"""The Quant Cognition web application: the composition root that wires `Library.App.V2` into the deployed Dash app, and its domain pages.

Pages are grouped by father route: `Trading`, `Research` (launch, results, comparison), `Strategy`, `Scheduler`, `Framework` (credentials, hierarchy)
and `Database`, with `Core` holding the plumbing shared by the managed pages. `WebAppAPI` is the app itself and `WebLaunchpadPageAPI` its landing page.
The `Service` subpackage (tray) is deliberately not re-exported, so importing this package does not load waitress or pystray.
"""
from Library.Web.Core import (
    StatusAPI,
    ArtifactAPI,
    ManagedPageAPI
)
from Library.Web.Trading import TradingPageAPI
from Library.Web.Framework import (
    HierarchyPageAPI,
    FrameworkPageAPI
)
from Library.Web.Database import (
    DatabaseTableAPI,
    MarketDatabasePageAPI,
    BookDatabasePageAPI,
    UniverseDatabasePageAPI,
    DatabasePageAPI
)
from Library.Web.Strategy import (
    StrategyBaseAPI,
    StrategyPageAPI,
    StrategySystemPageAPI,
    StrategyScopePageAPI,
    StrategyStrategyPageAPI
)
from Library.Web.Scheduler import (
    SchedulerBaseAPI,
    SchedulerSelectionAPI,
    SchedulerDetailAPI,
    SchedulerGridDetailAPI,
    SchedulerEntityAPI,
    SchedulerEntityPageAPI,
    SchedulerTaskAPI,
    SchedulerTaskPageAPI,
    SchedulerTaskDetailPageAPI,
    SchedulerWorkflowAPI,
    SchedulerWorkflowPageAPI,
    SchedulerWorkflowDetailPageAPI,
    SchedulerRunAPI,
    SchedulerRunPageAPI,
    SchedulerRunDetailPageAPI,
    SchedulerPageAPI
)
from Library.Web.Research import (
    LaunchFieldsAPI,
    LaunchAPI,
    ResultBaseAPI,
    ResultsPageAPI,
    LaunchedResultsPageAPI,
    ResultPageAPI,
    BacktestingPageAPI,
    OptimizationPageAPI,
    LearningPageAPI,
    ResearchPageAPI,
    ResearchRunPageAPI,
    ResearchResultPageAPI,
    ResearchComparisonPageAPI
)
from Library.Web.Launchpad import WebLaunchpadPageAPI
from Library.Web.App import WebAppAPI

__all__ = [
    "StatusAPI",
    "ArtifactAPI",
    "ManagedPageAPI",
    "TradingPageAPI",
    "HierarchyPageAPI",
    "FrameworkPageAPI",
    "DatabaseTableAPI",
    "MarketDatabasePageAPI",
    "BookDatabasePageAPI",
    "UniverseDatabasePageAPI",
    "DatabasePageAPI",
    "StrategyBaseAPI",
    "StrategyPageAPI",
    "StrategySystemPageAPI",
    "StrategyScopePageAPI",
    "StrategyStrategyPageAPI",
    "SchedulerBaseAPI",
    "SchedulerSelectionAPI",
    "SchedulerDetailAPI",
    "SchedulerGridDetailAPI",
    "SchedulerEntityAPI",
    "SchedulerEntityPageAPI",
    "SchedulerTaskAPI",
    "SchedulerTaskPageAPI",
    "SchedulerTaskDetailPageAPI",
    "SchedulerWorkflowAPI",
    "SchedulerWorkflowPageAPI",
    "SchedulerWorkflowDetailPageAPI",
    "SchedulerRunAPI",
    "SchedulerRunPageAPI",
    "SchedulerRunDetailPageAPI",
    "SchedulerPageAPI",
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
    "ResearchComparisonPageAPI",
    "WebLaunchpadPageAPI",
    "WebAppAPI"
]