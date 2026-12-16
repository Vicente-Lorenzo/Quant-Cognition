"""The `Scheduler.Workflow` table: `WorkflowAPI`, and the `Kind` enum the whole module shares."""
from dataclasses import dataclass
from typing import Union, ClassVar

from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI

class Kind(EnumerationAPI):
    """
    The one kind enum of the module, read per table.

    On a workflow it is the lifecycle (`Manual` on demand, `Scheduled` opened by its cron, `Service` one resident cycle);
    on a task, how it executes (standalone on demand, run to completion, always on); on a cycle or a run, what
    triggered it (a person, the daemon, supervision).
    """

    Manual = 0
    Scheduled = 1
    Service = 2

@dataclass
class WorkflowAPI(DatapointAPI):
    """
    A group of tasks run together as cycles, owned and guarded by two role thresholds.

    Args:
        UID: The identifier.
        Name: The display name.
        Owner: The owning user, who always has access.
        RunRole: The lowest role that may run it; empty means the owner only.
        EditRole: The lowest role that may edit it; empty means the owner only.
        Enabled: Whether it runs.
        Kind: Its lifecycle; inferred from the schedule when not given.
        Schedule: The cron expression that opens its cycles, in its zone's wall-clock time.
        Zone: The IANA zone of the schedule; empty means this machine's zone.
        After: The workflow it waits for: while that one has an open cycle, a due cycle of this one waits.
        Waits: Whether a due cycle waits for the open one; False resets the open cycle and opens a fresh one.
        Description: Free text.
    """

    Schema: ClassVar[str] = "Scheduler"
    Table: ClassVar[str] = "Workflow"
    Enums: ClassVar[dict] = {"Kind": Kind, "RunRole": RoleAPI, "EditRole": RoleAPI}

    Defaults: ClassVar[dict] = {"Enabled": True, "Waits": True}

    UID: Union[str, None] = None
    Name: Union[str, None] = None
    Owner: Union[str, None] = None
    RunRole: Union[str, RoleAPI, None] = None
    EditRole: Union[str, RoleAPI, None] = None
    Enabled: Union[bool, None] = None
    Kind: Union[str, Kind, None] = None
    Schedule: Union[str, None] = None
    Zone: Union[str, None] = None
    After: Union[str, None] = None
    Waits: Union[bool, None] = None
    Description: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Name: pl.String(),
            self.ID.Owner: ForeignKey(pl.String, reference=UserAPI.reference()),
            self.ID.RunRole: pl.String(),
            self.ID.EditRole: pl.String(),
            self.ID.Enabled: pl.Boolean(),
            self.ID.Kind: pl.String(),
            self.ID.Schedule: pl.String(),
            self.ID.Zone: pl.String(),
            self.ID.After: ForeignKey(pl.String, reference=WorkflowAPI.reference("ON DELETE SET NULL")),
            self.ID.Waits: pl.Boolean(),
            self.ID.Description: pl.String(),
            **super().Structure
        }