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