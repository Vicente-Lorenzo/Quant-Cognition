"""The V1 app shell: `AppAPI` builds the Dash app, its layout, pages, navigation, callbacks and notifications, and serves it.

Building runs once, in a fixed order, in the constructor: addresses from the hosting, the Dash app with its ids and
asset routes, the layout, the pages, the navigation derived from the page tree, then every decorated callback of the app
and its pages. Navigation is server-side: the location callback swaps the page content and fires the enter, reenter,
route and leave stores that the lifecycle injections listen to.
"""
import time
import uuid
import base64
import hashlib
from typing import Callable
from functools import wraps
from pathlib import Path, PurePath, PurePosixPath

import dash
from dash import dcc, html
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate

import flask
from fastapi import FastAPI
from a2wsgi import WSGIMiddleware

from Library.App.V1 import (
    LocationAPI,
    TriggerAPI,
    Component,
    IconAPI,
    TextAPI,
    IntervalAPI,
    StorageAPI,
    ButtonAPI,
    ButtonContainerAPI,
    PaginatorAPI,
    DropdownAPI,
    DropdownContainerAPI,
    NavigatorAPI,
    NavigatorContainerAPI,
    LoadingAPI,
    ModalAPI,
    DefaultLayoutAPI,
    ComponentID,
    HostingAPI,
    NotifierAPI,
    PageAPI,
    Trigger,
    Output,
    Input,
    State,
    InjectionType,
    inject_callback_args,
    inject_clientside_callback,
    inject_serverside_callback,
    clientside_callback,
    serverside_callback,
    InjectorAPI
)
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.File import FileAPI
from Library.Utility.Runtime import find_host_port
from Library.Utility.Typing import MISSING, Missing, getmro, iscallable
from Library.Utility.Path import inspect_file, inspect_path, inspect_file_path, traceback_current_module, traceback_calling_module

class AppAPI:
    """
    A Dash app with a header, a sidebar and content body, a footer, toasts, a modal, page routing and lifecycle callbacks.

    Subclasses override `ids()`, `components()` and `pages()`; callbacks are methods decorated with `clientside_callback` or
    `serverside_callback`, on the app or on its pages, registered once per context.

    Args:
        name: The app name, shown in the header.
        title: The browser tab title.
        team: The owning team, shown in the header and the contacts panel.
        description: A fixed header description; without one, each page's description is shown.
        contact: The contact email of the contacts panel.
        update: The tab title Dash shows while a callback runs.
        protocol: The protocol the app is reached with.
        host: The host the server binds to.
        port: The port the server binds to; the first free one from 8050 when not given.
        domain: The address the app is reached at, when it differs from the host address.
        proxy: The Dash proxy specification; derived from the host and domain when not given.
        anchor: The path the app is served under.
        assets: An extra asset folder layered between the application's assets and the library's, so a deployment brands
            its apps (logo, favicon, stylesheets) without touching the shared defaults.
        hosting: Where the app is served and who sent a request; the local `HostingAPI` when not given.
        debug: Dash debug mode.
        notification_limit: The most toasts on screen at once.
        notification_duration: Milliseconds a toast stays, one value or a dict per `VerboseLevel`; `None` keeps it until
            dismissed.
        notification_dismissable: Whether toasts show a close button.
        notification_persistence: Dash persistence for the toasts.
        high_frequency_interval: The notification poll, in milliseconds.
        medium_frequency_interval: The medium interval (the deploy version check), in milliseconds.
        low_frequency_interval: The low interval, in milliseconds.
        slow_callback: Seconds at or above which a server callback is logged at Info as slow.
    """

    # Placeholders the decorators below name at class-body time; each instance shadows them with real ids in __init_ids__
    GLOBAL_LOCATION_ID: dict | ComponentID = ComponentID()
    GLOBAL_LOCATION_STORAGE_ID: dict | ComponentID = ComponentID()
    GLOBAL_DESCRIPTION_ID: dict | ComponentID = ComponentID()
    GLOBAL_NAVIGATION_ID: dict | ComponentID = ComponentID()
    GLOBAL_CONTENT_ID: dict | ComponentID = ComponentID()
    GLOBAL_CONTENT_LOADING_ID: dict | ComponentID = ComponentID()
    GLOBAL_SIDEBAR_ID: dict | ComponentID = ComponentID()
    GLOBAL_SIDEBAR_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_SIDEBAR_LOADING_ID: dict | ComponentID = ComponentID()
    GLOBAL_SIDEBAR_COLLAPSE_ID: dict | ComponentID = ComponentID()

    GLOBAL_BACKWARD_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_BACKWARD_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_REFRESH_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_REFRESH_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_FORWARD_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_FORWARD_ASYNC_ID: dict | ComponentID = ComponentID()

    GLOBAL_CONTACTS_ARROW_ID: dict | ComponentID = ComponentID()
    GLOBAL_CONTACTS_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_CONTACTS_COLLAPSE_ID: dict | ComponentID = ComponentID()
    GLOBAL_CONTACTS_ID: dict | ComponentID = ComponentID()

    GLOBAL_IMPORT_ID: dict | ComponentID = ComponentID()
    GLOBAL_IMPORT_UPLOAD_ID: dict | ComponentID = ComponentID()
    GLOBAL_EXPORT_ID: dict | ComponentID = ComponentID()
    GLOBAL_EXPORT_DOWNLOAD_ID: dict | ComponentID = ComponentID()

    GLOBAL_NOTIFICATION_ID: dict | ComponentID = ComponentID()

    GLOBAL_ENTER_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_REENTER_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_ROUTE_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_LEAVE_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_ROUTING_STORAGE_ID: dict | ComponentID = ComponentID()

    GLOBAL_MEMORY_STORAGE_ID: dict | ComponentID = ComponentID()
    GLOBAL_SESSION_STORAGE_ID: dict | ComponentID = ComponentID()
    GLOBAL_LOCAL_STORAGE_ID: dict | ComponentID = ComponentID()

    GLOBAL_CLEAN_MEMORY_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_MEMORY_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_SESSION_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_SESSION_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_LOCAL_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_LOCAL_ASYNC_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_RESET_BUTTON_ID: dict | ComponentID = ComponentID()
    GLOBAL_CLEAN_RESET_ASYNC_ID: dict | ComponentID = ComponentID()

    GLOBAL_MODAL_ID: dict | ComponentID = ComponentID()
    GLOBAL_MODAL_HEADER_ID: dict | ComponentID = ComponentID()
    GLOBAL_MODAL_BODY_ID: dict | ComponentID = ComponentID()
    GLOBAL_MODAL_FOOTER_ID: dict | ComponentID = ComponentID()
    GLOBAL_MODAL_BUTTON_ID: dict | ComponentID = ComponentID()

    GLOBAL_EMAIL_STORAGE_ID: dict | ComponentID = ComponentID()
    GLOBAL_VERSION_STORAGE_ID: dict | ComponentID = ComponentID()

    GLOBAL_HIGH_FREQUENCY_INTERVAL_ID: dict | ComponentID = ComponentID()
    GLOBAL_MEDIUM_FREQUENCY_INTERVAL_ID: dict | ComponentID = ComponentID()
    GLOBAL_LOW_FREQUENCY_INTERVAL_ID: dict | ComponentID = ComponentID()

    # Full-page placeholder layouts, built once the asset URLs are known
    GLOBAL_NOT_FOUND_LAYOUT: Component
    GLOBAL_LOADING_LAYOUT: Component
    GLOBAL_MAINTENANCE_LAYOUT: Component
    GLOBAL_DEVELOPMENT_LAYOUT: Component
    GLOBAL_NOT_INDEXED_LAYOUT: Component

    def __init__(self, *,
                 name: str = "<Insert App Name>",
                 title: str = "<Insert App Title>",
                 team: str = "<Insert Team Name>",
                 description: str = None,
                 contact: str = "<Insert Contact Email>",
                 update: str = "",
                 protocol: str = None,
                 host: str = None,
                 port: int = None,
                 domain: str = None,
                 proxy: str = None,
                 anchor: str = None,
                 assets: str | Path | Missing = MISSING,
                 hosting: HostingAPI | Missing = MISSING,
                 debug: bool = False,
                 notification_limit: int = 10,
                 notification_duration: int | dict[VerboseLevel, int | None] | None = 5000,
                 notification_dismissable: bool = True,
                 notification_persistence: bool | str = None,
                 high_frequency_interval: int = 2000,
                 medium_frequency_interval: int = 60 * 1000,
                 low_frequency_interval: int = 60 * 60 * 1000,
                 slow_callback: float = 1.0) -> None:
        """Resolves the settings, addresses and asset folders, then builds the whole app; the class docstring lists the arguments."""

        self._log_ = LoggingAPI()

        self._name_: str = name
        self._log_.debug(lambda: f"Defined Name = {self._name_}")
        self._title_: str = title
        self._log_.debug(lambda: f"Defined Title = {self._title_}")
        self._team_: str = team
        self._log_.debug(lambda: f"Defined Team = {self._team_}")
        self._description_: str = description
        self._log_.debug(lambda: f"Defined Description = {self._description_}")
        self._contact_: str = contact
        self._log_.debug(lambda: f"Defined Contact = {self._contact_}")
        self._update_: str = update
        self._log_.debug(lambda: f"Defined Update = {self._update_}")

        host: str = host or "localhost"
        self._host_: str = inspect_file_path(host, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Host = {self._host_}")
        self._port_: int = port or find_host_port(host=self._host_, port_min=8050)
        self._log_.debug(lambda: f"Defined Port = {self._port_}")

        # The hosting decides where the app is served, so it runs once the port is known and before any address is derived
        self._hosting_: HostingAPI = hosting or HostingAPI()
        protocol, domain, anchor = self._hosting_.resolve(log=self._log_, port=self._port_, protocol=protocol, domain=domain, anchor=anchor)
        self._log_.debug(lambda: f"Defined Hosting = {type(self._hosting_).__name__} · Stripped {self._hosting_.Stripped}")

        protocol: str = protocol or "http"
        self._protocol_: str = inspect_file_path(protocol, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Protocol = {self._protocol_}")

        host_address: str = f"{self._host_}:{self._port_}"
        self._host_address_: str = inspect_file_path(host_address, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Host Address = {self._host_address_}")
        self._host_url_: str = f"{self._protocol_}://{self._host_address_}"
        self._log_.debug(lambda: f"Defined Host URL = {self._host_url_}")

        domain_address: str = domain or self._host_address_
        self._domain_address_: str = inspect_file_path(domain_address, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Domain Address = {self._domain_address_}")
        self._domain_url_: str = f"{self._protocol_}://{self._domain_address_}"
        self._log_.debug(lambda: f"Defined Domain URL = {self._domain_url_}")

        self._proxy_: str = proxy or f"{self._host_url_}::{self._domain_url_}"
        self._log_.debug(lambda: f"Defined Proxy = {self._proxy_}")

        # The same path twice: the anchor has no trailing slash and prefixes pages, the endpoint has one and prefixes routes
        anchor: str = anchor or "/"
        self._anchor_: PurePath = inspect_file(anchor, header=True, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Anchor = {self._anchor_}")
        self._endpoint_: str = inspect_file_path(anchor, header=True, footer=True, builder=PurePosixPath)
        self._log_.debug(lambda: f"Defined Endpoint = {self._endpoint_}")

        # The library folder is this module's; the application folder is that of the first other file on the call stack
        self._library_: Path = traceback_current_module(resolve=True)
        self._log_.debug(lambda: f"Defined Library = {self._library_}")
        self._library_assets_: Path = self._library_ / "Assets"
        self._log_.debug(lambda: f"Defined Library Assets = {self._library_assets_}")
        self._library_assets_url_: str = "_library_"
        self._log_.debug(lambda: f"Defined Library Assets URL = {self._library_assets_url_}")
        self._application_: Path = traceback_calling_module(resolve=True)
        self._log_.debug(lambda: f"Defined Application = {self._application_}")
        self._application_assets_: Path = self._application_ / "Assets"
        self._log_.debug(lambda: f"Defined Application Assets = {self._application_assets_}")
        self._application_assets_url_: str = "_application_"
        self._log_.debug(lambda: f"Defined Application Assets URL = {self._application_assets_url_}")
        self._extra_assets_: Path | Missing = inspect_file(assets, resolve=True) if assets else MISSING
        self._log_.debug(lambda: f"Defined Extra Assets = {self._extra_assets_ or 'None'}")
        self._extra_assets_url_: str = "_extra_"
        self._log_.debug(lambda: f"Defined Extra Assets URL = {self._extra_assets_url_}")

        self._debug_: bool = debug
        self._log_.debug(lambda: f"Defined Debug = {self._debug_}")
        self._notification_limit_: int = notification_limit
        self._log_.debug(lambda: f"Defined Notification Limit = {self._notification_limit_}")
        self._notification_duration_: int | dict[VerboseLevel, int | None] | None = notification_duration
        self._log_.debug(lambda: f"Defined Notification Duration = {self._notification_duration_}")
        self._notification_dismissable_: bool = notification_dismissable
        self._log_.debug(lambda: f"Defined Notification Dismissable = {self._notification_dismissable_}")
        self._notification_persistence_: bool | str = notification_persistence
        self._log_.debug(lambda: f"Defined Notification Persistence = {self._notification_persistence_}")

        self._high_frequency_interval_: int = high_frequency_interval
        self._log_.debug(lambda: f"Defined High Frequency Interval = {self._high_frequency_interval_}")
        self._medium_frequency_interval_: int = medium_frequency_interval
        self._log_.debug(lambda: f"Defined Medium Frequency Interval = {self._medium_frequency_interval_}")
        self._low_frequency_interval_: int = low_frequency_interval
        self._log_.debug(lambda: f"Defined Low Frequency Interval = {self._low_frequency_interval_}")
        self._slow_callback_: float = slow_callback
        self._log_.debug(lambda: f"Defined Slow Callback = {self._slow_callback_}s")

        # Filled once every callback is registered; the hidden version store holds this very dict
        self._version_: dict = {}

        self._init_app_()
        self._log_.info(lambda: "Initialized App")

        self._init_layout_()
        self._log_.info(lambda: "Initialized Layout")

        self._init_pages_()
        self._log_.info(lambda: "Initialized Pages")

        self._init_navigation_()
        self._log_.info(lambda: "Initialized Navigation")

        self._init_callbacks_()
        self._log_.info(lambda: "Initialized Callbacks")

        self._init_notifications_()
        self._log_.info(lambda: "Initialized Notifications")

    def __init_ids__(self) -> None:
        """Registers every global component id over its class placeholder, then the subclass's own through `ids()`."""
        self._ids_: set = set()
        self.GLOBAL_LOCATION_ID: dict = self.register(type="location", name="location")
        self.GLOBAL_LOCATION_STORAGE_ID: dict = self.register(type="storage", name="location")
        self.GLOBAL_DESCRIPTION_ID: dict = self.register(type="div", name="description")
        self.GLOBAL_NAVIGATION_ID: dict = self.register(type="navigator", name="navigation")
        self.GLOBAL_CONTENT_ID: dict = self.register(type="div", name="content")
        self.GLOBAL_CONTENT_LOADING_ID: dict = self.register(type="loading", name="content")
        self.GLOBAL_SIDEBAR_ID: dict = self.register(type="div", name="sidebar")
        self.GLOBAL_SIDEBAR_BUTTON_ID: dict = self.register(type="button", name="sidebar")
        self.GLOBAL_SIDEBAR_LOADING_ID: dict = self.register(type="loading", name="sidebar")
        self.GLOBAL_SIDEBAR_COLLAPSE_ID: dict = self.register(type="collapse", name="sidebar")

        self.GLOBAL_BACKWARD_BUTTON_ID: dict = self.register(type="button", name="backward")
        self.GLOBAL_BACKWARD_ASYNC_ID: dict = self.register(type="asyncer", name="backward")
        self.GLOBAL_REFRESH_BUTTON_ID: dict = self.register(type="button", name="refresh")
        self.GLOBAL_REFRESH_ASYNC_ID: dict = self.register(type="asyncer", name="refresh")
        self.GLOBAL_FORWARD_BUTTON_ID: dict = self.register(type="button", name="forward")
        self.GLOBAL_FORWARD_ASYNC_ID: dict = self.register(type="asyncer", name="forward")

        self.GLOBAL_CONTACTS_ARROW_ID: dict = self.register(type="icon", name="contacts")
        self.GLOBAL_CONTACTS_BUTTON_ID: dict = self.register(type="button", name="contacts")
        self.GLOBAL_CONTACTS_COLLAPSE_ID: dict = self.register(type="collapse", name="contacts")
        self.GLOBAL_CONTACTS_ID: dict = self.register(type="card", name="contacts")

        self.GLOBAL_IMPORT_ID: dict = self.register(type="button", name="import")
        self.GLOBAL_IMPORT_UPLOAD_ID: dict = self.register(type="upload", name="import")
        self.GLOBAL_EXPORT_ID: dict = self.register(type="button", name="export")
        self.GLOBAL_EXPORT_DOWNLOAD_ID: dict = self.register(type="download", name="export")

        self.GLOBAL_NOTIFICATION_ID: dict = self.register(type="div", name="notification")

        self.GLOBAL_ENTER_ASYNC_ID: dict = self.register(type="asyncer", name="enter")
        self.GLOBAL_REENTER_ASYNC_ID: dict = self.register(type="asyncer", name="reenter")
        self.GLOBAL_ROUTE_ASYNC_ID: dict = self.register(type="asyncer", name="route")
        self.GLOBAL_LEAVE_ASYNC_ID: dict = self.register(type="asyncer", name="leave")
        self.GLOBAL_ROUTING_STORAGE_ID: dict = self.register(type="storage", name="routing")

        self.GLOBAL_MEMORY_STORAGE_ID: dict = self.register(type="storage", name="memory", portable="data")
        self.GLOBAL_SESSION_STORAGE_ID: dict = self.register(type="storage", name="session", portable="data")
        self.GLOBAL_LOCAL_STORAGE_ID: dict = self.register(type="storage", name="local", portable="data")

        self.GLOBAL_CLEAN_MEMORY_BUTTON_ID: dict = self.register(type="button", name="memory")
        self.GLOBAL_CLEAN_MEMORY_ASYNC_ID: dict = self.register(type="asyncer", name="memory")
        self.GLOBAL_CLEAN_SESSION_BUTTON_ID: dict = self.register(type="button", name="session")
        self.GLOBAL_CLEAN_SESSION_ASYNC_ID: dict = self.register(type="asyncer", name="session")
        self.GLOBAL_CLEAN_LOCAL_BUTTON_ID: dict = self.register(type="button", name="local")
        self.GLOBAL_CLEAN_LOCAL_ASYNC_ID: dict = self.register(type="asyncer", name="local")
        self.GLOBAL_CLEAN_RESET_BUTTON_ID: dict = self.register(type="button", name="reset")
        self.GLOBAL_CLEAN_RESET_ASYNC_ID: dict = self.register(type="asyncer", name="reset")

        self.GLOBAL_MODAL_ID: dict = self.register(type="modal", name="global")
        self.GLOBAL_MODAL_HEADER_ID: dict = self.register(type="div", name="modal_header")
        self.GLOBAL_MODAL_BODY_ID: dict = self.register(type="div", name="modal_body")
        self.GLOBAL_MODAL_FOOTER_ID: dict = self.register(type="div", name="modal_footer")
        self.GLOBAL_MODAL_BUTTON_ID: dict = self.register(type="button", name="modal_close")

        self.GLOBAL_EMAIL_STORAGE_ID: dict = self.register(type="storage", name="email")
        self.GLOBAL_VERSION_STORAGE_ID: dict = self.register(type="storage", name="version")

        self.GLOBAL_HIGH_FREQUENCY_INTERVAL_ID: dict = self.register(type="interval", name="high")
        self.GLOBAL_MEDIUM_FREQUENCY_INTERVAL_ID: dict = self.register(type="interval", name="medium")
        self.GLOBAL_LOW_FREQUENCY_INTERVAL_ID: dict = self.register(type="interval", name="low")

        self.ids()

    def __init_stylesheets__(self) -> list[str]:
        """
        Lists the external stylesheets: Bootstrap, its icons, then the application's own.

        The library's stylesheets are absent because Dash serves its assets folder, the library's, by itself.

        Returns:
            The URLs, the application's sorted by path.
        """
        stylesheets = [dbc.themes.BOOTSTRAP, dbc.icons.BOOTSTRAP]
        if self._application_assets_.exists():
            for css_file in sorted(self._application_assets_.rglob("*.css")):
                rel_path = css_file.relative_to(self._application_assets_).as_posix()
                stylesheets.append(self.asset(path=rel_path, url=True))
                self._log_.debug(lambda p=rel_path: f"Init Stylesheets: Caching Stylesheet = {p}")
        return stylesheets

    def __init_scripts__(self) -> list[str]:
        """Returns the URLs of the application's own scripts, sorted by path; Dash serves the library's by itself."""
        scripts = []
        if self._application_assets_.exists():
            for js_file in sorted(self._application_assets_.rglob("*.js")):
                rel_path = js_file.relative_to(self._application_assets_).as_posix()
                scripts.append(self.asset(path=rel_path, url=True))
                self._log_.debug(lambda p=rel_path: f"Init Scripts: Caching Script = {p}")
        return scripts

    def __init_extra_stylesheets__(self) -> list[str]:
        """
        Lists the extra asset folder's stylesheets.

        Returns:
            Their URLs, sorted by path; empty without an extra folder.
        """
        stylesheets = []
        if self._extra_assets_ and self._extra_assets_.exists():
            for css_file in sorted(self._extra_assets_.rglob("*.css")):
                rel_path = css_file.relative_to(self._extra_assets_).as_posix()
                stylesheets.append(f"{self._endpoint_}{self._extra_assets_url_}/{rel_path}")
                self._log_.debug(lambda p=rel_path: f"Init Stylesheets: Caching Extra Stylesheet = {p}")
        return stylesheets

    def __init_index__(self) -> None:
        """Injects the extra stylesheets after the library CSS, so they win, and points the favicon at the resolved asset."""
        links = "".join(f'\n        <link rel="stylesheet" href="{url}">' for url in self.__init_extra_stylesheets__())
        favicon = f'<link rel="icon" type="image/x-icon" href="{self.asset(path="favicon.ico", url=True)}">'
        self.app.index_string = self.app.index_string.replace("{%css%}", "{%css%}" + links).replace("{%favicon%}", favicon)

    def __init_assets__(self):
        """
        Registers the asset, version, stale-callback and client-cookie hooks on the Flask server.

        Every route sits under the routes prefix the hosting decides: `/` behind a stripping proxy, the endpoint otherwise.
        """
        prefix = self.app.config.routes_pathname_prefix
        # Flask endpoint names must be unique, so each one carries the instance id
        def serve_application(filename: str):
            """Serves a file of the application's `Assets` folder."""
            return flask.send_from_directory(self._application_assets_, filename)
        self.app.server.add_url_rule(
            rule=f"{prefix}{self._application_assets_url_}/<path:filename>",
            endpoint=f"_{self._application_assets_url_}_{id(self)}",
            view_func=serve_application
        )
        if self._extra_assets_:
            def serve_extra(filename: str):
                """Serves a file of the extra asset folder."""
                return flask.send_from_directory(self._extra_assets_, filename)
            self.app.server.add_url_rule(
                rule=f"{prefix}{self._extra_assets_url_}/<path:filename>",
                endpoint=f"_{self._extra_assets_url_}_{id(self)}",
                view_func=serve_extra
            )
        # The deploy token as plain text, never cached, so an open tab can tell that the server changed under it
        def serve_version():
            """Serves the current deploy token, empty until the callbacks are registered."""
            return flask.Response(self._version_.get("token", ""), mimetype="text/plain", headers={"Cache-Control": "no-store"})
        self.app.server.add_url_rule(rule=f"{prefix}_version_", endpoint=f"_version_{id(self)}", view_func=serve_version)
        # A tab opened before a redeploy calls outputs this server no longer has; Dash would answer each poll with a 500
        def skip_stale():
            """Answers a callback request for an unknown output with an empty 204; None lets every other request through."""
            if flask.request.method != "POST" or not flask.request.path.endswith("_dash-update-component"):
                return None
            body = flask.request.get_json(silent=True)
            output = body.get("output") if isinstance(body, dict) else None
            if not output or output in self.app.callback_map:
                return None
            self._log_.debug(lambda: "Callback Dispatch: Skipped · Unknown output from a tab opened before the deploy")
            return flask.Response(status=204)
        self.app.server.before_request(skip_stale)
        # One random id per browser, so the notifier queues each browser's toasts apart
        def mark_client(response: flask.Response) -> flask.Response:
            """Sets the notifier's client cookie on a browser that has none yet."""
            if NotifierAPI.cookie() not in flask.request.cookies:
                response.set_cookie(NotifierAPI.cookie(), uuid.uuid4().hex, httponly=True, samesite="Lax", path="/")
            return response
        self.app.server.after_request(mark_client)

    def _init_app_(self) -> None:
        """
        Creates the Dash app with the hosting's prefixes, then its stylesheets, scripts, ids, assets and index.

        Behind a stripping proxy Dash routes at `/` while the browser requests under the endpoint; otherwise both prefixes
        are the endpoint.
        """
        self.app = dash.Dash(
            name=self._name_,
            title=self._title_,
            update_title=self._update_,
            routes_pathname_prefix=None if self._hosting_.Stripped else self._endpoint_,
            requests_pathname_prefix=self._endpoint_,
            assets_url_path=self._library_assets_url_,
            assets_folder=inspect_path(self._library_assets_),
            suppress_callback_exceptions=True,
            prevent_initial_callbacks=True
        )
        self._log_.debug(lambda: "Init App: Loaded App")
        stylesheets = self.__init_stylesheets__()
        self.app.config.external_stylesheets = stylesheets
        self._log_.debug(lambda: "Init App: Loaded Stylesheets")
        scripts = self.__init_scripts__()
        self.app.config.external_scripts = scripts
        self._log_.debug(lambda: "Init App: Loaded Scripts")
        self.__init_ids__()
        self._log_.debug(lambda: "Init App: Loaded IDs")
        self.__init_assets__()
        self._log_.debug(lambda: "Init App: Loaded Assets")
        self.__init_index__()
        self._log_.debug(lambda: "Init App: Loaded Index")

    def __init_default_layout__(self):
        """Builds the full-page placeholder layouts: not found, loading, maintenance, development and not indexed."""
        self.GLOBAL_NOT_FOUND_LAYOUT = DefaultLayoutAPI(
            image=self.asset(path="Images/404.png", url=True),
            title="Resource Not Found",
            description="Unable to find the resource you are looking for.",
            details="Please check the url path.",
            classname="empty"
        ).build()
        self.GLOBAL_LOADING_LAYOUT = DefaultLayoutAPI(
            image=self.asset(path="Images/loading.gif", url=True),
            title="Loading...",
            description="This resource is loading its content.",
            details="Please wait a moment.",
            classname="loading"
        ).build()
        self.GLOBAL_MAINTENANCE_LAYOUT = DefaultLayoutAPI(
            image=self.asset(path="Images/maintenance.png", url=True),
            title="Resource Under Maintenance",
            description="This resource is temporarily down for maintenance.",
            details="Please try again later.",
            classname="maintenance"
        ).build()
        self.GLOBAL_DEVELOPMENT_LAYOUT = DefaultLayoutAPI(
            image=self.asset(path="Images/development.png", url=True),
            title="Resource Under Development",
            description="This resource is currently under development.",
            details="Please try again later.",
            classname="development"
        ).build()
        self.GLOBAL_NOT_INDEXED_LAYOUT = DefaultLayoutAPI(
            image=self.asset(path="Images/indexed.png", url=True),
            title="Resource Not Indexed",
            description="This resource is not indexed at any page.",
            details="Please try again later.",
            classname="empty"
        ).build()

    def __init_header_layout__(self) -> Component:
        """Returns the header: logo, app name, team and description, then the page navigation and the location buttons."""
        return html.Div(children=[
            html.Div(children=[
                html.Div(children=[html.Img(src=self.asset(path="Images/logo.png", url=True), className="image")], className="logo"),
                html.Div(children=[html.H1(self._name_, className="title"), html.H4(self._team_, className="team")], className="titles"),
                html.Div(children=[self._description_], id=self.GLOBAL_DESCRIPTION_ID, className="description")
            ], className="information"),
            html.Div(children=[
                html.Div(children=[
                ], className="navigation", id=self.GLOBAL_NAVIGATION_ID),
                html.Div(children=[
                    *ButtonContainerAPI(elements=[
                        ButtonAPI(id=self.GLOBAL_BACKWARD_BUTTON_ID, label=[IconAPI(icon="bi bi-arrow-left")], asyncer=self.GLOBAL_BACKWARD_ASYNC_ID),
                        ButtonAPI(id=self.GLOBAL_REFRESH_BUTTON_ID, label=[IconAPI(icon="bi bi-arrow-repeat")], asyncer=self.GLOBAL_REFRESH_ASYNC_ID),
                        ButtonAPI(id=self.GLOBAL_FORWARD_BUTTON_ID, label=[IconAPI(icon="bi bi-arrow-right")], asyncer=self.GLOBAL_FORWARD_ASYNC_ID)
                    ], background="primary").build()
                ], className="location")
            ], className="controls")
        ], className="header")

    def __init_body_layout__(self) -> Component:
        """Returns the body: the collapsible sidebar and the content, each with its own loading overlay over the page part."""
        return html.Div(children=[
                dbc.Collapse(children=[
                    html.Div(children=[
                        html.Div(children=[
                            self.GLOBAL_LOADING_LAYOUT
                        ], id=self.GLOBAL_SIDEBAR_ID, className="page"),
                        *LoadingAPI(id=self.GLOBAL_SIDEBAR_LOADING_ID, hidden=True).build()
                    ], className="sidebar")
                ], id=self.GLOBAL_SIDEBAR_COLLAPSE_ID, is_open=False, className="collapse"),
                html.Div(children=[
                    html.Div(children=[
                        self.GLOBAL_LOADING_LAYOUT
                    ], id=self.GLOBAL_CONTENT_ID, className="page"),
                    *LoadingAPI(id=self.GLOBAL_CONTENT_LOADING_ID, hidden=True).build()
                ], className="content"),
        ], className="body")

    def __init_footer_layout__(self) -> Component:
        """Returns the footer: sidebar, contacts and snapshot buttons on the left, the store cleaning buttons on the right."""
        return html.Div(children=[
            html.Div(children=[
                *ButtonAPI(id=self.GLOBAL_SIDEBAR_BUTTON_ID, background="primary", label=[IconAPI(icon="bi bi-layout-sidebar-inset")]).build(),
                *ButtonAPI(
                    id=self.GLOBAL_CONTACTS_BUTTON_ID,
                    background="primary",
                    label=[IconAPI(icon="bi bi-caret-down-fill", id=self.GLOBAL_CONTACTS_ARROW_ID), TextAPI(text="  Contacts  "), IconAPI(icon="bi bi-question-circle")]
                ).build(),
                *ButtonAPI(id=self.GLOBAL_IMPORT_ID, upload=self.GLOBAL_IMPORT_UPLOAD_ID, background="warning", label=[TextAPI(text="Import Snapshot  "), IconAPI(icon="bi bi-upload")]).build(),
                *ButtonAPI(id=self.GLOBAL_EXPORT_ID, download=self.GLOBAL_EXPORT_DOWNLOAD_ID, background="warning", label=[TextAPI(text="Export Snapshot  "), IconAPI(icon="bi bi-download")]).build(),
                dbc.Collapse(dbc.Card(dbc.CardBody([
                    html.Div(children=[html.B("Team: "), html.Span(self._team_)]),
                    html.Div(children=[html.B("Contact: "), html.A(self._contact_, href=f"mailto:{self._contact_}")])
                ]), className="panel"), id=self.GLOBAL_CONTACTS_COLLAPSE_ID, is_open=False)
            ], className="left"),
            html.Div(children=[
                *ButtonAPI(
                    id=self.GLOBAL_CLEAN_MEMORY_BUTTON_ID,
                    background="danger",
                    label=[IconAPI(icon="bi bi-eraser-fill"), TextAPI(text="  Clean Memory  ")],
                    asyncer=self.GLOBAL_CLEAN_MEMORY_ASYNC_ID
                ).build(),
                *ButtonAPI(
                    id=self.GLOBAL_CLEAN_SESSION_BUTTON_ID,
                    background="danger",
                    label=[IconAPI(icon="bi bi-eraser-fill"), TextAPI(text="  Clean Session  ")],
                    asyncer=self.GLOBAL_CLEAN_SESSION_ASYNC_ID
                ).build(),
                *ButtonAPI(
                    id=self.GLOBAL_CLEAN_LOCAL_BUTTON_ID,
                    background="danger",
                    label=[IconAPI(icon="bi bi-eraser-fill"), TextAPI(text="  Clean Local  ")],
                    asyncer=self.GLOBAL_CLEAN_LOCAL_ASYNC_ID
                ).build(),
                *ButtonAPI(
                    id=self.GLOBAL_CLEAN_RESET_BUTTON_ID,
                    background="danger",
                    label=[IconAPI(icon="bi bi-trash"), TextAPI(text="  Clean & Reset  ")],
                    asyncer=self.GLOBAL_CLEAN_RESET_ASYNC_ID
                ).build(),
            ], className="right"),
        ], className="footer")

    def __init_notification_layout__(self) -> Component:
        """Returns the empty container the notification poll fills with toasts."""
        return html.Div(
            id=self.GLOBAL_NOTIFICATION_ID,
            className="notifications"
        )

    def __init_hidden_layout__(self) -> Component:
        """Returns the invisible components: the location, the global stores and the polling intervals."""
        hidden: list = [dcc.Location(id=self.GLOBAL_LOCATION_ID, refresh=False)]
        hidden.extend(StorageAPI(id=self.GLOBAL_LOCATION_STORAGE_ID, persistence="session").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_ENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_REENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_ROUTE_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_LEAVE_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_ROUTING_STORAGE_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_MEMORY_STORAGE_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_SESSION_STORAGE_ID, persistence="session").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_LOCAL_STORAGE_ID, persistence="local").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_EMAIL_STORAGE_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.GLOBAL_VERSION_STORAGE_ID, data=self._version_, persistence="memory").build())
        hidden.extend(IntervalAPI(id=self.GLOBAL_HIGH_FREQUENCY_INTERVAL_ID, interval=self._high_frequency_interval_).build())
        hidden.extend(IntervalAPI(id=self.GLOBAL_MEDIUM_FREQUENCY_INTERVAL_ID, interval=self._medium_frequency_interval_).build())
        hidden.extend(IntervalAPI(id=self.GLOBAL_LOW_FREQUENCY_INTERVAL_ID, interval=self._low_frequency_interval_).build())
        return html.Div(children=hidden, className="hidden")

    def __init_modal_layout__(self) -> Component:
        """Returns the closed global modal, whose header, body and footer are empty containers that callbacks fill by id."""
        return html.Div(children=ModalAPI(
            id=self.GLOBAL_MODAL_ID,
            size="lg",
            open=False,
            fade=False,
            centered=True,
            keyboard=True,
            backdrop=True,
            header=[
                html.Div(id=self.GLOBAL_MODAL_HEADER_ID)
            ],
            body=[
                html.Div(id=self.GLOBAL_MODAL_BODY_ID)
            ],
            footer=[
                html.Div(id=self.GLOBAL_MODAL_FOOTER_ID, style={"flex": "1"}),
                *ButtonAPI(id=self.GLOBAL_MODAL_BUTTON_ID, label=[TextAPI(text="Close")], background="primary").build()
            ]
        ).build(), className="modal")

    def _init_layout_(self) -> None:
        """Builds the shared components and the placeholder layouts first, then assembles every part into the Dash layout."""
        self.components()
        self._log_.debug(lambda: "Init Layout: Loaded Components")
        self.__init_default_layout__()
        self._log_.debug(lambda: "Init Pages: Loaded Default Layout")
        header = self.__init_header_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Header Layout")
        body = self.__init_body_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Body Layout")
        footer = self.__init_footer_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Footer Layout")
        notification = self.__init_notification_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Notification Layout")
        hidden = self.__init_hidden_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Hidden Layout")
        modal = self.__init_modal_layout__()
        self._log_.debug(lambda: "Init Layout: Loaded Modal Layout")
        layout = html.Div(children=[header, body, footer, notification, hidden, modal], className="app")
        self.app.layout = layout
        self._log_.debug(lambda: "Init Layout: Loaded App Layout")

    def _init_pages_(self) -> None:
        """Creates the page index by endpoint and fills it through the subclass's `pages()`."""
        self._pages_: dict[str, PageAPI] = {}
        self.pages()
        self._log_.debug(lambda: "Init Pages: Loaded Custom Pages")

    def _init_navigation_(self) -> None:
        """
        Builds each page's header navigation from its place in the page tree.

        A page that brings its own navigation keeps it, a page with no relatives has none and a leaf shares its parent's.
        Every other page shows back buttons to its `backwards()`, then one button per `currents()` page with a dropdown of
        that page's `forwards()`.
        """
        for endpoint, page in self._pages_.items():
            if page._navigation_ or getattr(page.navigation, "__func__", None) is not PageAPI.navigation:
                self._log_.debug(lambda: f"Init Navigation: Preserving Custom Navigation for {endpoint}")
                continue
            if not page.parent and not page.children:
                page._navigation_ = []
                self._log_.debug(lambda: f"Init Navigation: Loaded Page = {endpoint} with No Navigation")
                continue
            if page.parent and not page.children:
                page._navigation_ = page.parent._navigation_
                self._log_.debug(lambda: f"Init Navigation: Loaded Page = {endpoint} with Parent Navigation")
                continue
            currents = []
            for b in page.backwards():
                backward = PaginatorAPI(
                    href=b.endpoint,
                    label=[IconAPI(icon="bi bi-arrow-bar-left"), TextAPI(text=f"  {b.button}")],
                    background="white",
                    outline_color="black",
                    outline_style="solid",
                    outline_width="1px",
                )
                currents.append(NavigatorAPI(element=backward, typename="header-navigation"))
            for c in page.currents():
                forwards = []
                for f in page.forwards(c):
                    forward = PaginatorAPI(
                        href=f.endpoint,
                        label=[TextAPI(text=f.button)],
                        background="white"
                    )
                    forwards.append(DropdownAPI(element=forward))
                dropdown = DropdownContainerAPI(
                    elements=forwards,
                    background="white",
                    align_end=True
                ) if forwards else None
                current = PaginatorAPI(
                    href=c.endpoint,
                    label=[TextAPI(text=c.button)],
                    dropdown=dropdown,
                    background="white",
                    outline_color="black",
                    outline_style="solid",
                    outline_width="1px",
                )
                currents.append(NavigatorAPI(element=current, typename="header-navigation"))
            page._navigation_ = NavigatorContainerAPI(elements=currents).build()

    def _requested_(self) -> str:
        """Renders the requester as a log suffix: ` · <requester>`, or `""` when the hosting knows none."""
        requester = self.requester()
        return f" · {requester}" if requester else ""

    def _time_callback_(self, owner: str, name: str, func: Callable) -> Callable:
        """
        Wraps a server callback so its outcome and duration are logged.

        A failure logs at Error and a run at or above `slow_callback` at Info, both naming the requester; anything else logs
        at Debug. Exceptions, `PreventUpdate` included, are re-raised unchanged.

        Args:
            owner: The class owning the callback.
            name: The callback's name.
            func: The callback, already wrapped by its injections.

        Returns:
            The timed callback.
        """
        @wraps(func)
        def timed(*args, **kwargs):
            """Runs the callback and logs its outcome and duration, whatever way it ends."""
            start = time.perf_counter()
            outcome = "Completed"
            try:
                return func(*args, **kwargs)
            except PreventUpdate:
                outcome = "Prevented"
                raise
            except Exception as error:
                outcome = f"Failed · {type(error).__name__}: {error}"
                raise
            finally:
                elapsed = time.perf_counter() - start
                if outcome.startswith("Failed"):
                    self._log_.error(lambda: f"Callback {owner}.{name}: {outcome} · {elapsed:.2f}s{self._requested_()}")
                elif elapsed >= self._slow_callback_:
                    self._log_.info(lambda: f"Callback {owner}.{name}: Slow · {outcome} · {elapsed:.2f}s{self._requested_()}")
                else:
                    self._log_.debug(lambda: f"Callback {owner}.{name}: {outcome} · {elapsed:.2f}s")
        return timed

    def __register_callback__(self, context, func, name, is_page):
        """
        Registers one decorated callback for a context: injections, background wiring, timing, then Dash.

        Args:
            context: The app or page owning the callback.
            func: The decorated function, as found on the class.
            name: The attribute name.
            is_page: Whether the context is a page.
        """
        is_client = getattr(func, "js", False)
        args = list(getattr(func, "args", []))
        # A copy: the decorator's dict is shared by every instance of the class, and the ids built below are per context
        kwargs = dict(getattr(func, "kwargs", {}))
        # A page's outputs are mounted only while it is shown, and its callbacks watch global stores
        if is_page: kwargs["optional"] = True
        # A client-side method returns its JavaScript source, so it is called here; a server-side one is the callback itself
        target = getattr(context, name)() if is_client else getattr(context, name)
        running_extras = []
        cancel_extras = []
        # Each injection wraps the result of the previous one, so they nest in the injector's order
        for injection in self._injector_.match(func):
            mode = getattr(func, injection.flag, False)
            mode = InjectionType.coerce(mode, injection.default)
            if mode is not InjectionType.Disabled:
                injection.register(page=context.endpoint if is_page else None)
                running_extras.extend(injection.running())
                cancel_extras.extend(injection.cancel())
                py, js = injection(app=self, is_page=is_page)
                extras = injection.args(is_page)
                if injection.owned():
                    args, _ = inject_callback_args(mode, extras, args)
                    continue
                inject_func = js if is_client else py
                if is_client:
                    target, args = inject_clientside_callback(
                        mode=mode,
                        injected_func=inject_func,
                        injected_args=extras,
                        original_js=target,
                        original_args=args
                    )
                else:
                    target, args = inject_serverside_callback(
                        mode=mode,
                        injected_func=inject_func,
                        injected_args=extras,
                        original_func=target,
                        original_args=args
                    )
        # The Dash options that may name components: their triggers are resolved like the callback's own arguments
        for attr in ["running", "cancel", "progress", "interval", "progress_default"]:
            val = getattr(func, attr, None)
            if attr == "running" and running_extras:
                val = (val or []) + running_extras
            elif attr == "cancel" and cancel_extras:
                val = (val or []) + cancel_extras
            if val is not None:
                if attr == "running":
                    kwargs[attr] = [
                        (i[0].build(context), i[1], i[2]) if isinstance(i, (list, tuple)) and len(i) == 3 and isinstance(i[0], Trigger) else i
                        for i in val
                    ]
                elif attr in ["cancel", "progress"] and isinstance(val, list):
                    kwargs[attr] = [i.build(context) if isinstance(i, Trigger) else i for i in val]
                elif isinstance(val, Trigger):
                    kwargs[attr] = val.build(context)
                else:
                    kwargs[attr] = val
        args = [a.build(context=context) if isinstance(a, Trigger) else a for a in args]
        # A background callback's runtime is the job's queueing and polling, which says nothing about the callback
        if not is_client and not kwargs.get("background"):
            target = self._time_callback_(type(context).__name__, name, target)
        if is_client:
            self.app.clientside_callback(target, *args, **kwargs)
            self._log_.info(lambda: f"Init Callbacks: Loaded Client-Side Callback: {name}")
        else:
            self.app.callback(*args, **kwargs)(target)
            self._log_.info(lambda: f"Init Callbacks: Loaded Server-Side Callback: {name}")

    def __register_callbacks__(self):
        """Registers every decorated method of the app and of each indexed page, walking each class hierarchy."""
        for context in [self] + list(self._pages_.values()):
            is_page = isinstance(context, PageAPI)
            # The first definition along the MRO wins, so an overridden callback is registered once
            processed = set()
            for cls in getmro(context):
                if cls is object: continue
                for name, func in cls.__dict__.items():
                    if name in processed or not iscallable(func) or not getattr(func, "callback", False):
                        continue
                    processed.add(name)
                    self.__register_callback__(context, func, name, is_page)

    def _init_callbacks_(self) -> None:
        """Registers every callback, then derives the deploy version from the callback graph."""
        self._injector_ = InjectorAPI(self)
        self._log_.debug(lambda: "Init Callbacks: Loaded Injector")
        self.__register_callbacks__()
        self._log_.debug(lambda: "Init Callbacks: Loaded Callbacks")
        # The token changes exactly when the callback graph changes, which is when an open tab's callbacks go stale; the
        # digest is no security use, so it keeps working on FIPS-restricted builds
        self._version_.update(token=hashlib.sha1("\n".join(sorted(self.app.callback_map)).encode("utf-8"), usedforsecurity=False).hexdigest()[:16], url=f"{self._endpoint_}_version_")
        self._log_.info(lambda: f"Init Callbacks: Version {self._version_['token']}")

    def _init_notifications_(self) -> None:
        """Creates the notifier callbacks use to raise toasts, `self.notify`."""
        self.notify = NotifierAPI(
            duration=self._notification_duration_,
            dismissable=self._notification_dismissable_,
            persistence=self._notification_persistence_
        )
        self._log_.debug(lambda: "Init Notifications: Loaded Notifier")

    def asset(self, *, path: str, url: bool = True) -> str:
        """
        Resolves an asset from the application's `Assets`, then the extra folder, then the library.

        Args:
            path: The asset path relative to an `Assets` folder.
            url: Whether to return the served URL rather than the content.

        Returns:
            The URL, or the file content (a base64 data URI for images).

        Raises:
            RuntimeError: No folder holds the asset.
        """
        def read_content(file_path: Path) -> str:
            """Returns an image as a base64 data URI and any other file as its text."""
            if file_path.suffix.lower() in [".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp"]:
                suffix = file_path.suffix.lower().strip(".")
                if suffix == "jpg": suffix = "jpeg"
                elif suffix == "svg": suffix = "svg+xml"
                mime_type = f"image/{suffix}"
                encoded = base64.b64encode(file_path.read_bytes()).decode("utf-8")
                return f"data:{mime_type};base64,{encoded}"
            return str(FileAPI(file_path, encoding="utf-8"))
        # Most specific first: the application overrides the deployment's extra folder, which overrides the library defaults
        if (self._application_assets_ / path).exists():
            self._log_.debug(lambda: f"Resolve Asset: Asset Found = {path} (Application)")
            if url:
                return f"{self._endpoint_}{self._application_assets_url_}/{path}"
            else:
                return read_content(self._application_assets_ / path)
        if self._extra_assets_ and (self._extra_assets_ / path).exists():
            self._log_.debug(lambda: f"Resolve Asset: Asset Found = {path} (Extra)")
            if url:
                return f"{self._endpoint_}{self._extra_assets_url_}/{path}"
            else:
                return read_content(self._extra_assets_ / path)
        if (self._library_assets_ / path).exists():
            self._log_.debug(lambda: f"Resolve Asset: Asset Found = {path} (Library)")
            if url:
                return self.app.get_asset_url(path)
            else:
                return read_content(self._library_assets_ / path)
        raise RuntimeError(f"Resolve Asset: Asset Not Found: {path}")

    def identify(self, *, page: str = None, type: str, name: str, portable: str = "", **kwargs) -> dict:
        """
        Builds a component's dict id.

        Args:
            page: The owning page endpoint; `global` for app components.
            type: The component type.
            name: The component name.
            portable: The property exported in snapshots, or `""`.
            **kwargs: Extra id fields, such as an index for pattern-matching callbacks.

        Returns:
            The id; the extra fields are sorted, so it is the same whatever the call order.
        """
        page = page or "global"
        kwargs = dict(sorted(kwargs.items()))
        cid = {"app": self.__class__.__name__, "page": page, "type": type, "name": name, "portable": portable, **kwargs}
        self._log_.debug(lambda: f"Identify Component: Identified Component = {cid}")
        return cid

    def register(self, *, page: str = "global", type: str, name: str, portable: str = "", **kwargs) -> dict:
        """
        Builds a component's dict id and reserves it.

        Returns:
            The id.

        Raises:
            RuntimeError: The same id is already registered; ids differing only in an extra field are distinct.
        """
        cid = self.identify(page=page, type=type, name=name, portable=portable, **kwargs)
        # Every field and its name: ids differing only in an extra field (an index) are distinct components
        key = tuple(cid.items())
        if key not in self._ids_:
            self._ids_.add(key)
            self._log_.debug(lambda: f"Register Component: Registered Component = {cid}")
            return cid
        raise RuntimeError(f"Duplicate Dash ID detected: {cid}")

    def release(self, *, page: str) -> None:
        """Frees every id reserved under a page, so the page that replaces it can register its own."""
        self._ids_ = {key for key in self._ids_ if ("page", page) not in key}

    def resolve(self, *, path: str | PurePath, relative: bool, footer: bool = None) -> str:
        """
        Normalizes a path into an absolute URL path.

        Args:
            path: The path, with or without a leading slash.
            relative: Whether the path is relative to the app anchor, which is then prefixed.
            footer: True adds a trailing slash, False strips it, None leaves the path as it is.

        Returns:
            The path with a leading slash; a root path stripped of its trailing slash is the empty string.
        """
        path = inspect_file(path, header=False, builder=PurePosixPath)
        self._log_.debug(lambda: f"Resolve Path: Received = {path}")
        path = self._anchor_ / path if relative else path
        resolve = inspect_file_path(path, header=True, footer=footer, builder=PurePosixPath)
        self._log_.debug(lambda: f"Resolve Path: Resolved = {resolve}")
        return resolve

    def anchorize(self, *, path: str | PurePath, relative: bool = True) -> str:
        """Resolves a path to its anchor form, without a trailing slash: the address shown in the browser."""
        anchor = self.resolve(path=path, relative=relative, footer=False)
        self._log_.debug(lambda: f"Anchorize Path: Resolved = {anchor}")
        return anchor

    def endpointize(self, *, path: str | PurePath, relative: bool = True) -> str:
        """Resolves a path to its endpoint form, with a trailing slash: the key pages are indexed under."""
        endpoint = self.resolve(path=path, relative=relative, footer=True)
        self._log_.debug(lambda: f"Endpointize Path: Resolved = {endpoint}")
        return endpoint

    def relativize(self, *, path: str | PurePath) -> str:
        """
        Strips the app anchor from a browser pathname, for pages comparing it with their own routes.

        Args:
            path: The pathname, such as `/svc/app/echo/`.

        Returns:
            The path relative to the anchor without a trailing slash (`/echo`), `/` for the anchor itself; a path outside
            the anchor is only normalized.
        """
        anchor = self.anchorize(path="/", relative=True).rstrip("/")
        path = "/" + str(path or "/").strip("/")
        if anchor and (path == anchor or path.startswith(anchor + "/")):
            path = path[len(anchor):]
        relative = path.rstrip("/") or "/"
        self._log_.debug(lambda: f"Relativize Path: Resolved = {relative}")
        return relative

    def locate(self, *, endpoint: str) -> tuple[str, PageAPI | None]:
        """Returns the endpoint with the page indexed under it, or None when there is none."""
        page = self._pages_.get(endpoint, None)
        self._log_.debug(lambda: f"Locate Page: {'Found' if page else 'Not Found'} = {endpoint}")
        return endpoint, page

    def redirect(self, *, endpoint: str) -> tuple[str, PageAPI | None]:
        """
        Follows the page redirects from an endpoint until a page that points to itself.

        Args:
            endpoint: The endpoint to start from.

        Returns:
            The final endpoint and its page, or None when the endpoint or a redirect target is not indexed.
        """
        endpoint, page = self.locate(endpoint=endpoint)
        while page and page.endpoint != page.redirect:
            self._log_.debug(lambda: f"Redirect Page: Redirect = {page.endpoint} -> {page.redirect}")
            endpoint, page = self.locate(endpoint=page.redirect)
        return endpoint, page

    def index(self, *, endpoint: str, page: PageAPI) -> None:
        """Indexes a page under an endpoint, replacing any page already there."""
        self._pages_[endpoint] = page
        self._log_.debug(lambda: f"Index Page: Indexed = {endpoint}")

    def link(self, page: PageAPI) -> None:
        """
        Adds a page to the app: resolves its address, attaches it to its parent and initializes it.

        Every missing level between the root and the page gets a "not indexed" placeholder page, so the page tree has no
        gaps; a page linked over an existing one merges with it, taking over its parent and children.

        Args:
            page: The page to link, usually from `pages()`.
        """
        relative_path = inspect_file(page.path, header=True, builder=PurePosixPath)
        self._log_.debug(lambda: f"Page Linking: Relative Path = {relative_path}")
        relative_anchor = self.anchorize(path=relative_path, relative=True)
        self._log_.debug(lambda: f"Page Linking: Relative Anchor = {relative_anchor}")
        relative_endpoint = self.endpointize(path=relative_path, relative=True)
        self._log_.debug(lambda: f"Page Linking: Relative Endpoint = {relative_endpoint}")
        intermediate_alias = inspect_file("/", builder=PurePosixPath)
        _, intermediate_parent = self.locate(endpoint=self.endpointize(path=intermediate_alias, relative=True))
        # The parts between the leading slash and the page's own name, walked from the root down
        for part in relative_path.parts[1:-1]:
            intermediate_path = inspect_file(part, header=True, builder=PurePosixPath)
            intermediate_alias /= intermediate_path.name
            self._log_.debug(lambda: f"Page Linking: Intermediate Path = {intermediate_alias}")
            intermediate_anchor = self.anchorize(path=intermediate_alias, relative=True)
            self._log_.debug(lambda: f"Page Linking: Intermediate Anchor = {intermediate_anchor}")
            intermediate_endpoint = self.endpointize(path=intermediate_alias, relative=True)
            self._log_.debug(lambda: f"Page Linking: Intermediate Endpoint = {intermediate_endpoint}")
            _, intermediate_page = self.locate(endpoint=intermediate_endpoint)
            if not intermediate_page:
                intermediate_page = PageAPI(
                    app=self,
                    path=inspect_path(intermediate_alias),
                    description="Resource Not Indexed",
                    add_backward_parent=True,
                    add_backward_children=False,
                    add_current_parent=False,
                    add_current_children=False,
                    add_forward_parent=False,
                    add_forward_children=False
                )
                self._log_.debug(lambda: f"Page Linking: Created Intermediate Page = {intermediate_endpoint}")
            intermediate_page.anchor = intermediate_anchor
            intermediate_page.endpoint = intermediate_endpoint
            intermediate_page._init_()
            self.index(endpoint=intermediate_page.endpoint, page=intermediate_page)
            self._log_.debug(lambda: f"Page Linking: Linked Intermediate Page = {intermediate_endpoint}")
            intermediate_page.attach(parent=intermediate_parent)
            intermediate_parent = intermediate_page
        page.anchor = relative_anchor
        page.endpoint = relative_endpoint
        _, existing = self.locate(endpoint=relative_endpoint)
        if existing:
            page.merge(existing)
            # The replaced page had its ids registered, and the same names come back with the new one
            self.release(page=page.endpoint)
            self.index(endpoint=page.endpoint, page=page)
            self._log_.debug(lambda: f"Page Linking: Merged Relative Page = {relative_endpoint}")
        else:
            self.index(endpoint=page.endpoint, page=page)
            self._log_.info(lambda: f"Page Linking: Linked {page}")
        page.attach(parent=intermediate_parent)
        page._init_()

    @clientside_callback(
        Input(GLOBAL_ROUTING_STORAGE_ID, "data")
    )
    def _global_async_routing_location_callback_(self):
        """Opens the address a callback wrote to the routing store: in the app, by a reload or in a new tab."""
        return self.asset(path="Callbacks/Routing.js", url=False)

    @serverside_callback(
        Output(GLOBAL_LOCATION_ID, "pathname"),
        Output(GLOBAL_LOCATION_STORAGE_ID, "data"),
        Output(GLOBAL_DESCRIPTION_ID, "children"),
        Output(GLOBAL_NAVIGATION_ID, "children"),
        Output(GLOBAL_SIDEBAR_ID, "children"),
        Output(GLOBAL_CONTENT_ID, "children"),
        Output(GLOBAL_ENTER_ASYNC_ID, "data"),
        Output(GLOBAL_REENTER_ASYNC_ID, "data"),
        Output(GLOBAL_ROUTE_ASYNC_ID, "data"),
        Output(GLOBAL_LEAVE_ASYNC_ID, "data"),
        Input(GLOBAL_LOCATION_ID, "pathname"),
        State(GLOBAL_LOCATION_STORAGE_ID, "data"),
        State(GLOBAL_ENTER_ASYNC_ID, "data"),
        State(GLOBAL_REENTER_ASYNC_ID, "data"),
        State(GLOBAL_ROUTE_ASYNC_ID, "data"),
        State(GLOBAL_LEAVE_ASYNC_ID, "data"),
        on_init=InjectionType.Hidden
    )
    def _global_async_update_location_callback_(self, path: str, location: dict, enter: dict, reenter: dict, route: dict, leave: dict):
        """
        Shows the page at a new browser path, records it in the history and fires the lifecycle stores.

        Staying on the current page fires reenter; a move to the previous, the next or a new page fires enter and leave,
        whether the browser or the app's own back and forward buttons made it; route fires in every case.

        Args:
            path: The browser pathname.
            location: The stored `LocationAPI` history.
            enter: The enter trigger.
            reenter: The reenter trigger.
            route: The route trigger.
            leave: The leave trigger.

        Returns:
            The redirected pathname, the history, the description, navigation, sidebar and content, then the four
            triggers; an endpoint with no page shows the not-found layout.
        """
        self._log_.debug(lambda: f"Update Location Callback: Received Path = {path}")
        anchor = self.anchorize(path=path, relative=False)
        self._log_.debug(lambda: f"Update Location Callback: Parsed Anchor = {anchor}")
        endpoint = self.endpointize(path=path, relative=False)
        self._log_.debug(lambda: f"Update Location Callback: Parsed Endpoint = {endpoint}")
        location = LocationAPI(**location)
        enter = TriggerAPI(**enter)
        reenter = TriggerAPI(**reenter)
        route = TriggerAPI(**route)
        leave = TriggerAPI(**leave)
        # The back and forward buttons step the history before the browser moves, so the page is current but just arrived at
        moved, location.moved = location.moved, False
        if location.current() == endpoint and not moved:
            self._log_.debug(lambda: "Update Location Callback: Current Page Detected")
            enter = dash.no_update
            reenter = reenter.trigger().dict()
            route = route.trigger().dict()
            leave = dash.no_update
        elif location.current() == endpoint:
            self._log_.debug(lambda: "Update Location Callback: Stepped Page Detected")
            enter = enter.trigger().dict()
            reenter = dash.no_update
            route = route.trigger().dict()
            leave = leave.trigger().dict()
        elif location.backward(step=False) == endpoint:
            self._log_.debug(lambda: "Update Location Callback: Backward Page Detected")
            location.backward(step=True)
            enter = enter.trigger().dict()
            reenter = dash.no_update
            route = route.trigger().dict()
            leave = leave.trigger().dict()
        elif location.forward(step=False) == endpoint:
            self._log_.debug(lambda: "Update Location Callback: Forward Page Detected")
            location.forward(step=True)
            enter = enter.trigger().dict()
            reenter = dash.no_update
            route = route.trigger().dict()
            leave = leave.trigger().dict()
        else:
            self._log_.debug(lambda: "Update Location Callback: New Page Detected")
            location.register(path=endpoint)
            enter = enter.trigger().dict()
            reenter = dash.no_update
            route = route.trigger().dict()
            leave = leave.trigger().dict()
        redirect, page = self.redirect(endpoint=endpoint)
        # At a root mount the root page anchors at "", which the browser would take as an empty path
        anchor = self.anchorize(path=redirect, relative=False) or "/"
        self._log_.debug(lambda: "Update Location Callback: Normalized Anchor")
        if page:
            # An app description covers every page; without one each page shows its own, or none
            description = dash.no_update if self._description_ else page.description
            self._log_.debug(lambda: "Update Location Callback: Updated Description")
            # Written even when empty, or a page without navigation would keep the previous page's
            navigation = page._navigation_
            self._log_.debug(lambda: "Update Location Callback: Updated Navigation")
            sidebar = page._sidebar_
            self._log_.debug(lambda: "Update Location Callback: Updated Sidebar")
            content = page._content_
            self._log_.debug(lambda: "Update Location Callback: Updated Content")
        else:
            description = dash.no_update
            self._log_.debug(lambda: "Update Location Callback: Did not Update Description")
            navigation = dash.no_update
            self._log_.debug(lambda: "Update Location Callback: Did not Update Navigation")
            sidebar = self.GLOBAL_NOT_FOUND_LAYOUT
            self._log_.debug(lambda: "Update Location Callback: Updated Sidebar")
            content = self.GLOBAL_NOT_FOUND_LAYOUT
            self._log_.debug(lambda: "Update Location Callback: Updated Content")
        return anchor, location.dict(), description, navigation, sidebar, content, enter, reenter, route, leave

    @serverside_callback(
        Output(GLOBAL_LOCATION_ID, "pathname"),
        Output(GLOBAL_LOCATION_STORAGE_ID, "data"),
        Input(GLOBAL_BACKWARD_BUTTON_ID, "n_clicks"),
        State(GLOBAL_LOCATION_STORAGE_ID, "data"),
        on_click=InjectionType.Hidden
    )
    def _global_async_backward_location_callback_(self, _, location: dict):
        """Steps the history back one page and goes there; does nothing at the start of the history."""
        location = LocationAPI(**location)
        path = location.backward(step=True)
        if not path:
            self._log_.debug(lambda: "Backward Location Callback: No Backward Path Available")
            raise PreventUpdate
        location.moved = True
        self._log_.debug(lambda: f"Backward Location Callback: Navigating to {path}")
        return path, location.dict()

    @clientside_callback(
        Input(GLOBAL_REFRESH_BUTTON_ID, "n_clicks"),
        Input(GLOBAL_REFRESH_ASYNC_ID, "data")
    )
    def _global_async_refresh_location_callback_(self):
        """Reloads the browser page, on the refresh button or on the refresh store that a clean and reset writes."""
        return self.asset(path="Callbacks/Refresh.js", url=False)

    @serverside_callback(
        Output(GLOBAL_LOCATION_ID, "pathname"),
        Output(GLOBAL_LOCATION_STORAGE_ID, "data"),
        Input(GLOBAL_FORWARD_BUTTON_ID, "n_clicks"),
        State(GLOBAL_LOCATION_STORAGE_ID, "data"),
        on_click=InjectionType.Hidden
    )
    def _global_async_forward_location_callback_(self, _, location: dict):
        """Steps the history forward one page and goes there; does nothing at the end of the history."""
        location = LocationAPI(**location)
        path = location.forward(step=True)
        if not path:
            self._log_.debug(lambda: "Forward Location Callback: No Forward Path Available")
            raise PreventUpdate
        location.moved = True
        self._log_.debug(lambda: f"Forward Location Callback: Navigating to {path}")
        return path, location.dict()

    @clientside_callback(
        Output(GLOBAL_SIDEBAR_COLLAPSE_ID, "is_open"),
        Input(GLOBAL_SIDEBAR_BUTTON_ID, "n_clicks"),
        State(GLOBAL_SIDEBAR_COLLAPSE_ID, "is_open"),
        on_click=InjectionType.Hidden
    )
    def _global_async_sidebar_button_callback_(self):
        """Opens or closes the sidebar."""
        return self.asset(path="Callbacks/Collapse.js", url=False)

    @clientside_callback(
        Output(GLOBAL_CONTACTS_COLLAPSE_ID, "is_open"),
        Output(GLOBAL_CONTACTS_ARROW_ID, "className"),
        Input(GLOBAL_CONTACTS_BUTTON_ID, "n_clicks"),
        State(GLOBAL_CONTACTS_COLLAPSE_ID, "is_open"),
        State(GLOBAL_CONTACTS_ARROW_ID, "className"),
        on_click=InjectionType.Hidden
    )
    def _global_async_contacts_button_callback_(self):
        """Opens or closes the contacts panel and turns its arrow."""
        return self.asset(path="Callbacks/Collapse.js", url=False)

    @clientside_callback(
        Input(GLOBAL_EMAIL_STORAGE_ID, "data")
    )
    def _global_async_email_client_callback_(self):
        """Opens the user's mail client on the draft written to the email store."""
        return self.asset(path="Callbacks/Email.js", url=False)

    @clientside_callback(
        Input(GLOBAL_IMPORT_UPLOAD_ID, "contents"),
        State(GLOBAL_IMPORT_UPLOAD_ID, "filename")
    )
    def _global_async_import_snapshot_callback_(self):
        """Restores the component values of an uploaded snapshot file."""
        return self.asset(path="Callbacks/Import.js", url=False)

    @clientside_callback(
        Output(GLOBAL_EXPORT_DOWNLOAD_ID, "data"),
        Input(GLOBAL_EXPORT_ID, "n_clicks"),
        State(GLOBAL_LOCATION_ID, "pathname"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "data"}, "data"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "value"}, "value"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "input"}, "input"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "filter"}, "filter"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "date"}, "date"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "checked"}, "checked"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "start_date"}, "start_date"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "end_date"}, "end_date"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "options"}, "options"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "disabled"}, "disabled"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "is_open"}, "is_open"),
        State({"app": dash.ALL, "page": dash.ALL, "type": dash.ALL, "name": dash.ALL, "portable": "active_tab"}, "active_tab")
    )
    def _global_async_export_snapshot_callback_(self):
        """Downloads the portable components' values as a JSON snapshot; an id's `portable` field names the property to save."""
        return self.asset(path="Callbacks/Export.js", url=False)

    @clientside_callback(
        Output(GLOBAL_MEMORY_STORAGE_ID, "data"),
        on_clean_memory=InjectionType.Hidden
    )
    def _global_async_clean_memory_callback_(self):
        """Empties the global memory store."""
        return self.asset(path="Callbacks/Clear.js", url=False)

    @clientside_callback(
        Output(GLOBAL_SESSION_STORAGE_ID, "data"),
        on_clean_session=InjectionType.Hidden
    )
    def _global_async_clean_session_callback_(self):
        """Empties the global session store."""
        return self.asset(path="Callbacks/Clear.js", url=False)

    @clientside_callback(
        Output(GLOBAL_LOCAL_STORAGE_ID, "data"),
        on_clean_local=InjectionType.Hidden
    )
    def _global_async_clean_local_callback_(self):
        """Empties the global local store."""
        return self.asset(path="Callbacks/Clear.js", url=False)

    @clientside_callback(
        Output(GLOBAL_CLEAN_MEMORY_ASYNC_ID, "data"),
        Output(GLOBAL_CLEAN_SESSION_ASYNC_ID, "data"),
        Output(GLOBAL_CLEAN_LOCAL_ASYNC_ID, "data"),
        State(GLOBAL_CLEAN_MEMORY_ASYNC_ID, "data"),
        State(GLOBAL_CLEAN_SESSION_ASYNC_ID, "data"),
        State(GLOBAL_CLEAN_LOCAL_ASYNC_ID, "data"),
        on_clean_reset=InjectionType.Hidden
    )
    def _global_async_clean_reset_callback_(self):
        """Fires the three clean triggers at once, so every store empties on a clean and reset."""
        return self.asset(path="Callbacks/Reset.js", url=False)

    @serverside_callback(
        Output(GLOBAL_REFRESH_ASYNC_ID, "data"),
        State(GLOBAL_REFRESH_ASYNC_ID, "data"),
        State(GLOBAL_LOCATION_ID, "pathname"),
        on_clean_reset=InjectionType.Hidden
    )
    def _global_sync_clean_reset_callback_(self, refresh: dict, pathname: str):
        """
        Waits until the emptied stores of the app and the current page have reported back, then fires the reload.

        Args:
            refresh: The refresh trigger.
            pathname: The browser pathname, naming the page whose stores are awaited.

        Returns:
            The fired refresh trigger.
        """
        # Counted per browser, so another one emptying its stores neither ends nor restarts this wait
        client = self.notify.client()
        self._injector_.on_clean_memory.reset(client)
        self._injector_.on_clean_session.reset(client)
        self._injector_.on_clean_local.reset(client)
        self._log_.debug(lambda: "Clean Reset Sync: Waiting")
        endpoint = self.endpointize(path=pathname, relative=False)
        # A reload before the stores are empty would bring their old values back; the three waits share ten seconds
        deadline = time.monotonic() + 10
        self._injector_.on_clean_memory.wait(self._injector_.on_clean_memory.count(page=endpoint), deadline - time.monotonic(), client)
        self._injector_.on_clean_session.wait(self._injector_.on_clean_session.count(page=endpoint), deadline - time.monotonic(), client)
        self._injector_.on_clean_local.wait(self._injector_.on_clean_local.count(page=endpoint), deadline - time.monotonic(), client)
        self._log_.debug(lambda: "Clean Reset Sync: Refreshing")
        refresh = TriggerAPI(**refresh)
        return refresh.trigger().dict()

    @serverside_callback(
        Input(GLOBAL_MEMORY_STORAGE_ID, "data")
    )
    def _global_async_update_memory_callback_(self, data):
        """Counts an emptied global memory store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials: its values never reach a log
        self._log_.debug(lambda: f"Global Memory Storage: {StorageAPI.describe(data)}")
        if not data: self._injector_.on_clean_memory.increment(self.notify.client())

    @serverside_callback(
        Input(GLOBAL_SESSION_STORAGE_ID, "data")
    )
    def _global_async_update_session_callback_(self, data):
        """Counts an emptied global session store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials: its values never reach a log
        self._log_.debug(lambda: f"Global Session Storage: {StorageAPI.describe(data)}")
        if not data: self._injector_.on_clean_session.increment(self.notify.client())

    @serverside_callback(
        Input(GLOBAL_LOCAL_STORAGE_ID, "data")
    )
    def _global_async_update_local_callback_(self, data):
        """Counts an emptied global local store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials: its values never reach a log
        self._log_.debug(lambda: f"Global Local Storage: {StorageAPI.describe(data)}")
        if not data: self._injector_.on_clean_local.increment(self.notify.client())

    @staticmethod
    def _global_async_stream_callback_(logs: list[Component], elements: list[Component], limit: int):
        """
        Appends new elements to a displayed list, dropping the oldest beyond a limit.

        Args:
            logs: The new elements.
            elements: The elements on screen.
            limit: The most elements kept.

        Returns:
            The last new elements when nothing is on screen, otherwise a patch, so the browser keeps what it shows.

        Raises:
            PreventUpdate: There is nothing new.
        """
        if not logs: raise PreventUpdate
        if not elements: return logs[-limit:]
        patch = dash.Patch()
        patch.extend(logs)
        overflow = len(elements) + len(logs) - limit
        for _ in range(overflow): del patch[0]
        return patch

    @clientside_callback(
        Output(GLOBAL_VERSION_STORAGE_ID, "data"),
        Input(GLOBAL_LOCATION_ID, "pathname"),
        Input(GLOBAL_MEDIUM_FREQUENCY_INTERVAL_ID, "n_intervals"),
        State(GLOBAL_VERSION_STORAGE_ID, "data")
    )
    def _global_async_version_callback_(self):
        """Compares the deploy token with the server's on every route and medium tick, offering a reload on a mismatch."""
        return self.asset(path="Callbacks/Version.js", url=False)

    @clientside_callback(
        Output(GLOBAL_MODAL_ID, "is_open"),
        Input(GLOBAL_MODAL_BUTTON_ID, "n_clicks")
    )
    def _global_async_dismiss_modal_callback_(self):
        """Closes the global modal on its close button."""
        return self.asset(path="Callbacks/Dismiss.js", url=False)

    @serverside_callback(
        Output(GLOBAL_NOTIFICATION_ID, "children"),
        Input(GLOBAL_HIGH_FREQUENCY_INTERVAL_ID, "n_intervals"),
        State(GLOBAL_NOTIFICATION_ID, "children")
    )
    def _global_async_notification_stream_callback_(self, _, notifications: list[Component]):
        """Shows the toasts queued for this browser since the last high-frequency tick."""
        return self._global_async_stream_callback_(logs=self.notify.stream(), elements=notifications, limit=self._notification_limit_)

    def ids(self) -> None:
        """
        Override this method to register custom Dash IDs.
        """
        pass

    def components(self) -> None:
        """
        Override this method to initialize shared components.
        """
        pass

    def pages(self) -> None:
        """
        Override this method to register pages.
        """
        pass

    def requester(self) -> str:
        """Names the end user behind the current request, as the hosting knows it; `""` when it knows none."""
        return self._hosting_.requester()

    def sync(self, profile: dict) -> None:
        """
        Override this hook to act on a signed-in user's directory profile; `LoginAPI` calls it after a sign-in.

        Args:
            profile: The profile `authenticate` returned.
        """
        pass

    def run(self):
        """Serves the app with Dash's own server and blocks until it stops; in a notebook it opens in an external tab."""
        self._log_.info(lambda: f"Starting Server at {self._host_url_}")
        return self.app.run(
            host=self._host_,
            port=self._port_,
            proxy=self._proxy_,
            debug=self._debug_,
            jupyter_mode="external",
            jupyter_server_url=self._domain_url_
        )

    def mount(self):
        """
        Wraps the Flask server in a FastAPI app.

        It mounts at `/` in both hosting modes: a Starlette mount moves its path into `SCRIPT_NAME`, so Flask would see the
        stripped path while its routes keep the endpoint. With a full hosting the routes carry the endpoint and receive the
        full path; behind a stripping proxy the prefix is already gone.

        Returns:
            The FastAPI app.
        """
        app = FastAPI()
        path: str = "/"
        self._log_.info(lambda: f"Mounting Server at {path}")
        # Responses queue without a limit, so a client that stops reading never holds one of the threads
        app.mount(path, WSGIMiddleware(self.app.server, workers=40, send_queue_size=0))
        return app

    def __repr__(self) -> str:
        """Returns the app class name with its host URL."""
        return repr(f"{self.__class__.__name__} @ {self._host_url_}")