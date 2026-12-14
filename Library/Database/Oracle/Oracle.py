"""The Oracle dialect: `OracleDatabaseAPI`, over the oracledb driver.

The driver is imported inside the methods that use it, so the package imports on a machine that lacks it.

Oracle keeps databases and schemas out of plain SQL: the templates that create or drop them do nothing, and the ones
that rename them raise. Neither an INSERT nor a MERGE hands rows back here, so returned columns are read by a second
statement, not atomic with the first.
"""
from typing import Union, Callable, Any
from typing_extensions import Self
from collections.abc import Sequence

from Library.Database.Dataframe import pl
from Library.Database.Query import QueryAPI
from Library.Utility.Typing import MISSING, Missing
from Library.Database.Database import DatabaseAPI, Text

class OracleDatabaseAPI(DatabaseAPI):
    """Oracle SQL database implementation."""

    _ADMIN_: str = "ORCL"
    _PARAMETER_TOKEN_: Callable[[int], str] = staticmethod(lambda i: f":{i}")
    # Well within the 65535 bind variables a statement accepts
    _PARAMETER_LIMIT_: int = 32000
    # Oracle has no multi-row VALUES: the expected columns are SELECTs from dual
    _CHECK_SEPARATOR_: str = "\nUNION ALL\n"

    # The type names `all_tab_columns` reports
    _CHECK_DATATYPE_MAPPING_: dict = {
        pl.Binary: "BLOB",
        pl.Boolean: "NUMBER",

        pl.Int8: "NUMBER",
        pl.Int16: "NUMBER",
        pl.Int32: "NUMBER",
        pl.Int64: "NUMBER",

        pl.UInt8: "NUMBER",
        pl.UInt16: "NUMBER",
        pl.UInt32: "NUMBER",
        pl.UInt64: "NUMBER",

        pl.Float32: "FLOAT",
        pl.Float64: "FLOAT",
        pl.Decimal: "NUMBER",

        pl.String: "VARCHAR2",
        pl.Utf8: "VARCHAR2",

        pl.Date: "DATE",
        pl.Time: "INTERVAL DAY TO SECOND",
        pl.Datetime: "TIMESTAMP",
        pl.Datetime(time_zone="UTC"): "TIMESTAMP WITH TIME ZONE",
        pl.Duration: "INTERVAL DAY TO SECOND",

        pl.List: "VARCHAR2",
        pl.Array: "VARCHAR2",
        pl.Field: "VARCHAR2",
        pl.Struct: "VARCHAR2",

        pl.Enum: "VARCHAR2",
        pl.Categorical: "VARCHAR2",
        pl.Object: "VARCHAR2",

        Text: "CLOB"
    }

    # The type names CREATE TABLE declares
    _CREATE_DATATYPE_MAPPING_: dict = {
        pl.Binary: "BLOB",
        pl.Boolean: "NUMBER(1)",

        pl.Int8: "NUMBER(3)",
        pl.Int16: "NUMBER(5)",
        pl.Int32: "NUMBER(10)",
        pl.Int64: "NUMBER(19)",

        pl.UInt8: "NUMBER(3)",
        pl.UInt16: "NUMBER(5)",
        pl.UInt32: "NUMBER(10)",
        pl.UInt64: "NUMBER(20)",

        pl.Float32: "FLOAT(24)",
        pl.Float64: "FLOAT(53)",
        pl.Decimal: "NUMBER(38, 18)",

        pl.String: "VARCHAR2(4000)",
        pl.Utf8: "VARCHAR2(4000)",

        pl.Date: "DATE",
        pl.Time: "INTERVAL DAY TO SECOND",
        pl.Datetime: "TIMESTAMP",
        pl.Datetime(time_zone="UTC"): "TIMESTAMP WITH TIME ZONE",
        pl.Duration: "INTERVAL DAY TO SECOND",

        pl.List: "VARCHAR2(4000)",
        pl.Array: "VARCHAR2(4000)",
        pl.Field: "VARCHAR2(4000)",
        pl.Struct: "VARCHAR2(4000)",

        pl.Enum: "VARCHAR2(4000)",
        pl.Categorical: "VARCHAR2(4000)",
        pl.Object: "VARCHAR2(4000)",

        Text: "CLOB"
    }

    def __init__(self, *,
                 host: str = "localhost",
                 port: int = 1521,
                 user: str = "ORCL",
                 password: str = "ORCL",
                 admin: bool = False,
                 database: Union[str, None] = None,
                 schema: Union[str, None] = None,
                 table: Union[str, None] = None,
                 legacy: bool = False,
                 migrate: bool = False,
                 autocommit: bool = True) -> None:
        """
        Args:
            host: The database host address.
            port: The database port number.
            user: The database username.
            password: The database password.
            admin: If True, connects with administrative privileges.
            database: The target database name.
            schema: The target schema name.
            table: The target table name.
            legacy: If True, returns Pandas DataFrames instead of Polars.
            migrate: If True, performs database migrations on connection.
            autocommit: If True, enables autocommit mode.
        """

        super().__init__(
            host=host,
            port=port,
            user=user,
            password=password,
            admin=admin,
            database=database,
            schema=schema,
            table=table,
            legacy=legacy,
            migrate=migrate,
            autocommit=autocommit
        )

    def _described_(self) -> tuple:
        """Returns the oracledb type codes mapped to polars types."""
        import oracledb
        return (
            (oracledb.DATETIME, pl.Datetime),
            (oracledb.STRING, pl.String),
            (oracledb.BINARY, pl.Binary)
        )

    def _driver_(self, admin: bool) -> Any:
        """
        Opens an oracledb connection to the service named after the database.

        Args:
            admin: If True, connects to the administrative service.

        Returns:
            The connection, in the handle's autocommit mode and reading character LOBs as strings.
        """
        import oracledb
        database = self._ADMIN_ if admin or not self.database else self.database
        dsn = oracledb.makedsn(
            host=self._host_,
            port=self._port_,
            service_name=database
        )
        connection = oracledb.connect(
            user=self._user_,
            password=self._password_,
            dsn=dsn
        )
        connection.autocommit = self._autocommit_
        # Text columns are CLOBs; fetched as strings they read like any other string column.
        connection.outputtypehandler = self._text_
        return connection

    @property
    def _quote_(self) -> tuple[str, str]:
        """Returns the double quotes around an identifier, which keep its case."""
        return '"', '"'

    def _cast_(self, column: str) -> str:
        """Returns the expression casting a column to text."""
        return f"TO_CHAR({column})"

    @staticmethod
    def _text_(cursor: Any, metadata: Any) -> Any:
        """
        Fetches a CLOB or NCLOB column as a string instead of a LOB locator.

        Args:
            cursor: The cursor the column is fetched through.
            metadata: The column's description.

        Returns:
            A string variable for a character LOB, else None to keep the driver's default.
        """
        import oracledb
        return cursor.var(oracledb.DB_TYPE_LONG, arraysize=cursor.arraysize) if metadata.type_code in (oracledb.DB_TYPE_CLOB, oracledb.DB_TYPE_NCLOB) else None

    @staticmethod
    def _bytes_(cursor: Any, metadata: Any) -> Any:
        """
        Fetches a BLOB column as raw bytes, and a character LOB as a string.

        Args:
            cursor: The cursor the column is fetched through.
            metadata: The column's description.

        Returns:
            A raw variable for a BLOB, else what `_text_` decides; a cursor handler replaces the connection's.
        """
        import oracledb
        if metadata.type_code is oracledb.DB_TYPE_BLOB: return cursor.var(oracledb.DB_TYPE_LONG_RAW, arraysize=cursor.arraysize)
        return OracleDatabaseAPI._text_(cursor, metadata)

    def _raw_(self) -> Any:
        """Returns a cursor that fetches a BLOB as raw bytes instead of a LOB locator."""
        cursor = self._connection_.cursor()
        cursor.outputtypehandler = self._bytes_
        return cursor

    def listen(self, *, channel: str) -> bool:
        """
        Subscribes this connection to an Oracle alert channel via `DBMS_ALERT.REGISTER`.

        Args:
            channel: The notification channel name.

        Returns:
            True when the subscription is active.
        """
        cursor = self._connection_.cursor()
        cursor.callproc("DBMS_ALERT.REGISTER", [channel])
        return True

    def notify(self, *, channel: str) -> bool:
        """
        Publishes an Oracle alert on a channel via `DBMS_ALERT.SIGNAL`.

        Oracle delivers an alert on commit, so this commits whatever the connection has open.

        Args:
            channel: The notification channel name.

        Returns:
            True when the notification was published.
        """
        cursor = self._connection_.cursor()
        cursor.callproc("DBMS_ALERT.SIGNAL", [channel, ""])
        self._connection_.commit()
        return True

    def wait(self, *, timeout: float) -> bool:
        """
        Blocks until any registered alert fires or the timeout elapses via `DBMS_ALERT.WAITANY`.

        Args:
            timeout: The maximum number of seconds to block.

        Returns:
            True when an alert arrived, False on timeout.
        """
        cursor = self._connection_.cursor()
        name, message, status = cursor.var(str), cursor.var(str), cursor.var(int)
        cursor.callproc("DBMS_ALERT.WAITANY", [name, message, status, timeout])
        return status.getvalue() == 0

    def _limit_(self, sql: str, limit: int) -> str:
        """Returns a select restricted to its first `limit` rows."""
        return f"{sql} FETCH FIRST {limit} ROWS ONLY"

    def realign(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                source: Union[str, None] = None) -> Self:
        """
        Re-points the foreign keys `all_constraints` shows on the temporary copy; see `DatabaseAPI.realign`.

        Args:
            database: Target database.
            schema: Target schema.
            table: The rebuilt table, which the keys must reference.
            source: The temporary copy they reference now; without one there is nothing to do.

        Returns:
            Self reference.
        """
        if not source or not table: return self
        # Each key with both column lists in key order, so a composite key pairs its columns as before
        sql = ("SELECT c.constraint_name AS name, c.owner AS holder_schema, c.table_name AS holder_table, "
               "c.delete_rule AS deletion, "
               "(SELECT LISTAGG('\"' || k.column_name || '\"', ', ') WITHIN GROUP (ORDER BY k.position) "
               "FROM all_cons_columns k WHERE k.owner = c.owner AND k.constraint_name = c.constraint_name) AS holders, "
               "(SELECT LISTAGG('\"' || k.column_name || '\"', ', ') WITHIN GROUP (ORDER BY k.position) "
               "FROM all_cons_columns k WHERE k.owner = r.owner AND k.constraint_name = r.constraint_name) AS targets "
               "FROM all_constraints c JOIN all_constraints r ON r.owner = c.r_owner AND r.constraint_name = c.r_constraint_name "
               "WHERE c.constraint_type = 'R' AND r.table_name = :realign_source:")
        frame = self.executeone(QueryAPI(sql), database=database, admin=False, realign_source=source).fetchall(legacy=False)
        target = self._target_(schema, table)
        for row in self._records_(frame):
            clause = f'FOREIGN KEY ({row["holders"]}) REFERENCES {target} ({row["targets"]})'
            # NO ACTION is the default and has no clause to write
            if row["deletion"] and row["deletion"] != "NO ACTION": clause += f' ON DELETE {row["deletion"]}'
            self._repoint_(self._target_(row["holder_schema"], row["holder_table"]), row["name"], clause, database, table)
        return self

    def _ordinals_(self, *,
                   database: Union[str, None, Missing] = MISSING,
                   schema: Union[str, None, Missing] = MISSING,
                   table: Union[str, None, Missing] = MISSING) -> list:
        """
        Lists the columns of a table in physical order from `all_tab_columns`, since Oracle has no information schema.

        Args:
            database: Target database.
            schema: The schema holding the table.
            table: The table.

        Returns:
            The column names, empty for a table that does not exist.
        """
        frame = self.executeone(QueryAPI("SELECT column_name FROM all_tab_columns WHERE owner = :order_schema: "
                                         "AND table_name = :order_table: ORDER BY column_id"),
                                database=database, admin=False, order_schema=schema, order_table=table).fetchall(legacy=False)
        return self._column_(frame)

    def _carry_(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                columns: str = "",
                source: str = "") -> str:
        """
        Builds the copy of a rebuild as one PL/SQL block that lifts a generated identity; see `DatabaseAPI._carry_`.

        The block finds the identity column, lets it take explicit values, copies the rows and restores it, numbering on
        after the highest copied value. Each step is dynamic SQL because PL/SQL runs no ALTER TABLE directly.

        Args:
            database: Target database.
            schema: Target schema.
            table: The new table.
            columns: The shared columns, quoted and comma separated.
            source: The temporary copy holding the rows, quoted.

        Returns:
            The statement.
        """
        target = self._target_(schema, table)
        insert = f"INSERT INTO {target} ({columns}) SELECT {columns} FROM {source}"
        alter = f"""'ALTER TABLE {target} MODIFY ("' || generated || '" GENERATED """
        return ("DECLARE generated VARCHAR2(128); BEGIN "
                "BEGIN SELECT column_name INTO generated FROM all_tab_identity_cols "
                f"WHERE owner = '{schema}' AND table_name = '{table}' AND generation_type = 'ALWAYS' AND ROWNUM = 1; "
                "EXCEPTION WHEN NO_DATA_FOUND THEN generated := NULL; END; "
                f"IF generated IS NOT NULL THEN EXECUTE IMMEDIATE {alter}BY DEFAULT AS IDENTITY)'; END IF; "
                f"EXECUTE IMMEDIATE '{insert}'; "
                f"IF generated IS NOT NULL THEN EXECUTE IMMEDIATE {alter}ALWAYS AS IDENTITY (START WITH LIMIT VALUE))'; END IF; END;")

    @staticmethod
    def _row_(name: str, datatype: str, is_pk: int, is_fk: int) -> str:
        """
        Renders one declared column as a SELECT from dual, joined to the others by UNION ALL.

        Args:
            name: The column name.
            datatype: The type name the catalog reports.
            is_pk: 1 for a primary key column, else 0.
            is_fk: 1 for a foreign key column, else 0.

        Returns:
            The SELECT.
        """
        return f"SELECT '{name}' AS column_name, '{datatype}' AS data_type, {is_pk} AS is_pk, {is_fk} AS is_fk FROM dual"

    def _located_(self, target: str, returning: Sequence[str]) -> str:
        """
        Builds the read-back of one inserted row by its ROWID.

        Args:
            target: The quoted table.
            returning: The columns to read back.

        Returns:
            The select, bound on `returning_rowid`.
        """
        return f"SELECT {self._quoted_(*returning)} FROM {target} WHERE ROWID = {QueryAPI.named('returning_rowid')}"

    def _keyed_(self, target: str, keys: Sequence[str], returning: Sequence[str], rows: int = 1) -> str:
        """
        Builds the read-back of upserted rows by their key.

        Args:
            target: The quoted table.
            keys: The conflict key the rows were merged on.
            returning: The columns to read back.
            rows: The number of rows the merge carried.

        Returns:
            The select, bound on the same names as the merge, so one set of bindings serves both.
        """
        matches = " OR ".join("(" + " AND ".join(f"{self._quoted_(key)} = {QueryAPI.named(self._binding_(key, MISSING if rows == 1 else index))}" for key in keys) + ")" for index in range(rows))
        return f"SELECT {self._quoted_(*returning)} FROM {target} WHERE {matches}"

    def _inserted_(self, target: str, columns: Sequence[str], returning: Sequence[str], chunk: list, database: Any, schema: Any, table: Any) -> pl.DataFrame:
        """
        Inserts one chunk row by row, reading each row back by the ROWID the driver reports.

        Args:
            target: The quoted table.
            columns: The inserted columns.
            returning: The columns to return.
            chunk: The rows of one statement.
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            One row of returned columns per inserted row.
        """
        # RETURNING INTO binds output variables row by row; the ROWID read-back needs no driver-specific binding.
        insert = QueryAPI(self._insert_(target, self._quoted_(*columns), ", ".join(QueryAPI.named(column) for column in columns)))
        located = QueryAPI(self._located_(target, returning))
        frames = []
        for row in chunk:
            rowid = self.executeone(insert, database=database, schema=schema, table=table, admin=False, **row)._cursor_.lastrowid
            frames.append(self.executeone(located, database=database, schema=schema, table=table, admin=False, returning_rowid=rowid).fetchall(legacy=False))
        return self._concat_(frames)

    def _upserted_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str], returning: Sequence[str], chunk: list, database: Any, schema: Any, table: Any) -> pl.DataFrame:
        """
        Upserts one chunk, then selects its returning columns by the key.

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
            One row of returned columns per upserted row.
        """
        # MERGE has no RETURNING before Oracle 23; the key the merge matched on finds the same rows again.
        bindings = self._bindings_(chunk, columns)
        self.executeone(QueryAPI(self._upsert_(target, columns, keys, exclude, (), rows=len(chunk))), database=database, schema=schema, table=table, admin=False, **bindings)
        return self.executeone(QueryAPI(self._keyed_(target, keys, returning, rows=len(chunk))), database=database, schema=schema, table=table, admin=False, **bindings).fetchall(legacy=False)

    def _upsert_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str] = (), returning: Sequence[str] = (), rows: int = 1) -> str:
        """
        Builds a MERGE fed by one SELECT from dual per row.

        Args:
            target: The quoted table.
            columns: The columns each row carries.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.
            returning: Must be empty: a MERGE cannot return here.
            rows: The number of rows the statement carries.

        Returns:
            The statement.

        Raises:
            NotImplementedError: If columns to return are given; `_upserted_` reads them back instead.
        """
        # The statement itself cannot return: _upserted_ reads the rows back by key instead.
        if returning: raise NotImplementedError("Oracle MERGE does not support RETURNING via this driver path")
        source = " UNION ALL ".join("SELECT " + ", ".join(f"{QueryAPI.named(self._binding_(column, MISSING if rows == 1 else index))} AS {self._quoted_(column)}" for column in columns) + " FROM dual" for index in range(rows))
        return f"MERGE INTO {target} target USING ({source}) source ON ({self._pairs_(keys, 'target.', 'source.', ' AND ')}){self._matched_(columns, keys, exclude)}"