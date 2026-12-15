"""The Market page: `MarketDatabasePageAPI`, one row per tracked security with its tick feed state and a month-by-month coverage strip.

The state, lag and counts come from the download summary the Market service keeps; the strip shows, per month, how many days are complete, empty or failed.
"""
import calendar
from dash import html
from datetime import datetime, timedelta
from dash.exceptions import PreventUpdate

from Library.App.V2 import ComponentID, ContainerAPI, Output, Input, RefreshAPI, TextAPI, serverside_callback
from Library.Database import PostgresDatabaseAPI
from Library.Market.Download import DownloadAPI
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import utc_now
from Library.Web.Database.Database import DatabaseTableAPI

class MarketDatabasePageAPI(DatabaseTableAPI):
    """The `/database/market` page: the feed state of every tracked security and the coverage of the days each month holds."""

    _COLUMNS_ = ["Ticker", "State", "Through", "Lag", "First Day", "Last Day", "Complete", "Empty", "Failed", "Ticks", "Tracked"]
    _ROW_KEY_ = "UID"
    _SHEET_ = "Feeds"
    _POLL_ = 30000

    COVERAGE_ID: ComponentID | dict = ComponentID()

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/database/market`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/database/market", button="Market", icon="bi bi-activity", description="The tick feed of every tracked security · live state, lag and the days each month holds")

    def ids(self) -> None:
        """Registers the coverage panel's id after the table's own."""
        super().ids()
        self.COVERAGE_ID = self.register(type="div", name="coverage")

    def _columns_(self) -> list:
        """Returns the grid columns."""
        return self._COLUMNS_

    @staticmethod
    def _state_(summary: dict, now: datetime) -> str:
        """
        Classifies a security's feed from the freshness of its download summary.

        Args:
            summary: The security's summary row, or an empty dict when it has none.
            now: The current UTC time.

        Returns:
            `Waiting` without any update; `Live` when its last day is today and it updated within 2 minutes; `Backfilling` when it updated within 5 minutes; otherwise `Stopped`.
        """
        if summary.get("UpdatedAt") is None: return "Waiting"
        idle = (now - summary["UpdatedAt"]).total_seconds()
        if summary.get("Through") is not None and summary.get("Last") is not None and summary["Last"] >= now.replace(hour=0, minute=0, second=0, microsecond=0) and idle < 120: return "Live"
        if idle < 300: return "Backfilling"
        return "Stopped"

    @staticmethod
    def _date_(moment):
        """Returns the date of a moment, or None."""
        return moment.date() if moment is not None else None

    @staticmethod
    def _lag_(through, now: datetime) -> str:
        """
        Formats how far the feed trails the clock.

        Args:
            through: The time the ticks run through, or None.
            now: The current UTC time.

        Returns:
            The lag in seconds, minutes, hours or days by magnitude, never negative; an empty string when there is no time.
        """
        if through is None: return ""
        seconds = max(0.0, (now - through).total_seconds())
        if seconds < 120: return f"{seconds:.0f}s"
        if seconds < 7200: return f"{seconds / 60:.0f}m"
        if seconds < 172800: return f"{seconds / 3600:.1f}h"
        return f"{seconds / 86400:.0f}d"

    def _fetch_(self) -> tuple[list, dict, dict]:
        """
        Reads the securities, their download summaries and their monthly coverage in one connection.

        Returns:
            The tracked securities (and the untracked ones that were ever downloaded), the summary rows by security UID and the coverage rows by security UID and month.
        """
        with PostgresDatabaseAPI.attach(database=self.app.Database) as db:
            securities = db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, columns=["UID", "Ticker", "Tracked"])
            summary, months = DownloadAPI.summary(db), DownloadAPI.months(db)
        summaries = {row["Security"]: row for row in summary.to_dicts()} if summary.height else {}
        coverage = {}
        for row in months.to_dicts() if months.height else []: coverage.setdefault(row["Security"], {})[row["Month"]] = row
        return [row for row in securities if row["Tracked"] or row["UID"] in summaries], summaries, coverage

    def _rows_(self) -> list:
        """Returns one grid row per listed security, sorted by ticker; the lag is shown only while the feed is live."""
        securities, summaries, _ = self._fetch_()
        now, rows = utc_now(), []
        for security in sorted(securities, key=lambda row: row["Ticker"]):
            summary = summaries.get(security["UID"], {})
            state = self._state_(summary, now)
            rows.append({"UID": security["UID"], "Ticker": security["Ticker"], "State": state, "Through": summary.get("Through"), "Lag": self._lag_(summary.get("Through"), now) if state == "Live" else "",
                         "First Day": self._date_(summary.get("First")), "Last Day": self._date_(summary.get("Last")), "Complete": summary.get("Complete"), "Empty": summary.get("Empty"), "Failed": summary.get("Failed"),
                         "Ticks": summary.get("Ticks"), "Tracked": bool(security["Tracked"])})
        return rows

    @staticmethod
    def _cell_(ticker: str, month: datetime, row: dict | None, today: datetime) -> html.Span:
        """
        Builds one month's cell of the coverage strip.

        Args:
            ticker: The security's ticker, for the tooltip.
            month: The first day of the month.
            row: The month's coverage row, or None when nothing was downloaded.
            today: Today's date at midnight; the current month counts only the days before today.

        Returns:
            A cell colored failed, live, empty (every day settled without ticks), complete, or partial, with its counts as the tooltip.
        """
        if row is None: return html.Span(className="app-strip-cell is-none", title=f"{ticker} {month:%Y-%m} · Nothing yet")
        days = calendar.monthrange(month.year, month.month)[1] if (month.year, month.month) != (today.year, today.month) else today.day - 1
        settled = row["Complete"] + row["Empty"]
        if row["Failed"]: state = "is-failed"
        elif row["Live"]: state = "is-live"
        elif settled >= days and not row["Complete"]: state = "is-empty"
        elif settled >= days: state = "is-complete"
        else: state = "is-partial"
        detail = f"{row['Complete']} Complete · {row['Empty']} Empty · {row['Failed']} Failed · {row['Ticks'] or 0:,} Ticks"
        return html.Span(className=f"app-strip-cell {state}", title=f"{ticker} {month:%Y-%m} · {detail}")

    def _coverage_(self) -> list:
        """Returns the coverage strip: one row of month cells per downloaded security, a year axis and the legend; a hint when nothing was downloaded."""
        securities, _, coverage = self._fetch_()
        tracked = sorted((row for row in securities if row["UID"] in coverage), key=lambda row: row["Ticker"])
        if not tracked: return [self._hint_("No day has been downloaded yet")]
        first = min(min(coverage[row["UID"]]) for row in tracked)
        today = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
        months, month = [], first
        while month <= today:
            months.append(month)
            month = (month + timedelta(days=32)).replace(day=1)
        strips = [html.Div([html.Span(row["Ticker"], className="app-strip-label"), html.Div([self._cell_(row["Ticker"], month, coverage[row["UID"]].get(month), today) for month in months], className="app-strip-cells")],
                           className="app-strip-row") for row in tracked]
        years = html.Div([html.Span(className="app-strip-label"), html.Div([html.Span(f"{month:%Y}" if month.month == 1 or not index else "", className="app-strip-year") for index, month in enumerate(months)], className="app-strip-cells")], className="app-strip-row app-strip-axis")
        legend = html.Div([html.Span([html.Span(className=f"app-strip-cell {state}"), label], className="app-strip-key") for state, label in
                           (("is-complete", "Every day settled"), ("is-partial", "Some days missing"), ("is-empty", "No ticks that month"), ("is-live", "Live"), ("is-failed", "A day failed"), ("is-none", "Not downloaded"))], className="app-strip-legend")
        return [html.Div([*strips, years], className="app-strip"), legend]

    def _preface_(self) -> list:
        """Returns the coverage panel shown above the grid."""
        return [ContainerAPI(fluid=True, classname="panel", elements=[TextAPI(text="Coverage by Month", classname="panel-title", builder=html.H5), html.Div(id=self.COVERAGE_ID)])]

    @serverside_callback(
        Output(COVERAGE_ID, "children"),
        Input(RefreshAPI.RELOAD_STORE_ID, "data"),
    )
    def _covered_(self, token):
        """
        Redraws the coverage strip whenever the page reloads.

        Args:
            token: The reload token; None before the first load.

        Raises:
            PreventUpdate: Before the first load.
        """
        if token is None: raise PreventUpdate
        return self._coverage_()

    def _fingerprint_(self):
        """Returns a digest of every security's day counts and feed state, so the poll reloads only when the feed changed."""
        with PostgresDatabaseAPI.attach(database=self.app.Database) as db: summary = DownloadAPI.summary(db)
        now = utc_now()
        return "|".join(f"{row['Security']}:{row['Complete']}:{row['Empty']}:{row['Failed']}:{self._state_(row, now)}" for row in sorted(summary.to_dicts(), key=lambda row: row["Security"])) if summary.height else ""