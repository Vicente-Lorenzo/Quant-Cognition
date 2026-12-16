"""The `Scheduler.Cycle` table: `CycleAPI`, one execution of a workflow."""
import uuid
from datetime import datetime
from dataclasses import dataclass
from typing_extensions import Self
from typing import Union, ClassVar

from Library.Scheduler.Workflow import WorkflowAPI, Kind
from Library.Database.Dataframe import pl
from Library.Database.Database import DatabaseAPI, PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI

@dataclass
class CycleAPI(DatapointAPI):
    """
    One execution of a workflow: the runs of its members belong to it, and it closes once none is left to run.

    Args:
        UID: The identifier.
        WID: The workflow.
        Kind: What opened it: the cron, a person or supervision.
        Status: A run status: `Waiting` behind an upstream, `Running`, `Approving` or `Reviewing` while a member waits
            for a decision, then `Success` or `Failure`.
        StartedAt: The instant it stands for, in UTC; a cron cycle carries the logical firing time.
        StoppedAt: When it closed, in UTC.
    """

    Schema: ClassVar[str] = WorkflowAPI.Schema
    Table: ClassVar[str] = "Cycle"

    UID: Union[str, None] = None
    WID: Union[str, None] = None
    Kind: Union[str, Kind, None] = None
    Status: Union[str, None] = None
    StartedAt: Union[datetime, None] = None
    StoppedAt: Union[datetime, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.WID: ForeignKey(pl.String, reference=WorkflowAPI.reference()),
            self.ID.Kind: pl.String(),
            self.ID.Status: pl.String(),
            self.ID.StartedAt: pl.Datetime(),
            self.ID.StoppedAt: pl.Datetime(),
            **super().Structure
        }

    @classmethod
    def start(cls, db: DatabaseAPI, wid: str, kind: str, started: datetime, by: str, *, waiting: bool = False) -> Self:
        """
        Opens a cycle and saves it.

        Args:
            db: An open database handle.
            wid: The workflow.
            kind: What opened it.
            started: The instant it stands for, in UTC.
            by: Who opened it, stamped on the row.
            waiting: If True, opens it `Waiting` behind an upstream instead of `Running`.

        Returns:
            The saved cycle.
        """
        # Imported here: the run module imports this one
        from Library.Scheduler.Run import RunStatus
        cycle = cls(UID=uuid.uuid4().hex, WID=wid, Kind=kind, Status=(RunStatus.Waiting if waiting else RunStatus.Running).name, StartedAt=started, db=db)
        cycle.save(by=by)
        return cycle