"""The Optimization page: `OptimizationPageAPI`, the optimization runs with a launch form for the market, optimization and output fields."""
from Library.System.System import SystemType

from Library.Web.Research.Launch import LaunchAPI, LaunchFieldsAPI
from Library.Web.Research.Result import LaunchedResultsPageAPI

class OptimizationPageAPI(LaunchedResultsPageAPI):
    """The `/research/optimization` page: the optimization runs, launched through `Research.Optimization`."""

    _FAMILY_ = "Optimization"
    _SYSTEM_ = SystemType.Optimization.name
    _TASK_ = "Research.Optimization"
    _LAUNCH_ = LaunchFieldsAPI.MARKET + LaunchFieldsAPI.OPTIMIZATION + LaunchFieldsAPI.OUTPUT
    _ANCHOR_ = "/research"

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research/optimization`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/optimization", button="Optimization", icon="bi bi-sliders2", description="Search the parameter space and review the elected configuration")

    _open_launch_, _close_launch_, _submit_launch_ = LaunchAPI.launch_callbacks(_LAUNCH_)