"""The stored snapshot of a live strategy and the policy for the actions it wanted while down."""
from datetime import datetime
from dataclasses import dataclass
from typing import ClassVar, Union

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Scheduler.Task import TaskAPI
from Library.Utility.Enumeration import EnumerationAPI

class CatchUp(EnumerationAPI):
    """What a recovering strategy does with the actions it wanted while it was down.

    `Wait` sends the protective ones still valid and drops those that add exposure, `Act` sends those that add exposure too, and `Alert` sends none and warns instead.
    """

    Wait = 0
    Act = 1
    Alert = 2

@dataclass
class SnapshotAPI(DatapointAPI):
    """The strategy's state after one cycle, with the actions it was about to send, keyed by its deployment's task and a sequence number.

    Args:
        Task: The deployment's task UID; the snapshot is deleted with the task.
        Sequence: The cycle's sequence number.
        Run: The run that wrote it.
        CreatedAt: When it was written.
        Layout: The hash of the machines and memory layout, to refuse restoring a changed one.
        State: The strategy's state, as JSON.
        Actions: The actions it was about to send, as JSON; empty when none.
    """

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
        """Returns the table's columns and types."""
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