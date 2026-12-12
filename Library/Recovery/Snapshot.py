from datetime import datetime
from dataclasses import dataclass
from typing import ClassVar, Union

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Scheduler.Task import TaskAPI
from Library.Utility.Enumeration import EnumerationAPI

class CatchUp(EnumerationAPI):

    Wait = 0
    Act = 1
    Alert = 2

@dataclass
class SnapshotAPI(DatapointAPI):

    Schema: ClassVar[str] = "Recovery"
    Table: ClassVar[str] = "Snapshot"

    Nullable: ClassVar[tuple] = ("Actions",)

    Task: Union[str, None] = None
    Sequence: Union[int, None] = None
    Run: Union[str, None] = None
    CreatedAt: Union[datetime, None] = None
    Layout: Union[str, None] = None
    State: Union[str, None] = None
    Actions: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        return {
            self.ID.Task: ForeignKey(pl.String, reference=TaskAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Sequence: PrimaryKey(pl.Int64),
            self.ID.Run: pl.String(),
            self.ID.CreatedAt: pl.Datetime(),
            self.ID.Layout: pl.String(),
            self.ID.State: pl.String(),
            self.ID.Actions: pl.String(),
            **super().Structure
        }