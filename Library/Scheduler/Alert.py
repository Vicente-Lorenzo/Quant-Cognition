"""The `Scheduler.Alert` table: `AlertAPI`, which turns run statuses into notification messages."""
from dataclasses import dataclass
from typing import Union, ClassVar

from Library.Auth.User import UserAPI
from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Notification.Message import Severity
from Library.Scheduler.Workflow import WorkflowAPI
from Library.Scheduler.Task import TaskAPI

@dataclass
class AlertAPI(DatapointAPI):
    """
    A watch on run statuses that writes a notification message whenever a watched status is reached.

    It targets one task, every task of a workflow, or, with neither set, every task. The database trigger that reads it
    is created by `SchedulerAPI.migrate`.

    Args:
        UID: The identifier.
        Name: The display name.
        WID: The workflow whose tasks it watches.
        TID: The task it watches; wins over the workflow.
        Statuses: The watched run statuses, separated by commas.
        Audience: The audience its messages go to.
        Severity: The messages' severity; one audience reached by several alerts gets the highest.
        Enabled: Whether it fires.
        Owner: The user who created it.
    """

    Schema: ClassVar[str] = WorkflowAPI.Schema
    Table: ClassVar[str] = "Alert"
    Enums: ClassVar[dict] = {"Severity": Severity}

    Defaults: ClassVar[dict] = {"Enabled": True, "Severity": Severity.Warning.name}

    UID: Union[str, None] = None
    Name: Union[str, None] = None
    WID: Union[str, None] = None
    TID: Union[str, None] = None
    Statuses: Union[str, None] = None
    Audience: Union[str, None] = None
    Severity: Union[str, Severity, None] = None
    Enabled: Union[bool, None] = None
    Owner: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Name: pl.String(),
            self.ID.WID: ForeignKey(pl.String, reference=WorkflowAPI.reference("ON DELETE CASCADE")),
            self.ID.TID: ForeignKey(pl.String, reference=TaskAPI.reference("ON DELETE CASCADE")),
            self.ID.Statuses: pl.String(),
            self.ID.Audience: pl.String(),
            self.ID.Severity: pl.String(),
            self.ID.Enabled: pl.Boolean(),
            self.ID.Owner: ForeignKey(pl.String, reference=UserAPI.reference()),
            **super().Structure
        }