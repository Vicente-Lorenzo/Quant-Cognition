"""`Market.Download`: one row per security and UTC day recording what was fetched, and the queries over that record.

`DownloadAPI` is the resume, gap and coverage record of the tick history and of the live stream; `DownloadStatus` is its state.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Query import QueryAPI
from Library.Database.Datapoint import DatapointAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Enumeration import EnumerationAPI
from Library.Universe.Security import SecurityAPI
from Library.Market.Gap import GapAPI

if TYPE_CHECKING: from Library.Database.Database import DatabaseAPI

class DownloadStatus(EnumerationAPI):
    """The state of one security-day: `Complete` (ticks fetched), `Empty` (no ticks exist), `Failed` or `Live` (streamed so far)."""

    Complete = 0
    Empty = 1
    Failed = 2
    Live = 3

@dataclass
class DownloadAPI(DatapointAPI):
    """The fetch record of one security and UTC day: tick count, status and the moment it is complete up to.

    Attributes:
        Security: The security's UID.
        Timestamp: The UTC day.
        Ticks: The ticks stored for the day.
        Status: The state of the day.
        Through: The moment the day is complete up to.
    """

    Schema: ClassVar[str] = "Market"
    Table: ClassVar[str] = "Download"
    Enums: ClassVar[dict] = {"Status": DownloadStatus}

    Security: Union[int, None] = None
    Timestamp: Union[datetime, None] = None
    Ticks: Union[int, None] = None
    Status: Union[DownloadStatus, str, None] = None
    Through: Union[datetime, None] = None

    @property
    def Structure(self) -> dict:
        """The table's columns: a composite primary key of security and day, then the counts and the state."""
        return {
            self.ID.Security: ForeignKey(pl.Int64, reference=SecurityAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Timestamp: PrimaryKey(pl.Datetime),
            self.ID.Ticks: pl.Int64(),
            self.ID.Status: pl.String(),
            self.ID.Through: pl.Datetime(),
            **super().Structure
        }

    @classmethod
    def settled(cls, db: DatabaseAPI, security: int) -> dict:
        """Reads the status of every recorded day of a security.

        Args:
            db: The open connection.
            security: The security's UID.

        Returns:
            The status name by day.
        """
        rows = db.records(schema=cls.Schema, table=cls.Table, columns=["Timestamp", "Status"], condition='"Security" = :security:', parameters={"security": security})
        return {row["Timestamp"]: row["Status"] for row in rows}

    @classmethod
    def successor(cls, db: DatabaseAPI, security: int, day: datetime, before: datetime) -> Union[datetime, None]:
        """Finds the next day after one that holds ticks, skipping empty days.

        Args:
            db: The open connection.
            security: The security's UID.
            day: The day to start after.
            before: The first day not to look at.

        Returns:
            The next `Complete` day, or `None` if a day that is not `Empty` or `Complete` (or the limit) comes first.
        """
        settled, following = cls.settled(db, security), day + timedelta(days=1)
        while following < before and settled.get(following) == DownloadStatus.Empty.name: following += timedelta(days=1)
        return following if following < before and settled.get(following) == DownloadStatus.Complete.name else None

    @classmethod
    def covers(cls, db: DatabaseAPI, security: int, start: datetime, stop: datetime) -> bool:
        """Tells whether every day of a window was fetched up to its end.

        Args:
            db: The open connection.
            security: The security's UID.
            start: The window's first moment.
            stop: The window's last moment.

        Returns:
            `True` when each day of the window has a row that is not `Failed` and the latest `Through` reaches `stop`.
        """
        first, last = start.replace(hour=0, minute=0, second=0, microsecond=0), stop.replace(hour=0, minute=0, second=0, microsecond=0)
        days = (last - first).days + 1
        stored = db.records(schema=cls.Schema, table=cls.Table, columns=["Timestamp", "Through"], condition='"Security" = :security: AND "Timestamp" BETWEEN :first: AND :last: AND "Status" <> :failed:',
                            parameters={"security": security, "first": first, "last": last, "failed": DownloadStatus.Failed.name})
        return len(stored) == days and max(row["Through"] for row in stored) >= stop

    @classmethod
    def through(cls, db: DatabaseAPI, security: int) -> Union[datetime, None]:
        """Reads how far a security's history is complete.

        Args:
            db: The open connection.
            security: The security's UID.

        Returns:
            The `Through` of the latest day that has one and did not fail, or `None`.
        """
        row = db.first(schema=cls.Schema, table=cls.Table, columns=["Through"], condition='"Security" = :security: AND "Status" <> :failed: AND "Through" IS NOT NULL', order='"Timestamp" DESC', parameters={"security": security, "failed": DownloadStatus.Failed.name})
        return row["Through"] if row else None

    @classmethod
    def reached(cls, db: DatabaseAPI, day: datetime) -> list[dict]:
        """Returns how far the live ticks of each security reach on a day, as `Security` and `Through`."""
        return db.records(schema=cls.Schema, table=cls.Table, columns=["Security", "Through"], condition='"Timestamp" = :day: AND "Status" = :live: AND "Through" IS NOT NULL', parameters={"day": day, "live": DownloadStatus.Live.name})

    @classmethod
    def cover(cls, db: DatabaseAPI, securities: list, day: datetime, through: datetime, by: str) -> None:
        """
        Records how far the live ticks of a day reach: never past the start of a gap still to be filled.

        Args:
            db: The open connection.
            securities: The securities streamed.
            day: The current day.
            through: The moment the stream is complete up to.
            by: The writer's name.
        """
        db.executeone(QueryAPI(f'''INSERT INTO "{cls.Schema}"."{cls.Table}" ("Security", "Timestamp", "Status", "Through", "UpdatedAt", "UpdatedBy")
            SELECT "Live"."Security", :day:, :status:, GREATEST(CAST(:day: AS TIMESTAMP), LEAST(CAST(:through: AS TIMESTAMP), MIN("Gap"."Start"))), :now:, :by:
            FROM UNNEST(CAST(:securities: AS BIGINT[])) AS "Live"("Security") LEFT JOIN "{GapAPI.Schema}"."{GapAPI.Table}" AS "Gap" ON "Gap"."Security" = "Live"."Security"
            GROUP BY "Live"."Security" ORDER BY "Live"."Security"
            ON CONFLICT ("Security", "Timestamp") DO UPDATE SET "Ticks" = NULL, "Status" = EXCLUDED."Status", "Through" = EXCLUDED."Through", "UpdatedAt" = EXCLUDED."UpdatedAt", "UpdatedBy" = EXCLUDED."UpdatedBy"'''),
            securities=list(securities), day=day, through=through, status=DownloadStatus.Live.name, now=utc_now(), by=by)

    @classmethod
    def summary(cls, db: DatabaseAPI) -> pl.DataFrame:
        """Summarizes each security's record, for the Market page.

        Args:
            db: The open connection.

        Returns:
            One row per security: first and last day, the count of complete, empty and failed days, the latest `Through`, the ticks of the days that did not fail and the latest update.
        """
        return db.executeone(QueryAPI(f'''SELECT "Security", MIN("Timestamp") AS "First", MAX("Timestamp") AS "Last",
            COUNT(*) FILTER (WHERE "Status" = :complete:) AS "Complete", COUNT(*) FILTER (WHERE "Status" = :empty:) AS "Empty",
            COUNT(*) FILTER (WHERE "Status" = :failed:) AS "Failed", MAX("Through") FILTER (WHERE "Status" <> :failed:) AS "Through",
            CAST(SUM("Ticks") FILTER (WHERE "Status" <> :failed:) AS BIGINT) AS "Ticks", MAX("UpdatedAt") AS "UpdatedAt"
            FROM "{cls.Schema}"."{cls.Table}" GROUP BY "Security"'''), complete=DownloadStatus.Complete.name, empty=DownloadStatus.Empty.name, failed=DownloadStatus.Failed.name).fetchall(legacy=False)

    @classmethod
    def months(cls, db: DatabaseAPI) -> pl.DataFrame:
        """Counts each security's days by month and status, for the Market page.

        Args:
            db: The open connection.

        Returns:
            One row per security and month: the count of complete, empty, failed and live days and the ticks of the days that did not fail.
        """
        return db.executeone(QueryAPI(f'''SELECT "Security", DATE_TRUNC('month', "Timestamp") AS "Month", COUNT(*) FILTER (WHERE "Status" = :complete:) AS "Complete",
            COUNT(*) FILTER (WHERE "Status" = :empty:) AS "Empty", COUNT(*) FILTER (WHERE "Status" = :failed:) AS "Failed", COUNT(*) FILTER (WHERE "Status" = :live:) AS "Live",
            CAST(SUM("Ticks") FILTER (WHERE "Status" <> :failed:) AS BIGINT) AS "Ticks" FROM "{cls.Schema}"."{cls.Table}" GROUP BY 1, 2 ORDER BY 1, 2'''),
            complete=DownloadStatus.Complete.name, empty=DownloadStatus.Empty.name, failed=DownloadStatus.Failed.name, live=DownloadStatus.Live.name).fetchall(legacy=False)