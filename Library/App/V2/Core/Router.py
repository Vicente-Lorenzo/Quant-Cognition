"""
Routing for the V2 app: `RouterAPI` resolves paths to pages and redirects, and its location callback swaps the content on every navigation.

It also enforces access: a page above the visitor's role is replaced by the forbidden layout, or by the login page for a guest.
"""
from __future__ import annotations

import dash
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from Library.App.V2.Core.Callback import Output, Input, State, InjectionType, serverside_callback
from Library.App.V2.Core.Identity import GlobalAPI
from Library.App.V2.Session import TriggerAPI
from Library.Utility.Path import inspect_file, inspect_file_path

if TYPE_CHECKING:
    from Library.App.V2.Page.Page import PageAPI

class RouterAPI(GlobalAPI):
    """Maps addresses to pages: anchors are the paths shown in the browser, endpoints the same paths with a trailing slash that index the pages."""

    def resolve(self, *, path: PurePosixPath | str, relative: bool, footer: bool = None) -> str:
        """
        Resolves a path to an absolute one.

        Args:
            path: The path.
            relative: Whether it is relative to the app anchor rather than absolute.
            footer: Whether the result ends with a slash; unchanged when not given.

        Returns:
            The path with a leading slash.
        """
        path = inspect_file(path, header=False, builder=PurePosixPath)
        path = self._anchor_ / path if relative else path
        return inspect_file_path(path, header=True, footer=footer, builder=PurePosixPath)

    def anchorize(self, *, path: PurePosixPath | str, relative: bool = True) -> str:
        """
        Builds the address shown in the browser: no trailing slash.

        Args:
            path: The path.
            relative: Whether it is relative to the app anchor.
        """
        return self.resolve(path=path, relative=relative, footer=False)

    def endpointize(self, *, path: PurePosixPath | str, relative: bool = True) -> str:
        """
        Builds the key a page is indexed under: with a trailing slash.

        Args:
            path: The path.
            relative: Whether it is relative to the app anchor.
        """
        return self.resolve(path=path, relative=relative, footer=True)

    def locate(self, *, endpoint: str) -> tuple[str, PageAPI | None]:
        """
        Finds the page of an endpoint, falling back to the parametric page that owns the path.

        Args:
            endpoint: The endpoint.

        Returns:
            The endpoint and its page, None when no page owns it.
        """
        page = self._pages_.get(endpoint, None)
        if page is not None: return endpoint, page
        if self._parametrics_: return self._locate_parametric_(endpoint=endpoint)
        return endpoint, None

    def _locate_parametric_(self, *, endpoint: str) -> tuple[str, PageAPI | None]:
        """
        Finds a parametric page by the longest registered parent of the endpoint.

        Args:
            endpoint: The endpoint, whose last segments are the parameter values.

        Returns:
            The endpoint and the parametric page, None when no parent is registered.
        """
        parts = inspect_file(endpoint, header=True, builder=PurePosixPath).parts
        for cut in range(len(parts) - 1, 1, -1):
            entry = self._parametrics_.get(self.endpointize(path=PurePosixPath(*parts[:cut]), relative=False))
            if entry is not None: return endpoint, entry[0]
        return endpoint, None

    def redirect(self, *, endpoint: str) -> tuple[str, PageAPI | None]:
        """
        Follows the page redirects until a page that stays.

        Args:
            endpoint: The endpoint to start from.

        Returns:
            The final endpoint and its page, None when it is missing.
        """
        endpoint, page = self.locate(endpoint=endpoint)
        while page and page.endpoint != page.redirect:
            endpoint, page = self.locate(endpoint=page.redirect)
        return endpoint, page

    def destination(self, page: PageAPI) -> str:
        """
        Finds the address a link to the page leads to, after its redirects.

        Args:
            page: The page.

        Returns:
            The anchor of the final page, or its endpoint when it has none.
        """
        _, target = self.redirect(endpoint=page.endpoint)
        resolved = target or page
        return resolved.anchor or resolved.endpoint

    def index(self, *, endpoint: str, page: PageAPI) -> None:
        """
        Registers a page under an endpoint.

        Args:
            endpoint: The endpoint.
            page: The page.
        """
        self._pages_[endpoint] = page
        self._log_.debug(lambda: f"Index Operation: Indexed ({endpoint})")

    @serverside_callback(
        Output(GlobalAPI.GLOBAL_LOCATION_ID, "pathname"),
        Output(GlobalAPI.GLOBAL_ROUTING_STORAGE_ID, "data"),
        Output(GlobalAPI.GLOBAL_NAVIGATION_ID, "children"),
        Output(GlobalAPI.GLOBAL_SIDEBAR_ID, "children"),
        Output(GlobalAPI.GLOBAL_CONTENT_ID, "children"),
        Output(GlobalAPI.GLOBAL_ENTER_ASYNC_ID, "data"),
        Output(GlobalAPI.GLOBAL_REENTER_ASYNC_ID, "data"),
        Output(GlobalAPI.GLOBAL_ROUTE_ASYNC_ID, "data"),
        Output(GlobalAPI.GLOBAL_LEAVE_ASYNC_ID, "data"),
        Output(GlobalAPI.GLOBAL_USER_STORAGE_ID, "data"),
        Input(GlobalAPI.GLOBAL_LOCATION_ID, "pathname"),
        State(GlobalAPI.GLOBAL_ROUTING_STORAGE_ID, "data"),
        State(GlobalAPI.GLOBAL_ENTER_ASYNC_ID, "data"),
        State(GlobalAPI.GLOBAL_REENTER_ASYNC_ID, "data"),
        State(GlobalAPI.GLOBAL_ROUTE_ASYNC_ID, "data"),
        State(GlobalAPI.GLOBAL_LEAVE_ASYNC_ID, "data"),
        on_init=InjectionType.Hidden
    )
    def _global_async_update_location_callback_(self, pathname, routing, enter, reenter, route, leave):
        """
        Renders the page of a new address and steps the page events.

        Args:
            pathname: The address in the browser.
            routing: The routing store, which remembers the current endpoint.
            enter: The enter event store.
            reenter: The reenter event store.
            route: The route event store.
            leave: The leave event store.

        Returns:
            The normalized address, the routing store, the navigation, the sidebar, the content, the four event stores and the signed-in account.
        """
        endpoint = self.endpointize(path=pathname, relative=False)
        current = (routing or {}).get("current")
        redirect, page = self.redirect(endpoint=endpoint)
        forbidden, role, account = False, None, dash.no_update
        # An unauthorized visitor goes to the login page and a signed-in one to the forbidden layout
        if self._auth_ is not None:
            from flask_login import current_user
            role = current_user.Role
            account = {"name": current_user.Name or current_user.Username, "role": role.name} if current_user.is_authenticated else None
            if redirect != self._login_ and not current_user.grants(self._required_(page)):
                if current_user.is_authenticated: forbidden = True
                else: redirect, page = self.redirect(endpoint=self._login_)
        enter, reenter, route, leave = TriggerAPI(**(enter or {})), TriggerAPI(**(reenter or {})), TriggerAPI(**(route or {})), TriggerAPI(**(leave or {}))
        # The same endpoint as before only reenters: the page is already rendered, so its layouts stay
        if current == redirect:
            enter, reenter, route, leave = dash.no_update, reenter.trigger().dict(), route.trigger().dict(), dash.no_update
            self._log_.debug(lambda: f"Route Operation: Reentered ({redirect})")
        else:
            enter, reenter, route, leave = enter.trigger().dict(), dash.no_update, route.trigger().dict(), leave.trigger().dict()
            self._log_.info(lambda: f"Route Operation: Entered ({redirect})")
        if forbidden:
            navigation, sidebar, content = dash.no_update, self.GLOBAL_FORBIDDEN_LAYOUT, self.GLOBAL_FORBIDDEN_LAYOUT
            self._log_.warning(lambda: f"Access Operation: Denied ({endpoint})")
        elif page:
            # Written even when empty, or a page without navigation would keep the previous page's
            navigation = page._navigation_
            dynamic = page.personalize(role)
            sidebar, content = page._sidebar_, dynamic if dynamic is not None else page._content_
        else:
            navigation, sidebar, content = dash.no_update, self.GLOBAL_NOT_FOUND_LAYOUT, self.GLOBAL_NOT_FOUND_LAYOUT
            self._log_.warning(lambda: f"Route Operation: Missing ({endpoint})")
        # A reentered page keeps what it shows
        if current == redirect and not forbidden and page:
            navigation = sidebar = content = dash.no_update
        # The browser address is corrected to the redirected anchor
        normalized = self.anchorize(path=redirect, relative=False) or "/"
        return (normalized if normalized != pathname else dash.no_update), {"current": redirect}, navigation, sidebar, content, enter, reenter, route, leave, account