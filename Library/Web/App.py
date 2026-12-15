"""The deployed web app: `WebAppAPI`, the `AppAPI` that registers every page of the Quant Cognition site with its minimum role.

It also installs the artifact download route and opens one database scope per POST request, so every callback of a page reads and writes through one connection.
"""
from flask import g, request
from typing_extensions import Self

from Library.App.V2 import AppAPI, LinkAPI, PageAPI
from Library.Auth import AuthAPI, RoleAPI
from Library.Credential import SessionAPI
from Library.Database import PostgresDatabaseAPI
from Library.Platform.Brand import ASSETS
from Library.Utility.IO import read_text
from Library.Utility.Path import traceback_root
from Library.Web.Core import ArtifactAPI
from Library.Web.Launchpad import WebLaunchpadPageAPI
from Library.Web.Trading import TradingPageAPI
from Library.Web.Framework import (
    CredentialPageAPI,
    HierarchyPageAPI,
    FrameworkPageAPI
)
from Library.Web.Database import (
    DatabasePageAPI,
    UniverseDatabasePageAPI,
    MarketDatabasePageAPI,
    BookDatabasePageAPI
)
from Library.Web.Strategy import (
    StrategyPageAPI,
    StrategySystemPageAPI,
    StrategyScopePageAPI,
    StrategyStrategyPageAPI
)
from Library.Web.Scheduler import (
    SchedulerPageAPI,
    SchedulerWorkflowPageAPI,
    SchedulerWorkflowDetailPageAPI,
    SchedulerTaskPageAPI,
    SchedulerTaskDetailPageAPI,
    SchedulerRunPageAPI,
    SchedulerRunDetailPageAPI
)
from Library.Web.Research import (
    BacktestingPageAPI,
    OptimizationPageAPI,
    LearningPageAPI,
    ResearchPageAPI,
    ResearchRunPageAPI,
    ResearchResultPageAPI,
    ResearchComparisonPageAPI
)

class WebAppAPI(AppAPI):
    """
    The Quant Cognition app: its identity, its database, its page tree with the role each page requires and its external links.

    Attributes:
        Launchpad: The landing page class.
        Database: The database every page and every session reads and writes.
    """

    Launchpad = WebLaunchpadPageAPI

    Database = "Quant"

    _MOTTOS_ = traceback_root() / "MOTTOS.md"

    def __init__(self, *, motto: str | list = None, auth: AuthAPI | None = None, access: RoleAPI = RoleAPI.Viewer, **kwargs) -> None:
        """
        Builds the app, installs the artifact route and the per-request database scope.

        Args:
            motto: The footer mottos; the lines of `MOTTOS.md` when not given.
            auth: The authenticator; one over `Database`, signed with the stored session secret, when not given.
            access: The role a page requires unless it is registered with another.
            **kwargs: Forwarded to `AppAPI`.
        """
        super().__init__(motto=motto if motto is not None else self._mottos_(), auth=auth if auth is not None else AuthAPI(database=self.Database, secret=SessionAPI.secret(database=self.Database)), access=access, **kwargs)
        ArtifactAPI.shared().install(self.app.server)
        self._scoped_(self.app.server, self.Database)

    @classmethod
    def build(cls, **overrides) -> Self:
        """
        Builds the deployed app under its fixed identity (name, title, team, contact, assets, loopback host and port 8050).

        Args:
            **overrides: Constructor arguments that replace the identity's own.

        Returns:
            The app, not yet served.
        """
        return cls(**{"name": "Quant Cognition", "title": "Quant Cognition", "team": "Vicente Lorenzo", "contact": "vicente.aser.lorenzo@gmail.com", "assets": ASSETS, "host": "127.0.0.1", "port": 8050, **overrides})

    @staticmethod
    def _scoped_(server, database: str) -> None:
        """
        Opens a database scope around every POST request and closes it when the request ends.

        Args:
            server: The Flask server of the app.
            database: The database the scope attaches to.
        """
        @server.before_request
        def _open_():
            """Enters a database scope for a POST request (the callbacks); other methods read without one."""
            if request.method != "POST": return None
            g._scope_ = PostgresDatabaseAPI.scope(database=database)
            g._scope_.__enter__()
            return None

        @server.teardown_request
        def _close_(error):
            """
            Leaves the scope the request opened, passing the request's error on so a failed callback rolls back.

            Args:
                error: The exception that ended the request, or None.
            """
            scope = g.pop("_scope_", None)
            if scope is not None: scope.__exit__(type(error) if error else None, error, None)

    @classmethod
    def _mottos_(cls) -> list:
        """Returns the footer mottos: every non-empty `- ` line of `MOTTOS.md`, without its bullet."""
        return [line[2:].strip() for line in read_text(cls._MOTTOS_).splitlines() if line.startswith("- ") and line[2:].strip()]

    def _page_(self, page: PageAPI, access: RoleAPI) -> None:
        """
        Registers one page under the role that may open it.

        Args:
            page: The page to register.
            access: The minimum role of the page.
        """
        page.access = access
        self.link(page)

    def pages(self) -> None:
        """Registers every page of the site; Trading is for administrators, the Strategy and Scheduler pages and Research for editors, and the Framework and Database pages for viewers (the Book mirror for editors)."""
        self._page_(TradingPageAPI(app=self), RoleAPI.Administrator)
        self._page_(ResearchPageAPI(app=self), RoleAPI.Editor)
        self._page_(ResearchRunPageAPI(app=self), RoleAPI.Editor)
        self._page_(BacktestingPageAPI(app=self), RoleAPI.Editor)
        self._page_(OptimizationPageAPI(app=self), RoleAPI.Editor)
        self._page_(LearningPageAPI(app=self), RoleAPI.Editor)
        self._page_(ResearchComparisonPageAPI(app=self), RoleAPI.Editor)
        self._page_(ResearchResultPageAPI(app=self), RoleAPI.Editor)
        self._page_(StrategyPageAPI(app=self), RoleAPI.Editor)
        self._page_(StrategySystemPageAPI(app=self), RoleAPI.Editor)
        self._page_(StrategyScopePageAPI(app=self), RoleAPI.Editor)
        self._page_(StrategyStrategyPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerWorkflowPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerTaskPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerRunPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerWorkflowDetailPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerTaskDetailPageAPI(app=self), RoleAPI.Editor)
        self._page_(SchedulerRunDetailPageAPI(app=self), RoleAPI.Editor)
        self._page_(FrameworkPageAPI(app=self), RoleAPI.Viewer)
        self._page_(CredentialPageAPI(app=self), RoleAPI.Viewer)
        self._page_(HierarchyPageAPI(app=self), RoleAPI.Viewer)
        self._page_(DatabasePageAPI(app=self), RoleAPI.Viewer)
        self._page_(UniverseDatabasePageAPI(app=self), RoleAPI.Viewer)
        self._page_(MarketDatabasePageAPI(app=self), RoleAPI.Viewer)
        self._page_(BookDatabasePageAPI(app=self), RoleAPI.Editor)

    def apps(self) -> list[LinkAPI]:
        """Returns the external links of the launchpad: the cTrader web platform and TradingView."""
        return [
            LinkAPI(name="cTrader", url="https://app.ctrader.com", icon="bi bi-graph-up-arrow", description="Open the cTrader web trading platform"),
            LinkAPI(name="TradingView", url="https://www.tradingview.com/chart", icon="bi bi-bar-chart-line", description="Open TradingView charts in a new tab"),
        ]