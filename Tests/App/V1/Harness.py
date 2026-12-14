"""Shared fixtures for the V1 app tests: a recording logger and small apps built on `Library.App.V1`."""
from dash import html

from Library.App.V1 import AppAPI, PageAPI, ComponentID, Output, Input, serverside_callback

class RecorderAPI:
    """Stands in for an app or page logger, keeping every message with its level name, rendered."""

    def __init__(self) -> None:
        """Starts with no message kept."""
        self.records: list[tuple[str, str]] = []

    def _record_(self, level: str, content) -> None:
        """Renders a lazy or plain message and keeps it."""
        self.records.append((level, content() if callable(content) else str(content)))

    def debug(self, content, *args) -> None:
        """Keeps a Debug message."""
        self._record_("Debug", content)

    def info(self, content, *args) -> None:
        """Keeps an Info message."""
        self._record_("Info", content)

    def alert(self, content, *args) -> None:
        """Keeps an Alert message."""
        self._record_("Alert", content)

    def warning(self, content, *args) -> None:
        """Keeps a Warning message."""
        self._record_("Warning", content)

    def error(self, content, *args) -> None:
        """Keeps an Error message."""
        self._record_("Error", content)

    def exception(self, content, *args) -> None:
        """Keeps an Exception message."""
        self._record_("Exception", content)

    def at(self, level: str) -> list[str]:
        """Lists the messages kept at one level."""
        return [message for kept, message in self.records if kept == level]

    def text(self) -> str:
        """Joins every kept message, for leak checks."""
        return "\n".join(message for _, message in self.records)

class EchoPageAPI(PageAPI):
    """A page with plain content and one store-driven callback of its own."""

    ECHO_ID = ComponentID()

    def ids(self) -> None:
        """Registers the echo store."""
        self.ECHO_ID = self.register(type="storage", name="echo")

    def content(self) -> list:
        """Shows a fixed line."""
        return [html.Div("echo")]

    @serverside_callback(
        Output(ECHO_ID, "data"),
        Input(ECHO_ID, "modified_timestamp"),
        running=[(Output(ECHO_ID, "clear_data"), True, False)]
    )
    def _echo_callback_(self, stamp):
        """Echoes the store's timestamp back into it."""
        return {"stamp": stamp}

class EchoAppAPI(AppAPI):
    """An app with one echo page and one app-level callback."""

    ECHO_ID = ComponentID()

    def __init__(self, **kwargs) -> None:
        """Builds the app on a fixed port, so no test probes for a free one; keyword arguments override the app's."""
        kwargs.setdefault("port", 8197)
        super().__init__(name="Echo", title="Echo", team="Team", contact="team@echo.test", **kwargs)

    def ids(self) -> None:
        """Registers the app echo store."""
        self.ECHO_ID = self.register(type="storage", name="echo")

    def pages(self) -> None:
        """Links the echo page."""
        self.link(EchoPageAPI(app=self, path="/echo", button="Echo"))

    @serverside_callback(
        Output(ECHO_ID, "data"),
        Input(ECHO_ID, "modified_timestamp")
    )
    def _echo_callback_(self, stamp):
        """Echoes the store's timestamp back into it."""
        return {"stamp": stamp}

def output_key(app: AppAPI, fragment: str) -> str:
    """Finds the one callback-map key whose output contains a fragment."""
    keys = [key for key in app.app.callback_map if fragment in key]
    assert len(keys) == 1, keys
    return keys[0]