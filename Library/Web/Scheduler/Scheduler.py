"""The Scheduler section page: `SchedulerPageAPI`, the launchpad of the workflow, task and run pages."""
from Library.App.V2 import SectionPageAPI

class SchedulerPageAPI(SectionPageAPI):
    """The `/scheduler` section page, a launchpad over the pages beneath it."""

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/scheduler`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/scheduler", button="Scheduler", icon="bi bi-calendar2-week", description="Create, schedule and monitor workflows, tasks and their runs")