"""The dialect-independent database layer: `DatabaseAPI`, the base every dialect extends, and the column markers.

A handle names a server, a database, a schema and a table, and connects only when it is entered or a statement needs
it. A call may name another database, schema or table: it then runs on a pooled clone of the handle, which borrows the
handle's connection when only the schema or the table differs. SQL is written once with `::name::`, `:name:` and `:?:`
placeholders (see `QueryAPI`); each dialect supplies its quoting, type tables, upsert and the `.sql` templates in its folder.

A table structure is a dictionary from column name to polars or Python type. `PrimaryKey`, `IdentityKey` and
`ForeignKey` wrap the type of a key column, and `Text` declares an unbounded string.
"""
import time
import uuid
import datetime
import threading
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing_extensions import Self
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Union, Callable, Any

from Library.Utility.Profiler import Timer
from Library.Database.Dataframe import DataframeAPI, pd, pl
from Library.Database.Query import QueryAPI
from Library.Utility.Service import ServiceAPI
from Library.Utility.Memory import memory_to_string
from Library.Logging import LoggingAPI
from Library.Utility.Path import PathAPI, traceback_package
from Library.Utility.Typing import MISSING, Missing

@dataclass
class IdentityKey:
    """
    A column whose values the database generates (a surrogate key).

    Args:
        dtype: The column type, an integer one.
        primary: If True the column is the primary key, or part of it; otherwise it is declared UNIQUE.
    """
    dtype: Union[type, pl.DataType]
    primary: bool = False

@dataclass
class PrimaryKey:
    """
    A primary key column; several in one structure form a composite key.

    Args:
        dtype: The column type.
    """
    dtype: Union[type, pl.DataType]

@dataclass
class ForeignKey:
    """
    A column referencing another table.

    Args:
        dtype: The column type.
        reference: The referenced column as SQL, `"Schema"."Table"("Column")`, followed by any clause such as
            `ON DELETE CASCADE`.
        primary: If True the column is also part of the primary key.
    """
    dtype: Union[type, pl.DataType]
    reference: str
    primary: bool = False

class Text:
    """
    Marks a structure column as unbounded text: declare the column as the class itself or an instance (`"Content": Text`).

    A plain string column becomes a bounded type on some dialects (`VARCHAR2(4000)` on Oracle), too short for
    free text such as a log record. `Text` maps to each dialect's unbounded type (`TEXT` on Postgres,
    `NVARCHAR(MAX)` on SQL Server, `CLOB` on Oracle) and reads back as a string column.
    """

class DatabaseAPI(ServiceAPI, DataframeAPI, ABC):
    """
    The base of every dialect: connection handling, schema changes, reads and writes against one server.

    Every call takes its target as `database`, `schema` and `table`. An omitted one falls back to the handle's own, and a
    list or tuple runs the call once per item. A dialect sets the type tables and the limits below and implements the
    abstract hooks (`_driver_`, `_quote_`, `_cast_`, `_limit_`, `_upsert_`); every other hook defaults to standard SQL
    and is overridden where an engine differs.
    """

    # The column list of a select that names none
    _ALL_: str = "*"
    # The database an administrative connection opens
    _ADMIN_: Union[str, None] = None
    # Renders the driver's placeholder for the n-th parameter of a statement, counted from 1
    _PARAMETER_TOKEN_: Callable[[int], str] | None = None
    # The most parameters one multi-row statement binds; `_chunks_` splits the rows by it
    _PARAMETER_LIMIT_: int = 1000
    # Joins the expected columns in the structure check
    _CHECK_SEPARATOR_: str = ",\n    "
    # The handles scope() bound, keyed by class and link; a context variable, so each thread and request has its own
    _SCOPES_: contextvars.ContextVar = contextvars.ContextVar("_SCOPES_", default=None)
    # The result of a catalog search that finds nothing
    _CATALOG_: pl.DataFrame = pl.DataFrame({"Database": [], "Schema": [], "Table": [], "Column": []})

    # The Python types a structure may declare a column with
    _PYTHON_DATATYPE_MAPPING_: dict = {
        bytes: pl.Binary,
        bool: pl.Boolean,
        int: pl.Int64,
        float: pl.Float64,
        str: pl.String,
        datetime.date: pl.Date,
        datetime.datetime: pl.Datetime
    }

    # Polars type to SQL type, set by each dialect: the name the catalog reports, then the name CREATE TABLE declares
    _CHECK_DATATYPE_MAPPING_: Union[dict, None] = None
    _CREATE_DATATYPE_MAPPING_: Union[dict, None] = None
    # The structure a call uses when it is given none; a subclass or an instance may set it
    _STRUCTURE_: dict[str, type | type[pl.DataType] | pl.DataType | IdentityKey | PrimaryKey | ForeignKey] | None = None

    def __init_subclass__(cls, **kwargs) -> None:
        """
        Loads the `.sql` templates from the dialect's own folder.

        Only a direct subclass, a dialect, carries templates; a class derived from a dialect inherits them.
        """
        super().__init_subclass__(**kwargs)
        if DatabaseAPI not in cls.__bases__: return
        module: str = traceback_package(package=cls.__module__)
        cls._CHECK_DATABASE_QUERY_ = QueryAPI(PathAPI(path="Database/Check.sql", module=module))
        cls._CREATE_DATABASE_QUERY_ = QueryAPI(PathAPI(path="Database/Create.sql", module=module))
        cls._DELETE_DATABASE_QUERY_ = QueryAPI(PathAPI(path="Database/Delete.sql", module=module))
        cls._REFACTOR_DATABASE_QUERY_ = QueryAPI(PathAPI(path="Database/Refactor.sql", module=module))
        cls._CHECK_SCHEMA_QUERY_ = QueryAPI(PathAPI(path="Schema/Check.sql", module=module))
        cls._CREATE_SCHEMA_QUERY_ = QueryAPI(PathAPI(path="Schema/Create.sql", module=module))
        cls._DELETE_SCHEMA_QUERY_ = QueryAPI(PathAPI(path="Schema/Delete.sql", module=module))
        cls._REFACTOR_SCHEMA_QUERY_ = QueryAPI(PathAPI(path="Schema/Refactor.sql", module=module))
        cls._CHECK_TABLE_QUERY_ = QueryAPI(PathAPI(path="Table/Check.sql", module=module))
        cls._CREATE_TABLE_QUERY_ = QueryAPI(PathAPI(path="Table/Create.sql", module=module))
        cls._DELETE_TABLE_QUERY_ = QueryAPI(PathAPI(path="Table/Delete.sql", module=module))
        cls._REFACTOR_TABLE_QUERY_ = QueryAPI(PathAPI(path="Table/Refactor.sql", module=module))
        cls._RENAME_COLUMN_QUERY_ = QueryAPI(PathAPI(path="Table/Rename.sql", module=module))
        cls._CHECK_STRUCTURE_QUERY_ = QueryAPI(PathAPI(path="Table/Structure.sql", module=module))
        cls._LIST_CATALOG_QUERY_ = QueryAPI(PathAPI(path="System/List.sql", module=module))
        cls._SEARCH_CATALOG_QUERY_ = QueryAPI(PathAPI(path="System/Search.sql", module=module))
        cls._LIST_SESSIONS_QUERY_ = QueryAPI(PathAPI(path="System/Sessions.sql", module=module))
        cls._KILL_SESSION_QUERY_ = QueryAPI(PathAPI(path="System/Kill.sql", module=module))
        cls._SIZE_CATALOG_QUERY_ = QueryAPI(PathAPI(path="System/Size.sql", module=module))

    def __init__(self, *,
                 host: str,
                 port: int,
                 user: str,
                 password: str,
                 admin: bool,
                 database: Union[str, None],
                 schema: Union[str, None],
                 table: Union[str, None],
                 legacy: bool,
                 migrate: bool,
                 autocommit: bool) -> None:
        """
        Args:
            host: The database host address.
            port: The database port number.
            user: The database username.
            password: The database password.
            admin: If True, connects to the dialect's administrative database instead of `database`.
            database: The default database of every call, or None.
            schema: The default schema of every call, or None.
            table: The default table of every call, or None.
            legacy: If True, returns Pandas DataFrames instead of Polars.
            migrate: If True, entering the handle creates or migrates its database, schema and table first.
            autocommit: If True, every statement commits on its own; otherwise `commit` ends the transaction.
        """
        super().__init__(legacy=legacy)

        self._host_: str = host
        self._port_: int = port
        self._user_: str = user
        self._password_: str = password
        self._admin_: bool = admin
        self._migrate_: bool = migrate
        self._autocommit_: bool = autocommit

        self._database_: Union[str, None] = database
        self._schema_: Union[str, None] = schema
        self._table_: Union[str, None] = table

        self._connection_ = None
        self._transaction_ = None
        self._cursor_ = None
        # Set on a clone: the handle it came from, and whether it is using that handle's connection
        self._origin_ = None
        self._borrowed_ = False
        # Clones by parameter hash, so repeated calls on another table reuse one handle; the lock guards the pool
        self._pool_ = {}
        self._lock_ = threading.RLock()

        self._log_ = LoggingAPI(*(value for value in (database, schema, table) if value is not None))

    @property
    @abstractmethod
    def _quote_(self) -> tuple[str, str]:
        """Returns the characters that open and close a quoted identifier."""
        raise NotImplementedError

    @abstractmethod
    def _cast_(self, column: str) -> str:
        """Returns the expression casting a column to text, so `search` can compare any type."""
        raise NotImplementedError

    @abstractmethod
    def _limit_(self, sql: str, limit: int) -> str:
        """Returns a select restricted to its first `limit` rows."""
        raise NotImplementedError

    @abstractmethod
    def _upsert_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str] = (), returning: Sequence[str] = (), rows: int = 1) -> str:
        """
        Builds the statement that inserts rows, or updates the ones whose key already exists.

        Args:
            target: The quoted table.
            columns: The columns each row carries.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.
            returning: The columns to return; none by default.
            rows: The number of rows the statement carries.

        Returns:
            The statement, its placeholders named as `_values_` names them.
        """
        raise NotImplementedError

    @abstractmethod
    def _driver_(self, admin: bool) -> Any:
        """
        Opens a connection with the dialect's driver.

        Args:
            admin: If True, connects to the administrative database.

        Returns:
            The driver's connection, its autocommit mode already set.
        """
        raise NotImplementedError

    def _borrow_(self, admin: bool) -> Any:
        """
        Finds the live connection this clone can share with the handle it was cloned from.

        Sharing is refused for an administrative connection, for a transactional one (two handles would share one
        transaction), for a disconnected origin and when `_link_` differs, as it does for another database.

        Args:
            admin: Whether an administrative connection is asked for.

        Returns:
            The origin's connection, or None when this handle must open its own.
        """
        origin = self._origin_
        if admin or origin is None or not self.autocommited() or not origin.connected(): return None
        return origin._connection_ if origin._link_ == self._link_ else None

    def _raw_(self) -> Any:
        """Returns a cursor that yields binary values as raw bytes; the driver's plain cursor by default."""
        return self._connection_.cursor()

    def _connect_(self, admin: bool = False) -> None:
        """
        Borrows the origin's connection or opens one, then opens this handle's own cursor on it.

        Args:
            admin: If True, connects to the administrative database.
        """
        shared = self._borrow_(admin)
        self._borrowed_ = shared is not None
        self._connection_ = shared if self._borrowed_ else self._driver_(admin=admin or self._admin_)
        self._transaction_ = False
        self._cursor_ = self._connection_.cursor()

    def __enter__(self) -> Self:
        """Connects, running the full migration first when the handle was built with `migrate=True`."""
        return self.migration() if self._migrate_ else self.connect()

    def _disconnect_(self) -> None:
        """Closes the cursor, and the connection too unless it is borrowed: its origin closes that one."""
        if self._cursor_ is not None:
            self._cursor_.close()
            self._cursor_ = None
        if self._connection_ is not None:
            if not self._borrowed_: self._connection_.close()
            self._connection_ = None
            self._borrowed_ = False

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        """Commits when the block succeeded, rolls back when it raised, then disconnects; see `ServiceAPI.__exit__`."""
        if exc_type or exc_val or exc_tb: self.rollback()
        else: self.commit()
        return super().__exit__(exc_type, exc_val, exc_tb)

    @staticmethod
    def _select_(target: str, columns: str) -> str:
        """Returns a SELECT of a column list that is already rendered."""
        return f"SELECT {columns} FROM {target}"

    @staticmethod
    def _condition_(sql: str, condition: Union[str, None]) -> str:
        """Returns the statement with a WHERE clause, or unchanged without a condition."""
        return f"{sql} WHERE {condition}" if condition else sql

    @staticmethod
    def _order_(sql: str, order: Union[str, None]) -> str:
        """Returns the statement with an ORDER BY clause, or unchanged without an order."""
        return f"{sql} ORDER BY {order}" if order else sql

    @staticmethod
    def _insert_(target: str, columns: str, values: str) -> str:
        """Returns an INSERT of one row; an empty column list inserts by position."""
        return f"INSERT INTO {target} ({columns}) VALUES ({values})" if columns else f"INSERT INTO {target} VALUES ({values})"

    @staticmethod
    def _update_(target: str, set_string: str) -> str:
        """Returns an UPDATE with the given assignments and no condition."""
        return f"UPDATE {target} SET {set_string}"

    @staticmethod
    def _delete_(target: str) -> str:
        """Returns a DELETE with no condition."""
        return f"DELETE FROM {target}"

    @staticmethod
    def _add_(target: str, column: str, datatype: str) -> str:
        """Returns the ALTER TABLE that adds a column."""
        return f"ALTER TABLE {target} ADD {column} {datatype}"

    @staticmethod
    def _drop_(target: str, column: str) -> str:
        """Returns the ALTER TABLE that drops a column."""
        return f"ALTER TABLE {target} DROP COLUMN {column}"

    @staticmethod
    def _concat_(frames: Sequence) -> pl.DataFrame:
        """
        Joins frames by row.

        Args:
            frames: The frames, all Polars or all Pandas.

        Returns:
            One frame, Polars column types widened to fit every part; an empty Polars frame when there are none.
        """
        if not frames: return pl.DataFrame()
        return pl.concat(frames, how="vertical_relaxed") if isinstance(frames[0], pl.DataFrame) else pd.concat(frames)

    @staticmethod
    def _unbounded_(dtype) -> bool:
        """Returns whether a structure dtype is `Text`, the class or an instance."""
        return dtype is Text or isinstance(dtype, Text)

    @classmethod
    def _normalize_(cls, dtype) -> type:
        """
        Reduces a structure dtype to the polars type class the type tables are keyed by.

        Args:
            dtype: A polars type or instance, a Python type, `Text` or a key wrapper.

        Returns:
            The polars type class.

        Raises:
            TypeError: If the dtype is none of those.
        """
        if isinstance(dtype, (IdentityKey, PrimaryKey, ForeignKey)): dtype = dtype.dtype
        if cls._unbounded_(dtype): return pl.String
        dtype = cls._PYTHON_DATATYPE_MAPPING_.get(dtype, dtype)
        if isinstance(dtype, type) and issubclass(dtype, pl.DataType): return dtype
        if isinstance(dtype, pl.DataType): return dtype.__class__
        raise TypeError(f"Not a valid Structure dtype: {dtype}")

    @classmethod
    def _mapped_(cls, mapping: dict, dtype) -> str:
        """
        Looks a structure dtype up in a dialect's type table.

        Args:
            mapping: The dialect's check or create type table.
            dtype: A structure dtype, key wrapper or plain type.

        Returns:
            The dialect's type name; an aware Datetime of any unit and zone takes the aware entry, since every engine stores
            one instant whatever zone it was written in.

        Raises:
            KeyError: If the table lacks the type.
            TypeError: If the dtype is not a type a structure accepts.
        """
        inner = dtype.dtype if isinstance(dtype, (IdentityKey, PrimaryKey, ForeignKey)) else dtype
        # Text and an aware Datetime have their own entries; normalizing first would fold them into String and naive Datetime.
        if cls._unbounded_(inner): return mapping[Text]
        return mapping[pl.Datetime(time_zone="UTC")] if isinstance(inner, pl.Datetime) and inner.time_zone else mapping[cls._normalize_(dtype)]

    def _target_(self, schema: str, table: str) -> str:
        """Returns the quoted `schema.table` name every statement is written against."""
        ql, qr = self._quote_
        return f"{ql}{schema}{qr}.{ql}{table}{qr}"

    def _quoted_(self, *columns: str, prefix: str = "") -> str:
        """Returns the quoted columns joined with commas, each behind an optional prefix such as `source.`."""
        ql, qr = self._quote_
        return ", ".join(f"{prefix}{ql}{c}{qr}" for c in columns)

    def _pairs_(self, columns: Sequence[str], left: str, right: str, separator: str = ", ") -> str:
        """
        Builds `left.column = right.column` for each column.

        Args:
            columns: The column names.
            left: The prefix of the left side.
            right: The prefix of the right side.
            separator: The text between pairs: a comma for assignments, ` AND ` for a join condition.

        Returns:
            The joined pairs.
        """
        return separator.join(f"{self._quoted_(column, prefix=left)} = {self._quoted_(column, prefix=right)}" for column in columns)

    @staticmethod
    def _updatable_(columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str]) -> list:
        """Returns the columns an upsert may overwrite: neither keys nor excluded ones."""
        return [column for column in columns if column not in keys and column not in exclude]

    def _matched_(self, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str]) -> str:
        """
        Builds the WHEN clauses of a MERGE between `target` and `source`.

        Args:
            columns: The columns each row carries.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.

        Returns:
            The clauses; a matched row is left alone when no column may be updated.
        """
        updates = self._pairs_(self._updatable_(columns, keys, exclude), "target.", "source.")
        matched = f" WHEN MATCHED THEN UPDATE SET {updates}" if updates else ""
        return f"{matched} WHEN NOT MATCHED THEN INSERT ({self._quoted_(*columns)}) VALUES ({self._quoted_(*columns, prefix='source.')})"

    @staticmethod
    def _binding_(column: str, index: int = MISSING) -> str:
        """Returns the parameter name of a column, numbered by row when a statement carries several rows."""
        return column if index is MISSING else f"{column}_{index}"

    def _values_(self, columns: Sequence[str], rows: int = 1) -> str:
        """
        Builds the placeholders of a VALUES list.

        Args:
            columns: The columns each row binds.
            rows: The number of rows; a single row binds plain column names, several bind numbered ones.

        Returns:
            One parenthesized group per row, comma separated.
        """
        return ", ".join("(" + ", ".join(QueryAPI.named(self._binding_(column, MISSING if rows == 1 else index)) for column in columns) + ")" for index in range(rows))

    @staticmethod
    def _records_(frame: Union[pd.DataFrame, pl.DataFrame]) -> list:
        """Returns a frame's rows as dictionaries, whether it is Polars or Pandas."""
        return frame.to_dicts() if hasattr(frame, "to_dicts") else frame.to_dict("records")

    @classmethod
    def _scalar_(cls, frame: Union[pd.DataFrame, pl.DataFrame]) -> Any:
        """Returns the first value of the first row, or None for an empty frame."""
        records = cls._records_(frame)
        return next(iter(records[0].values())) if records else None

    @classmethod
    def _column_(cls, frame: Union[pd.DataFrame, pl.DataFrame]) -> list:
        """Returns the first column of a frame as a list."""
        return [next(iter(row.values())) for row in cls._records_(frame)]

    @staticmethod
    def _hierarchy_(database: Any, schema: Any, table: Any) -> dict:
        """
        Checks that a target names every level above it, and returns the levels given.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            The non-empty levels by name, ready to fill a template.

        Raises:
            ValueError: If no level is given, a table lacks its schema or database, or a schema lacks its database.
        """
        if table and (not database or not schema): raise ValueError("Schema and Database must be provided to operate on a Table")
        if schema and not database: raise ValueError("Database must be provided to operate on a Schema")
        if not database and not schema and not table: raise ValueError("At least one structure must be specified")
        return {k: v for k, v in {"database": database, "schema": schema, "table": table}.items() if v}

    @staticmethod
    def _require_(database: Any, schema: Any, table: Any, action: str) -> None:
        """
        Checks that a call on a table's rows or columns has a full target.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            action: What the caller is doing, for the error message.

        Raises:
            ValueError: If any of the three is missing.
        """
        if not database or not schema or not table: raise ValueError(f"Database, Schema and Table must be provided to {action}")

    @property
    def _params_(self) -> dict:
        """Returns the constructor arguments that rebuild this handle, used to clone it and to key the clone pool."""
        keys = ["_host_", "_port_", "_user_", "_password_", "_admin_", "_database_", "_schema_", "_table_", "_legacy_", "_migrate_", "_autocommit_"]
        return {k.strip("_"): v for k, v in self.__dict__.items() if k in keys}

    @property
    def _link_(self) -> tuple:
        """Returns what identifies a physical connection: every parameter except schema, table, legacy and migrate."""
        return self._host_, self._port_, self._user_, self._password_, self._admin_, self._database_, self._autocommit_

    @property
    def _hash_(self) -> int:
        """Returns the clone pool key of this handle's own parameters."""
        return hash(tuple(sorted(self._params_.items())))

    def _query_(self, query: QueryAPI, **kwargs) -> tuple[str, list[Union[int, str]], dict]:
        """
        Compiles a query with the handle's database, schema and table as default template values.

        Args:
            query: The query.
            **kwargs: Template and parameter values, which override the defaults.

        Returns:
            The SQL text, the order its parameters bind in, and the values merged with the defaults.
        """
        defaults = {}
        if self.database is not None: defaults["database"] = self.database
        if self.schema is not None: defaults["schema"] = self.schema
        if self.table is not None: defaults["table"] = self.table
        kwargs = {**defaults, **kwargs}
        sql, configuration = query.compile(self._PARAMETER_TOKEN_, **kwargs)
        return sql, configuration, kwargs

    def _described_(self) -> tuple:
        """
        Maps the driver's cursor-description type codes to polars types, for columns outside the structure.

        Returns:
            (type code, polars type) pairs; empty here, so every unmapped column is inferred by polars.
        """
        return ()

    def _frame_(self, result, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Builds a frame from fetched rows, typed by the structure first and the driver's description second.

        Args:
            result: What a fetch returned: None, one row or a list of rows.
            legacy: If True, returns a Pandas DataFrame; the handle's setting when omitted.

        Returns:
            The frame, its columns in cursor order.
        """
        if result is None: rows = []
        elif isinstance(result, list): rows = result
        elif isinstance(result, tuple): rows = [result]
        else: rows = list(result)
        schema = {}
        described = self._described_()
        for col_name, type_code, *_ in self._cursor_.description or []:
            # The declared type wins: a driver's code cannot tell every type apart
            if self._STRUCTURE_ and col_name in self._STRUCTURE_:
                schema[col_name] = self._normalize_(self._STRUCTURE_[col_name])
            else:
                schema[col_name] = next((p for d, p in described if type_code == d), None)
        return self.frame(data=rows, schema=schema, legacy=legacy)

    @staticmethod
    def _row_(name: str, datatype: str, is_pk: int, is_fk: int) -> str:
        """
        Renders one declared column as a row of the structure check's expected side.

        Args:
            name: The column name.
            datatype: The type name the engine's catalog reports.
            is_pk: 1 for a primary key column, else 0.
            is_fk: 1 for a foreign key column, else 0.

        Returns:
            The row as SQL, a VALUES tuple here.
        """
        return f"('{name}', '{datatype}', {is_pk}, {is_fk})"

    def _check_(self, structure: Union[dict, None] = None) -> str:
        """
        Renders a structure as the expected side of the structure check.

        Args:
            structure: The table structure definition, defaulting to the handle's.

        Returns:
            One `_row_` per column, joined with `_CHECK_SEPARATOR_`.
        """
        structure = structure if structure is not None else self._STRUCTURE_
        return self._CHECK_SEPARATOR_.join(self._row_(name, self._mapped_(self._CHECK_DATATYPE_MAPPING_, dtype), int(self.primary(dtype)), int(isinstance(dtype, ForeignKey))) for name, dtype in structure.items())

    def _datatype_(self, dtype, *, indexed: bool = False) -> str:
        """
        Names the type a column is created with.

        Args:
            dtype: A structure dtype, key wrapper or plain type.
            indexed: Whether the column is a key, for a dialect whose unbounded string cannot be indexed.

        Returns:
            The dialect's type name.
        """
        return self._mapped_(self._CREATE_DATATYPE_MAPPING_, dtype)

    def _identity_(self) -> str:
        """Returns the clause that makes a column a generated identity."""
        return " GENERATED ALWAYS AS IDENTITY"

    def _declare_(self, dtype, inline: bool = False) -> str:
        """
        Renders a column's type with its identity, uniqueness and reference clauses.

        Args:
            dtype: A structure dtype, key wrapper or plain type.
            inline: If True, a primary key is declared on the column itself, for an ALTER TABLE, which has no
                table-level clause.

        Returns:
            The declaration that follows the column name.
        """
        datatype = self._datatype_(dtype, indexed=isinstance(dtype, (IdentityKey, PrimaryKey, ForeignKey)))
        # The identity clause follows the type directly: Oracle accepts no constraint between the two
        if isinstance(dtype, IdentityKey): datatype += self._identity_()
        if inline and self.primary(dtype): datatype += " PRIMARY KEY"
        if isinstance(dtype, IdentityKey) and not dtype.primary: datatype += " UNIQUE"
        if isinstance(dtype, ForeignKey): datatype += f" REFERENCES {dtype.reference}"
        return datatype

    def _create_(self, structure: Union[dict, None] = None) -> str:
        """
        Renders a structure as the body of a CREATE TABLE.

        Args:
            structure: The table structure definition, defaulting to the handle's.

        Returns:
            The column declarations, then one PRIMARY KEY clause over every primary column.
        """
        structure = structure if structure is not None else self._STRUCTURE_
        definitions = [f"{self._quoted_(name)} {self._declare_(dtype)}" for name, dtype in structure.items()]
        keys = [name for name, dtype in structure.items() if self.primary(dtype)]
        if keys: definitions.append(f"PRIMARY KEY ({self._quoted_(*keys)})")
        return ",\n    ".join(definitions)

    @staticmethod
    def primary(dtype: Any) -> bool:
        """
        Checks whether a structure dtype takes part in the primary key.

        Args:
            dtype: A structure dtype, key wrapper or plain type.

        Returns:
            True for a primary key, or an identity or foreign key declared primary.
        """
        return isinstance(dtype, PrimaryKey) or (isinstance(dtype, (IdentityKey, ForeignKey)) and dtype.primary)

    def _structure_keys_(self) -> list:
        """Returns the primary key columns of the handle's own structure, empty without one."""
        if not self._STRUCTURE_: return []
        return [name for name, dtype in self._STRUCTURE_.items() if self.primary(dtype)]

    def _route_(self, method: str, database: Any, schema: Any, table: Any, args: tuple = (), **kwargs) -> Union[tuple[str | None, str | None, str | None], list]:
        """
        Resolves a call's target against the handle's defaults, running the call once per item when a level is a list.

        Args:
            method: The name of the public method being routed.
            database: Target database(s); MISSING takes the handle's.
            schema: Target schema(s); MISSING takes the handle's.
            table: Target table(s); MISSING takes the handle's.
            args: Positional arguments passed on to each repeated call.
            **kwargs: Keyword arguments passed on to each repeated call.

        Returns:
            The resolved (database, schema, table), or the list of results when the call was repeated; the caller tells
            the two apart by type.

        Raises:
            ValueError: If `refactor` is given several targets and a list of names of another length.
        """
        db = database if database is not MISSING else self._database_
        sc = schema if schema is not MISSING else self._schema_
        tb = table if table is not MISSING else self._table_
        def resolve_refactor(items, field_name):
            """
            Renames each item to the name at the same position; a plain repeat would give every item the whole list of names.

            Args:
                items: The structures to rename.
                field_name: The level they belong to: Database, Schema or Table.

            Returns:
                The handle in a list, marking the call as repeated.

            Raises:
                ValueError: If the names and the items differ in length.
            """
            names = kwargs.get("name")
            if not isinstance(names, (list, tuple)) or len(names) != len(items):
                raise ValueError(f"Name must be a list/tuple of the same length as {field_name}")
            for item, n in zip(items, names):
                kw = {"database": db, "schema": sc, "table": tb}
                kw.update({k: v for k, v in kwargs.items() if k != "name"})
                kw.update({field_name.lower(): item, "name": n})
                getattr(self, method)(*args, **kw)
            return [self]
        # The parts of a repeated read stay Polars so they can be joined; the caller converts the whole once
        if isinstance(db, (list, tuple)):
            if method == "refactor" and isinstance(kwargs.get("name"), (list, tuple)): return resolve_refactor(db, "Database")
            return [getattr(self, method)(*args, database=d, schema=sc, table=tb, **{**kwargs, "legacy": False} if "legacy" in kwargs else kwargs) for d in db]
        if isinstance(sc, (list, tuple)):
            if method == "refactor" and isinstance(kwargs.get("name"), (list, tuple)): return resolve_refactor(sc, "Schema")
            return [getattr(self, method)(*args, database=db, schema=s, table=tb, **{**kwargs, "legacy": False} if "legacy" in kwargs else kwargs) for s in sc]
        if isinstance(tb, (list, tuple)):
            if method == "refactor" and isinstance(kwargs.get("name"), (list, tuple)): return resolve_refactor(tb, "Table")
            return [getattr(self, method)(*args, database=db, schema=sc, table=t, **{**kwargs, "legacy": False} if "legacy" in kwargs else kwargs) for t in tb]
        return db, sc, tb

    def _clone_(self, method: str, args: tuple, database: Any, schema: Any, table: Any, admin: Any, **kwargs) -> Union[Self, None]:
        """
        Runs a method on the clone that owns a target, when that target is not this handle's own.

        Args:
            method: The name of the method to run.
            args: Its positional arguments.
            database: Target database.
            schema: Target schema.
            table: Target table.
            admin: Whether the call needs the administrative connection; MISSING takes the handle's setting.
            **kwargs: Its keyword arguments.

        Returns:
            What the method returned on the connected clone, or None when this handle is the right one to run it.
        """
        target_admin = admin if admin is not MISSING else self._admin_
        db = self.clone(database=database, schema=schema, table=table, admin=target_admin)
        if db is not self:
            db.connect()
            return getattr(db, method)(*args, database=database, schema=schema, table=table, admin=admin, **kwargs)
        return None

    def _forward_(self, method: str, query: QueryAPI, args: tuple, database: Any, schema: Any, table: Any, admin: Any, kwargs: dict) -> tuple[Union[Self, None], dict]:
        """
        Sends an execution to the handle that owns its target.

        Args:
            method: The name of the executing method.
            query: The query.
            args: Its positional parameters.
            database: Target database(s).
            schema: Target schema(s).
            table: Target table(s).
            admin: Whether the call needs the administrative connection.
            kwargs: Its named parameters.

        Returns:
            The handle the execution ran on, or None when the caller must run it itself, and the named parameters with the
            target added. A fetch must follow on the returned handle, whose cursor holds the result.
        """
        routed = self._route_(method, database, schema, table, args=(query, *args), admin=admin, **kwargs)
        if isinstance(routed, list): return self, kwargs
        database, schema, table = routed
        forwarded = self._clone_(method, (query, *args), database, schema, table, admin, **kwargs)
        if forwarded is not None: return forwarded, kwargs
        return None, {**kwargs, **{key: value for key, value in {"database": database, "schema": schema, "table": table}.items() if value is not MISSING}}

    def _expand_(self, query: QueryAPI, frame: pl.DataFrame, **kwargs) -> pl.DataFrame:
        """
        Repeats a catalog query inside each database it listed, since a catalog shows the tables of the connected one only.

        Args:
            query: The catalog query.
            frame: Its result on the administrative connection.
            **kwargs: The remaining values of the query.

        Returns:
            The joined results, keeping the first result's rows for a database that returned none.
        """
        databases = frame["Database"].unique().to_list()
        frames = []
        for name in databases:
            expanded = self.executeone(query, database=name, admin=False, **kwargs).fetchall(legacy=False)
            frames.append(expanded if not expanded.is_empty() else frame.filter(pl.col("Database") == name))
        return self._concat_(frames) if frames else frame

    def _close_(self, label: str, action: Callable) -> Self:
        """
        Ends the open transaction, if there is one.

        Args:
            label: The operation name the log lines carry.
            action: The driver's commit or rollback.

        Returns:
            Self reference; nothing runs when disconnected, in autocommit mode or with no transaction open.
        """
        if not self.connected(): self._log_.debug(lambda: f"{label} Operation: Skipped (Not Connected)")
        elif self.autocommited(): self._log_.debug(lambda: f"{label} Operation: Skipped (Autocommit Enabled)")
        elif not self.transitioned(): self._log_.debug(lambda: f"{label} Operation: Skipped (No Open Transaction)")
        else:
            timer = Timer().start()
            action()
            self._transaction_ = False
            timer.stop()
            self._log_.debug(lambda: f"{label} Operation: Closed Transaction ({timer.result()})")
        return self

    def _rows_(self, label: str, fetch: Callable, legacy: Union[bool, Missing]) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Fetches from the cursor into a frame, timed and logged, rolling back on failure.

        Args:
            label: The operation name the log lines carry.
            fetch: The cursor call.
            legacy: If True, returns a Pandas DataFrame; the handle's setting when omitted.

        Returns:
            The frame.
        """
        timer, df = self._fetch_(callback=lambda: self._frame_(fetch(), legacy=legacy), abort=self.rollback)
        self._log_.debug(lambda: f"{label} Operation: Fetched {len(df)} Data Points ({timer.result()})")
        return df

    def _timed_(self, label: str, *callbacks: Callable) -> None:
        """
        Runs the steps of one migration stage in order and logs the time they took.

        Args:
            label: The stage the log line names.
            *callbacks: The steps.
        """
        timer = Timer().start()
        for callback in callbacks: callback()
        timer.stop()
        self._log_.info(lambda: f"Migration Operation: Migrated {label} ({timer.result()})")

    def _provision_(self, operation: str, database: Any, schema: Any, kwargs: dict) -> None:
        """
        Creates the database and the schema a table is about to live in, when they are missing.

        Args:
            operation: The operation name the log lines carry.
            database: Target database; an empty one is skipped.
            schema: Target schema; an empty one is skipped.
            kwargs: The values the creation templates are filled with.
        """
        if database and not self.exists(database=database, schema=None, table=None):
            self._log_.warning(lambda: f"{operation} Operation: Missing {database} Database")
            self.executeone(self._CREATE_DATABASE_QUERY_, **kwargs, admin=True).commit()
            self._log_.alert(lambda: f"{operation} Operation: Created {database} Database")
        if schema and not self.exists(database=database, schema=schema, table=None):
            self._log_.warning(lambda: f"{operation} Operation: Missing {schema} Schema")
            self.executeone(self._CREATE_SCHEMA_QUERY_, **kwargs, admin=False).commit()
            self._log_.alert(lambda: f"{operation} Operation: Created {schema} Schema")

    def _build_(self, operation: str, table: Any, kwargs: dict, structure: dict, recreate: bool = False) -> None:
        """
        Creates a table from its structure, dropping it first when it is rebuilt.

        Args:
            operation: The operation name the log lines carry.
            table: The table name.
            kwargs: The database, schema and table the statements run against.
            structure: The table structure definition.
            recreate: If True, drops the existing table first.
        """
        if recreate: self.executeone(self._DELETE_TABLE_QUERY_, **kwargs, admin=False).commit()
        else: self._log_.warning(lambda: f"{operation} Operation: Missing {table} Table")
        # The statement is ddl()'s, so what a reviewer reads is what runs.
        statement = self.ddl(database=kwargs.get("database"), schema=kwargs.get("schema"), table=table, structure=structure)
        self.executeone(QueryAPI(statement), **kwargs, admin=False).commit()
        self._log_.alert(lambda: f"{operation} Operation: {'Recreated' if recreate else 'Created'} {table} Table")

    def _repoint_(self, owner: str, name: str, clause: str, database: Any, table: Any) -> None:
        """
        Replaces one foreign key with the same key referencing another table.

        Args:
            owner: The table holding the key, already quoted.
            name: The constraint name.
            clause: The new constraint definition.
            database: The database holding both tables.
            table: The table the key now references, for the log line.
        """
        constraint = self._quoted_(name)
        self.executeone(QueryAPI(f"ALTER TABLE {owner} DROP CONSTRAINT {constraint}"), database=database, admin=False)
        self.executeone(QueryAPI(f"ALTER TABLE {owner} ADD CONSTRAINT {constraint} {clause}"), database=database, admin=False)
        self._log_.alert(lambda: f"Realign Operation: Repointed {name} · To {table}")

    @property
    def database(self) -> Union[str, None]:
        """Returns the database this handle connects to, the administrative one for an admin handle or when none was given."""
        if self._admin_ or not self._database_: return self._ADMIN_
        return self._database_

    @property
    def schema(self) -> Union[str, None]:
        """Returns the current schema name."""
        return self._schema_

    @property
    def table(self) -> Union[str, None]:
        """Returns the current table name."""
        return self._table_

    @property
    def rowcount(self) -> int:
        """Returns the number of rows affected by the last executed statement."""
        return self._cursor_.rowcount if self._cursor_ is not None else 0

    def connected(self) -> bool:
        """
        Checks whether the connection is live, dropping one the server has closed so the next connect opens a fresh one.

        Returns:
            True with a live connection, and also with one lost inside an open transaction: replacing it would silently
            lose the transaction's work, so its next statement or commit raises instead.
        """
        if self._connection_ is None or self._cursor_ is None: return False
        if (self._transaction_ is True and not self.autocommited()) or not self._lost_(): return True
        self._log_.warning(lambda: "Connect Operation: Lost · The server closed the connection · Reconnecting")
        self._connection_, self._cursor_ = None, None
        return False

    def _lost_(self) -> bool:
        """Returns whether the server closed the connection; False for a driver that does not report it."""
        return False

    def disconnected(self) -> bool:
        """Checks if the database connection is closed."""
        return self._connection_ is None and self._cursor_ is None

    def autocommited(self) -> bool:
        """Checks if autocommit mode is enabled."""
        return self._autocommit_ is True

    def transitioned(self) -> bool:
        """Checks if a transaction is currently open."""
        return self._transaction_ is True

    def databased(self) -> bool:
        """Checks if a database is currently selected."""
        return self.database is not None

    def schemed(self) -> bool:
        """Checks if a schema is currently selected."""
        return self.schema is not None

    def tabled(self) -> bool:
        """Checks if a table is currently selected."""
        return self.table is not None

    def structured(self) -> bool:
        """Checks if a table structure is defined."""
        return self._STRUCTURE_ is not None

    @classmethod
    @contextmanager
    def scope(cls, **params) -> Any:
        """
        Binds one connection to the enclosing block, for every attach() nested inside it to reuse.

        A caller that makes several calls in a row otherwise pays a fresh connection for each, and a connection is the
        expensive part by an order of magnitude: the server builds a backend process for it. Scoping one to the unit of work
        spends that once. The binding lives in a context variable, so concurrent requests never see each other's connection,
        and it is released when the block exits. A connection is never reused across scopes, which is what keeps the count
        bounded by work in flight rather than by uptime.

        The binding is lazy: the connection opens on the first attach() that needs it, so wrapping a unit of work that turns
        out to touch nothing costs nothing.

        Args:
            **params: Connection parameters, as passed to the constructor.

        Returns:
            A context manager yielding the bound instance.
        """
        db = cls(**params)
        scopes = {**(cls._SCOPES_.get() or {}), (cls, db._link_): db}
        token = cls._SCOPES_.set(scopes)
        try: yield db
        finally:
            cls._SCOPES_.reset(token)
            db.disconnect()

    @classmethod
    @contextmanager
    def attach(cls, **params) -> Any:
        """
        Yields the connection an enclosing scope() bound, or opens one for this block when there is none.

        Args:
            **params: Connection parameters, as passed to the constructor.

        Returns:
            A context manager yielding a connected instance.
        """
        db = cls(**params)
        scoped = (cls._SCOPES_.get() or {}).get((cls, db._link_))
        if scoped is not None:
            if scoped.disconnected(): scoped.connect()
            yield scoped
            return
        with db as opened: yield opened

    def sibling(self) -> Self:
        """
        Creates an unconnected instance with the same parameters, for work that needs a connection of its own.

        Returns:
            A new DatabaseAPI instance.
        """
        return self.__class__(**self._params_)

    def clone(self, **kwargs) -> Self:
        """
        Returns a handle with some parameters changed, reusing the one already cloned for the same parameters.

        Args:
            **kwargs: The connection or structural parameters to change; a MISSING one keeps this handle's value.

        Returns:
            The pooled clone, unconnected when new, or this handle itself when nothing differs.
        """
        params = self._params_
        for k, v in kwargs.items():
            if v is not MISSING: params[k] = v
        key = hash(tuple(sorted(params.items())))
        if key == self._hash_:
            self._log_.debug(lambda: "Clone Operation: Skipped (Parameters match self)")
            return self
        with self._lock_:
            if key in self._pool_:
                self._log_.debug(lambda: "Clone Operation: Skipped (Retrieved from pool)")
                return self._pool_[key]
            self._log_.debug(lambda: "Clone Operation: Created (Added to pool)")
            clone = self.__class__(**params)
            clone._origin_ = self
            self._pool_[key] = clone
            return clone

    def disconnect(self) -> bool:
        """
        Closes the database connection, after every pooled clone's, and clears the clone pool.

        Returns:
            Self reference.
        """
        with self._lock_:
            # Clones close first: they may hold cursors on this handle's connection
            for db in self._pool_.values():
                db.disconnect()
            self._pool_.clear()
        return super().disconnect()

    def _clones_(self) -> list[Self]:
        """Returns the pooled clones whose transactions end with this handle's; none in autocommit mode."""
        if self.autocommited(): return []
        with self._lock_: return [*self._pool_.values()]

    def commit(self) -> Self:
        """
        Commits this handle's open transaction, then its clones'; nothing to do in autocommit mode.

        A call on another database, schema or table ran on a clone, on a connection and a transaction of its own. They commit
        one after the other, so a failure leaves the ones before it committed.

        Returns:
            Self reference.
        """
        self._close_("Commit", lambda: self._connection_.commit())
        for db in self._clones_(): db.commit()
        return self

    def rollback(self) -> Self:
        """
        Rolls back this handle's open transaction and its clones'; nothing to do in autocommit mode.

        Returns:
            Self reference.
        """
        # The clones go first: their work is undone even when this handle's connection was lost
        for db in self._clones_(): db.rollback()
        return self._close_("Rollback", lambda: self._connection_.rollback())

    def fetchone(self, *, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Fetches the next row of a query result set.

        Args:
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame containing the fetched row.
        """
        return self._rows_("Fetch One", lambda: self._cursor_.fetchone(), legacy)

    def fetchmany(self, *, n: int, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Fetches the next set of rows of a query result.

        Args:
            n: The number of rows to fetch.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame containing the fetched rows.
        """
        return self._rows_("Fetch Many", lambda: self._cursor_.fetchmany(n), legacy)

    def fetchall(self, *, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Fetches all remaining rows of a query result.

        Args:
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame containing the fetched rows.
        """
        return self._rows_("Fetch All", lambda: self._cursor_.fetchall(), legacy)

    def executeone(self, query: QueryAPI, *args, database: Union[str, Sequence, None, Missing] = MISSING, schema: Union[str, Sequence, None, Missing] = MISSING, table: Union[str, Sequence, None, Missing] = MISSING, admin: Union[bool, Missing] = MISSING, **kwargs) -> Self:
        """
        Executes a query with a single set of parameters.

        Args:
            query: The QueryAPI instance to execute.
            *args: Values of the positional placeholders, in order.
            database: Target database.
            schema: Target schema.
            table: Target table.
            admin: If True, executes with administrative privileges.
            **kwargs: Additional query parameters.

        Returns:
            The handle the query ran on, a clone when the target is not this handle's own: fetch from it.

        Raises:
            KeyError: If the query names a parameter that was not given.
            ValueError: If there are fewer positional values than placeholders.
        """
        forwarded, kwargs = self._forward_("executeone", query, args, database, schema, table, admin, kwargs)
        if forwarded is not None: return forwarded
        sql, configuration, kwargs = self._query_(query, **kwargs)
        parameters = query.bind(configuration, *args, **kwargs) if configuration else None
        def _execute_():
            """Runs the statement; with no parameters the driver is given none, so it leaves a `%` in the SQL alone."""
            if parameters is not None: self._cursor_.execute(sql, parameters)
            else: self._cursor_.execute(sql)
            self._transaction_ = True
        timer = self._execute_(callback=_execute_, abort=self.rollback)
        self._log_.debug(lambda: f"Execute One Operation: Executed ({timer.result()})")
        return self

    def executemany(self, query: QueryAPI, *args, database: Union[str, Sequence, None, Missing] = MISSING, schema: Union[str, Sequence, None, Missing] = MISSING, table: Union[str, Sequence, None, Missing] = MISSING, admin: Union[bool, Missing] = MISSING, **kwargs) -> Self:
        """
        Executes a query repeatedly with a batch of parameters.

        Args:
            query: The QueryAPI instance to execute.
            *args: The rows, or one collection of rows: all tuples, all lists or all dictionaries.
            database: Target database.
            schema: Target schema.
            table: Target table.
            admin: If True, executes with administrative privileges.
            **kwargs: Additional query parameters, shared by every row.

        Returns:
            The handle the query ran on, a clone when the target is not this handle's own.

        Raises:
            ValueError: If the batch is empty, holds anything but rows or mixes row types.
        """
        forwarded, kwargs = self._forward_("executemany", query, args, database, schema, table, admin, kwargs)
        if forwarded is not None: return forwarded
        batch = self.flatten(args[0]) if len(args) == 1 else self.flatten(args)
        if not batch or not all(isinstance(row, (list, tuple, dict)) for row in batch):
            e = ValueError("Expecting batch as tuple/list of tuples/lists or tuple/list of dicts")
            self._log_.failure(lambda: f"Execute Many Operation: Failed · {e}")
            raise e
        if not all(isinstance(row, type(batch[0])) for row in batch):
            e = ValueError("Expecting batch to be the same type (all tuples, all lists, or all dicts)")
            self._log_.failure(lambda: f"Execute Many Operation: Failed · {e}")
            raise e
        sql, configuration, kwargs = self._query_(query, **kwargs)
        parameters = []
        # A row's own values override the ones shared by the batch
        for row in batch:
            if isinstance(row, dict): parameters.append(query.bind(configuration, **{**kwargs, **row}))
            else: parameters.append(query.bind(configuration, *row, **kwargs))
        def _execute_():
            """Runs the statement once per row."""
            self._cursor_.executemany(sql, parameters)
            self._transaction_ = True
        timer = self._execute_(callback=_execute_, abort=self.rollback)
        self._log_.debug(lambda: f"Execute Many Operation: Executed ({timer.result()})")
        return self

    def execute(self, query: QueryAPI, *args, database: Union[str, Sequence, None, Missing] = MISSING, schema: Union[str, Sequence, None, Missing] = MISSING, table: Union[str, Sequence, None, Missing] = MISSING, admin: Union[bool, Missing] = MISSING, **kwargs) -> Self:
        """
        Executes a query, handling either single or multiple parameter sets automatically.

        Args:
            query: The QueryAPI instance to execute.
            *args: The parameters: one row, a collection of rows, a dataclass or a DataFrame; none runs the query once.
            database: Target database.
            schema: Target schema.
            table: Target table.
            admin: If True, executes with administrative privileges.
            **kwargs: Additional query parameters.

        Returns:
            The handle the query ran on, a clone when the target is not this handle's own: fetch from it. Self reference when
            there are no rows to run.
        """
        if not args:
            return self.executeone(query, database=database, schema=schema, table=table, admin=admin, **kwargs)
        data = args[0] if len(args) == 1 else args
        columns, records, multiple = self.parse(data)
        if not records: return self
        if multiple:
            return self.executemany(query, records, database=database, schema=schema, table=table, admin=admin, **kwargs)
        if columns:
            return self.executeone(query, database=database, schema=schema, table=table, admin=admin, **{**kwargs, **records[0]})
        return self.executeone(query, *records[0], database=database, schema=schema, table=table, admin=admin, **kwargs)

    def binary(self, query: QueryAPI, **kwargs) -> Union[tuple, None]:
        """
        Executes a query and reads its first row with every binary value as raw bytes, on a cursor each driver
        prepares for it, so a large blob arrives without a text encoding in between.

        Args:
            query: The QueryAPI instance to execute.
            **kwargs: Query parameters.

        Returns:
            The first row, or None when the query returns none.
        """
        sql, configuration, kwargs = self._query_(query, **kwargs)
        parameters = query.bind(configuration, **kwargs) if configuration else None
        def _read_():
            """Runs the query on the raw cursor and returns its first row, closing the cursor on every path."""
            cursor = self._raw_()
            try:
                if parameters is not None: cursor.execute(sql, parameters)
                else: cursor.execute(sql)
                return cursor.fetchone()
            finally: cursor.close()
        timer, row = self._fetch_(callback=_read_, abort=self.rollback)
        self._log_.debug(lambda: f"Binary Operation: Fetched ({timer.result()})")
        return row

    def list(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               system: bool = False,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Lists available databases, schemas, and tables.

        Args:
            database: Target database(s), each a LIKE pattern.
            schema: Target schema(s), each a LIKE pattern.
            table: Target table(s), each a LIKE pattern.
            system: If True, includes system tables.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame of Database, Schema and Table; a database listed without tables has None in the last two.
        """
        routed = self._route_("list", database, schema, table, system=system, legacy=legacy)
        if isinstance(routed, list): return self.frame(self._concat_(routed), legacy=legacy)
        database, schema, table = routed
        database = database or "%"
        schema = schema or "%"
        table = table or "%"
        system = 1 if system else 0
        self._log_.debug(lambda: "List Operation: Fetching structural catalog")
        df = self.executeone(self._LIST_CATALOG_QUERY_, database=database, schema=schema, table=table, system=system, admin=True).fetchall(legacy=False)
        if df.is_empty() or "Database" not in df.columns:
            return self.frame(df, legacy=legacy)
        return self.frame(self._expand_(self._LIST_CATALOG_QUERY_, df, schema=schema, table=table, system=system), legacy=legacy)

    def search(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               column: Union[str, Sequence, None] = None,
               row: Union[int, float, str, None] = None,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Searches the catalog for columns by name, and those columns for a value.

        Args:
            database: Target database(s), each a LIKE pattern.
            schema: Target schema(s), each a LIKE pattern.
            table: Target table(s), each a LIKE pattern.
            column: Target column(s) to search in, each a LIKE pattern; every column when omitted.
            row: The value to search for, compared with each column's text; None matches on the column name alone.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame of Database, Schema, Table and Column, one row per matching column.

        Raises:
            ValueError: If neither a column nor a row is given.
        """
        if column is None and row is None:
            raise ValueError("Column or Row must be provided to search")
        routed = self._route_("search", database, schema, table, column=column, row=row, legacy=legacy)
        if isinstance(routed, list): return self.frame(self._concat_(routed), legacy=legacy)
        database, schema, table = routed
        if isinstance(column, (list, tuple)):
            return self.frame(self._concat_([self.search(database=database, schema=schema, table=table, column=c, row=row, legacy=False) for c in column]), legacy=legacy)
        database = database or "%"
        schema = schema or "%"
        table = table or "%"
        column = column or "%"
        self._log_.debug(lambda: "Search Operation: Searching catalog")
        # The column catalog covers the connected database only, so each database is searched on a connection of its own
        databases = self.executeone(self._LIST_CATALOG_QUERY_, database=database, schema="%", table="%", system=0, admin=True).fetchall(legacy=False)
        if databases.is_empty() or "Database" not in databases.columns:
            return self.frame(self._CATALOG_, legacy=legacy)
        catalog_frames = []
        for db_name in databases["Database"].unique().to_list():
            df = self.executeone(self._SEARCH_CATALOG_QUERY_, database=db_name, schema=schema, table=table, column=column, admin=False).fetchall(legacy=False)
            if not df.is_empty():
                catalog_frames.append(df)
        catalog = self._concat_(catalog_frames) if catalog_frames else self._CATALOG_
        if catalog.is_empty() or row is None:
            return self.frame(catalog, legacy=legacy)
        value = str(row)
        frames = []
        for db_name, s_name, t_name, c_name in catalog.iter_rows():
            target = self._target_(s_name, t_name)
            condition = f"{self._cast_(self._quoted_(c_name))} = {QueryAPI.Positional}"
            sql = self._limit_(self._condition_(self._select_(target, "1"), condition), 1)
            try:
                df = self.executeone(QueryAPI(sql), value, database=db_name, schema=s_name, table=t_name, admin=False).fetchall(legacy=False)
                if not df.is_empty():
                    frames.append(pl.DataFrame({"Database": [db_name], "Schema": [s_name], "Table": [t_name], "Column": [c_name]}))
            # A column that cannot be read or cast to text is skipped, so one of them never ends the search
            except Exception:
                pass
        return self.frame(self._concat_(frames) if frames else self._CATALOG_, legacy=legacy)

    def exists(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING) -> bool:
        """
        Checks if a database, schema, or table exists.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            True if every level given exists, for every item of a list; False otherwise.

        Raises:
            ValueError: If a level is given without the ones above it.
        """
        routed = self._route_("exists", database, schema, table)
        if isinstance(routed, list): return all(routed)
        database, schema, table = routed
        kwargs = self._hierarchy_(database, schema, table)
        if database:
            self._log_.debug(lambda: f"Check Operation: Checking {database} Database")
            db = self.executeone(self._CHECK_DATABASE_QUERY_, **kwargs, admin=True)
            empty = db.fetchall(legacy=False).is_empty()
            if empty: return False
        if schema:
            self._log_.debug(lambda: f"Check Operation: Checking {schema} Schema")
            db = self.executeone(self._CHECK_SCHEMA_QUERY_, **kwargs, admin=False)
            empty = db.fetchall(legacy=False).is_empty()
            if empty: return False
        if table:
            self._log_.debug(lambda: f"Check Operation: Checking {table} Table")
            db = self.executeone(self._CHECK_TABLE_QUERY_, **kwargs, admin=False)
            empty = db.fetchall(legacy=False).is_empty()
            if empty: return False
        return True

    def diff(self, *,
               database: Union[str, None, Missing] = MISSING,
               schema: Union[str, None, Missing] = MISSING,
               table: Union[str, None, Missing] = MISSING,
               structure: Union[dict, None, Missing] = MISSING) -> bool:
        """
        Checks for differences between the expected structure and the actual table structure.

        Column order counts as a difference. A declaration states the order its columns should be read in, so a table whose
        physical order has drifted from it is out of date even when every column is present with the right type.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            structure: The expected table structure, defaulting to the handle's.

        Returns:
            True if differences exist in columns, types, keys or order, False otherwise.

        Raises:
            ValueError: If there is no structure, or the target is incomplete.
        """
        routed = self._route_("diff", database, schema, table, structure=structure)
        if isinstance(routed, list): return any(routed)
        database, schema, table = routed
        structure = structure if structure is not MISSING else self._STRUCTURE_
        if not structure:
            raise ValueError("Structure must be provided to diff a Table")
        kwargs = self._hierarchy_(database, schema, table)
        definitions = self._check_(structure=structure)
        self._log_.debug(lambda: f"Diff Operation: Checking {table} Structure")
        db = self.executeone(self._CHECK_STRUCTURE_QUERY_, definitions=definitions, **kwargs, admin=False)
        empty = db.fetchall(legacy=False).is_empty()
        if not empty: return True
        return self.disordered(database=database, schema=schema, table=table, structure=structure)

    def disordered(self, *,
                   database: Union[str, None, Missing] = MISSING,
                   schema: Union[str, None, Missing] = MISSING,
                   table: Union[str, None, Missing] = MISSING,
                   structure: Union[dict, None, Missing] = MISSING) -> bool:
        """
        Checks whether the physical column order has drifted from the declared order.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            structure: The expected table structure, defaulting to the handle's.

        Returns:
            True when the table lists its columns in a different order than the structure declares; False also without a
            structure, without a table name and for a table that does not exist.
        """
        structure = structure if structure is not MISSING else self._STRUCTURE_
        if not structure or not table: return False
        actual = self._ordinals_(database=database, schema=schema, table=table)
        declared = [str(column) for column in structure]
        return bool(actual) and actual != declared

    def _ordinals_(self, *,
                   database: Union[str, None, Missing] = MISSING,
                   schema: Union[str, None, Missing] = MISSING,
                   table: Union[str, None, Missing] = MISSING) -> list:
        """
        Lists the columns of a table in the physical order the driver stores them in.

        Reads the standard information schema, which every driver exposing one orders by the same ordinal. A driver without
        one overrides this with its own catalog.

        Args:
            database: Target database.
            schema: The schema holding the table.
            table: The table.

        Returns:
            The column names, empty for a table that does not exist.
        """
        frame = self.select(
            database=database,
            schema="information_schema",
            table="columns",
            columns="column_name",
            condition="table_schema = :order_schema: AND table_name = :order_table: ORDER BY ordinal_position",
            parameters={"order_schema": schema, "order_table": table}
        )
        return self._column_(frame)

    def sessions(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Retrieves active database sessions, leaving out the administrative connection that reads them.

        Args:
            database: Target database(s), each compared by its exact name, so `kill` never reaches a database it does not
                name; `%` or None lists every database's sessions.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame of Id, Database, User, State and Query, one row per session.
        """
        database = database if database is not MISSING else self.database
        if isinstance(database, (list, tuple)):
            return self.frame(self._concat_([self.sessions(database=d, legacy=False) for d in database]), legacy=legacy)
        self._log_.debug(lambda: "Sessions Operation: Fetching active sessions")
        return self.executeone(self._LIST_SESSIONS_QUERY_, database=database or "%", admin=True).fetchall(legacy=legacy)

    def size(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Retrieves the storage consumption of databases, schemas, and tables.

        The databases are listed on the administrative connection, then each is sized on a connection of its own: a size
        catalog shows the connected database only.

        Args:
            database: Target database(s), each a LIKE pattern; the system databases are left out.
            schema: Target schema(s), each a LIKE pattern.
            table: Target table(s), each a LIKE pattern.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame of Database, Schema, Table, Size in bytes and Formatted, the size as readable text.
        """
        routed = self._route_("size", database, schema, table, legacy=legacy)
        if isinstance(routed, list): return self.frame(self._concat_(routed), legacy=legacy)
        database, schema, table = routed
        database = database or "%"
        schema = schema or "%"
        table = table or "%"
        self._log_.debug(lambda: "Size Operation: Fetching storage usage catalog")
        databases = self.executeone(self._LIST_CATALOG_QUERY_, database=database, schema="%", table="%", system=0, admin=True).fetchall(legacy=False)
        if databases.is_empty() or "Database" not in databases.columns:
            return self.frame(databases, legacy=legacy)
        frames = [self.executeone(self._SIZE_CATALOG_QUERY_, database=name, schema=schema, table=table, admin=False).fetchall(legacy=False) for name in databases["Database"].unique().to_list()]
        df = self._concat_([frame for frame in frames if not frame.is_empty()])
        if not df.is_empty() and "Size" in df.columns:
            df = df.with_columns(pl.col("Size").map_elements(memory_to_string, return_dtype=pl.String).alias("Formatted"))
        return self.frame(df, legacy=legacy)

    def create(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               structure: Union[dict, None, Missing] = MISSING) -> Self:
        """
        Creates a database, schema, or table if it does not exist, along with the levels above it.

        An existing table that differs from the structure, column order included, is rebuilt only while it is empty. The
        rebuild drops it with every inbound foreign key, so a table holding rows is refused: `migrate()` changes it without
        losing them, copying the rows and checking their count.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            structure: The table structure definition, defaulting to the handle's.

        Returns:
            Self reference.

        Raises:
            RuntimeError: If the table exists, differs from the structure and holds rows.
            ValueError: If a table has no structure, or the target is incomplete.
        """
        routed = self._route_("create", database, schema, table, structure=structure)
        if isinstance(routed, list): return self
        database, schema, table = routed
        kwargs = self._hierarchy_(database, schema, table)
        self._provision_("Create", database, schema, kwargs)
        if table:
            structure_val = structure if structure is not MISSING else self._STRUCTURE_
            if structure_val is None:
                raise ValueError("Structure must be provided to create a Table")
            if not self.exists(database=database, schema=schema, table=table):
                self._build_("Create", table, kwargs, structure_val)
            elif self.diff(database=database, schema=schema, table=table, structure=structure_val):
                self._log_.warning(lambda: f"Create Operation: Mismatched {table} Structure")
                # One row is enough to refuse, so the check reads at most one instead of counting the table.
                if self.first(database=database, schema=schema, table=table, columns="1") is not None:
                    raise RuntimeError(f"Create Operation: Refused to rebuild {table} · It holds rows · Use migrate() to change its structure")
                self._build_("Create", table, kwargs, structure_val, recreate=True)
        return self

    def ddl(self, *,
            database: Union[str, Sequence, None, Missing] = MISSING,
            schema: Union[str, Sequence, None, Missing] = MISSING,
            table: Union[str, Sequence, None, Missing] = MISSING,
            structure: Union[dict, None, Missing] = MISSING) -> str:
        """
        Builds the statement `create()` runs for a table, without a connection.

        Args:
            database: Target database(s); the statement does not name it (the connection does), so a list only
                repeats it.
            schema: Target schema(s), defaulting to the handle's; a list gives one statement each.
            table: Target table(s), defaulting to the handle's; a list gives one statement each.
            structure: The table structure definition, defaulting to the handle's.

        Returns:
            The dialect's `CREATE TABLE` statement, one per line-separated table when a level is a list.

        Raises:
            ValueError: If the schema, the table or the structure is missing.
        """
        # Routed like create(): an omitted level takes the handle's, and a list at any level repeats the call per item
        routed = self._route_("ddl", database, schema, table, structure=structure)
        if isinstance(routed, list): return "\n".join(routed)
        _, schema, table = routed
        structure = structure if structure is not MISSING else self._STRUCTURE_
        if not schema or not table: raise ValueError("Schema and Table must be provided to build a Table definition")
        if not structure: raise ValueError("Structure must be provided to build a Table definition")
        statement, _ = self._CREATE_TABLE_QUERY_.compile(self._PARAMETER_TOKEN_, schema=schema, table=table, definitions=self._create_(structure=structure))
        return statement

    def delete(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING) -> Self:
        """
        Deletes a database, schema, or table: the lowest level given, and only if it exists.

        A dropped table takes its inbound foreign keys with it where the dialect's drop cascades (Postgres, Oracle). An
        omitted level falls back to the handle's, so a handle that names a table needs `table=None` to delete the schema.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            Self reference.

        Raises:
            ValueError: If the target is incomplete.
        """
        routed = self._route_("delete", database, schema, table)
        if isinstance(routed, list): return self
        database, schema, table = routed
        kwargs = self._hierarchy_(database, schema, table)
        if table:
            if self.exists(database=database, schema=schema, table=table):
                self.executeone(self._DELETE_TABLE_QUERY_, **kwargs, admin=False).commit()
                self._log_.alert(lambda: f"Delete Operation: Deleted {table} Table")
        elif schema:
            if self.exists(database=database, schema=schema, table=None):
                self.executeone(self._DELETE_SCHEMA_QUERY_, **kwargs, admin=False).commit()
                self._log_.alert(lambda: f"Delete Operation: Deleted {schema} Schema")
        elif database:
            if self.exists(database=database, schema=None, table=None):
                # An engine refuses to drop a database that has connections, this handle's own included
                self.disconnect()
                self.executeone(self._DELETE_DATABASE_QUERY_, **kwargs, admin=True).commit()
                self._log_.alert(lambda: f"Delete Operation: Deleted {database} Database")
        return self

    def refactor(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               name: Union[str, Sequence, None] = None) -> Self:
        """
        Renames a database, schema, or table: the lowest level given. The handle follows when it named the old one.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            name: The new name for the structure; several targets take a list of names of the same length.

        Returns:
            Self reference.

        Raises:
            ValueError: If the name is missing, or the target is incomplete or does not exist.
        """
        if name is None:
            raise ValueError("Name must be provided to refactor a structure")
        routed = self._route_("refactor", database, schema, table, name=name)
        if isinstance(routed, list): return self
        database, schema, table = routed
        if table:
            if not database or not schema:
                raise ValueError("Schema and Database must be provided to operate on a Table")
            if not self.exists(database=database, schema=schema, table=table):
                raise ValueError(f"Table {table} does not exist in {database}.{schema}")
            self.executeone(self._REFACTOR_TABLE_QUERY_, database=database, schema=schema, table=table, name=name, admin=False).commit()
            if self._table_ == table: self._table_ = name
            self._log_.alert(lambda: f"Refactor Operation: Refactored {table} Table to {name}")
        elif schema:
            if not database:
                raise ValueError("Database must be provided to operate on a Schema")
            if not self.exists(database=database, schema=schema, table=None):
                raise ValueError(f"Schema {schema} does not exist in {database}")
            self.executeone(self._REFACTOR_SCHEMA_QUERY_, database=database, schema=schema, name=name, admin=False).commit()
            if self._schema_ == schema: self._schema_ = name
            self._log_.alert(lambda: f"Refactor Operation: Refactored {schema} Schema to {name}")
        elif database:
            if not self.exists(database=database, schema=None, table=None):
                raise ValueError(f"Database {database} does not exist")
            # An engine refuses to rename a database that has connections, this handle's own included
            self.disconnect()
            self.executeone(self._REFACTOR_DATABASE_QUERY_, database=database, name=name, admin=True).commit()
            if self._database_ == database: self._database_ = name
            self._log_.alert(lambda: f"Refactor Operation: Refactored {database} Database to {name}")
        else: raise ValueError("At least one structure must be specified")
        return self

    def migrate(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               structure: Union[dict, None, Missing] = MISSING) -> Self:
        """
        Brings a table to its declared structure, keeping its rows, and creates whatever does not exist yet.

        A table that already matches is left alone. One that differs is renamed aside, created again as declared and filled
        with the columns both versions share. The original is dropped only once the row counts agree and the inbound foreign
        keys point at the new table; any failure before that restores it. A table that shares no column with the structure is
        dropped and created empty.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            structure: The updated table structure definition, defaulting to the handle's.

        Returns:
            Self reference.

        Raises:
            RuntimeError: If the new table holds a different number of rows than the original.
            ValueError: If a table has no structure, or the target is incomplete.
        """
        routed = self._route_("migrate", database, schema, table, structure=structure)
        if isinstance(routed, list): return self
        database, schema, table = routed
        kwargs = self._hierarchy_(database, schema, table)
        self._provision_("Migrate", database, schema, kwargs)
        if table:
            structure_val = structure if structure is not MISSING else self._STRUCTURE_
            if structure_val is None:
                raise ValueError("Structure must be provided to migrate a Table")
            if not self.exists(database=database, schema=schema, table=table):
                self._build_("Migrate", table, kwargs, structure_val)
            elif self.diff(database=database, schema=schema, table=table, structure=structure_val):
                self._log_.warning(lambda: f"Migrate Operation: Structure mismatch for {table} Table")
                definitions = self._check_(structure=structure_val)
                diff_df = self.executeone(self._CHECK_STRUCTURE_QUERY_, definitions=definitions, **kwargs, admin=False).fetchall(legacy=False)
                # A column listed on both sides changed type or key and still has values to copy; one only expected is new
                new_only = set(diff_df["expected_column_name"].drop_nulls().to_list())
                actual = set(diff_df["actual_column_name"].drop_nulls().to_list())
                new_only -= actual
                common = [c for c in structure_val if c not in new_only]
                if not common:
                    self._build_("Migrate", table, kwargs, structure_val, recreate=True)
                else:
                    temp_table = f"{table}_{uuid.uuid4().hex[:8]}"
                    original_table = self._table_
                    self.refactor(database=database, schema=schema, table=table, name=temp_table)
                    # The rename moved the handle to the temporary name; the handle keeps naming the declared table
                    if original_table == table: self._table_ = original_table
                    try:
                        self.create(database=database, schema=schema, table=table, structure=structure_val)
                        target_temp = self._target_(schema, temp_table)
                        cols_str = self._quoted_(*common)
                        carry = self._carry_(database=database, schema=schema, table=table, columns=cols_str, source=target_temp)
                        self.executeone(QueryAPI(carry), database=database, schema=schema, table=table, admin=False)
                        # Nothing is dropped until the new table holds every row and the foreign keys point at it
                        moved = self.count(database=database, schema=schema, table=table)
                        kept = self.count(database=database, schema=schema, table=temp_table)
                        if moved != kept:
                            raise RuntimeError(f"Migrate Operation: Refused to drop {temp_table} · {moved} of {kept} rows copied")
                        self.realign(database=database, schema=schema, table=table, source=temp_table)
                        self.discard(database=database, schema=schema, table=temp_table)
                    except Exception:
                        self.revert(database=database, schema=schema, table=table, source=temp_table)
                        raise
                    self._log_.alert(lambda: f"Migrate Operation: Migrated {table} Table")
        return self

    def realign(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                source: Union[str, None] = None) -> Self:
        """
        Re-points foreign keys that followed a table through a rebuild.

        Renaming a table carries its dependents with it, so every inbound key ends up referencing the temporary copy the
        rebuild is about to drop. Left alone the drop fails, or worse succeeds and takes referential integrity with it. Each
        driver reads its own catalog to find those keys; this default re-points none.

        Args:
            database: Target database.
            schema: Target schema.
            table: The rebuilt table, which the keys must reference.
            source: The temporary copy they reference now; without one there is nothing to do.

        Returns:
            Self reference.
        """
        return self

    def discard(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING) -> Self:
        """
        Drops a table without cascading, so anything still depending on it refuses the drop.

        `delete()` cascades where the dialect can, which is right when the intent is to remove a table and everything tied to
        it. A rebuild has the opposite intent: the temporary copy must go, and a foreign key still pointing at it means
        realign() missed one. Cascading there destroys that key silently and leaves the database referentially poorer than it
        started; refusing says so instead.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            Self reference.
        """
        self.executeone(QueryAPI(f"DROP TABLE {self._target_(schema, table)}"), database=database, schema=schema, table=table, admin=False)
        self._log_.alert(lambda: f"Discard Operation: Dropped {table} Table")
        return self

    def revert(self, *,
               database: Union[str, None, Missing] = MISSING,
               schema: Union[str, None, Missing] = MISSING,
               table: Union[str, None, Missing] = MISSING,
               source: Union[str, None] = None) -> Self:
        """
        Puts a failed rebuild back the way it was, restoring the original table under its own name.

        Without this a failure leaves the rows stranded in a temporary table nobody will look for and the declared name owned
        by a half-filled copy. Foreign keys track a table by identity rather than by name, so renaming the original back also
        restores every key that followed it. A failure here is logged with the name of the temporary table and never raised,
        so the rebuild's own error reaches the caller.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            source: The temporary copy holding the original rows.

        Returns:
            Self reference.
        """
        if not source or not table: return self
        try:
            if self.exists(database=database, schema=schema, table=table):
                self.discard(database=database, schema=schema, table=table)
            self.refactor(database=database, schema=schema, table=source, name=table)
            self._log_.alert(lambda: f"Revert Operation: Restored {table} Table ({source})")
        except Exception as error:
            self._log_.error(lambda error=error: f"Revert Operation: Failed · {error}")
            self._log_.error(lambda: f"Revert Operation: Rows remain in {source} · Restore it manually before retrying")
        return self

    def _carry_(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                columns: str = "",
                source: str = "") -> str:
        """
        Builds the statement a rebuild copies rows across with.

        A generated identity column rejects an explicit value, and each driver lifts that differently: one takes a clause
        inside the insert, another a session switch around it. Returning the whole statement keeps whatever a driver needs in
        a single execution, so a switch cannot be stranded on a connection the insert never sees.

        Args:
            database: Target database.
            schema: Target schema.
            table: The new table.
            columns: The shared columns, quoted and comma separated.
            source: The temporary copy holding the rows, quoted.

        Returns:
            The statement, which must hold no placeholder token.
        """
        return f"INSERT INTO {self._target_(schema, table)} ({columns}) SELECT {columns} FROM {source}"

    def count(self, *,
              database: Union[str, None, Missing] = MISSING,
              schema: Union[str, None, Missing] = MISSING,
              table: Union[str, None, Missing] = MISSING) -> int:
        """
        Counts the rows a table currently holds.

        Args:
            database: Target database.
            schema: Target schema; unlike other calls, it must be given.
            table: Target table; unlike other calls, it must be given.

        Returns:
            The row count.
        """
        frame = self.executeone(QueryAPI(f"SELECT COUNT(*) FROM {self._target_(schema, table)}"), database=database, schema=schema, table=table, admin=False).fetchall(legacy=False)
        return int(self._scalar_(frame) or 0)

    def add(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               structure: Union[dict, None] = None) -> Self:
        """
        Adds new columns to an existing table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            structure: A dictionary mapping column names to their data types.

        Returns:
            Self reference.

        Raises:
            ValueError: If there is no structure, or the target is incomplete.
        """
        if not structure:
            raise ValueError("Structure must be provided to add a Column")
        routed = self._route_("add", database, schema, table, structure=structure)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "add a Column")
        target = self._target_(schema, table)
        for name, dtype in structure.items():
            sql = self._add_(target, self._quoted_(name), self._declare_(dtype, inline=True))
            self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False)
        self._log_.alert(lambda: f"Add Operation: Added Columns to {table} Table")
        return self

    def drop(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               column: Union[str, Sequence, None] = None) -> Self:
        """
        Drops a column from an existing table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            column: The name of the column to drop, or a list of names.

        Returns:
            Self reference.

        Raises:
            ValueError: If the column is missing, or the target is incomplete.
        """
        if column is None:
            raise ValueError("Column must be provided to drop a Column")
        routed = self._route_("drop", database, schema, table, column=column)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "drop a Column")
        if isinstance(column, (list, tuple)):
            for c in column: self.drop(database=database, schema=schema, table=table, column=c)
            return self
        target = self._target_(schema, table)
        sql = self._drop_(target, self._quoted_(column))
        self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False)
        self._log_.alert(lambda: f"Drop Operation: Dropped {column} Column from {table} Table")
        return self

    def rename(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               column: Union[str, Sequence, None] = None,
               name: Union[str, Sequence, None] = None) -> Self:
        """
        Renames a column in an existing table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            column: The current column name, or a list of names.
            name: The new column name, or a list of the same length.

        Returns:
            Self reference.

        Raises:
            ValueError: If the column or the name is missing, the two lists differ in length, the target is incomplete or the
                table does not exist.
        """
        if column is None or name is None:
            raise ValueError("Column and Name must be provided to rename a Column")
        routed = self._route_("rename", database, schema, table, column=column, name=name)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "rename a Column")
        if isinstance(column, (list, tuple)):
            if not isinstance(name, (list, tuple)) or len(name) != len(column):
                raise ValueError("Name must be a list/tuple of the same length as Column")
            for c, n in zip(column, name): self.rename(database=database, schema=schema, table=table, column=c, name=n)
            return self
        if not self.exists(database=database, schema=schema, table=table):
            raise ValueError(f"Table {table} does not exist in {database}.{schema}")
        self.executeone(self._RENAME_COLUMN_QUERY_, database=database, schema=schema, table=table, column=column, name=name, admin=False).commit()
        self._log_.alert(lambda: f"Rename Operation: Renamed {column} Column to {name} in {table} Table")
        return self

    def reorder(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               columns: Union[Sequence[str], None] = None,
               structure: Union[dict, None] = None) -> Self:
        """
        Reorders the columns in an existing table, migrating it to the same structure in the new order.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            columns: The columns to move first, in their new order; every other column follows in its current order.
            structure: The table structure definition, defaulting to the handle's; without either, the types are inferred
                from one row, which carries no keys.

        Returns:
            Self reference.

        Raises:
            ValueError: If no columns are given, the structure lacks one of them or cannot be inferred, or the target is
                incomplete.
        """
        if not columns:
            raise ValueError("Columns must be provided to reorder a Table")
        if isinstance(columns, str): columns = [columns]
        routed = self._route_("reorder", database, schema, table, columns=columns, structure=structure)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "reorder a Table")
        source = structure or self._STRUCTURE_
        if source is None:
            df = self.select(database=database, schema=schema, table=table, limit=1, legacy=False)
            if not isinstance(df, pl.DataFrame):
                raise ValueError("Structure must be provided to reorder a Table without Polars DataFrames")
            source = {k: v for k, v in df.schema.items()}
            # An empty table or an all-null column reads back as Null, which no column type matches
            if any(v == pl.Null for v in source.values()):
                raise ValueError("Cannot infer structure from empty table or null columns. Structure must be provided explicitly.")
        missing = [c for c in columns if c not in source]
        if missing:
            raise ValueError(f"Columns {missing} not found in Structure")
        # The migration drops a column the new structure leaves out, so every column the source holds is kept
        new_structure = {c: source[c] for c in [*columns, *(c for c in source if c not in columns)]}
        self.migrate(database=database, schema=schema, table=table, structure=new_structure)
        self._log_.alert(lambda: f"Reorder Operation: Reordered Columns in {table} Table")
        return self

    def select(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               columns: Union[str, Sequence, None] = None,
               condition: Union[str, None] = None,
               order: Union[str, None] = None,
               limit: Union[int, None] = None,
               parameters: Union[dict, None] = None,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """
        Selects data from a table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            columns: Columns to retrieve: a list is quoted, a string goes into the SQL as it is; every column when omitted.
            condition: The WHERE condition, as SQL with `:name:` placeholders.
            order: The ORDER BY clause, as SQL.
            limit: The maximum number of rows to retrieve.
            parameters: Parameters for the query.
            legacy: If True, returns Pandas DataFrames instead of Polars.

        Returns:
            A DataFrame containing the selected data.

        Raises:
            ValueError: If the target is incomplete.
        """
        routed = self._route_("select", database, schema, table, columns=columns, condition=condition, order=order, limit=limit, parameters=parameters, legacy=legacy)
        if isinstance(routed, list): return self.frame(self._concat_(routed), legacy=legacy)
        database, schema, table = routed
        self._require_(database, schema, table, "select rows")
        target = self._target_(schema, table)
        cols_str = self._ALL_ if columns is None else self._quoted_(*columns) if isinstance(columns, (list, tuple)) else columns
        sql = self._select_(target, cols_str)
        sql = self._condition_(sql, condition)
        sql = self._order_(sql, order)
        if limit is not None: sql = self._limit_(sql, limit)
        db = self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False, **(parameters or {}))
        return db.fetchall(legacy=legacy)

    def records(self, **select) -> list:
        """
        Selects rows from a table as dictionaries.

        Args:
            **select: The arguments select() accepts; the result is always read through Polars.

        Returns:
            One dictionary per selected row.
        """
        return self._records_(self.select(**{**select, "legacy": False}))

    def first(self, **select) -> Union[dict, None]:
        """
        Selects the first row of a table as a dictionary.

        Args:
            **select: The arguments select() accepts; the limit is forced to one row.

        Returns:
            The row, or None when nothing matches.
        """
        rows = self.records(**{**select, "limit": 1})
        return rows[0] if rows else None

    def where(self, **columns) -> tuple[Union[str, None], Union[dict, None]]:
        """
        Builds an equality condition over columns, joined with AND.

        Args:
            **columns: Column values; MISSING skips the column and None matches NULL.

        Returns:
            The condition and its parameters, each None when nothing constrains the rows.
        """
        conditions, parameters = [], {}
        for name, value in columns.items():
            if value is MISSING: continue
            if value is None: conditions.append(f"{self._quoted_(name)} IS NULL")
            else:
                conditions.append(f"{self._quoted_(name)} = {QueryAPI.named(name)}")
                parameters[name] = value
        return " AND ".join(conditions) or None, parameters or None

    def compare(self, column: str, operator: str, value: Any) -> tuple[str, dict]:
        """
        Builds one parameterized comparison on a column, quoted for this dialect.

        Args:
            column: The column name.
            operator: One of `=`, `<>`, `<`, `<=`, `>`, `>=` and `LIKE`.
            value: The value compared against; never None (`where()` matches NULL).

        Returns:
            The condition and its parameters. Join several with ` AND ` and merge their parameters, `where()`'s
            included: the parameter is named after the column and the operator, so it never collides with
            `where()`'s, which is named after the column alone.

        Raises:
            ValueError: If the operator is not one of the accepted ones, or the value is None.
        """
        # The operator is written into the SQL verbatim, so only a fixed set is accepted; each names its parameter.
        suffixes = {"=": "eq", "<>": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge", "LIKE": "like"}
        if operator not in suffixes: raise ValueError(f"Operator must be one of {', '.join(suffixes)}: {operator}")
        if value is None: raise ValueError(f"Value must not be None to compare {column} · Use where() to match NULL")
        name = f"{column}_{suffixes[operator]}"
        return f"{self._quoted_(column)} {operator} {QueryAPI.named(name)}", {name: value}

    def fingerprint(self, *,
                    database: Union[str, Sequence, None, Missing] = MISSING,
                    schema: Union[str, Sequence, None, Missing] = MISSING,
                    table: Union[str, Sequence, None, Missing] = MISSING,
                    condition: Union[str, None] = None,
                    parameters: Union[dict, None] = None,
                    column: Union[str, None] = None) -> str:
        """
        Computes a lightweight change token for a relation without pulling its rows, cheap enough to poll: the token only
        changes when the target rows change.

        Drivers may expose an O(1) statistics-based token via the `_fingerprint_` hook. Otherwise, or for a filtered target
        or one whose schema and table are not both named by the call, the portable fallback counts the rows and optionally
        folds in the maximum of a stamp column; it misses a change that moves neither.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            condition: Optional WHERE condition to fingerprint a filtered subset.
            parameters: Parameters for the condition.
            column: Optional column whose maximum is folded into the token (e.g. an UpdatedAt stamp).

        Returns:
            A stable string token to compare with an earlier one.
        """
        if condition is None and isinstance(schema, str) and isinstance(table, str):
            try: token = self._fingerprint_(database=database, schema=schema, table=table)
            # The statistics may be out of this user's reach; the fallback needs only the table
            except Exception: token = None
            if token is not None: return token
        expression = "COUNT(*)" if column is None else f"COUNT(*), MAX({self._quoted_(column)})"
        frame = self.select(database=database, schema=schema, table=table, columns=expression, condition=condition, parameters=parameters)
        records = self._records_(frame)
        if not records: return ""
        return "|".join("" if value is None else str(value) for value in records[0].values())

    def _fingerprint_(self, *,
                      database: Union[str, Sequence, None, Missing] = MISSING,
                      schema: Union[str, Sequence, None, Missing] = MISSING,
                      table: Union[str, Sequence, None, Missing] = MISSING) -> Union[str, None]:
        """
        Reads a change token from the engine's own table statistics, in constant time.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            The token, or None when the engine offers none, which selects the counting fallback.
        """
        return None

    def listen(self, *, channel: str) -> bool:
        """
        Subscribes this connection to a named notification channel so that subsequent `wait` calls return as soon as a
        `notify` on that channel arrives. Drivers without native push support keep the portable default and report False, in
        which case `wait` degrades to plain sleeping.

        Args:
            channel: The notification channel name.

        Returns:
            True when the subscription is active, False when unsupported.
        """
        return False

    def notify(self, *, channel: str) -> bool:
        """
        Publishes a notification on a named channel, waking every connection currently listening on it. Drivers without
        native push support keep the portable default and report False.

        Args:
            channel: The notification channel name.

        Returns:
            True when the notification was published, False when unsupported.
        """
        return False

    def wait(self, *, timeout: float) -> bool:
        """
        Blocks until a notification arrives on a channel this connection listens to, or until the timeout elapses. The
        portable default simply sleeps for the timeout so that callers can poll uniformly regardless of driver capability.

        Args:
            timeout: The maximum number of seconds to block.

        Returns:
            True when a notification arrived, False on timeout or when unsupported.
        """
        time.sleep(timeout)
        return False

    def _chunks_(self, records: list, columns: Sequence[str]) -> list:
        """
        Splits records into the multi-row statements one execution can bind.

        Args:
            records: The rows, as dictionaries.
            columns: The columns each row binds.

        Returns:
            The chunks, each small enough to stay under the driver's parameter limit.
        """
        size = max(1, self._PARAMETER_LIMIT_ // max(1, len(columns)))
        return [records[start:start + size] for start in range(0, len(records), size)]

    def _bindings_(self, chunk: list, columns: Sequence[str]) -> dict:
        """
        Names a chunk's values the way `_values_` numbers its placeholders.

        Args:
            chunk: The rows of one statement.
            columns: The columns each row binds.

        Returns:
            The row itself for a single row, else every value under its column and row index.
        """
        return chunk[0] if len(chunk) == 1 else {self._binding_(column, index): row[column] for index, row in enumerate(chunk) for column in columns}

    def _returning_(self, target: str, columns: Sequence[str], returning: Sequence[str], rows: int = 1) -> str:
        """
        Builds a multi-row insert that returns columns of the inserted rows.

        Args:
            target: The quoted table.
            columns: The inserted columns.
            returning: The columns to return, generated identities among them.
            rows: The number of rows the statement inserts.

        Returns:
            The statement; the default is the `RETURNING` form, a dialect without it overrides this.
        """
        return f"INSERT INTO {target} ({self._quoted_(*columns)}) VALUES {self._values_(columns, rows)} RETURNING {self._quoted_(*returning)}"

    def _inserted_(self, target: str, columns: Sequence[str], returning: Sequence[str], chunk: list, database: Any, schema: Any, table: Any) -> pl.DataFrame:
        """
        Inserts one chunk and reads back its returning columns.

        Args:
            target: The quoted table.
            columns: The inserted columns.
            returning: The columns to return.
            chunk: The rows of one statement.
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            One row of returned columns per inserted row. A dialect that cannot return from an insert overrides this.
        """
        sql = self._returning_(target, columns, returning, rows=len(chunk))
        return self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False, **self._bindings_(chunk, columns)).fetchall(legacy=False)

    def _upserted_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str], returning: Sequence[str], chunk: list, database: Any, schema: Any, table: Any) -> pl.DataFrame:
        """
        Upserts one chunk and reads back its returning columns.

        Args:
            target: The quoted table.
            columns: The upserted columns.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.
            returning: The columns to return.
            chunk: The rows of one statement.
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            One row of returned columns per upserted row. A dialect whose upsert cannot return overrides this.
        """
        sql = self._upsert_(target, columns, keys, exclude, returning, rows=len(chunk))
        return self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False, **self._bindings_(chunk, columns)).fetchall(legacy=False)

    def insert(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               data: Any = None,
               returning: Union[str, Sequence[str], None] = None) -> Union[Self, pd.DataFrame, pl.DataFrame]:
        """
        Inserts data into a table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The data to insert: a dictionary, a dataclass, a positional row, a list of any of them, or a DataFrame.
            returning: Columns to return from the inserted rows (e.g. a generated identity). When set, returns a DataFrame
                instead of self.

        Returns:
            Self reference, or a DataFrame of returned columns when `returning` is set and there are rows to insert.

        Raises:
            ValueError: If there is no data, the target is incomplete, or `returning` is set with several targets or with
                positional rows.
        """
        if data is None: raise ValueError("Data must be provided to insert rows")
        routed = self._route_("insert", database, schema, table, data=data, returning=returning)
        if isinstance(routed, list):
            if returning: raise ValueError("returning is not supported with multiple targets")
            return self
        database, schema, table = routed
        self._require_(database, schema, table, "insert rows")
        columns, records, multiple = self.parse(data)
        if not records: return self
        target = self._target_(schema, table)
        # One statement per chunk, read back as it runs: a driver's executemany keeps no returned rows
        if returning:
            if not columns: raise ValueError("Dictionary or DataFrame structure required for inserts that return columns")
            returning_cols = [returning] if isinstance(returning, str) else list(returning)
            frames = [self._inserted_(target, columns, returning_cols, chunk, database, schema, table) for chunk in self._chunks_(records, columns)]
            self._log_.alert(lambda: f"Insert Operation: Processed {len(records)} rows in {table} Table")
            return self.frame(self._concat_(frames), legacy=self._legacy_)
        if columns:
            cols_str = self._quoted_(*columns)
            vals_str = ", ".join(QueryAPI.named(c) for c in columns)
            sql = self._insert_(target, cols_str, vals_str)
        else:
            vals_str = ", ".join(QueryAPI.Positional for _ in records[0])
            sql = self._insert_(target, "", vals_str)
        self.execute(QueryAPI(sql), records, database=database, schema=schema, table=table, admin=False)
        self._log_.alert(lambda: f"Insert Operation: Processed {len(records)} rows in {table} Table")
        return self

    def update(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               data: Any = None,
               condition: Union[str, None] = None,
               parameters: dict = MISSING) -> Self:
        """
        Updates data in a table, running the statement once per row of data.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The data to update, as rows with named columns.
            condition: The WHERE condition, which may use a column of the row, as in `id = :id:`; without one every row of
                the table is updated.
            parameters: Parameters for the condition, bound beneath each row's values.

        Returns:
            Self reference.

        Raises:
            ValueError: If a condition parameter shares a name with an updated column, there is no data, its rows are
                positional or the target is incomplete.
        """
        if data is None: raise ValueError("Data must be provided to update rows")
        routed = self._route_("update", database, schema, table, data=data, condition=condition, parameters=parameters)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "update rows")
        columns, records, multiple = self.parse(data)
        if not records: return self
        if not columns: raise ValueError("Dictionary or DataFrame structure required for updates to identify columns")
        parameters = parameters or {}
        if clashes := sorted(set(parameters) & set(columns)): raise ValueError(f"Update parameters shadow updated columns: {', '.join(clashes)}")
        target = self._target_(schema, table)
        set_str = ", ".join(f"{self._quoted_(c)} = {QueryAPI.named(c)}" for c in columns)
        sql = self._update_(target, set_str)
        sql = self._condition_(sql, condition)
        self.execute(QueryAPI(sql), records, database=database, schema=schema, table=table, admin=False, **(parameters or {}))
        self._log_.alert(lambda: f"Update Operation: Processed {len(records)} rows in {table} Table")
        return self

    def upsert(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               data: Any = None,
               key: Union[str, Sequence[str], None] = None,
               exclude: Union[Sequence[str], None] = None,
               returning: Union[str, Sequence[str], None] = None) -> Union[Self, pd.DataFrame, pl.DataFrame]:
        """
        Upserts (inserts or updates) data in a table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The data to upsert, as rows with named columns.
            key: The primary key or constraint for conflict resolution, defaulting to the primary key of the handle's
                structure.
            exclude: Columns to exclude from the update on conflict.
            returning: Columns to return from the upserted rows (e.g. auto-generated UID). When set, returns a DataFrame
                instead of self.

        Returns:
            Self reference, or a DataFrame of returned columns when `returning` is set and there are rows to upsert.

        Raises:
            ValueError: If there is no key, the rows are positional, the target is incomplete, or `returning` is set with
                several targets.
        """
        if not key:
            key = self._structure_keys_()
            if not key:
                raise ValueError("Key must be provided to upsert rows")
        routed = self._route_("upsert", database, schema, table, data=data, key=key, exclude=exclude, returning=returning)
        if isinstance(routed, list):
            if returning: raise ValueError("returning is not supported with multiple targets")
            return self
        database, schema, table = routed
        self._require_(database, schema, table, "upsert rows")
        columns, records, _ = self.parse(data)
        if not records: return self
        if not columns: raise ValueError("Dictionary or DataFrame structure required for upserts to identify columns")
        target = self._target_(schema, table)
        keys = [key] if isinstance(key, str) else list(key)
        returning_cols = [returning] if isinstance(returning, str) else (list(returning) if returning else ())
        if not returning_cols:
            sql = self._upsert_(target, columns, keys, exclude or (), ())
            self.execute(QueryAPI(sql), records, database=database, schema=schema, table=table, admin=False)
            self._log_.alert(lambda: f"Upsert Operation: Processed {len(records)} rows in {table} Table")
            return self
        frames = [self._upserted_(target, columns, keys, exclude or (), returning_cols, chunk, database, schema, table) for chunk in self._chunks_(records, columns)]
        self._log_.alert(lambda: f"Upsert Operation: Processed {len(records)} rows in {table} Table")
        return self.frame(self._concat_(frames), legacy=self._legacy_)

    def copy(self, *,
             database: Union[str, Sequence, None, Missing] = MISSING,
             schema: Union[str, Sequence, None, Missing] = MISSING,
             table: Union[str, Sequence, None, Missing] = MISSING,
             data: Any = None,
             columns: Union[Sequence[str], None] = None) -> Self:
        """
        Appends rows through the engine's bulk loader; only a dialect that has one implements it.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The rows to load.
            columns: The columns to load, in order; every column of the data when omitted.

        Returns:
            Self reference.

        Raises:
            NotImplementedError: If the dialect has no bulk loader.
        """
        raise NotImplementedError(f"{self.__class__.__name__}.copy() is not implemented")

    def merge(self, *,
              database: Union[str, Sequence, None, Missing] = MISSING,
              schema: Union[str, Sequence, None, Missing] = MISSING,
              table: Union[str, Sequence, None, Missing] = MISSING,
              data: Any = None,
              key: Union[str, Sequence[str], None] = None,
              exclude: Union[Sequence[str], None] = None) -> Self:
        """
        Upserts a large batch; a plain `upsert` here, overridden by a dialect with a bulk loader.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The rows to merge.
            key: The conflict key, defaulting to the primary key of the handle's structure.
            exclude: Columns to exclude from the update on conflict.

        Returns:
            Self reference.

        Raises:
            ValueError: If there is no key, or the target is incomplete.
        """
        return self.upsert(database=database, schema=schema, table=table, data=data, key=key, exclude=exclude)

    def remove(self, *,
               database: Union[str, Sequence, None, Missing] = MISSING,
               schema: Union[str, Sequence, None, Missing] = MISSING,
               table: Union[str, Sequence, None, Missing] = MISSING,
               condition: Union[str, None] = None,
               parameters: Union[dict, None] = None) -> Self:
        """
        Removes rows from a table.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            condition: The WHERE condition; without one every row is removed.
            parameters: Parameters for the query.

        Returns:
            Self reference.

        Raises:
            ValueError: If the target is incomplete.
        """
        routed = self._route_("remove", database, schema, table, condition=condition, parameters=parameters)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "remove rows")
        target = self._target_(schema, table)
        sql = self._delete_(target)
        sql = self._condition_(sql, condition)
        self.executeone(QueryAPI(sql), database=database, schema=schema, table=table, admin=False, **(parameters or {}))
        self._log_.alert(lambda: f"Remove Operation: Removed rows from {table} Table")
        return self

    def migration(self) -> Self:
        """
        Performs a full migration of the database, schema, and table structures, leaving the handle connected.

        Returns:
            Self reference.

        Raises:
            Exception: Whatever a stage raises, after a rollback.
        """
        try:
            timer = Timer().start()
            # A missing database cannot be connected to, so it is created from an administrative connection first
            if self.databased(): self._timed_("Database", self.disconnect, lambda: self.connect(admin=True), lambda: self.create(database=self._database_, schema=None, table=None))
            self.disconnect()
            self.connect()
            if self.schemed(): self._timed_("Schema", lambda: self.create(database=self._database_, schema=self._schema_, table=None))
            if self.tabled(): self._timed_("Table", self.migrate)
            timer.stop()
            self._log_.info(lambda: f"Migration Operation: Migrated ({timer.result()})")
            return self
        except Exception as e:
            self.rollback()
            self._log_.failure(lambda e=e: f"Migration Operation: Failed · {e}")
            raise

    def kill(self, *,
               id: Union[int, str, Sequence, None, Missing] = MISSING,
               database: Union[str, Sequence, None, Missing] = MISSING) -> Self:
        """
        Terminates active database sessions. A session that cannot be ended is logged, never raised.

        Args:
            id: The session ID(s) to kill; every session `sessions()` lists when omitted, this handle's own among them.
            database: Target database by exact name, the handle's when omitted; the handle's clones on it disconnect first.

        Returns:
            Self reference.
        """
        database = database if database is not MISSING else self.database
        if isinstance(database, (list, tuple)):
            for d in database: self.kill(id=id, database=d)
            return self
        with self._lock_:
            # These sessions are among the ones about to end, so their clones close cleanly first
            for clone_db in list(self._pool_.values()):
                if clone_db._database_ == database:
                    clone_db.disconnect()
        if isinstance(id, (list, tuple)):
            for i in id: self.kill(id=i, database=database)
            return self
        if id is MISSING:
            self._log_.debug(lambda: "Kill Operation: Fetching all active sessions to terminate")
            df = self.sessions(database=database, legacy=False)
            if not df.is_empty():
                self.kill(id=df["Id"].to_list(), database=database)
            return self
        self._log_.alert(lambda: f"Kill Operation: Terminating session {id}")
        try:
            self.executeone(self._KILL_SESSION_QUERY_, id=id, admin=True).commit()
        except Exception as e:
            self._log_.failure(lambda e=e: f"Kill Operation: Failed · Session {id} · {e}")
        return self