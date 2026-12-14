"""Toast notifications for V1 apps, queued per browser and drained by the app's notification stream."""
from typing import Union
from threading import RLock
from collections import deque

import flask

from Library.Logging import VerboseLevel
from Library.App.V1.Component import Component, NotificationAPI
from Library.Utility.Typing import MISSING

class NotifierAPI:
    """
    Queues toasts per browser so that one user's notifications never reach another's screen.

    A toast raised inside a request goes to the queue of the browser that sent it, identified by the client cookie the app
    sets on every response; a toast raised outside any request (a background thread) goes to a shared queue that the next
    real browser to poll drains.

    Args:
        duration: Milliseconds a toast stays on screen, one value for every level or a dict per level; `None` keeps it
            until dismissed.
        dismissable: Whether toasts show a close button.
        persistence: Dash persistence for the toasts.
    """

    # The CSS class that colors each level, defined in notification.css
    _COLORS_ = {
        VerboseLevel.Debug: "level-debug",
        VerboseLevel.Info: "level-info",
        VerboseLevel.Alert: "level-alert",
        VerboseLevel.Warning: "level-warning",
        VerboseLevel.Error: "level-error",
        VerboseLevel.Exception: "level-exception"
    }

    # The Bootstrap icon of each level
    _ICONS_ = {
        VerboseLevel.Debug: "bi bi-gear-fill",
        VerboseLevel.Info: "bi bi-info-circle-fill",
        VerboseLevel.Alert: "bi bi-bell-fill",
        VerboseLevel.Warning: "bi bi-exclamation-triangle-fill",
        VerboseLevel.Error: "bi bi-x-circle-fill",
        VerboseLevel.Exception: "bi bi-exclamation-octagon-fill"
    }

    def __init__(self, duration: int | dict[VerboseLevel, int | None] | None, dismissable: bool, persistence: bool | str) -> None:
        """Creates the empty per-browser queues and expands a single duration to every level; the class docstring lists the arguments."""
        self._buffers_: dict[str | None, deque[Component]] = {}
        self._lock_: RLock = RLock()
        self._durations_: dict[VerboseLevel, int | None] = duration if isinstance(duration, dict) else dict.fromkeys(VerboseLevel, duration)
        self._dismissable_: bool = dismissable
        self._persistence_: Union[bool, str] = persistence

    @staticmethod
    def cookie() -> str:
        """Names the cookie that identifies a browser to the notifier."""
        return "app_client"

    @staticmethod
    def client() -> str | None:
        """
        Identifies the browser behind the current request.

        Returns:
            The client cookie's value, or `None` outside a request or before the cookie is set.
        """
        return flask.request.cookies.get(NotifierAPI.cookie()) if flask.has_request_context() else None

    def _push_(self, verbose: VerboseLevel, message: str, duration: int, dismissable: bool, persistence: Union[bool, str]) -> None:
        """Builds a toast and queues it for the requesting browser; arguments left at `MISSING` take the notifier's defaults (the duration per level)."""
        toast = NotificationAPI(
            element=message,
            header=verbose.name,
            icon=self._ICONS_.get(verbose, "bi bi-info-circle-fill"),
            background=self._COLORS_.get(verbose, "primary"),
            duration=duration if duration is not MISSING else self._durations_.get(verbose),
            dismissable=dismissable if dismissable is not MISSING else self._dismissable_,
            persistence=persistence if persistence is not MISSING else self._persistence_
        ).build()
        with self._lock_:
            self._buffers_.setdefault(self.client(), deque()).extend(toast)
            # Bounded: browsers that never poll again would otherwise keep their queues forever; the oldest go first
            while len(self._buffers_) > 1000:
                del self._buffers_[next(iter(self._buffers_))]

    def stream(self) -> list[Component]:
        """
        Drains the toasts due to the polling browser.

        Returns:
            The caller's own queue, plus the shared queue of toasts raised outside a request when the caller is a real browser.
        """
        client = self.client()
        with self._lock_:
            items = list(self._buffers_.pop(client, ()))
            if client is not None:
                items.extend(self._buffers_.pop(None, ()))
            return items

    def debug(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises a Debug toast; `MISSING` settings take the notifier's defaults, here and in every method below."""
        self._push_(verbose=VerboseLevel.Debug, message=message, duration=duration, dismissable=dismissable, persistence=persistence)

    def info(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises an Info toast."""
        self._push_(verbose=VerboseLevel.Info, message=message, duration=duration, dismissable=dismissable, persistence=persistence)

    def alert(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises an Alert toast."""
        self._push_(verbose=VerboseLevel.Alert, message=message, duration=duration, dismissable=dismissable, persistence=persistence)

    def warning(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises a Warning toast."""
        self._push_(verbose=VerboseLevel.Warning, message=message, duration=duration, dismissable=dismissable, persistence=persistence)

    def error(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises an Error toast."""
        self._push_(verbose=VerboseLevel.Error, message=message, duration=duration, dismissable=dismissable, persistence=persistence)

    def exception(self, message: str, duration: int = MISSING, dismissable: bool = MISSING, persistence: Union[bool, str] = MISSING) -> None:
        """Raises an Exception toast."""
        self._push_(verbose=VerboseLevel.Exception, message=message, duration=duration, dismissable=dismissable, persistence=persistence)