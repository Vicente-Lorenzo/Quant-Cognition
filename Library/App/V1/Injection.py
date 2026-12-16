"""Lifecycle injections for the V1 app: the extra dependencies and guards a callback gains from its `on_*`, `loading*` and `email` flags.

`InjectionAPI` is the base: the dependencies to add, a Python and a JavaScript guard that run before the callback, and
the Dash running and cancel entries. `OnClickInjectionAPI` guards a click, the `OnClean*` family listens to the footer's
cleaning buttons, the `OnSync` family (enter, reenter, route, leave) listens to the page lifecycle, the `Loading*`
family shows the overlays and `EmailInjectionAPI` adds the email store the callback writes. `InjectorAPI` holds one of each and matches them
to a callback by its flags.
"""
import threading
from abc import ABC, abstractmethod
from dash.exceptions import PreventUpdate
from typing import Callable, Any

from Library.App.V1.Session import TriggerAPI
from Library.App.V1.Callback import Input, Output, State, InjectionType

class InjectionAPI(ABC):
    """One lifecycle flag: what it adds to a callback, and a thread-safe count of its uses and of each browser's completed runs."""

    def __init__(self, flag: str, default: InjectionType):
        """
        Args:
            flag: The callback attribute that enables this injection.
            default: The injection type the flag means when it is `True`.
        """
        self.flag = flag
        self.default = default
        self.mapping: dict[str, int] = {}
        self.counter: int = 0
        # Completed runs of each browser being awaited, from its `reset` to the end of its `wait`
        self.index: dict[str | None, int] = {}
        # A condition, so that `wait` sleeps until a run completes
        self.lock: threading.Condition = threading.Condition()

    @abstractmethod
    def args(self, is_page: bool) -> list:
        """
        Returns the dependencies to merge into the callback.

        Args:
            is_page: Whether the callback belongs to a page rather than to the app.
        """
        pass

    @staticmethod
    def py(payload: dict) -> Any:
        """
        Runs before a server-side callback; the base does nothing.

        Args:
            payload: The injected and original inputs and states, as `inject_serverside_callback` builds it.

        Returns:
            The values of the injected outputs, or None to leave them unchanged.

        Raises:
            PreventUpdate: In a subclass, to stop the callback from running.
        """
        return None

    @staticmethod
    def js(app) -> str | None:
        """Returns the JavaScript guard run before a client-side callback, where `no_update` stops it; the base has none."""
        return None

    @staticmethod
    def owned() -> bool:
        """Returns whether the callback itself returns the added outputs' values; the base's guards return them."""
        return False

    @staticmethod
    def running() -> list[tuple]:
        """Returns the Dash `running` entries: an output with its value during and after the callback; the base has none."""
        return []

    @staticmethod
    def cancel() -> list[Any]:
        """Returns the Dash `cancel` inputs; the base has none."""
        return []

    def __call__(self, app, is_page: bool) -> tuple[Callable | None, str | None]:
        """
        Returns the guards for a callback.

        Args:
            app: The app, used to read the JavaScript source.
            is_page: Whether the callback belongs to a page.

        Returns:
            The Python guard and the JavaScript guard.
        """
        return self.py, self.js(app)

    def register(self, page: str = None) -> None:
        """Counts one callback using this injection, under its page's endpoint or under the app when none is given."""
        with self.lock:
            self.counter += 1
            key = page or "global"
            self.mapping[key] = self.mapping.get(key, 0) + 1

    def increment(self, client: str | None = None) -> None:
        """Counts one completed run of a browser, ignored unless that browser is awaited (see `reset`)."""
        with self.lock:
            if client not in self.index: return
            self.index[client] += 1
            self.lock.notify_all()

    def reset(self, client: str | None = None) -> None:
        """Starts counting a browser's completed runs from zero, until its `wait` ends."""
        with self.lock:
            self.index[client] = 0

    def wait(self, target: int, timeout: float, client: str | None = None) -> bool:
        """
        Waits until a number of a browser's runs have completed since its last reset, then stops counting them.

        Args:
            target: The number of runs to wait for.
            timeout: The longest wait in seconds.
            client: The browser, as `NotifierAPI.client` names it.

        Returns:
            Whether they completed in time.
        """
        with self.lock:
            completed = self.lock.wait_for(lambda: self.index.get(client, 0) >= target, max(timeout, 0))
            self.index.pop(client, None)
            return completed

    def count(self, app: bool = True, page: bool | str = False) -> int:
        """
        Counts the callbacks registered with this injection.

        Args:
            app: Whether to include the app's own callbacks.
            page: One page's endpoint, True for every page, or False for none.

        Returns:
            The number of callbacks.
        """
        with self.lock:
            total = 0
            if app:
                total += self.mapping.get("global", 0)
            if isinstance(page, str):
                total += self.mapping.get(page, 0)
            elif page:
                total += sum(v for k, v in self.mapping.items() if k != "global")
            return total

class OnClickInjectionAPI(InjectionAPI):
    """Runs the callback only on a real click: its first input must be a non-zero `n_clicks`."""

    def __init__(self):
        """Binds the injection to the `on_click` flag."""
        super().__init__(flag="on_click", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns no dependencies: the guard reads the callback's own first input."""
        return []

    def py(self, payload: dict) -> Any:
        """Raises `PreventUpdate` unless the callback's first input holds a click."""
        original_inputs = payload.get("original_inputs", [])
        clicks = original_inputs[0] if original_inputs else None
        # Mounting a button fires its callback with no clicks, which is not a user action
        if not clicks: raise PreventUpdate

    def js(self, app) -> str:
        """Returns the client-side click guard."""
        return app.asset(path="Callbacks/Click.js", url=False)

class OnCleanInjectionAPI(InjectionAPI, ABC):
    """Runs the callback when a store is cleaned: by its footer button, or by the trigger store a clean and reset writes."""

    def py(self, payload: dict) -> Any:
        """Raises `PreventUpdate` unless the button was clicked or the trigger store holds data."""
        injected_inputs = payload.get("injected_inputs", [])
        clicks = injected_inputs[0] if len(injected_inputs) > 0 else None
        trigger = injected_inputs[1] if len(injected_inputs) > 1 else None
        if not clicks and not trigger: raise PreventUpdate

    def js(self, app) -> str:
        """Returns the client-side clean guard."""
        return app.asset(path="Callbacks/Clean.js", url=False)

class OnCleanMemoryInjectionAPI(OnCleanInjectionAPI):
    """Runs the callback when the memory stores are cleaned."""

    def __init__(self):
        """Binds the injection to the `on_clean_memory` flag."""
        super().__init__(flag="on_clean_memory", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the clean-memory button and its trigger store as inputs."""
        # AppAPI is imported here and below because its module imports this one
        from Library.App.V1 import AppAPI
        return [Input(AppAPI.GLOBAL_CLEAN_MEMORY_BUTTON_ID, "n_clicks"),
                Input(AppAPI.GLOBAL_CLEAN_MEMORY_ASYNC_ID, "data")]

class OnCleanSessionInjectionAPI(OnCleanInjectionAPI):
    """Runs the callback when the session stores are cleaned."""

    def __init__(self):
        """Binds the injection to the `on_clean_session` flag."""
        super().__init__(flag="on_clean_session", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the clean-session button and its trigger store as inputs."""
        from Library.App.V1 import AppAPI
        return [Input(AppAPI.GLOBAL_CLEAN_SESSION_BUTTON_ID, "n_clicks"),
                Input(AppAPI.GLOBAL_CLEAN_SESSION_ASYNC_ID, "data")]

class OnCleanLocalInjectionAPI(OnCleanInjectionAPI):
    """Runs the callback when the local stores are cleaned."""

    def __init__(self):
        """Binds the injection to the `on_clean_local` flag."""
        super().__init__(flag="on_clean_local", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the clean-local button and its trigger store as inputs."""
        from Library.App.V1 import AppAPI
        return [Input(AppAPI.GLOBAL_CLEAN_LOCAL_BUTTON_ID, "n_clicks"),
                Input(AppAPI.GLOBAL_CLEAN_LOCAL_ASYNC_ID, "data")]

class OnCleanResetInjectionAPI(OnCleanInjectionAPI):
    """Runs the callback on a clean and reset, which empties every store and reloads the page."""

    def __init__(self):
        """Binds the injection to the `on_clean_reset` flag."""
        super().__init__(flag="on_clean_reset", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the clean-and-reset button and its trigger store as inputs."""
        from Library.App.V1 import AppAPI
        return [Input(AppAPI.GLOBAL_CLEAN_RESET_BUTTON_ID, "n_clicks"),
                Input(AppAPI.GLOBAL_CLEAN_RESET_ASYNC_ID, "data")]

class OnSyncInjectionAPI(InjectionAPI, ABC):
    """
    Runs the callback on a page lifecycle event, fired by the location callback through a global trigger store.

    A page callback also copies the trigger into the page's own store; an app callback only listens, with no guard.
    """

    def py(self, payload: dict) -> Any:
        """
        Steps the global trigger into the page's own trigger store.

        Returns:
            The stepped trigger, for the page's store.

        Raises:
            PreventUpdate: The event has never fired.
        """
        injected_inputs = payload.get("injected_inputs", [])
        trigger = injected_inputs[0] if injected_inputs else None
        if not trigger: raise PreventUpdate
        return TriggerAPI(**trigger).trigger().dict()

    def js(self, app) -> str:
        """Returns the client-side equivalent of `py`."""
        return app.asset(path="Callbacks/Trigger.js", url=False)

    def __call__(self, app, is_page: bool) -> tuple[Callable | None, str | None]:
        """Returns the guards for a page callback, and none for an app callback, which has no page store to write."""
        return (self.py, self.js(app)) if is_page else (None, None)

class OnEnterInjectionAPI(OnSyncInjectionAPI):
    """Runs the callback when the browser arrives at a page from another one."""

    def __init__(self):
        """Binds the injection to the `on_enter` flag."""
        super().__init__(flag="on_enter", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the global enter store as input, plus the page's own enter store for a page callback."""
        from Library.App.V1 import AppAPI, PageAPI
        if is_page:
            return [Output(PageAPI.PAGE_ENTER_ASYNC_ID, "data"),
                    Input(AppAPI.GLOBAL_ENTER_ASYNC_ID, "data"),
                    State(PageAPI.PAGE_ENTER_ASYNC_ID, "data")]
        return [Input(AppAPI.GLOBAL_ENTER_ASYNC_ID, "data")]

class OnReenterInjectionAPI(OnSyncInjectionAPI):
    """Runs the callback when the location resolves to the page already current, as on a reload."""

    def __init__(self):
        """Binds the injection to the `on_reenter` flag."""
        super().__init__(flag="on_reenter", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the global reenter store as input, plus the page's own reenter store for a page callback."""
        from Library.App.V1 import AppAPI, PageAPI
        if is_page:
            return [Output(PageAPI.PAGE_REENTER_ASYNC_ID, "data"),
                    Input(AppAPI.GLOBAL_REENTER_ASYNC_ID, "data"),
                    State(PageAPI.PAGE_REENTER_ASYNC_ID, "data")]
        return [Input(AppAPI.GLOBAL_REENTER_ASYNC_ID, "data")]

class OnRouteInjectionAPI(OnSyncInjectionAPI):
    """Runs the callback on every location update, whether the page changed or not."""

    def __init__(self):
        """Binds the injection to the `on_route` flag."""
        super().__init__(flag="on_route", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the global route store as input, plus the page's own route store for a page callback."""
        from Library.App.V1 import AppAPI, PageAPI
        if is_page:
            return [Output(PageAPI.PAGE_ROUTE_ASYNC_ID, "data"),
                    Input(AppAPI.GLOBAL_ROUTE_ASYNC_ID, "data"),
                    State(PageAPI.PAGE_ROUTE_ASYNC_ID, "data")]
        return [Input(AppAPI.GLOBAL_ROUTE_ASYNC_ID, "data")]

class OnLeaveInjectionAPI(OnSyncInjectionAPI):
    """Runs the callback when the browser leaves a page for another one."""

    def __init__(self):
        """Binds the injection to the `on_leave` flag."""
        super().__init__(flag="on_leave", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns the global leave store as input, plus the page's own leave store for a page callback."""
        from Library.App.V1 import AppAPI, PageAPI
        if is_page:
            return [Output(PageAPI.PAGE_LEAVE_ASYNC_ID, "data"),
                    Input(AppAPI.GLOBAL_LEAVE_ASYNC_ID, "data"),
                    State(PageAPI.PAGE_LEAVE_ASYNC_ID, "data")]
        return [Input(AppAPI.GLOBAL_LEAVE_ASYNC_ID, "data")]

class LoadingInjectionAPI(InjectionAPI):
    """Shows the content and the sidebar loading overlays while the callback runs."""

    def __init__(self):
        """Binds the injection to the `loading` flag."""
        super().__init__(flag="loading", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns no dependencies: the overlays are driven by Dash's `running` entries."""
        return []

    def running(self) -> list[tuple]:
        """Returns both overlays, displayed during the callback and hidden after it."""
        from Library.App.V1 import AppAPI
        return [(Output(AppAPI.GLOBAL_CONTENT_LOADING_ID, "style"), {"display": "flex"}, {"display": "none"}),
                (Output(AppAPI.GLOBAL_SIDEBAR_LOADING_ID, "style"), {"display": "flex"}, {"display": "none"})]

class LoadingContentInjectionAPI(InjectionAPI):
    """Shows only the content loading overlay while the callback runs."""

    def __init__(self):
        """Binds the injection to the `loading_content` flag."""
        super().__init__(flag="loading_content", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns no dependencies: the overlay is driven by Dash's `running` entries."""
        return []

    def running(self) -> list[tuple]:
        """Returns the content overlay, displayed during the callback and hidden after it."""
        from Library.App.V1 import AppAPI
        return [(Output(AppAPI.GLOBAL_CONTENT_LOADING_ID, "style"), {"display": "flex"}, {"display": "none"})]

class LoadingSidebarInjectionAPI(InjectionAPI):
    """Shows only the sidebar loading overlay while the callback runs."""

    def __init__(self):
        """Binds the injection to the `loading_sidebar` flag."""
        super().__init__(flag="loading_sidebar", default=InjectionType.Hidden)

    def args(self, is_page: bool) -> list:
        """Returns no dependencies: the overlay is driven by Dash's `running` entries."""
        return []

    def running(self) -> list[tuple]:
        """Returns the sidebar overlay, displayed during the callback and hidden after it."""
        from Library.App.V1 import AppAPI
        return [(Output(AppAPI.GLOBAL_SIDEBAR_LOADING_ID, "style"), {"display": "flex"}, {"display": "none"})]

class EmailInjectionAPI(InjectionAPI):
    """
    Adds the global email store to the callback's own outputs, so the callback returns the draft to open.

    The draft (`EmailAPI(...).trigger().dict()`) is the callback's last returned value, or its first with `Prepend`;
    `no_update` opens none.
    """

    def __init__(self):
        """Binds the injection to the `email` flag, appended after the callback's own outputs."""
        super().__init__(flag="email", default=InjectionType.Append)

    @staticmethod
    def owned() -> bool:
        """Returns True: the draft is the callback's to write."""
        return True

    def args(self, is_page: bool) -> list:
        """Returns the global email store as output."""
        from Library.App.V1 import AppAPI
        return [Output(AppAPI.GLOBAL_EMAIL_STORAGE_ID, "data")]

class InjectorAPI:
    """One app's set of injections, in the order they wrap a callback."""

    def __init__(self, app):
        """
        Args:
            app: The app whose callbacks are injected.
        """
        self.app = app
        self.on_click = OnClickInjectionAPI()
        self.on_clean_memory = OnCleanMemoryInjectionAPI()
        self.on_clean_session = OnCleanSessionInjectionAPI()
        self.on_clean_local = OnCleanLocalInjectionAPI()
        self.on_clean_reset = OnCleanResetInjectionAPI()
        self.on_enter = OnEnterInjectionAPI()
        self.on_reenter = OnReenterInjectionAPI()
        self.on_route = OnRouteInjectionAPI()
        self.on_leave = OnLeaveInjectionAPI()
        self.loading = LoadingInjectionAPI()
        self.loading_content = LoadingContentInjectionAPI()
        self.loading_sidebar = LoadingSidebarInjectionAPI()
        self.email = EmailInjectionAPI()
        # The email store comes first: it extends the callback's own outputs, which the injections after it wrap
        self.injections = [
            self.email,
            self.on_click,
            self.on_clean_memory,
            self.on_clean_session,
            self.on_clean_local,
            self.on_clean_reset,
            self.on_enter,
            self.on_reenter,
            self.on_route,
            self.on_leave,
            self.loading,
            self.loading_content,
            self.loading_sidebar
        ]

    def match(self, func) -> list[InjectionAPI]:
        """
        Selects the injections a decorated callback asks for.

        Args:
            func: The decorated function, carrying one attribute per flag.

        Returns:
            The enabled injections, in wrapping order.
        """
        matched = []
        for inj in self.injections:
            mode = getattr(func, inj.flag, False)
            mode = InjectionType.coerce(mode)
            if mode is not InjectionType.Disabled:
                matched.append(inj)
        return matched