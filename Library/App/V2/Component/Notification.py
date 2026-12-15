"""Toast notifications for the V2 app: `NotifierAPI` pushes a toast into the app's notification container from any callback."""
import dash
from dash import Patch
from dash.development.base_component import Component

from Library.App.V2.Component.Component import NotificationAPI
from Library.Utility.Typing import MISSING

class NotifierAPI:
    """Shows toasts of four levels: info, success, warning and error."""

    _ICONS_ = {"info": "bi bi-info-circle", "success": "bi bi-check-circle", "warning": "bi bi-exclamation-triangle", "error": "bi bi-x-octagon"}

    def __init__(self, container: str | dict, *, duration: int | None = 5000) -> None:
        """
        Args:
            container: The id of the container the toasts are appended to.
            duration: The default time a toast stays in milliseconds; None keeps it until dismissed.
        """
        self._container_ = container
        self._duration_ = duration

    def _toast_(self, level: str, message: str, header: str, duration: int) -> Component:
        """
        Builds one toast.

        Args:
            level: The level, which picks the icon and the style.
            message: The text.
            header: The title; the level in title case when MISSING.
            duration: The time it stays in milliseconds; the default when MISSING.
        """
        return NotificationAPI(
            element=message,
            icon=self._ICONS_.get(level, self._ICONS_["info"]),
            header=header if header is not MISSING else level.title(),
            duration=duration if duration is not MISSING else self._duration_,
            dismissable=True,
            classname=f"app-toast app-toast-{level}"
        ).build()[0]

    def _push_(self, level: str, message: str, header: str, duration: int) -> None:
        """
        Appends a toast to the container without rewriting the others.

        Args:
            level: The level.
            message: The text.
            header: The title.
            duration: The time it stays in milliseconds.
        """
        patch = Patch()
        patch.append(self._toast_(level, message, header, duration))
        dash.set_props(self._container_, {"children": patch})

    def info(self, message: str, *, header: str = MISSING, duration: int = MISSING) -> None:
        """
        Shows an informative toast.

        Args:
            message: The text.
            header: The title; `Info` when not given.
            duration: The time it stays in milliseconds; the notifier's default when not given.
        """
        self._push_("info", message, header, duration)

    def success(self, message: str, *, header: str = MISSING, duration: int = MISSING) -> None:
        """
        Shows a toast for a success.

        Args:
            message: The text.
            header: The title; `Success` when not given.
            duration: The time it stays in milliseconds; the notifier's default when not given.
        """
        self._push_("success", message, header, duration)

    def warning(self, message: str, *, header: str = MISSING, duration: int = MISSING) -> None:
        """
        Shows a toast for a warning.

        Args:
            message: The text.
            header: The title; `Warning` when not given.
            duration: The time it stays in milliseconds; the notifier's default when not given.
        """
        self._push_("warning", message, header, duration)

    def error(self, message: str, *, header: str = MISSING, duration: int = MISSING) -> None:
        """
        Shows a toast for an error.

        Args:
            message: The text.
            header: The title; `Error` when not given.
            duration: The time it stays in milliseconds; the notifier's default when not given.
        """
        self._push_("error", message, header, duration)