"""The Postgres dialect: `PostgresDatabaseAPI`, over the psycopg 3 driver.

The driver is imported inside the methods that use it, so the package imports on a machine that lacks it.

Beyond the base it loads in bulk through COPY (`copy`, `merge`), waits on real notifications (`listen`, `notify`,
`wait`), notices a connection the server has closed and reads change tokens from the table statistics.
"""
import io
from typing import Union, Callable, Any
from typing_extensions import Self
from collections.abc import Sequence

from Library.Database.Dataframe import pl
from Library.Utility.Typing import MISSING, Missing
from Library.Database.Database import DatabaseAPI, Text

class PostgresDatabaseAPI(DatabaseAPI):
    """Postgres SQL database implementation."""

    _ADMIN_: str = "postgres"
    _PARAMETER_TOKEN_: Callable[[int], str] = staticmethod(lambda i: "%s")
    # Below the 65535 parameters the protocol can carry in a statement
    _PARAMETER_LIMIT_: int = 65000

    # The type names `information_schema` reports
    _CHECK_DATATYPE_MAPPING_: dict = {
        pl.Binary: "bytea",
        pl.Boolean: "boolean",

        pl.Int8: "smallint",
        pl.Int16: "smallint",
        pl.Int32: "integer",
        pl.Int64: "bigint",

        pl.UInt8: "integer",
        pl.UInt16: "integer",
        pl.UInt32: "bigint",
        pl.UInt64: "numeric",

        pl.Float32: "real",
        pl.Float64: "double precision",
        pl.Decimal: "numeric",

        pl.String: "character varying",
        pl.Utf8: "character varying",

        pl.Date: "date",
        pl.Time: "time without time zone",
        pl.Datetime: "timestamp without time zone",
        pl.Datetime(time_zone="UTC"): "timestamp with time zone",
        pl.Duration: "interval",

        pl.List: "character varying",
        pl.Array: "character varying",
        pl.Field: "character varying",
        pl.Struct: "character varying",

        pl.Enum: "character varying",
        pl.Categorical: "character varying",
        pl.Object: "character varying",

        Text: "text"
    }

    # The type names CREATE TABLE declares
    _CREATE_DATATYPE_MAPPING_: dict = {
        pl.Binary: "BYTEA",
        pl.Boolean: "BOOLEAN",

        pl.Int8: "SMALLINT",
        pl.Int16: "SMALLINT",
        pl.Int32: "INTEGER",
        pl.Int64: "BIGINT",

        pl.UInt8: "INTEGER",
        pl.UInt16: "INTEGER",
        pl.UInt32: "BIGINT",
        pl.UInt64: "NUMERIC",

        pl.Float32: "REAL",
        pl.Float64: "DOUBLE PRECISION",
        pl.Decimal: "NUMERIC",

        pl.String: "VARCHAR",
        pl.Utf8: "VARCHAR",

        pl.Date: "DATE",
        pl.Time: "TIME",
        pl.Datetime: "TIMESTAMP",
        pl.Datetime(time_zone="UTC"): "TIMESTAMPTZ",
        pl.Duration: "INTERVAL",

        pl.List: "VARCHAR",
        pl.Array: "VARCHAR",
        pl.Field: "VARCHAR",
        pl.Struct: "VARCHAR",

        pl.Enum: "VARCHAR",
        pl.Categorical: "VARCHAR",
        pl.Object: "VARCHAR",

        Text: "TEXT"
    }

    def __init__(self, *,
                 host: str = "localhost",
                 port: int = 5432,
                 user: str = "postgres",
                 password: str = "postgres",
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
            admin=admin,
            password=password,
            database=database,
            schema=schema,
            table=table,
            legacy=legacy,
            migrate=migrate,
            autocommit=autocommit
        )

    def _described_(self) -> tuple:
        """
        Returns the psycopg type codes mapped to polars types.

        psycopg's DATETIME code also matches a date, a time and an interval, so their own type identifiers come first.
        """
        import psycopg
        from psycopg.postgres import types
        return (
            (types.get("date").oid, pl.Date),
            (types.get("time").oid, pl.Time),
            (types.get("timetz").oid, pl.Time),
            (types.get("interval").oid, pl.Duration),
            (psycopg.DATETIME, pl.Datetime),
            (psycopg.STRING, pl.String),
            (psycopg.BINARY, pl.Binary)
        )

    def _driver_(self, admin: bool) -> Any:
        """
        Opens a psycopg connection whose session runs in UTC and plans every statement for its own values.

        Args:
            admin: If True, connects to the administrative database.

        Returns:
            The connection, in the handle's autocommit mode and reading aware timestamps as naive UTC ones.
        """
        import psycopg
        from psycopg.types.datetime import TimestampBinaryLoader, TimestampLoader
        database = self._ADMIN_ if admin or not self.database else self.database
        # force_custom_plan: psycopg prepares a statement at its fifth execution, and Postgres may then switch it to a generic
        # plan, which cannot exclude partitions while planning; a lookup of 1 ms and 7 locks measured 17.6 s and 16 329 locks
        # after the switch
        connection = psycopg.connect(
            host=self._host_,
            port=self._port_,
            user=self._user_,
            password=self._password_,
            dbname=database,
            options="-c TimeZone=UTC -c plan_cache_mode=force_custom_plan"
        )
        # The naive loader, for the text and the binary format: in a UTC session it reads an aware timestamp as naive UTC
        connection.adapters.register_loader("timestamptz", TimestampLoader)
        connection.adapters.register_loader("timestamptz", TimestampBinaryLoader)
        connection.autocommit = self._autocommit_
        return connection

    @property
    def _quote_(self) -> tuple[str, str]:
        """Returns the double quotes around an identifier, which keep its case."""
        return '"', '"'

    def _cast_(self, column: str) -> str:
        """Returns the expression casting a column to text."""
        return f"{column}::TEXT"

    def _limit_(self, sql: str, limit: int) -> str:
        """Returns a select restricted to its first `limit` rows."""
        return f"{sql} LIMIT {limit}"

    def _conflict_(self, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str]) -> str:
        """
        Builds the ON CONFLICT clause of an upsert.

        Args:
            columns: The columns each row carries.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.

        Returns:
            The clause: an update from the proposed row, or DO NOTHING when no column may be updated.
        """
        updates = self._pairs_(self._updatable_(columns, keys, exclude), "", "EXCLUDED.")
        return f"ON CONFLICT ({self._quoted_(*keys)}) {f'DO UPDATE SET {updates}' if updates else 'DO NOTHING'}"

    def _upsert_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str] = (), returning: Sequence[str] = (), rows: int = 1) -> str:
        """
        Builds an INSERT with an ON CONFLICT clause.

        Args:
            target: The quoted table.
            columns: The columns each row carries.
            keys: The conflict key.
            exclude: Columns left alone when a row is updated.
            returning: The columns to return; none by default.
            rows: The number of rows the statement carries.

        Returns:
            The statement.
        """
        sql = f"INSERT INTO {target} ({self._quoted_(*columns)}) VALUES {self._values_(columns, rows)} {self._conflict_(columns, keys, exclude)}"
        return f"{sql} RETURNING {self._quoted_(*returning)}" if returning else sql

    @staticmethod
    def _csvframe_(data: Any, columns: Union[Sequence[str], None]) -> pl.DataFrame:
        """
        Builds the frame a bulk load streams.

        Args:
            data: A Polars frame, or anything a Polars frame is built from.
            columns: The columns to keep, in order, ignoring any the data lacks; every column when empty.

        Returns:
            The frame.
        """
        frame = data if isinstance(data, pl.DataFrame) else pl.DataFrame(data, strict=False)
        if columns: frame = frame.select([c for c in columns if c in frame.columns])
        return frame

    def _raw_(self) -> Any:
        """Returns a cursor on the binary protocol, which hands a `bytea` over as raw bytes."""
        return self._connection_.cursor(binary=True)

    def _owner_(self, database: Any, schema: Any, table: Any) -> Self:
        """
        Returns the connected handle a bulk load streams through: this one, or the clone that owns the target.

        COPY runs on a connection directly rather than through `executeone`, so it must find the clone `executeone` would.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            The handle, connected to the target's database.
        """
        owner = self.clone(database=database, schema=schema, table=table, admin=False)
        owner.connect()
        return owner

    def _copy_(self, target: str, frame: pl.DataFrame) -> None:
        """
        Streams a frame into a table through COPY, as CSV built in memory.

        Args:
            target: The quoted table.
            frame: The rows; its column names are the columns loaded.
        """
        buffer = io.BytesIO()
        # Quoting everything but numbers keeps an empty string (quoted) apart from a NULL (an unquoted empty field)
        frame.write_csv(buffer, include_header=False, quote_style="non_numeric", null_value="", datetime_format="%Y-%m-%d %H:%M:%S%.6f")
        with self._cursor_.copy(f"COPY {target} ({self._quoted_(*frame.columns)}) FROM STDIN (FORMAT CSV, NULL '')") as copy:
            copy.write(buffer.getvalue())

    def copy(self, *,
             database: Union[str, Sequence, None, Missing] = MISSING,
             schema: Union[str, Sequence, None, Missing] = MISSING,
             table: Union[str, Sequence, None, Missing] = MISSING,
             data: Any = None,
             columns: Union[Sequence[str], None] = None) -> Self:
        """
        Appends rows through COPY, the fastest way to load many; a row whose key exists fails the whole batch.

        The stream runs on this handle's connection, or on the clone's that owns another database.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The rows, as a Polars frame or anything one is built from.
            columns: The columns to load, in order, ignoring any the data lacks; every column when omitted.

        Returns:
            Self reference.

        Raises:
            ValueError: If the target is incomplete.
        """
        routed = self._route_("copy", database, schema, table, data=data, columns=columns)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "copy rows")
        frame = self._csvframe_(data, columns)
        if frame.is_empty(): return self
        owner = self._owner_(database, schema, table)
        owner._copy_(self._target_(schema, table), frame)
        owner._transaction_ = True
        self._log_.alert(lambda: f"Copy Operation: Streamed {frame.height} rows in {table} Table")
        return self

    def merge(self, *,
              database: Union[str, Sequence, None, Missing] = MISSING,
              schema: Union[str, Sequence, None, Missing] = MISSING,
              table: Union[str, Sequence, None, Missing] = MISSING,
              data: Any = None,
              key: Union[str, Sequence[str], None] = None,
              exclude: Union[Sequence[str], None] = None) -> Self:
        """
        Upserts a large batch: copies it into a temporary table, then inserts from there with the conflict rule of `upsert`.

        Like `copy` it runs on the connection of the handle that owns the target. A key may appear only once in the batch,
        since Postgres refuses to update the same row twice in one statement.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.
            data: The rows, as a Polars frame or anything one is built from.
            key: The conflict key, defaulting to the primary key of the handle's structure.
            exclude: Columns to exclude from the update on conflict.

        Returns:
            Self reference.

        Raises:
            ValueError: If there is no key, or the target is incomplete.
        """
        if not key:
            key = self._structure_keys_()
            if not key: raise ValueError("Key must be provided to merge rows")
        routed = self._route_("merge", database, schema, table, data=data, key=key, exclude=exclude)
        if isinstance(routed, list): return self
        database, schema, table = routed
        self._require_(database, schema, table, "merge rows")
        frame = self._csvframe_(data, None)
        if frame.is_empty(): return self
        target = self._target_(schema, table)
        columns = list(frame.columns)
        keys = [key] if isinstance(key, str) else list(key)
        cols = self._quoted_(*columns)
        stage = self._quoted_(f"_merge_{table}")
        owner = self._owner_(database, schema, table)
        # One transaction, so the batch lands whole or not at all and the staging table goes at its end
        with owner._connection_.transaction():
            # The stage holds the batch's columns with their types alone: a constraint copied from the target, such as the
            # NOT NULL of a generated identity the batch leaves out, would refuse the rows
            owner._cursor_.execute(f"CREATE TEMP TABLE {stage} ON COMMIT DROP AS SELECT {cols} FROM {target} WITH NO DATA")
            owner._copy_(stage, frame)
            owner._cursor_.execute(f"INSERT INTO {target} ({cols}) SELECT {cols} FROM {stage} {self._conflict_(columns, keys, exclude or ())}")
        self._log_.alert(lambda: f"Merge Operation: Merged {frame.height} rows in {table} Table")
        return self

    def listen(self, *, channel: str) -> bool:
        """
        Subscribes this connection to a Postgres notification channel via `LISTEN`.

        Args:
            channel: The notification channel name.

        Returns:
            True when the subscription is active.
        """
        self._connection_.execute(f"LISTEN {self._quoted_(channel)}")
        return True

    def notify(self, *, channel: str) -> bool:
        """
        Publishes a Postgres notification on a channel via `NOTIFY`.

        Args:
            channel: The notification channel name.

        Returns:
            True when the notification was published.
        """
        self._connection_.execute(f"NOTIFY {self._quoted_(channel)}")
        return True

    def wait(self, *, timeout: float) -> bool:
        """
        Blocks on this connection until a listened notification arrives or the timeout elapses.

        Args:
            timeout: The maximum number of seconds to block.

        Returns:
            True when a notification arrived, False on timeout.
        """
        for _ in self._connection_.notifies(timeout=timeout, stop_after=1):
            return True
        return False

    def realign(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                source: Union[str, None] = None) -> Self:
        """
        Re-points the foreign keys `pg_constraint` shows on the temporary copy; see `DatabaseAPI.realign`.

        Args:
            database: Target database.
            schema: Target schema.
            table: The rebuilt table, which the keys must reference.
            source: The temporary copy they reference now; without one there is nothing to do.

        Returns:
            Self reference.
        """
        if not source or not table: return self
        # CAST in full, because a chained `::regclass::text` would read as a `::name::` placeholder; the copy is found by its
        # identifier, so no other table whose name contains the copy's is taken for it
        frame = self.select(
            database=database,
            schema="pg_catalog",
            table="pg_constraint",
            columns='conname AS name, CAST(CAST(conrelid AS regclass) AS text) AS owner, CAST(CAST(confrelid AS regclass) AS text) AS referenced, pg_get_constraintdef(oid) AS definition',
            condition="contype = 'f' AND confrelid = to_regclass(:realign_source:)",
            parameters={"realign_source": self._target_(schema, source)}
        )
        target = self._target_(schema, table)
        for row in self._records_(frame):
            # The definition names the copy as the catalog prints it, quoted and qualified only where needed, so that form is replaced
            clause = row["definition"].replace(f"REFERENCES {row['referenced']}(", f"REFERENCES {target}(")
            self._repoint_(row["owner"], row["name"], clause, database, table)
        return self

    def _carry_(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                columns: str = "",
                source: str = "") -> str:
        """
        Builds the copy of a rebuild as one DO block; see `DatabaseAPI._carry_`.

        OVERRIDING SYSTEM VALUE lets a generated identity take the copied values. It does not move the sequence behind it, so
        the block then restarts the sequence of every identity column after its highest copied value.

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
        restart = f"format('SELECT setval(pg_get_serial_sequence(%L, %L), COALESCE(MAX(%I), 0) + 1, false) FROM {target}', '{target}', generated, generated)"
        return (f"DO $carry$ DECLARE generated text; BEGIN INSERT INTO {target} ({columns}) OVERRIDING SYSTEM VALUE SELECT {columns} FROM {source}; "
                f"FOR generated IN SELECT attname FROM pg_attribute WHERE attrelid = to_regclass('{target}') AND attidentity <> '' AND NOT attisdropped LOOP EXECUTE {restart}; END LOOP; END $carry$")

    def _lost_(self) -> bool:
        """Returns whether psycopg has marked the connection closed, as it does once a statement meets the loss."""
        return bool(self._connection_.closed)

    def _fingerprint_(self, *,
                      database: Union[str, Sequence, None, Missing] = MISSING,
                      schema: Union[str, Sequence, None, Missing] = MISSING,
                      table: Union[str, Sequence, None, Missing] = MISSING) -> Union[str, None]:
        """
        Sums the rows inserted, updated and deleted in the table so far, from `pg_stat_all_tables`.

        The server publishes these counters a moment after a transaction ends, so a change shows with a short delay.

        Args:
            database: Target database.
            schema: Target schema.
            table: Target table.

        Returns:
            The sum as text, or None for a table without statistics.
        """
        frame = self.select(
            database=database,
            schema="pg_catalog",
            table="pg_stat_all_tables",
            columns="COALESCE(n_tup_ins, 0) + COALESCE(n_tup_upd, 0) + COALESCE(n_tup_del, 0)",
            condition='schemaname = :fingerprint_schema: AND relname = :fingerprint_table:',
            parameters={"fingerprint_schema": schema, "fingerprint_table": table}
        )
        token = self._scalar_(frame)
        return None if token is None else str(token)