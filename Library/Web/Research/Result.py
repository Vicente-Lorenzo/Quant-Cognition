"""The research result pages: `ResultsPageAPI` lists runs with Compare, Cancel and retention marks, `LaunchedResultsPageAPI` adds the launch dialog, and `ResultPageAPI` shows one run (or the comparison of several) as overview, charts and tables.

A result detail page renders an immutable artifact, so it does not poll. The overview unpacks the run's launch arguments and a headline metric card row read from the stored result payload.
"""
import re
import json
import yaml
from datetime import datetime

import dash
from dash import dcc, html
from dash.exceptions import PreventUpdate

from Library.Statistic import (
    AVERAGEHOLDINGTIME,
    AVERAGELOSINGTRADE,
    AVERAGETRADE,
    AVERAGEWINNINGTRADE,
    BENCHMARK_ALPHA,
    BENCHMARK_ALPHASIGNIFICANCE,
    BENCHMARK_BETA,
    BENCHMARK_CORRELATION,
    BENCHMARK_DOWNSIDECAPTURE,
    BENCHMARK_INFORMATIONRATIO,
    BENCHMARK_LABEL,
    BENCHMARK_TRACKINGERROR,
    BENCHMARK_TREYNORRATIO,
    BENCHMARK_UPSIDECAPTURE,
    CALMARRATIOANN,
    COMMISSIONSPNLVALUE,
    DOWNSIDEVOLATILITYANNPERC,
    GROSSPNLVALUE,
    LOSINGRATEPERC,
    MAXBALANCEDRAWDOWNPERC,
    MAXBALANCERUNUPPERC,
    MAXEQUITYDRAWDOWNPERC,
    MAXEQUITYRUNUPPERC,
    MAXLOSINGSTREAK,
    MAXWINNINGSTREAK,
    MEANEQUITYDRAWDOWNPERC,
    MEANEQUITYRUNUPPERC,
    MONEY_METRICS,
    NETPNLVALUE,
    NETRETURNANNPERC,
    NETRETURNPERC,
    NETVOLATILITYANNPERC,
    NET_BUY_INDIVIDUAL,
    NET_SELL_INDIVIDUAL,
    NET_TOTAL_INDIVIDUAL,
    PROFITFACTOR,
    RISKTOREWARDRATIO,
    SHARPERATIOANN,
    SORTINORATIOANN,
    SPREADSPNLVALUE,
    STERLINGRATIOANN,
    SWAPSPNLVALUE,
    TOTALTRADESVALUE,
    UPSIDEVOLATILITYANNPERC,
    WINNINGRATEPERC,
    compare,
    tabulate,
    transpose
)
from Library.App.V2 import (
    AppAPI,
    RefreshAPI,
    TableAPI,
    FieldAPI,
    ChoiceAPI,
    SegmentAPI,
    ComponentID,
    Output,
    Input,
    State,
    InjectionType,
    serverside_callback,
    clientside_callback,
    modal_callbacks,
    ButtonAPI,
    TextAPI,
    CrumbAPI,
    BreadcrumbAPI,
    StorageAPI,
    ModalAPI,
    WorkspaceAPI,
    LightweightAPI,
    LightweightChartAPI,
    LightweightTableAPI
)

from Library.Scheduler import RetentionLevel
from Library.Strategy.Ladder import LadderAPI
from Library.Utility.File import PruneAPI
from Library.Utility.IO import read_json, read_text
from Library.Utility.Typing import MISSING
from Library.System.System import SystemAPI
from Library.Web.Research.Launch import LaunchAPI, LaunchFieldsAPI
from Library.Strategy.Catalog import CatalogAPI
from Library.Web.Core.Artifact import ArtifactAPI
from Library.Web.Core.Managed import ManagedPageAPI

class ResultBaseAPI(ManagedPageAPI):
    """
    What the result pages share: the runs of the page's tasks and the artifacts each produced.

    Attributes:
        _ARTIFACTS_: The shared artifact lister.
        _FAMILY_: The family the page's breadcrumb belongs to.
        _TASK_: The task UID, or a tuple of them, whose runs the page lists.
    """

    _ARTIFACTS_: ArtifactAPI = ArtifactAPI.shared()
    _FAMILY_ = "Result"
    _TASK_ = None

    def _runs_(self, limit: int = 100) -> list:
        """
        Reads the page's runs.

        Args:
            limit: The most runs to read.

        Returns:
            The runs of the page's tasks (several tasks merged newest first); none when the page has no task.
        """
        if not self._TASK_: return []
        tasks = self._TASK_ if isinstance(self._TASK_, tuple) else (self._TASK_,)
        if len(tasks) == 1: return self._manager_.runs(task=tasks[0], limit=limit)
        merged = [run for task in tasks for run in self._manager_.runs(task=task, limit=limit)]
        merged.sort(key=lambda run: run.get("StartedAt") or datetime.min, reverse=True)
        return merged[:limit]

    def _produced_(self, run: dict) -> list:
        """Lists the artifacts a run produced."""
        return self._ARTIFACTS_.produced(run.get("UID"))

    @staticmethod
    def _weight_(size: int) -> str:
        """
        Formats a size in bytes.

        Args:
            size: The size in bytes.

        Returns:
            The size in the largest unit that keeps it below 1024, with one decimal except for bytes.
        """
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB": return f"{size:,.0f} {unit}" if unit == "B" else f"{size:,.1f} {unit}"
            size /= 1024.0
        return f"{size:,.1f} GB"

class ResultsPageAPI(SegmentAPI, ResultBaseAPI, TableAPI):
    """
    The grid of runs: one row per run with its artifacts, launch arguments, retention and live actions.

    Attributes:
        CANCEL_BTN: The Cancel button.
        COMPARE_BTN: The Compare button.
        TEMPORARY_SEGMENT: The segment that marks runs Temporary.
        PERSISTENT_SEGMENT: The segment that marks runs Persistent.
        FAVORITE_SEGMENT: The segment that marks runs Favorite.
    """

    CANCEL_BTN: ComponentID | dict = ComponentID()
    COMPARE_BTN: ComponentID | dict = ComponentID()
    TEMPORARY_SEGMENT: ComponentID | dict = ComponentID()
    PERSISTENT_SEGMENT: ComponentID | dict = ComponentID()
    FAVORITE_SEGMENT: ComponentID | dict = ComponentID()

    _CHOICES_ = (
        ChoiceAPI(value=RetentionLevel.Temporary.name, label="Temporary", icon="bi bi-hourglass", state="", tooltip="Let retention prune these runs and their artifacts"),
        ChoiceAPI(value=RetentionLevel.Persistent.name, label="Persistent", icon="bi bi-bookmark-check", state="✔", tooltip="Keep these runs and their artifacts beyond the retention horizon"),
        ChoiceAPI(value=RetentionLevel.Favorite.name, label="Favorite", icon="bi bi-star-fill", state="★", tooltip="Keep these runs and mark them important"),
    )

    _MARKS_ = {choice.value: choice.state for choice in _CHOICES_ if choice.state}

    _COLUMNS_ = ["Status", "UID", "Retention", "StartedAt", "StoppedAt", "Duration", "Artifacts"]
    _ROW_KEY_ = "UID"
    _SHEET_ = "Runs"
    _POLL_ = 5000
    _LAUNCH_: tuple = ()
    _ANCHOR_: str = None

    def ids(self) -> None:
        """Registers the Cancel and Compare buttons and the retention segment."""
        super().ids()
        self.CANCEL_BTN = self.register(type="button", name="cancel")
        self.COMPARE_BTN = self.register(type="button", name="compare")
        self._segment_ids_()

    def _row_(self, run: dict, produced: list, fields: dict) -> dict | None:
        """
        Builds a grid row.

        Args:
            run: The stored run.
            produced: The run's artifacts.
            fields: The run's launch arguments, parsed.

        Returns:
            The row, or None to leave the run out.
        """
        return {"Status": self._led_(run.get("Status")), "UID": run.get("UID"),
                "Retention": self._MARKS_.get(run.get("Retention"), ""), "StartedAt": run.get("StartedAt"),
                "StoppedAt": run.get("StoppedAt"), "Duration": self._elapsed_(run.get("Duration")),
                "Artifacts": len(produced), **fields}

    def _workspace_(self, columns: list = MISSING, rows: list = MISSING) -> WorkspaceAPI:
        """
        Builds the grid's workspace; the columns add one per launch argument found in any listed run.

        Args:
            columns: The columns, or all of them.
            rows: The rows, or the runs of the page.
        """
        runs = self._runs_() if rows is MISSING else []
        parsed = [FieldAPI.parse(self._LAUNCH_, run.get("Arguments")) for run in runs]
        if columns is MISSING: columns = self._COLUMNS_ + list(dict.fromkeys(name for fields in parsed for name in fields))
        if rows is MISSING: rows = [row for row in (self._row_(run, self._produced_(run), fields) for run, fields in zip(runs, parsed)) if row is not None]
        return super()._workspace_(columns, rows)

    def _detail_base_(self):
        """Returns the route a row opens under: the page's anchor when it names one, otherwise its own."""
        return self._ANCHOR_ or self.anchor

    def _cancel_button_(self) -> ButtonAPI:
        """Returns the Cancel button."""
        return ButtonAPI(id=self.CANCEL_BTN, label=self._icon_("bi bi-stop-circle", "Cancel", tint="danger"), background="secondary", tooltip="Stop the selected live runs")

    def _compare_button_(self) -> ButtonAPI:
        """Returns the Compare button."""
        return ButtonAPI(id=self.COMPARE_BTN, label=self._icon_("bi bi-bar-chart-steps", "Compare"), background="secondary", tooltip="Overlay the growth curves and metrics of the selected runs")

    def _actions_(self) -> list:
        """Returns the Compare and Cancel buttons and the retention segment."""
        return [self._compare_button_(), self._cancel_button_(), self._segment_()]

    def _extras_(self) -> list:
        """Returns the status legend."""
        return [self._legend_()]

    def _mark_(self, state, level: RetentionLevel):
        """
        Sets the retention of the selected runs.

        Args:
            state: The grid's selection state.
            level: The retention to apply.

        Returns:
            A new reload token, or no update when nothing was selected or changed.
        """
        keys = self._selection_(state, "Select runs first")
        if not keys: return dash.no_update
        return self._tally_(keys, lambda uid: self._manager_.retain(uid, level=level, by=self.app.actor()), f"run(s) marked {level.name}")

    @clientside_callback(
        Output(CANCEL_BTN, "disabled"),
        Input(TableAPI.STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_cancel_(self):
        """Enables Cancel only when a selected run is live (`Callbacks/GateLive.js`)."""
        return self.app.asset("Callbacks/GateLive.js", url=False)

    @clientside_callback(
        Output(COMPARE_BTN, "disabled"),
        Input(TableAPI.STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_compare_(self):
        """Enables Compare only for a selection that can be compared (`Callbacks/GatePair.js`)."""
        return self.app.asset("Callbacks/GatePair.js", url=False)

    @clientside_callback(
        Output(AppAPI.GLOBAL_LOCATION_ID, "pathname"),
        Input(COMPARE_BTN, "n_clicks"),
        State(TableAPI.STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _compare_(self):
        """Opens the comparison of the selected runs (`Callbacks/Compare.js`)."""
        return self.app.asset("Callbacks/Compare.js", url=False)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(CANCEL_BTN, "n_clicks"),
        State(TableAPI.STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _cancel_(self, clicks, state):
        """
        Cancels the selected live runs.

        Args:
            clicks: The click count, unused.
            state: The grid's selection state.
        """
        keys = self._selection_(state, "Select a live run first")
        if not keys: return dash.no_update
        return self._tally_(keys, lambda uid: self._manager_.cancel(uid, by=self.app.actor()), "run(s) canceled", "No selected run is live")

    @serverside_callback(
        Output(TEMPORARY_SEGMENT, "disabled"),
        Output(PERSISTENT_SEGMENT, "disabled"),
        Output(FAVORITE_SEGMENT, "disabled"),
        Output(TEMPORARY_SEGMENT, "active"),
        Output(PERSISTENT_SEGMENT, "active"),
        Output(FAVORITE_SEGMENT, "active"),
        Input(TableAPI.STATE_STORE_ID, "data"),
    )
    def _gate_segment_(self, state):
        """
        Mirrors the selection's retention on the segment.

        Args:
            state: The grid's selection state.

        Returns:
            The three segments' disabled flags, then their active flags.
        """
        disabled, active = self._segment_state_(state, "Retention")
        return (*disabled, *active)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(TEMPORARY_SEGMENT, "n_clicks"),
        Input(PERSISTENT_SEGMENT, "n_clicks"),
        Input(FAVORITE_SEGMENT, "n_clicks"),
        State(TableAPI.STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _retain_(self, temporary, persistent, favorite, state):
        """
        Marks the selected runs with the clicked retention.

        Args:
            temporary: The Temporary click count, unused.
            persistent: The Persistent click count, unused.
            favorite: The Favorite click count, unused.
            state: The grid's selection state.

        Raises:
            PreventUpdate: When the trigger is not one of the segments.
        """
        choice = self._segment_choice_(dash.ctx.triggered_id)
        if choice is None: raise PreventUpdate
        return self._mark_(state, RetentionLevel.parse(choice))

class LaunchedResultsPageAPI(LaunchAPI, ResultsPageAPI):
    """The grid of runs with a Run button that opens the launch dialog."""

    def ids(self) -> None:
        """Registers the launch ids after the grid's."""
        super().ids()
        self._launch_ids_()

    def _actions_(self) -> list:
        """Returns the Run button before the grid's own actions."""
        return [self._launch_button_()] + super()._actions_()

    def _extras_(self) -> list:
        """Returns the launch dialog before the grid's own extras."""
        return [self._launch_modal_(), *super()._extras_()]

class ResultPageAPI(ResultBaseAPI, RefreshAPI):
    """
    The detail page of one run, or the comparison of several joined by `+` in the URL: overview, charts and tables views, downloads and promotion of its parameters.

    Attributes:
        _SUMMARY_: The headline metric groups, as `(heading, ((source, label), ...))`.
        _SIGNED_: The metric labels shown green when positive and red when negative.
        _VIEWS_: The views, as `(key, caption, icon)`.
    """

    BREADCRUMB_ID: ComponentID | dict = ComponentID()
    FRAME_ID: ComponentID | dict = ComponentID()
    FIELDS_ID: ComponentID | dict = ComponentID()
    VIEWS_ID: ComponentID | dict = ComponentID()
    SINK_STORE_ID: ComponentID | dict = ComponentID()
    DOWNLOAD_BTN: ComponentID | dict = ComponentID()
    EXPORT_BTN: ComponentID | dict = ComponentID()
    CHART_ID: ComponentID | dict = ComponentID()
    SHEET_ID: ComponentID | dict = ComponentID()
    PROMOTE_BTN: ComponentID | dict = ComponentID()
    PROMOTE_MODAL_ID: ComponentID | dict = ComponentID()
    PROMOTE_SCOPE_ID: ComponentID | dict = ComponentID()
    PROMOTE_KIND_ID: ComponentID | dict = ComponentID()
    PROMOTE_APPLY_BTN: ComponentID | dict = ComponentID()
    PROMOTE_DISCARD_BTN: ComponentID | dict = ComponentID()

    _POLL_ = 5000
    _JOINER_ = "+"
    _CANVAS_ = "fill"
    _LAUNCH_: tuple = ()
    _LABEL_ = (FieldAPI.index(LaunchFieldsAPI.MARKET)["ticker"], FieldAPI.index(LaunchFieldsAPI.MARKET)["timeframe"])
    _SUMMARY_ = (
        ("Activity", ((TOTALTRADESVALUE, "Trades"), ("Buy Trades", "Buy"), ("Sell Trades", "Sell"),
                      (WINNINGRATEPERC, "Win Rate (%)"), (LOSINGRATEPERC, "Loss Rate (%)"),
                      (MAXWINNINGSTREAK, "Win Streak"), (MAXLOSINGSTREAK, "Loss Streak"),
                      (AVERAGEHOLDINGTIME, "Avg Hold (Days)"))),
        ("Returns", ((NETRETURNPERC, NETRETURNPERC), (NETRETURNANNPERC, "Annualized (%)"),
                     (GROSSPNLVALUE, "Gross P/L"), (SPREADSPNLVALUE, "Spreads"), (COMMISSIONSPNLVALUE, "Commissions"),
                     (SWAPSPNLVALUE, "Swaps"), (NETPNLVALUE, "Net P/L"),
                     (AVERAGEWINNINGTRADE, "Avg Win"), (AVERAGELOSINGTRADE, "Avg Loss"),
                     (AVERAGETRADE, "Expectancy"))),
        ("Volatility", ((NETVOLATILITYANNPERC, "Volatility (%)"),
                        (UPSIDEVOLATILITYANNPERC, "Upside (%)"),
                        (DOWNSIDEVOLATILITYANNPERC, "Downside (%)"))),
        ("Drawdown & Runup", ((MAXBALANCEDRAWDOWNPERC, "Balance DD (%)"), (MAXEQUITYDRAWDOWNPERC, "Equity DD (%)"),
                              (MEANEQUITYDRAWDOWNPERC, "Mean DD (%)"),
                              (MAXBALANCERUNUPPERC, "Balance Runup (%)"), (MAXEQUITYRUNUPPERC, "Equity Runup (%)"),
                              (MEANEQUITYRUNUPPERC, "Mean Runup (%)"))),
        ("Ratios", ((SHARPERATIOANN, SHARPERATIOANN), (SORTINORATIOANN, SORTINORATIOANN),
                    (CALMARRATIOANN, CALMARRATIOANN), (STERLINGRATIOANN, STERLINGRATIOANN),
                    (PROFITFACTOR, PROFITFACTOR), (RISKTOREWARDRATIO, "Risk / Reward"))),
        (BENCHMARK_LABEL, ((BENCHMARK_ALPHA, "Alpha (%)"), (BENCHMARK_BETA, BENCHMARK_BETA),
                       (BENCHMARK_ALPHASIGNIFICANCE, "Alpha t-Stat"), (BENCHMARK_INFORMATIONRATIO, BENCHMARK_INFORMATIONRATIO), (BENCHMARK_TREYNORRATIO, BENCHMARK_TREYNORRATIO),
                       (BENCHMARK_CORRELATION, BENCHMARK_CORRELATION), (BENCHMARK_TRACKINGERROR, "Tracking Error (%)"),
                       (BENCHMARK_UPSIDECAPTURE, BENCHMARK_UPSIDECAPTURE), (BENCHMARK_DOWNSIDECAPTURE, BENCHMARK_DOWNSIDECAPTURE))),
    )
    _SIGNED_ = frozenset({
        NETRETURNPERC, "Annualized (%)", "Gross P/L", "Net P/L", "Expectancy",
        SHARPERATIOANN, SORTINORATIOANN, CALMARRATIOANN, STERLINGRATIOANN,
        "Alpha (%)", "Alpha t-Stat", BENCHMARK_INFORMATIONRATIO, BENCHMARK_TREYNORRATIO,
    })
    _NUMBER_ = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
    _VIEWS_ = (("overview", "Overview", "bi bi-clipboard-data"),
               ("charts", "Charts", "bi bi-graph-up"),
               ("tables", "Tables", "bi bi-table"))

    def ids(self) -> None:
        """Registers the breadcrumb, views, result frame, download and export buttons, chart and sheet and the promote dialog."""
        self._refresh_ids_()
        self.BREADCRUMB_ID = self.register(type="div", name="breadcrumb")
        self.FRAME_ID = self.register(type="div", name="frame")
        self.FIELDS_ID = self.register(type="div", name="fields")
        self.VIEWS_ID = self.register(type="div", name="views")
        self.SINK_STORE_ID = self.register(type="store", name="sink")
        self.DOWNLOAD_BTN = self.register(type="button", name="download")
        self.EXPORT_BTN = self.register(type="button", name="export")
        self.CHART_ID = self.register(type="chart", name="result-chart")
        self.SHEET_ID = self.register(type="table", name="result-sheet")
        self.PROMOTE_BTN = self.register(type="button", name="promote")
        self.PROMOTE_MODAL_ID = self.register(type="modal", name="promote")
        self.PROMOTE_SCOPE_ID = self.register(type="field", name="promote-scope")
        self.PROMOTE_KIND_ID = self.register(type="field", name="promote-kind")
        self.PROMOTE_APPLY_BTN = self.register(type="button", name="promote-apply")
        self.PROMOTE_DISCARD_BTN = self.register(type="button", name="promote-discard")

    def capture(self, pathname: str) -> tuple:
        """
        Reads the runs and the view the URL asks for.

        Args:
            pathname: The URL path.

        Returns:
            The run UIDs (several when joined) and the view, `overview` unless the path names another.
        """
        parts = self.segments(pathname)
        if not parts: return [], "overview"
        view = parts[1] if len(parts) > 1 and parts[1] in {key for key, _, _ in self._VIEWS_} else "overview"
        return [uid for uid in parts[0].split(self._JOINER_) if uid], view

    def _views_(self, uid: str, current: str) -> html.Div:
        """
        Builds the view switch.

        Args:
            uid: The run UID, or the joined UIDs.
            current: The view shown.
        """
        base = f"{self.parent.anchor}/{uid}"
        buttons = []
        for key, label, icon in self._VIEWS_:
            link = ButtonAPI(
                href=base if key == "overview" else f"{base}/{key}",
                background="secondary",
                active=key == current,
                classname="app-segment-choice",
                label=self._icon_(icon, label)
            )
            buttons.extend(link.build())
        return html.Div(buttons, className="app-segment")

    def _trail_(self, label: str, target: str, view: str) -> list:
        """
        Builds the breadcrumb.

        Args:
            label: The run's crumb text.
            target: The run's path segment.
            view: The view shown; a view other than the overview adds a last crumb and links the run's.
        """
        crumbs = [CrumbAPI(label=self.parent.button, href=self.parent.anchor), CrumbAPI(label=label, href=f"{self.parent.anchor}/{target}" if view != "overview" else None)]
        if view != "overview": crumbs.append(CrumbAPI(label=next(caption for key, caption, _ in self._VIEWS_ if key == view)))
        return BreadcrumbAPI(trail=crumbs).build()

    def _canvas_view_(self, view: str, payload) -> list:
        """
        Builds the charts or the tables view.

        Args:
            view: `charts` or `tables`.
            payload: The result payload.
        """
        if view == "charts": return LightweightChartAPI(id=self.CHART_ID, workspace="result", payload=payload, height=self._CANVAS_).build()
        return LightweightTableAPI(id=self.SHEET_ID, workspace="result", payload=payload, height=self._CANVAS_).build()

    def _metrics_(self, document: dict) -> dict:
        """
        Collects the metrics the cards show.

        Args:
            document: The stored result document.

        Returns:
            The net totals, the benchmark metrics (the net ones win a repeated label) and the buy and sell trade counts, by label.
        """
        metrics = tabulate(document, "Net", NET_TOTAL_INDIVIDUAL)
        for label, value in transpose(document, BENCHMARK_LABEL).items(): metrics.setdefault(label, value)
        metrics["Buy Trades"] = tabulate(document, "Net", NET_BUY_INDIVIDUAL).get(TOTALTRADESVALUE)
        metrics["Sell Trades"] = tabulate(document, "Net", NET_SELL_INDIVIDUAL).get(TOTALTRADESVALUE)
        return metrics

    @classmethod
    def _tone_(cls, label: str, value) -> str:
        """
        Colors a metric by its sign.

        Args:
            label: The metric label.
            value: The displayed value; parentheses mean negative.

        Returns:
            A good or bad CSS class suffix for a signed metric, otherwise an empty string.
        """
        if label not in cls._SIGNED_ or value in (None, ""): return ""
        text = str(value)
        found = cls._NUMBER_.search(text)
        if found is None: return ""
        try: number = float(found.group().replace(",", ""))
        except ValueError: return ""
        if "(" in text and ")" in text: number = -abs(number)
        if number > 0: return " result-value-good"
        return " result-value-bad" if number < 0 else ""

    @staticmethod
    def _accent_(heading: str) -> str:
        """Turns a group heading into a CSS suffix."""
        return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")

    def _panel_(self, card, wide: bool = False) -> list:
        """
        Builds the metric groups.

        Args:
            card: Builds one card from a source and a label, or None to skip it.
            wide: Whether the cards use the wide layout.

        Returns:
            The panel; empty when no card was built.
        """
        groups = []
        for heading, entries in self._SUMMARY_:
            cards = [built for built in (card(source, label) for source, label in entries) if built is not None]
            if not cards: continue
            groups.append(html.Div([html.Div(heading, className="result-group-title"),
                                    html.Div(cards, className="result-cards result-cards-wide" if wide else "result-cards")],
                                   className=f"result-group result-group-{self._accent_(heading)}"))
        return [html.Div(groups, className="result-metrics")] if groups else []

    @staticmethod
    def _denominated_(source: str, label: str, currency) -> str:
        """
        Appends the account currency to a money metric's label.

        Args:
            source: The metric key.
            label: The label.
            currency: The account currency, or None.
        """
        return f"{label} ({currency})" if currency and source in MONEY_METRICS else label

    def _summary_(self, produced: list) -> list:
        """
        Builds the headline cards of a run.

        Args:
            produced: The run's artifacts.

        Returns:
            The panel; empty when the run stored no result payload.
        """
        payload = self._payload_(produced)
        if payload is None: return []
        document = json.loads(payload)
        metrics, currency = self._metrics_(document), document.get("currency")
        def card(source, label):
            """
            Builds one metric card.

            Args:
                source: The metric key.
                label: The label shown.

            Returns:
                The card, or None when the run has no value for it.
            """
            value = metrics.get(source)
            if value in (None, ""): return None
            return html.Div([html.Span(self._denominated_(source, label, currency), className="result-card-key"),
                             html.Span(value, className="result-card-val" + self._tone_(label, value))], className="result-card")
        return self._panel_(card)

    def _overview_(self, pairs: list, produced: list) -> html.Div:
        """
        Builds the overview: the run's fields and artifacts beside its metrics.

        Args:
            pairs: The label and value pairs of the run.
            produced: The run's artifacts.
        """
        return html.Div([html.Div([self._details_(pairs), *self._artifacts_(produced)], className="result-side"),
                         html.Div(self._summary_(produced), className="result-main")], className="result-overview")

    def _payload_(self, produced: list):
        """
        Reads the run's result payload.

        Args:
            produced: The run's artifacts.

        Returns:
            The result file's text when the run stored one; otherwise the payload embedded in its plot, or None.
        """
        result = next((entry for entry in produced if entry["Path"].is_file() and entry["Path"].name == SystemAPI.RESULT), None)
        if result is not None: return read_text(result["Path"]) or None
        artifact = next((entry for entry in produced if entry["Path"].is_file() and entry["Path"].suffix == ".html"), None)
        if artifact is None: return None
        document = read_text(artifact["Path"])
        marker = f'class="{LightweightAPI.PAYLOAD}">'
        opening = document.find(marker)
        if opening == -1: return None
        opening += len(marker)
        closing = document.find("</script>", opening)
        return document[opening:closing] if closing != -1 else None

    _BREADTH_ = tuple((rung, depth) for depth, rung in reversed(tuple(enumerate(LadderAPI.RUNGS, 1)))) + (("Everywhere", 0),)

    def _manifest_(self, uid: str) -> dict:
        """Reads the run's manifest, or an empty one when the run has no folder."""
        folder = self._ARTIFACTS_._folder_(uid)
        if folder is None: return {}
        return read_json(folder / SystemAPI.MANIFEST)

    def _promotable_(self, uid: str):
        """Returns the run's parameters file, or None when it produced none."""
        folder = self._ARTIFACTS_._folder_(uid)
        if folder is None: return None
        candidate = folder / SystemAPI.OUTPUT / SystemAPI.PARAMETERS
        return candidate if candidate.is_file() else None

    def _promote_modal_(self) -> ModalAPI:
        """Returns the dialog that picks how deep a scope the parameters apply to and which kind they apply as."""
        kinds = FieldAPI.choices(("Realtime", "Backtesting", "Optimization", "Learning"))
        breadth = [{"label": label, "value": str(depth)} for label, depth in self._BREADTH_]
        body = [
            self._field_("Apply To", dcc.Dropdown(id=self.PROMOTE_SCOPE_ID, options=breadth, value=str(self._BREADTH_[0][1]), clearable=False)),
            self._field_("Applies As", dcc.Dropdown(id=self.PROMOTE_KIND_ID, options=kinds, value="Backtesting", clearable=False))
        ]
        footer = [
            *ButtonAPI(id=self.PROMOTE_DISCARD_BTN, label=self._icon_("bi bi-x-lg", "Cancel", tint="danger"), background="secondary", tooltip="Close without promoting").build(),
            *ButtonAPI(id=self.PROMOTE_APPLY_BTN, label=self._icon_("bi bi-arrow-up-circle", "Promote", tint="success"), background="secondary", tooltip="Write these parameters as the override").build()
        ]
        return ModalAPI(
            id=self.PROMOTE_MODAL_ID,
            size="md",
            centered=True,
            open=False,
            header=[html.Span("Promote Parameters", className="modal-title")],
            body=body,
            footer=footer
        )

    def _promote_(self, uid: str, depth: int, kind: str) -> str:
        """
        Writes the run's parameters as an override.

        Args:
            uid: The run UID.
            depth: How many leading rungs of the run's recorded scope the override applies to; 0 is everywhere.
            kind: The kind of parameters the override applies as.

        Returns:
            The outcome, starting with `Promoted` when it was written; the reason otherwise (no parameters, unknown strategy, scope too shallow, unreadable file or nothing that differs).
        """
        source = self._promotable_(uid)
        if source is None: return "This run produced no parameters to promote"
        manifest = self._manifest_(uid)
        rungs = tuple(manifest.get("Scope") or ())
        strategy = CatalogAPI.CATALOG.get(manifest.get("Strategy"))
        if strategy is None: return f"Unknown strategy {manifest.get('Strategy')!r}"
        if depth and len(rungs) < depth: return "This run did not record a scope that deep"
        try: sections = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError) as error: return f"Could not read the parameters · {error}"
        ladder = LadderAPI()
        scope = rungs[:depth]
        resolved, _ = ladder.resolve(strategy, kind, *scope)
        delta = {name: body for name, body in sections.items() if body != resolved.get(name)}
        if not delta: return "These parameters already match what resolves there"
        ladder.promote(strategy, kind, delta, *scope, origin=f"{manifest.get('System', 'Run')} run {uid}")
        target = "/".join(scope) or "Everywhere"
        return f"Promoted {strategy.key()} {kind} to {target}"

    def content(self) -> list:
        """Returns the breadcrumb, the toolbar, the field list, the result frame and the promote dialog."""
        return [
            html.Div(id=self.BREADCRUMB_ID),
            self.toolbar([self._refresh_button_(), html.Div(id=self.VIEWS_ID, className="result-views"),
                          ButtonAPI(id=self.DOWNLOAD_BTN, label=self._icon_("bi bi-file-earmark-image", "Download All PNG"), background="secondary", tooltip="Save every panel of this view as PNG images"),
                          ButtonAPI(id=self.EXPORT_BTN, label=self._icon_("bi bi-filetype-csv", "Export All CSV"), background="secondary", tooltip="Export every table of this run as CSV"),
                          ButtonAPI(id=self.PROMOTE_BTN, label=self._icon_("bi bi-arrow-up-circle", "Promote", tint="success"), background="secondary", tooltip="Use this run's parameters as the override for a strategy on a provider, ticker or timeframe")], "table-toolbar"),
            html.Div(id=self.FIELDS_ID),
            html.Div(id=self.FRAME_ID, className="result-frame"),
            StorageAPI(id=self.SINK_STORE_ID, data=None),
            self._promote_modal_(),
            self._legend_(),
            *self._polling_(poll=False),
        ]

    @serverside_callback(
        Output(BREADCRUMB_ID, "children"),
        Output(VIEWS_ID, "children"),
        Output(FIELDS_ID, "children"),
        Output(FRAME_ID, "children"),
        Input(RefreshAPI.RELOAD_STORE_ID, "data"),
        State(AppAPI.GLOBAL_LOCATION_ID, "pathname"),
    )
    def _populate_(self, token, pathname):
        """
        Fills the page for the runs named in the URL.

        Args:
            token: The reload token.
            pathname: The URL path.

        Returns:
            The breadcrumb, the view switch, the field list and the frame; several runs are handed to the comparison.

        Raises:
            PreventUpdate: When the URL names no run.
        """
        uids, view = self.capture(pathname)
        if not uids: raise PreventUpdate
        if len(uids) > 1: return self._contrast_(uids, view)
        uid = uids[0]
        run = self._manager_.run(uid)
        trail = self._trail_(uid, uid, view)
        if run is None:
            return trail, [], self._details_([("Status", "Run not found")]), []
        produced = self._produced_(run)
        tabs = self._views_(uid, view)
        if view == "overview":
            pairs = [("Status", self._led_dot_(run.get("Status"))), ("Retention", run.get("Retention") or RetentionLevel.Temporary.name),
                     ("Started", self._stamp_(run.get("StartedAt"))), ("Stopped", self._stamp_(run.get("StoppedAt"))),
                     ("Duration", self._elapsed_(run.get("Duration"))), ("Exit Code", run.get("ExitCode")),
                     ("Auditor", run.get("Auditor"))]
            pairs += list(FieldAPI.parse(self._LAUNCH_, run.get("Arguments")).items()) if self._LAUNCH_ else []
            return trail, tabs, self._overview_(pairs, produced), []
        payload = self._payload_(produced)
        if payload is None:
            return trail, tabs, [], [TextAPI(text="This run produced no plot artifact · re-run it with --plot", classname="status-line", builder=html.P)]
        return trail, tabs, [], self._canvas_view_(view, payload)

    @classmethod
    def _label_(cls, run: dict, uid: str) -> str:
        """
        Names a run in a comparison.

        Args:
            run: The stored run.
            uid: The run UID.

        Returns:
            Its ticker and timeframe followed by the first six characters of the UID.
        """
        return " ".join([*FieldAPI.parse(cls._LABEL_, run.get("Arguments")).values(), uid[:6]])

    def _rivalry_(self, labels: list, records: list, currencies: list) -> list:
        """
        Builds the comparison cards: each metric with one value per run.

        Args:
            labels: The run labels.
            records: The metrics of each run.
            currencies: The account currency of each run; a money metric names it per run when they differ.
        """
        shared = currencies[0] if len(set(currencies)) == 1 else None
        def card(source, label):
            """
            Builds one comparison card.

            Args:
                source: The metric key.
                label: The label shown.

            Returns:
                The card, or None when no run has a value for it.
            """
            values = [(name if shared or source not in MONEY_METRICS or not currency else f"{name} · {currency}", record.get(source)) for name, record, currency in zip(labels, records, currencies)]
            if all(value in (None, "") for _, value in values): return None
            return html.Div([html.Span(self._denominated_(source, label, shared), className="result-card-key"),
                             *[html.Span([html.Span(name, className="result-rival-name"),
                                          html.Span(value if value not in (None, "") else "—", className="result-rival-val" + self._tone_(label, value))],
                                         className="result-rival") for name, value in values]], className="result-card")
        return self._panel_(card, wide=True)

    def _contrast_(self, uids: list, view: str) -> tuple:
        """
        Renders the comparison of several runs.

        Args:
            uids: The run UIDs.
            view: The view shown.

        Returns:
            The breadcrumb, the view switch, the field list and the frame; a note when fewer than two runs stored a plot.
        """
        joined = self._JOINER_.join(uids)
        trail = self._trail_(f"Compare · {len(uids)} Runs", joined, view)
        tabs = self._views_(joined, view)
        entries, pairs = [], []
        for uid in uids:
            run = self._manager_.run(uid)
            if run is None: pairs.append((uid, "Run not found")); continue
            label = self._label_(run, uid)
            pairs.append((label, self._stamp_(run.get("StartedAt"))))
            payload = self._payload_(self._produced_(run))
            if payload is not None: entries.append((label, json.loads(payload)))
        details = self._details_(pairs)
        if len(entries) < 2:
            return trail, tabs, details, [TextAPI(text="Fewer than two of the selected runs produced a plot artifact · re-run them with --plot", classname="status-line", builder=html.P)]
        if view == "overview":
            labels = [name for name, _ in entries]
            records = [self._metrics_(document) for _, document in entries]
            currencies = [document.get("currency") for _, document in entries]
            return trail, tabs, html.Div([html.Div(details, className="result-side"),
                                          html.Div(self._rivalry_(labels, records, currencies), className="result-main")], className="result-overview"), []
        return trail, tabs, [], self._canvas_view_(view, compare(entries).encode())

    @clientside_callback(
        Output(SINK_STORE_ID, "data"),
        Input(DOWNLOAD_BTN, "n_clicks"),
        on_click=InjectionType.Hidden,
    )
    def _download_(self):
        """Downloads every panel of the view as PNG images (`Callbacks/Download.js`)."""
        return self.app.asset("Callbacks/Download.js", url=False)

    @clientside_callback(
        Output(SINK_STORE_ID, "data"),
        Input(EXPORT_BTN, "n_clicks"),
        on_click=InjectionType.Hidden,
    )
    def _export_(self):
        """Exports every table of the run as CSV (`Callbacks/Sheets.js`)."""
        return self.app.asset("Callbacks/Sheets.js", url=False)

    def _artifacts_(self, produced: list) -> list:
        """
        Lists the run's artifacts with their sizes.

        Args:
            produced: The run's artifacts.
        """
        if not produced: return [TextAPI(text="This run produced no artifacts yet", classname="status-line", builder=html.P)]
        return [self._details_([(f"{entry['Kind']} · {entry['Name']}", self._weight_(PruneAPI.weight(entry["Path"]))) for entry in produced])]

    _open_promote_, _close_promote_ = modal_callbacks(PROMOTE_MODAL_ID, PROMOTE_BTN, PROMOTE_DISCARD_BTN)

    @serverside_callback(
        Output(PROMOTE_MODAL_ID, "is_open"),
        Input(PROMOTE_APPLY_BTN, "n_clicks"),
        State(PROMOTE_SCOPE_ID, "value"),
        State(PROMOTE_KIND_ID, "value"),
        State(AppAPI.GLOBAL_LOCATION_ID, "pathname"),
        on_click=InjectionType.Hidden,
    )
    def _apply_promote_(self, clicks, depth, kind, pathname):
        """
        Promotes the open run's parameters and closes the dialog.

        Args:
            clicks: The click count, unused.
            depth: The chosen scope depth.
            kind: The chosen kind.
            pathname: The URL path.

        Returns:
            False when no single run is open, otherwise None; either closes the dialog, and the outcome is notified.
        """
        uids, _ = self.capture(pathname)
        if len(uids) != 1:
            self.app.notify.warning("Open a single run to promote it", header="No Run")
            return False
        outcome = self._promote_(uids[0], int(depth or 0), kind or "Backtesting")
        if outcome.startswith("Promoted"): self.app.notify.success(outcome, header="Promoted")
        else: self.app.notify.warning(outcome, header="Not Promoted")
        return False