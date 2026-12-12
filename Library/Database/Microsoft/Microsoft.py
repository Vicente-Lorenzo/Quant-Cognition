import re
import pymssql
from typing import Union, Callable, Any
from typing_extensions import Self
from collections.abc import Sequence

from Library.Database.Dataframe import pl
from Library.Database.Query import QueryAPI
from Library.Utility.Typing import MISSING, Missing
from Library.Database.Database import DatabaseAPI, Text

class MicrosoftDatabaseAPI(DatabaseAPI):
    """
    Microsoft SQL Server database implementation.
    """

    _ADMIN_: str = "master"
    _PARAMETER_TOKEN_: Callable[[int], str] = staticmethod(lambda i: "%s")
    _PARAMETER_LIMIT_: int = 2000

    _CHECK_DATATYPE_MAPPING_: dict = {
        pl.Binary: "varbinary",
        pl.Boolean: "bit",

        pl.Int8: "smallint",
        pl.Int16: "smallint",
        pl.Int32: "int",
        pl.Int64: "bigint",

        pl.UInt8: "int",
        pl.UInt16: "int",
        pl.UInt32: "bigint",
        pl.UInt64: "decimal",

        pl.Float32: "real",
        pl.Float64: "float",
        pl.Decimal: "decimal",

        pl.String: "nvarchar",
        pl.Utf8: "nvarchar",

        pl.Date: "date",
        pl.Time: "time",
        pl.Datetime: "datetime2",
        pl.Datetime(time_zone="UTC"): "datetimeoffset",
        pl.Duration: "bigint",

        pl.List: "nvarchar",
        pl.Array: "nvarchar",
        pl.Field: "nvarchar",
        pl.Struct: "nvarchar",

        pl.Enum: "nvarchar",
        pl.Categorical: "nvarchar",
        pl.Object: "nvarchar",

        Text: "nvarchar"
    }

    _CREATE_DATATYPE_MAPPING_: dict = {
        pl.Binary: "VARBINARY(MAX)",
        pl.Boolean: "BIT",

        pl.Int8: "SMALLINT",
        pl.Int16: "SMALLINT",
        pl.Int32: "INT",
        pl.Int64: "BIGINT",

        pl.UInt8: "INT",
        pl.UInt16: "INT",
        pl.UInt32: "BIGINT",
        pl.UInt64: "DECIMAL(20, 0)",

        pl.Float32: "REAL",
        pl.Float64: "FLOAT",
        pl.Decimal: "DECIMAL(38, 18)",

        pl.String: "NVARCHAR(MAX)",
        pl.Utf8: "NVARCHAR(MAX)",

        pl.Date: "DATE",
        pl.Time: "TIME",
        pl.Datetime: "DATETIME2",
        pl.Datetime(time_zone="UTC"): "DATETIMEOFFSET",
        pl.Duration: "BIGINT",

        pl.List: "NVARCHAR(MAX)",
        pl.Array: "NVARCHAR(MAX)",
        pl.Field: "NVARCHAR(MAX)",
        pl.Struct: "NVARCHAR(MAX)",

        pl.Enum: "NVARCHAR(MAX)",
        pl.Categorical: "NVARCHAR(MAX)",
        pl.Object: "NVARCHAR(MAX)",

        Text: "NVARCHAR(MAX)"
    }

    # pymssql describes every type outside its first four groups as BINARY (DATE, TIME, DATETIME2,
    # DATETIMEOFFSET and UNIQUEIDENTIFIER among them), and a Binary schema reads those values as NULL;
    # VARBINARY values arrive as bytes, which polars infers as Binary unaided, so BINARY is left unmapped.
    _DESCRIPTION_DATATYPE_MAPPING_: tuple = (
        (pymssql.DATETIME, pl.Datetime),
        (pymssql.STRING, pl.String)
    )

    def __init__(self, *,
                 host: str = "localhost",
                 port: int = 1433,
                 user: str = "master",
                 password: str = "master",
                 admin: bool = False,
                 database: Union[str, None] = None,
                 schema: Union[str, None] = None,
                 table: Union[str, None] = None,
                 legacy: bool = False,
                 migrate: bool = False,
                 autocommit: bool = True) -> None:
        """
        Initializes the Microsoft SQL Server database connection.
        :param host: The database host address.
        :param port: The database port number.
        :param user: The database username.
        :param password: The database password.
        :param admin: If True, connects with administrative privileges.
        :param database: The target database name.
        :param schema: The target schema name.
        :param table: The target table name.
        :param legacy: If True, returns Pandas DataFrames instead of Polars.
        :param migrate: If True, performs database migrations on connection.
        :param autocommit: If True, enables autocommit mode.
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

    def _driver_(self, admin: bool) -> Any:
        database = self._ADMIN_ if admin or not self.database else self.database
        connection = pymssql.connect(
            server=self._host_,
            port=str(self._port_),
            user=self._user_,
            password=self._password_,
            database=database
        )
        connection.autocommit(self._autocommit_)
        return connection

    @property
    def _quote_(self) -> tuple[str, str]:
        return "[", "]"

    def _cast_(self, column: str) -> str:
        return f"CAST({column} AS NVARCHAR(MAX))"

    def listen(self, *, channel: str) -> bool:
        """
        Subscribes this connection to a Service Broker channel, creating the queue and
        service idempotently (requires the database to have the broker enabled).
        :param channel: The notification channel name.
        :return: True when the subscription is active.
        """
        cursor = self._connection_.cursor()
        cursor.execute(f"IF NOT EXISTS (SELECT 1 FROM sys.service_queues WHERE name = '{channel}') CREATE QUEUE [{channel}]")
        cursor.execute(f"IF NOT EXISTS (SELECT 1 FROM sys.services WHERE name = '{channel}') CREATE SERVICE [{channel}] ON QUEUE [{channel}] ([DEFAULT])")
        self._listened_ = channel
        return True

    def notify(self, *, channel: str) -> bool:
        """
        Publishes a Service Broker message on a channel, waking every ``wait`` on its queue.
        :param channel: The notification channel name.
        :return: True when the notification was published.
        """
        cursor = self._connection_.cursor()
        cursor.execute(f"DECLARE @handle UNIQUEIDENTIFIER; BEGIN DIALOG CONVERSATION @handle FROM SERVICE [{channel}] TO SERVICE '{channel}' WITH ENCRYPTION = OFF; SEND ON CONVERSATION @handle; END CONVERSATION @handle")
        return True

    def wait(self, *, timeout: float) -> bool:
        """
        Blocks on the listened Service Broker queue until a message arrives or the timeout
        elapses via ``WAITFOR (RECEIVE ...)``. Falls back to sleeping when nothing is listened.
        :param timeout: The maximum number of seconds to block.
        :return: True when a notification arrived, False on timeout.
        """
        channel = getattr(self, "_listened_", None)
        if channel is None: return super().wait(timeout=timeout)
        cursor = self._connection_.cursor()
        cursor.execute(f"WAITFOR (RECEIVE TOP (1) conversation_handle FROM [{channel}]), TIMEOUT {int(timeout * 1000)}")
        return cursor.fetchone() is not None

    def _limit_(self, sql: str, limit: int) -> str:
        return re.sub(r"(?i)^SELECT\s+(?:DISTINCT\s+|ALL\s+)?", lambda m: f"{m.group(0)}TOP {limit} ", sql.strip(), count=1)

    def _datatype_(self, dtype, *, indexed: bool = False) -> str:
        datatype = self._mapped_(self._CREATE_DATATYPE_MAPPING_, dtype)
        return "NVARCHAR(450)" if indexed and datatype == "NVARCHAR(MAX)" else datatype

    def _identity_(self) -> str:
        return " IDENTITY(1, 1)"

    def realign(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                source: Union[str, None] = None) -> Self:
        if not source or not table: return self
        columns = ("(SELECT STRING_AGG(QUOTENAME(c.name), ', ') WITHIN GROUP (ORDER BY k.constraint_column_id) "
                   "FROM sys.foreign_key_columns k JOIN sys.columns c ON c.object_id = k.{0}_object_id AND c.column_id = k.{0}_column_id "
                   "WHERE k.constraint_object_id = f.object_id)")
        sql = ("SELECT f.name AS name, "
               "QUOTENAME(SCHEMA_NAME(p.schema_id)) + '.' + QUOTENAME(p.name) AS owner, "
               f"{columns.format('parent')} AS holders, {columns.format('referenced')} AS targets, "
               "f.delete_referential_action_desc AS deletion, f.update_referential_action_desc AS updation "
               "FROM sys.foreign_keys f JOIN sys.objects p ON p.object_id = f.parent_object_id "
               "JOIN sys.objects r ON r.object_id = f.referenced_object_id WHERE r.name = :realign_source:")
        frame = self.executeone(QueryAPI(sql), database=database, admin=False, realign_source=source).fetchall(legacy=False)
        target = self._target_(schema, table)
        for row in self._records_(frame):
            clause = f'FOREIGN KEY ({row["holders"]}) REFERENCES {target} ({row["targets"]})'
            clause += f' ON DELETE {row["deletion"].replace("_", " ")} ON UPDATE {row["updation"].replace("_", " ")}'
            self._repoint_(row["owner"], row["name"], clause, database, table)
        return self

    def _carry_(self, *,
                database: Union[str, None, Missing] = MISSING,
                schema: Union[str, None, Missing] = MISSING,
                table: Union[str, None, Missing] = MISSING,
                columns: str = "",
                source: str = "") -> str:
        target = self._target_(schema, table)
        guard = f"IF OBJECTPROPERTY(OBJECT_ID('{target}'), 'TableHasIdentity') = 1 SET IDENTITY_INSERT {target}"
        return f"{guard} ON; INSERT INTO {target} ({columns}) SELECT {columns} FROM {source}; {guard} OFF;"

    def _fingerprint_(self, *,
                      database: Union[str, Sequence, None, Missing] = MISSING,
                      schema: Union[str, Sequence, None, Missing] = MISSING,
                      table: Union[str, Sequence, None, Missing] = MISSING) -> Union[str, None]:
        sql = ("SELECT SUM(leaf_insert_count + leaf_update_count + leaf_delete_count) AS token "
               "FROM sys.dm_db_index_operational_stats(DB_ID(), OBJECT_ID(:fingerprint_object:), NULL, NULL)")
        db = self.executeone(QueryAPI(sql), database=database, admin=False, fingerprint_object=self._target_(schema, table))
        frame = db.fetchall(legacy=False)
        records = self._records_(frame)
        if records and records[0].get("token") is not None: return str(records[0]["token"])
        return None

    def _returning_(self, target: str, columns: Sequence[str], returning: Sequence[str], rows: int = 1) -> str:
        """
        Builds a multi-row insert that returns columns of the inserted rows through `OUTPUT INSERTED`.

        Args:
            target: The quoted table.
            columns: The inserted columns.
            returning: The columns to return, generated identities among them.
            rows: The number of rows the statement inserts.

        Returns:
            The statement; SQL Server has no `RETURNING`, and its `OUTPUT` clause sits before `VALUES`.
        """
        return f"INSERT INTO {target} ({self._quoted_(*columns)}) OUTPUT {self._quoted_(*returning, prefix='inserted.')} VALUES {self._values_(columns, rows)};"

    def _upsert_(self, target: str, columns: Sequence[str], keys: Sequence[str], exclude: Sequence[str] = (), returning: Sequence[str] = (), rows: int = 1) -> str:
        sql = f"MERGE INTO {target} AS target USING (VALUES {self._values_(columns, rows)}) AS source({self._quoted_(*columns)}) ON {self._pairs_(keys, 'target.', 'source.', ' AND ')}{self._matched_(columns, keys, exclude)}"
        if returning: sql += f" OUTPUT {self._quoted_(*returning, prefix='inserted.')}"
        return f"{sql};"