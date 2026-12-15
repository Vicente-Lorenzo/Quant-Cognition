"""The Research section pages: the section page with its tiles, the all-runs journal, the result detail and the comparison.

`ResearchBaseAPI` holds what the four share: the three research tasks and the run's research name.
"""
from dash import html

from Library.App.V2 import SectionPageAPI
from Library.Web.Research.Launch import LaunchAPI, LaunchFieldsAPI
from Library.Web.Research.Result import ResultPageAPI, ResultsPageAPI, LaunchedResultsPageAPI

class ResearchBaseAPI:
    """What the research pages share: the task identifiers they list and the way a run names its research."""

    RESEARCH = ("Research.Backtesting", "Research.Optimization", "Research.Learning")

    _ANCHOR_ = "/research"

    @staticmethod
    def _research_(run: dict) -> str:
        """
        Names the research a run belongs to.

        Args:
            run: A run row.

        Returns:
            The last segment of the run's task identifier (`Backtesting`, `Optimization` or `Learning`).
        """
        return str(run.get("TID") or "").split(".")[-1]

class ResearchPageAPI(ResearchBaseAPI, SectionPageAPI):
    """The `/research` page: tiles for the research systems above the table of every run."""

    _FAMILY_ = "Research"

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research", button="Research", icon="bi bi-clipboard-data", description="Backtest, optimize and train — every run in one place")

class ResearchRunPageAPI(ResearchBaseAPI, LaunchedResultsPageAPI):
    """The `/research/all` journal: every backtesting, optimization and learning run in one table, with a launch form whose `system` field picks the task."""

    _FAMILY_ = "Research"
    _TASK_ = ResearchBaseAPI.RESEARCH
    _TASKS_ = LaunchFieldsAPI.TASKS
    _SYSTEMS_ = LaunchFieldsAPI.SYSTEMS
    _LAUNCH_ = LaunchFieldsAPI.EVERY
    _COLUMNS_ = ["Status", "UID", "Research", "Retention", "StartedAt", "StoppedAt", "Duration", "Progress", "Artifacts"]

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research/all`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/all", button="Journal", icon="bi bi-journal-text", description="Every backtest, optimization and learning run together")

    def _launch_button_(self):
        """Returns the launch button, relabeled for a run of any research."""
        button = super()._launch_button_()
        button.label = self._icon_("bi bi-play-fill", "Run Research", tint="success")
        button.tooltip = "Configure and dispatch a backtest, optimization or learning run"
        return button

    def _row_(self, run: dict, produced: list, fields: dict) -> dict | None:
        """
        Builds a grid row, adding the research name and the progress.

        Args:
            run: The run row.
            produced: The run's artifacts.
            fields: The run's launch arguments.

        Returns:
            The row.
        """
        return {**super()._row_(run, produced, fields), "Research": self._research_(run), "Progress": self._percentage_(run)}

    @staticmethod
    def _percentage_(run: dict) -> str:
        """
        Formats a run's progress.

        Args:
            run: The run row.

        Returns:
            The stored fraction as a whole percentage, or an empty string when the run reports none.
        """
        fraction = run.get("Progress")
        if fraction is None: return ""
        return f"{float(fraction) * 100.0:.0f}%"

    _open_launch_, _close_launch_, _submit_launch_ = LaunchAPI.launch_callbacks(_LAUNCH_)

class ResearchResultPageAPI(ResearchBaseAPI, ResultPageAPI):
    """The `/research/:uid` detail page of one run of any research."""

    _FAMILY_ = "Result"
    _LAUNCH_ = LaunchFieldsAPI.EVERY

    def __init__(self, *, app) -> None:
        """
        Registers the parametric page under `/research/:uid`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/:uid", button="Result", icon="bi bi-clipboard-data", parametric=True)

class ResearchComparisonPageAPI(ResearchBaseAPI, ResultsPageAPI):
    """The `/research/comparison` page: pick runs that stored a plot and overlay their growth curves and metrics."""

    _FAMILY_ = "Research"
    _TASK_ = ResearchBaseAPI.RESEARCH
    _LAUNCH_ = LaunchFieldsAPI.EVERY
    _COLUMNS_ = ["Status", "UID", "Research", "StartedAt", "Duration", "Artifacts"]

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/research/comparison`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/research/comparison", button="Comparison", icon="bi bi-bar-chart-steps", description="Overlay two or more runs — growth curves and metrics side by side")

    def _actions_(self) -> list:
        """Returns the page's actions: the compare button only."""
        return [self._compare_button_()]

    def _compare_button_(self):
        """Returns the compare button, styled as the page's primary action."""
        button = super()._compare_button_()
        button.background = "success"
        button.tooltip = "Overlay the growth curves and metrics of the selected runs"
        return button

    @staticmethod
    def _comparable_(produced: list) -> bool:
        """
        Tells whether a run can be overlaid.

        Args:
            produced: The run's artifacts.

        Returns:
            True when the run stored a plot.
        """
        return any(item.get("Kind") == "Plot" for item in produced)

    def _row_(self, run: dict, produced: list, fields: dict) -> dict | None:
        """
        Builds a grid row for a run that can be compared.

        Args:
            run: The run row.
            produced: The run's artifacts.
            fields: The run's launch arguments.

        Returns:
            The row, or None for a run without a plot, which is left out.
        """
        if not self._comparable_(produced): return None
        return {**super()._row_(run, produced, fields), "Research": self._research_(run)}

    def _extras_(self) -> list:
        """Returns the note on which runs can be overlaid, then the base page's extras."""
        return [html.P("Only runs that stored a plot can be overlaid — a run without one has no curve to draw",
                       className="status-line"), *super()._extras_()]