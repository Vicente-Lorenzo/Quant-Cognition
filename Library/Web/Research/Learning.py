"""The Learning page: `LearningPageAPI`, the training runs with a launch form for the market, learning and output fields."""
from Library.System.System import SystemType

from Library.Web.Research.Launch import LaunchAPI, LaunchFieldsAPI
from Library.Web.Research.Result import LaunchedResultsPageAPI

class LearningPageAPI(LaunchedResultsPageAPI):
    """The `/research/learning` page: the training runs, launched through `Research.Learning`."""

    _FAMILY_ = "Learning"
    _SYSTEM_ = SystemType.Learning.name
    _TASK_ = "Research.Learning"
    _LAUNCH_ = LaunchFieldsAPI.MARKET + LaunchFieldsAPI.LEARNING + LaunchFieldsAPI.OUTPUT
    _ANCHOR_ = "/research"

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research/learning`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/learning", button="Learning", icon="bi bi-robot", description="Train agents and review their weights and result views")

    _open_launch_, _close_launch_, _submit_launch_ = LaunchAPI.launch_callbacks(_LAUNCH_)