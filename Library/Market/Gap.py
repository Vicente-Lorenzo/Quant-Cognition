"""
`GapAPI`: the stretches of time in which a security's live ticks were missed, until the history fills them.

The live process writes a gap when its stream comes back and the history process removes it once it is filled, so the two
never have to run in one process and a gap outlives a crash of either.
"""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import utc_now

if TYPE_CHECKING: from Library.Database.Database import DatabaseAPI

@dataclass
class GapAPI(DatapointAPI):
    """A stretch of a security's live ticks the stream may have missed, from `Start` to `Stop`, open until the history side downloads it."""

    Schema: ClassVar[str] = "Market"
    Table: ClassVar[str] = "Gap"

    Security: Union[int, None] = None
    Start: Union[datetime, None] = None
    Stop: Union[datetime, None] = None

    @property
    def Structure(self) -> dict:
        """The table's columns: one row per security and start."""
        return {
            self.ID.Security: ForeignKey(pl.Int64, reference=SecurityAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Start: PrimaryKey(pl.Datetime),
            self.ID.Stop: pl.Datetime(),
            **super().Structure
        }

    @classmethod
    def open(cls, db: DatabaseAPI, starts: dict, stop: datetime, by: str) -> None:
        """
        Records one gap per security; a gap that already starts there is only made longer.

        Args:
            db: The open connection.
            starts: The moment each security's ticks are complete up to.
            stop: The moment they are complete from again.
            by: The writer's name.
        """
        rows = [{"Security": security, "Start": start, "Stop": stop, "UpdatedAt": utc_now(), "UpdatedBy": by} for security, start in sorted(starts.items()) if start < stop]
        if rows: db.upsert(schema=cls.Schema, table=cls.Table, data=rows, key=["Security", "Start"])

    @classmethod
    def pending(cls, db: DatabaseAPI) -> list[tuple[int, datetime, datetime]]:
        """Returns every gap still to fill as (security, start, stop), the newest first: what a reader is most likely to need."""
        rows = db.records(schema=cls.Schema, table=cls.Table, columns=["Security", "Start", "Stop"], order='"Stop" DESC, "Security"')
        return [(row["Security"], row["Start"], row["Stop"]) for row in rows]

    @classmethod
    def close(cls, db: DatabaseAPI, security: int, start: datetime, stop: datetime) -> None:
        """Removes a filled gap, unless it was made longer since it was read."""
        db.remove(schema=cls.Schema, table=cls.Table, condition='"Security" = :security: AND "Start" = :start: AND "Stop" = :stop:', parameters={"security": security, "start": start, "stop": stop})