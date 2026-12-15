"""
The injections behind the `on_*` flags of a callback: `InjectionAPI` and its variants, and `InjectorAPI`, the app's set of them.

An injection adds triggers, hooks and loading states to a decorated callback when it is wired, so a callback only states
the flag it wants.
"""
from abc import ABC
from typing import Any, Callable
from dash.exceptions import PreventUpdate

from Library.App.V2.Core.Callback import ComponentID, Input, Output, State, InjectionType
from Library.App.V2.Core.Identity import GlobalAPI
from Library.App.V2.Session import TriggerAPI

class InjectionAPI(ABC):
    """
    One flag of the callback decorators: what it adds to a callback that sets it.

    Subclasses override the pieces they need; the defaults add nothing.
    """

    def __init__(self, flag: str, default: InjectionType) -> None:
        """
        Args:
            flag: The decorator flag it answers to.
            default: The injection type when the flag is plain True.
        """
        self.flag = flag
        self.default = default

    def args(self, is_page: bool) -> list:
        """
        Returns the triggers it adds.

        Args:
            is_page: Whether the callback belongs to a page rather than the app.
        """
        return []

    def pre(self, app, is_page: bool) -> Callable | None:
        """
        Returns the Python hook that runs before the callback, or None.

        Args:
            app: The app.
            is_page: Whether the callback belongs to a page rather than the app.
        """
        return None

    def post(self, app, is_page: bool) -> Callable | None:
        """
        Returns the Python hook that runs after the callback, or None.

        Args:
            app: The app.
            is_page: Whether the callback belongs to a page rather than the app.
        """
        return None

    def pre_js(self, app, is_page: bool) -> str | None:
        """
        Returns the JavaScript source of the hook that runs before a clientside callback, or None.

        Args:
            app: The app.
            is_page: Whether the callback belongs to a page rather than the app.
        """
        return None

    def post_js(self, app, is_page: bool) -> str | None:
        """
        Returns the JavaScript source of the hook that runs after a clientside callback, or None.

        Args:
            app: The app.
            is_page: Whether the callback belongs to a page rather than the app.
        """
        return None

    def running(self) -> list[tuple]:
        """Returns the Dash `running` triples it adds."""
        return []

    def cancel(self) -> list[Any]:
        """Returns the triggers it adds that cancel a background callback."""
        return []

    def spec(self, app, is_page: bool, mode: InjectionType) -> dict:
        """
        Bundles what the injection adds into the spec `inject_serverside` and `inject_clientside` splice in.

        Args:
            app: The app.
            is_page: Whether the callback belongs to a page rather than the app.
            mode: How the injected values reach the callback.
        """
        return {"mode": mode, "args": self.args(is_page), "pre": self.pre(app, is_page), "post": self.post(app, is_page), "pre_js": self.pre_js(app, is_page), "post_js": self.post_js(app, is_page)}

class OnClickInjectionAPI(InjectionAPI):
    """`on_click`: skips the callback unless one of its own inputs is truthy."""

    def __init__(self) -> None:
        """Sets the `on_click` flag, hidden by default."""
        super().__init__(flag="on_click", default=InjectionType.Hidden)

    def pre(self, app, is_page: bool) -> Callable:
        """Returns the guard hook."""
        return self._guard_

    def pre_js(self, app, is_page: bool) -> str:
        """Returns the JavaScript guard hook."""
        return app.asset("Callbacks/Click.js", url=False)

    @staticmethod
    def _guard_(payload: dict) -> None:
        """
        Guards the callback.

        Args:
            payload: The hook payload: the injected and original inputs and states.

        Raises:
            PreventUpdate: None of the callback's own inputs is truthy.
        """
        if not any(payload["original_inputs"] or ()): raise PreventUpdate

class OnCleanInjectionAPI(InjectionAPI):
    """`on_clean_*`: fires the callback when its clean button is clicked or its clean trigger store changes."""

    def __init__(self, flag: str, button: ComponentID, asyncer: ComponentID) -> None:
        """
        Args:
            flag: The decorator flag.
            button: The clean button.
            asyncer: The clean trigger store.
        """
        super().__init__(flag=flag, default=InjectionType.Hidden)
        self.button = button
        self.asyncer = asyncer

    def args(self, is_page: bool) -> list:
        """Returns the button's clicks and the trigger store's data as inputs."""
        return [Input(self.button, "n_clicks"), Input(self.asyncer, "data")]

    def pre(self, app, is_page: bool) -> Callable:
        """Returns the guard hook."""
        return self._guard_

    def pre_js(self, app, is_page: bool) -> str:
        """Returns the JavaScript guard hook."""
        return app.asset("Callbacks/Clean.js", url=False)

    @staticmethod
    def _guard_(payload: dict) -> None:
        """
        Guards the callback.

        Args:
            payload: The hook payload: the injected and original inputs and states.

        Raises:
            PreventUpdate: Neither the button was clicked nor the trigger store carries a trigger.
        """
        injected = payload["injected_inputs"]
        clicks = injected[0] if len(injected) > 0 else None
        trigger = injected[1] if len(injected) > 1 else None
        if not clicks and not trigger: raise PreventUpdate

class OnSyncInjectionAPI(InjectionAPI):
    """`on_enter`, `on_reenter`, `on_route` and `on_leave`: fires the callback when the app's event store changes; a page callback also steps its own store."""

    def __init__(self, flag: str, source: ComponentID, target: ComponentID) -> None:
        """
        Args:
            flag: The decorator flag.
            source: The app's event store, which the router steps.
            target: The page's own event store.
        """
        super().__init__(flag=flag, default=InjectionType.Hidden)
        self.source = source
        self.target = target

    def args(self, is_page: bool) -> list:
        """Returns the source as input; for a page also the target as output and state."""
        if is_page: return [Output(self.target, "data"), Input(self.source, "data"), State(self.target, "data")]
        return [Input(self.source, "data")]

    def pre(self, app, is_page: bool) -> Callable | None:
        """Returns the step of the page's own store, or None for the app."""
        return self._trigger_ if is_page else None

    def pre_js(self, app, is_page: bool) -> str | None:
        """Returns the JavaScript step of the page's own store, or None for the app."""
        return app.asset("Callbacks/Trigger.js", url=False) if is_page else None

    @staticmethod
    def _trigger_(payload: dict) -> Any:
        """
        Steps the page's own store.

        Args:
            payload: The hook payload: the injected and original inputs and states.

        Returns:
            The page store's data with its index stepped.

        Raises:
            PreventUpdate: The app's event store carries no trigger.
        """
        injected = payload["injected_inputs"]
        trigger = injected[0] if injected else None
        if not trigger: raise PreventUpdate
        return TriggerAPI(**trigger).trigger().dict()

class OnLoadingInjectionAPI(InjectionAPI):
    """`on_loading*`: shows the loading overlays while the callback runs."""

    def __init__(self, flag: str, *loadings: ComponentID) -> None:
        """
        Args:
            flag: The decorator flag.
            *loadings: The overlays to show.
        """
        super().__init__(flag=flag, default=InjectionType.Hidden)
        self.loadings = loadings

    def running(self) -> list[tuple]:
        """Returns one `running` triple per overlay: shown while the callback runs, hidden after."""
        return [(Output(loading, "style"), {"display": "flex"}, {"display": "none"}) for loading in self.loadings]

class OnEmailInjectionAPI(InjectionAPI):
    """`on_email`: copies the callback's first output to the global email store."""

    def __init__(self) -> None:
        """Sets the `on_email` flag, appended by default."""
        super().__init__(flag="on_email", default=InjectionType.Append)

    def args(self, is_page: bool) -> list:
        """Returns the email store as an output."""
        return [Output(GlobalAPI.GLOBAL_EMAIL_STORAGE_ID, "data")]

    def post(self, app, is_page: bool) -> Callable:
        """Returns the hook that forwards the callback's first output."""
        return self._email_

    def post_js(self, app, is_page: bool) -> str:
        """Returns the JavaScript hook that forwards the callback's first output."""
        return app.asset("Callbacks/Email.js", url=False)

    @staticmethod
    def _email_(payload: dict) -> Any:
        """
        Forwards the callback's first output.

        Args:
            payload: The hook payload: the injected and original inputs, states and outputs.

        Returns:
            The first original output, or None when there is none.
        """
        outputs = payload["original_outputs"]
        return outputs[0] if outputs else None

class InjectorAPI:
    """The app's set of injections, one per decorator flag."""

    def __init__(self, app) -> None:
        """
        Args:
            app: The app.
        """
        from Library.App.V2.Page.Page import PageAPI
        self.app = app
        self.on_click = OnClickInjectionAPI()
        self.on_clean_memory = OnCleanInjectionAPI("on_clean_memory", GlobalAPI.GLOBAL_CLEAN_MEMORY_BUTTON_ID, GlobalAPI.GLOBAL_CLEAN_MEMORY_ASYNC_ID)
        self.on_clean_session = OnCleanInjectionAPI("on_clean_session", GlobalAPI.GLOBAL_CLEAN_SESSION_BUTTON_ID, GlobalAPI.GLOBAL_CLEAN_SESSION_ASYNC_ID)
        self.on_clean_local = OnCleanInjectionAPI("on_clean_local", GlobalAPI.GLOBAL_CLEAN_LOCAL_BUTTON_ID, GlobalAPI.GLOBAL_CLEAN_LOCAL_ASYNC_ID)
        self.on_clean_reset = OnCleanInjectionAPI("on_clean_reset", GlobalAPI.GLOBAL_CLEAN_RESET_BUTTON_ID, GlobalAPI.GLOBAL_CLEAN_RESET_ASYNC_ID)
        self.on_enter = OnSyncInjectionAPI("on_enter", GlobalAPI.GLOBAL_ENTER_ASYNC_ID, PageAPI.PAGE_ENTER_ASYNC_ID)
        self.on_reenter = OnSyncInjectionAPI("on_reenter", GlobalAPI.GLOBAL_REENTER_ASYNC_ID, PageAPI.PAGE_REENTER_ASYNC_ID)
        self.on_route = OnSyncInjectionAPI("on_route", GlobalAPI.GLOBAL_ROUTE_ASYNC_ID, PageAPI.PAGE_ROUTE_ASYNC_ID)
        self.on_leave = OnSyncInjectionAPI("on_leave", GlobalAPI.GLOBAL_LEAVE_ASYNC_ID, PageAPI.PAGE_LEAVE_ASYNC_ID)
        self.on_loading = OnLoadingInjectionAPI("on_loading", GlobalAPI.GLOBAL_CONTENT_LOADING_ID, GlobalAPI.GLOBAL_SIDEBAR_LOADING_ID)
        self.on_loading_content = OnLoadingInjectionAPI("on_loading_content", GlobalAPI.GLOBAL_CONTENT_LOADING_ID)
        self.on_loading_sidebar = OnLoadingInjectionAPI("on_loading_sidebar", GlobalAPI.GLOBAL_SIDEBAR_LOADING_ID)
        self.on_email = OnEmailInjectionAPI()
        self.injections = [self.on_click, self.on_clean_memory, self.on_clean_session, self.on_clean_local, self.on_clean_reset, self.on_enter, self.on_reenter, self.on_route, self.on_leave, self.on_loading, self.on_loading_content, self.on_loading_sidebar, self.on_email]

    def match(self, func) -> list[InjectionAPI]:
        """
        Finds the injections a callback asks for.

        Args:
            func: A decorated callback.

        Returns:
            The injections whose flag is set on it.
        """
        matched = []
        for injection in self.injections:
            mode = InjectionType.coerce(getattr(func, injection.flag, False))
            if mode is not InjectionType.Disabled: matched.append(injection)
        return matched