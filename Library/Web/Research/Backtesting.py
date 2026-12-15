"""The Backtesting page: `BacktestingPageAPI`, the backtest runs with a launch form for the market and output fields."""
from Library.System.System import SystemType

from Library.Web.Research.Launch import LaunchAPI, LaunchFieldsAPI
from Library.Web.Research.Result import LaunchedResultsPageAPI

class BacktestingPageAPI(LaunchedResultsPageAPI):
    """The `/research/backtesting` page: the backtest runs, launched through `Research.Backtesting`."""

    _FAMILY_ = "Backtest"
    _SYSTEM_ = SystemType.Backtesting.name
    _TASK_ = "Research.Backtesting"
    _LAUNCH_ = LaunchFieldsAPI.MARKET + LaunchFieldsAPI.OUTPUT
    _ANCHOR_ = "/research"

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research/backtesting`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/backtesting", button="Backtesting", icon="bi bi-rewind-circle", description="Launch backtests and review their result views")

    _open_launch_, _close_launch_, _submit_launch_ = LaunchAPI.launch_callbacks(_LAUNCH_)