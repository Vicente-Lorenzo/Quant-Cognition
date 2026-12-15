"""Run status rendering: `StatusAPI` maps each `RunStatus` to a color, a legend and an LED tag, and formats stamps and durations for the grids."""
from datetime import datetime

from dash import html

from Library.Scheduler import RunStatus

class StatusAPI:
    """Rendering helpers shared by the pages that list runs: the status LED, its legend, UTC stamps and elapsed times."""

    _STATUS_COLOR_ = {RunStatus.Waiting.name: "#868993", RunStatus.Initializing.name: "#4fc3f7", RunStatus.Running.name: "#2962ff", RunStatus.Terminating.name: "#78909c",
                      RunStatus.Approving.name: "#ffb300", RunStatus.Reviewing.name: "#ff7043", RunStatus.Retrying.name: "#ab47bc", RunStatus.Success.name: "#2f9e44",
                      RunStatus.Failure.name: "#ef5350", RunStatus.Halted.name: "#b71c1c"}
    _LEGEND_ = [(RunStatus.Waiting.name, "waiting"), (RunStatus.Initializing.name, "initializing"), (RunStatus.Running.name, "running"), (RunStatus.Terminating.name, "terminating"),
                (RunStatus.Approving.name, "approving"), (RunStatus.Reviewing.name, "reviewing"), (RunStatus.Retrying.name, "retrying"), (RunStatus.Success.name, "success"),
                (RunStatus.Failure.name, "failure"), (RunStatus.Halted.name, "halted"), ("No run", "none")]

    @classmethod
    def _key_(cls, status) -> str | None:
        """
        Validates a status name.

        Args:
            status: The status as stored, or any value.

        Returns:
            The status when it is a known run status, otherwise None.
        """
        return status if status in cls._STATUS_COLOR_ else None

    @classmethod
    def _legend_(cls) -> html.Div:
        """Returns the legend of every status LED, plus the one for a row without a run."""
        return html.Div([html.Span([html.Span(className=f"led led-{key}"), label]) for label, key in cls._LEGEND_], className="scheduler-legend")

    @classmethod
    def _led_(cls, status) -> str:
        """
        Renders a status as HTML for a Markdown grid column.

        Args:
            status: The status name.

        Returns:
            An LED followed by the name, or a dash after a neutral LED when the status is unknown.
        """
        key = cls._key_(status)
        return f'<span class="led-tag"><span class="led led-{key.lower() if key else "none"}"></span>{key or "—"}</span>'

    @classmethod
    def _led_dot_(cls, status):
        """
        Renders a status as a component.

        Args:
            status: The status name.

        Returns:
            An LED followed by the name, or a dash after a neutral LED when the status is unknown.
        """
        key = cls._key_(status)
        return html.Span([html.Span(className=f"led led-{key.lower() if key else 'none'}"), key or "—"], className="led-tag")

    @staticmethod
    def _stamp_(value):
        """
        Renders a datetime so the browser can convert it to the viewer's time zone.

        Args:
            value: The stored datetime (UTC) or any other value.

        Returns:
            A span with the stamp as text and as `data-utc`, or the value unchanged when it is not a datetime.
        """
        if not isinstance(value, datetime): return value
        text = value.isoformat(sep=" ", timespec="seconds")
        return html.Span(text, **{"data-utc": text})

    @staticmethod
    def _elapsed_(value) -> str:
        """
        Formats a duration.

        Args:
            value: Seconds, or None.

        Returns:
            `12.3s`, `4m 5s` or `2h 10m` by magnitude, and an empty string for None.
        """
        if value is None: return ""
        seconds = float(value)
        if seconds < 60: return f"{seconds:.1f}s"
        if seconds < 3600: return f"{seconds // 60:.0f}m {seconds % 60:.0f}s"
        return f"{seconds // 3600:.0f}h {(seconds % 3600) // 60:.0f}m"