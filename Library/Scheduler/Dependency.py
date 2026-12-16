"""The `Scheduler.Dependency` table: `DependencyAPI`, the edges of each workflow's task graph."""
from dataclasses import dataclass
from typing import Union, ClassVar

from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Workflow import WorkflowAPI
from Library.Database.Dataframe import pl
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Database import ForeignKey

@dataclass
class DependencyAPI(DatapointAPI):
    """
    One edge of a workflow's task graph: the successor waits for the predecessor; the three columns are the key.

    Args:
        WID: The workflow.
        Predecessor: The task that runs first.
        Successor: The task that waits for it.
    """

    Schema: ClassVar[str] = WorkflowAPI.Schema
    Table: ClassVar[str] = "Dependency"

    WID: Union[str, None] = None
    Predecessor: Union[str, None] = None
    Successor: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.WID: ForeignKey(pl.String, reference=WorkflowAPI.reference(), primary=True),
            self.ID.Predecessor: ForeignKey(pl.String, reference=TaskAPI.reference(), primary=True),
            self.ID.Successor: ForeignKey(pl.String, reference=TaskAPI.reference(), primary=True),
            **super().Structure
        }