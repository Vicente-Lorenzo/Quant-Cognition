"""The Research section of the web app: the launch form, the result pages and one page per research system (backtesting, optimization, learning) plus the all-runs and comparison pages."""
from Library.Web.Research.Launch import (
    LaunchFieldsAPI,
    LaunchAPI
)
from Library.Web.Research.Result import (
    ResultBaseAPI,
    ResultsPageAPI,
    LaunchedResultsPageAPI,
    ResultPageAPI
)
from Library.Web.Research.Backtesting import BacktestingPageAPI
from Library.Web.Research.Optimization import OptimizationPageAPI
from Library.Web.Research.Learning import LearningPageAPI
from Library.Web.Research.Research import (
    ResearchPageAPI,
    ResearchRunPageAPI,
    ResearchResultPageAPI,
    ResearchComparisonPageAPI
)

__all__ = [
    "LaunchFieldsAPI",
    "LaunchAPI",
    "ResultBaseAPI",
    "ResultsPageAPI",
    "LaunchedResultsPageAPI",
    "ResultPageAPI",
    "BacktestingPageAPI",
    "OptimizationPageAPI",
    "LearningPageAPI",
    "ResearchPageAPI",
    "ResearchRunPageAPI",
    "ResearchResultPageAPI",
    "ResearchComparisonPageAPI"
]