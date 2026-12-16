"""The `Scheduler.Task` table: `TaskAPI`, and `TaskType`, what its path is run with."""
from dataclasses import dataclass
from typing import Union, ClassVar

from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI
from Library.Scheduler.Workflow import WorkflowAPI, Kind
from Library.Utility.Enumeration import EnumerationAPI
from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI

class TaskType(EnumerationAPI):
    """What a task's path is run with: `cmd` for a batch file, `bash` for a shell script, this interpreter for Python."""

    Batch = 0
    Shell = 1
    Python = 2

@dataclass
class TaskAPI(DatapointAPI):
    """
    One runnable artifact, alone or a member of a workflow, owned and guarded by two role thresholds.

    Args:
        UID: The identifier.
        WID: The workflow it belongs to; empty for a standalone task.
        Name: The display name.
        Owner: The owning user, whose identity a run acts under.
        RunRole: The lowest role that may run it; empty means the owner only.
        EditRole: The lowest role that may edit it; empty means the owner only.
        Enabled: Whether it runs.
        Kind: How it executes: on demand, to completion, or always on.
        Type: What its path is run with.
        Schedule: A standalone task's cron trigger, or a member's earliest start inside its cycle.
        Path: The file run, relative to the project root or absolute.
        Arguments: The command-line arguments, split like a shell would.
        Waits: Whether it waits for its predecessors to finish; False starts it at its gate time.
        Tolerates: Whether a failed predecessor still lets it run.
        RequiresApproval: Whether a passing run waits for approval before it counts as a success.
        RequiresReview: Whether a failed run waits for review before it counts as a failure.
        MaxRetry: How often a crash is retried (for a service, how many crashes in a row are tolerated; 0 is no limit).
        RetryDelay: Seconds before a retry or a service restart.
        Description: Free text.
    """

    Schema: ClassVar[str] = WorkflowAPI.Schema
    Table: ClassVar[str] = "Task"
    Enums: ClassVar[dict] = {"Type": TaskType, "Kind": Kind, "RunRole": RoleAPI, "EditRole": RoleAPI}

    Defaults: ClassVar[dict] = {"Enabled": True, "Kind": Kind.Scheduled.name, "Type": TaskType.Python.name, "RequiresApproval": False, "RequiresReview": False, "MaxRetry": 0, "RetryDelay": 0, "Waits": True, "Tolerates": True}

    UID: Union[str, None] = None
    WID: Union[str, None] = None
    Name: Union[str, None] = None
    Owner: Union[str, None] = None
    RunRole: Union[str, RoleAPI, None] = None
    EditRole: Union[str, RoleAPI, None] = None
    Enabled: Union[bool, None] = None
    Kind: Union[str, Kind, None] = None
    Type: Union[str, TaskType, None] = None
    Schedule: Union[str, None] = None
    Path: Union[str, None] = None
    Arguments: Union[str, None] = None
    Waits: Union[bool, None] = None
    Tolerates: Union[bool, None] = None
    RequiresApproval: Union[bool, None] = None
    RequiresReview: Union[bool, None] = None
    MaxRetry: Union[int, None] = None
    RetryDelay: Union[int, None] = None
    Description: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.WID: ForeignKey(pl.String, reference=WorkflowAPI.reference()),
            self.ID.Name: pl.String(),
            self.ID.Owner: ForeignKey(pl.String, reference=UserAPI.reference()),
            self.ID.RunRole: pl.String(),
            self.ID.EditRole: pl.String(),
            self.ID.Enabled: pl.Boolean(),
            self.ID.Kind: pl.String(),
            self.ID.Type: pl.String(),
            self.ID.Schedule: pl.String(),
            self.ID.Path: pl.String(),
            self.ID.Arguments: pl.String(),
            self.ID.Waits: pl.Boolean(),
            self.ID.Tolerates: pl.Boolean(),
            self.ID.RequiresApproval: pl.Boolean(),
            self.ID.RequiresReview: pl.Boolean(),
            self.ID.MaxRetry: pl.Int64(),
            self.ID.RetryDelay: pl.Int64(),
            self.ID.Description: pl.String(),
            **super().Structure
        }