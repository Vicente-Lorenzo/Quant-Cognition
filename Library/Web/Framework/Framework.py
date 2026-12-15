"""The Framework section page: `FrameworkPageAPI`, the launchpad of its children (credentials and hierarchy)."""
from Library.App.V2 import SectionPageAPI

class FrameworkPageAPI(SectionPageAPI):
    """The `/framework` section page, a launchpad over the pages beneath it."""

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/framework`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/framework", button="Framework", icon="bi bi-boxes", description="The credentials the framework uses and the module hierarchy behind it")