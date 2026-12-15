"""Pages of the V2 app: `PageAPI`, one route with its content, sidebar, navigation and place in the page tree, and `RefreshAPI`, the reload and polling mixin."""
import uuid
from typing import Callable, Generic
from typing_extensions import Self

import dash
from dash import html
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate

from Library.App.V2 import AppType
from Library.App.V2.Component.Component import Component, ComponentAPI, ButtonAPI, IconAPI, IntervalAPI, StorageAPI, SwitchAPI, TextAPI
from Library.App.V2.Component.Field import FieldAPI
from Library.App.V2.Core.Callback import ComponentID, Output, Input, State, InjectionType, serverside_callback
from Library.Logging import LoggingAPI
from Library.Utility.Typing import MISSING

class PageAPI(Generic[AppType]):
    """
    One page of an app: its address, its three layouts, its own event stores and its parent and children.

    Subclasses override `ids()`, `content()`, `sidebar()` and `navigation()` and add decorated callbacks; content given to the
    constructor replaces the matching method. `AppAPI.link` places the page in the tree and initializes it, once. The
    layouts are built at that moment and shared by every visitor, except what `personalize` returns for a role.
    """

    PAGE_ENTER_ASYNC_ID: ComponentID | dict = ComponentID()
    PAGE_REENTER_ASYNC_ID: ComponentID | dict = ComponentID()
    PAGE_ROUTE_ASYNC_ID: ComponentID | dict = ComponentID()
    PAGE_LEAVE_ASYNC_ID: ComponentID | dict = ComponentID()

    def __init__(self, *,
                 app: AppType,
                 path: str,
                 anchor: str = None,
                 endpoint: str = None,
                 redirect: str = None,
                 button: str = None,
                 icon: str = None,
                 description: str = None,
                 access: str | int = None,
                 content: Component | list[Component] = None,
                 sidebar: Component | list[Component] = None,
                 navigation: Component | list[Component] = None,
                 add_backward_parent: bool = True,
                 add_backward_children: bool = False,
                 add_current_parent: bool = False,
                 add_current_children: bool = True,
                 add_forward_parent: bool = False,
                 add_forward_children: bool = True,
                 parametric: bool = False) -> None:
        """
        Args:
            app: The app the page belongs to.
            path: The page path, relative to the app anchor.
            anchor: The address shown in the browser; derived from the path by `AppAPI.link` when not given.
            endpoint: The key the page is indexed under; derived from the path by `AppAPI.link` when not given.
            redirect: The path this page forwards to instead of showing its own content.
            button: The label of the page's navigation buttons.
            icon: The icon class of the page.
            description: The header description while the page is shown.
            access: The minimum role to see the page; the app's when not given.
            content: The page content; `content()` when not given.
            sidebar: The sidebar content; `sidebar()` when not given.
            navigation: The header navigation; `navigation()`, then the one derived from the page tree, when not given.
            add_backward_parent: Whether the navigation has a back button to the parent.
            add_backward_children: Whether the navigation has back buttons to the parent's children.
            add_current_parent: Whether the navigation has a button for this page.
            add_current_children: Whether the navigation has buttons for this page's children.
            add_forward_parent: Whether each button's dropdown lists the button's own page.
            add_forward_children: Whether each button's dropdown lists the children of the button's page.
            parametric: Whether the page stands for any path below its parent, with the last segment as a parameter.
        """
        self._log_ = LoggingAPI("Page Management")
        self.app = app
        self.path = path
        self.button = button
        self.icon = icon
        self.description = description
        self.access = access
        self._add_backward_parent_ = add_backward_parent
        self._add_backward_children_ = add_backward_children
        self._add_current_parent_ = add_current_parent
        self._add_current_children_ = add_current_children
        self._add_forward_parent_ = add_forward_parent
        self._add_forward_children_ = add_forward_children
        self._parametric_ = parametric
        self._param_ = None
        self._anchor_ = self.app.anchorize(path=anchor, relative=True) if anchor else anchor
        self._endpoint_ = self.app.endpointize(path=endpoint, relative=True) if endpoint else endpoint
        self._redirect_ = self.app.endpointize(path=redirect, relative=True) if redirect else redirect
        self._sidebar_ = self.normalize(sidebar)
        self._content_ = self.normalize(content)
        self._navigation_ = self.normalize(navigation)
        self._parent_ = None
        self._children_ = []
        self._initialized_ = False

    @staticmethod
    def normalize(element: Component | list[Component]) -> list[Component]:
        """Returns the element as a list: empty for None, wrapped for one component, copied for a list or tuple."""
        if element is None: return []
        return list(element) if isinstance(element, (tuple, list)) else [element]

    @staticmethod
    def _icon_(name: str, label: str = None, tint: str = None) -> list[ComponentAPI]:
        """
        Builds an icon with an optional label.

        Args:
            name: The icon class.
            label: The text after the icon.
            tint: The color suffix of the icon class.
        """
        parts = [IconAPI(icon=name, classname=f"icon icon-{tint}") if tint else IconAPI(icon=name)]
        if label is not None: parts.append(TextAPI(text=label))
        return parts

    @staticmethod
    def toolbar(buttons: list, classname: str = "table-toolbar") -> Component:
        """
        Builds a row of toolbar buttons.

        Args:
            buttons: Components that build themselves, or built ones.
            classname: The CSS class of the row.
        """
        built = []
        for button in buttons: built.extend(button.build() if isinstance(button, ComponentAPI) else [button])
        return html.Div(built, className=classname)

    def identify(self, *, page: str = None, type: str, name: str, portable: str = "", **kwargs) -> dict:
        """Builds a component's dict id under this page unless another is named; see `AppAPI.identify`."""
        page = page or self.endpoint or "global"
        return self.app.identify(page=page, type=type, name=name, portable=portable, **kwargs)

    def _help_(self, help: str) -> list:
        """
        Builds a help icon with a tooltip, numbered within the page.

        Args:
            help: The tooltip text.
        """
        self._helps_ = getattr(self, "_helps_", 0) + 1
        identifier = self.register(type="icon", name=f"help-{self._helps_}")
        return IconAPI(id=identifier, icon="bi bi-question-circle", classname="app-help", tooltip=help, placement="right").build()

    def _field_(self, label: str, control, help: str = None) -> html.Div:
        """
        Builds a labeled form field.

        Args:
            label: The caption.
            control: The control or controls.
            help: The tooltip text; no icon when not given.
        """
        caption = [dbc.Label(label)]
        if help: caption += self._help_(help)
        control = control if isinstance(control, list) else [control]
        return html.Div([html.Div(caption, className="app-field-label"), *control], className="app-field")

    def _switch_(self, id: dict, label: str, value, help: str) -> html.Div:
        """
        Builds a switch with a help icon.

        Args:
            id: The switch id.
            label: The caption.
            value: The initial state.
            help: The tooltip text.
        """
        return html.Div([*SwitchAPI(id=id, label=label, value=value).build(), *self._help_(help)], className="app-switch-field")

    def _block_(self, entry: FieldAPI) -> html.Div:
        """
        Builds the field of a form entry: a switch, or a labeled control followed by its suffix.

        Args:
            entry: The form entry.
        """
        if entry.switched: return self._switch_(entry.bind(self), entry.label, entry.initial(self), entry.help)
        control = entry.build(self)
        if entry.suffix: control = [html.Div([*control, *entry.suffix(self)], className=entry.wrapper)]
        return self._field_(entry.label, control, help=entry.help)

    def _form_(self, fields) -> list:
        """
        Lays the entries out in order; neighbors sharing a group go in one row.

        Args:
            fields: The form entries; those not rendered are skipped.
        """
        body, row, current = [], [], None
        for entry in fields:
            if not entry.rendered: continue
            block = self._block_(entry)
            if entry.group and entry.group == current:
                row.append(block)
                continue
            if row: body.append(html.Div(row, className="app-field-row"))
            row, current = ([block], entry.group) if entry.group else ([], None)
            if not entry.group: body.append(block)
        if row: body.append(html.Div(row, className="app-field-row"))
        return body

    def _selection_(self, state, message: str) -> list:
        """
        Reads a table's selected keys, warning when there are none.

        Args:
            state: The table state.
            message: The warning text.

        Returns:
            The selected keys.
        """
        from Library.App.V2.Lightweight.Table import TableAPI
        keys = TableAPI.selected(state)
        if not keys: self.app.notify.warning(message, header="No Selection")
        return keys

    def _tally_(self, keys: list, action: Callable, done: str, blocked: str = MISSING):
        """
        Runs an action on each key and reports the outcome.

        Args:
            keys: The keys to act on.
            action: Called with a key; a truthy result counts as done.
            done: The text after the count in the success message.
            blocked: The warning when no key was done and none failed; none when not given.

        Returns:
            A fresh reload token when something was done, otherwise no update.
        """
        count, failure = 0, None
        for key in keys:
            # One failing key does not stop the others; the last error is reported after the loop
            try: count += 1 if action(key) else 0
            except Exception as error: failure = str(error)
        if failure: self.app.notify.error(failure, header="Action Failed")
        if not count:
            if blocked and not failure: self.app.notify.warning(blocked, header="No Action")
            return dash.no_update
        self.app.notify.success(f"{count} {done}", header="Done")
        return RefreshAPI.token()

    def _trial_(self, work: Callable, failure: str) -> bool:
        """
        Runs a piece of work and reports its failure to the user.

        Args:
            work: The work.
            failure: The header of the error notification.

        Returns:
            Whether it succeeded.
        """
        try:
            work()
        except Exception as error:
            self.app.notify.error(str(error), header=failure)
            return False
        return True

    def register(self, *, page: str = None, type: str, name: str, portable: str = "", **kwargs) -> dict:
        """Builds and reserves a component's dict id under this page unless another is named; see `AppAPI.register`."""
        page = page or self.endpoint or "global"
        return self.app.register(page=page, type=type, name=name, portable=portable, **kwargs)

    def segments(self, pathname: str) -> list[str]:
        """
        Splits an address below this page's parent into its path segments.

        Args:
            pathname: The address in the browser.

        Returns:
            The segments after the parent's anchor, empty when the address is not below it.
        """
        if not pathname or self.parent is None: return []
        endpoint = self.app.anchorize(path=pathname, relative=False)
        prefix = self.parent.anchor
        if not endpoint.startswith(prefix + "/"): return []
        return [part for part in endpoint[len(prefix) + 1:].split("/") if part]

    @property
    def anchor(self) -> str:
        """Returns the address shown in the browser, without a trailing slash."""
        return self._anchor_

    @anchor.setter
    def anchor(self, anchor: str) -> None:
        """Sets the anchor unless the page already has one: the one given to the constructor wins over the derived one."""
        self._anchor_ = self._anchor_ or anchor

    @property
    def endpoint(self) -> str:
        """Returns the key the page is indexed under."""
        return self._endpoint_

    @endpoint.setter
    def endpoint(self, endpoint: str) -> None:
        """Sets the endpoint unless the page already has one: the one given to the constructor wins over the derived one."""
        self._endpoint_ = self._endpoint_ or endpoint

    @property
    def redirect(self) -> str:
        """Returns the endpoint the page forwards to, its own when it does not forward."""
        return self._redirect_ or self.endpoint

    @property
    def parent(self) -> Self:
        """Returns the parent page, None for a root."""
        return self._parent_

    @property
    def children(self) -> list[Self]:
        """Returns the child pages."""
        return self._children_

    @property
    def family(self) -> list[Self]:
        """Returns the page followed by its children."""
        return [self] + self.children

    def backwards(self) -> list[Self]:
        """Returns the pages the navigation links back to."""
        if not self.parent: return []
        if self._add_backward_parent_: return self.parent.family if self._add_backward_children_ else [self.parent]
        else: return self.parent.children if self._add_backward_children_ else []

    def currents(self) -> list[Self]:
        """Returns the pages the navigation links as entries."""
        if self._add_current_parent_: return self.family if self._add_current_children_ else [self]
        else: return self.children if self._add_current_children_ else []

    def forwards(self, current: Self) -> list[Self]:
        """
        Returns the pages a navigation entry's dropdown lists.

        Args:
            current: The entry's page.
        """
        if self._add_forward_parent_: return current.family if self._add_forward_children_ else [current]
        else: return current.children if self._add_forward_children_ else []

    def attach(self, parent: Self) -> None:
        """
        Makes the page a child of a parent, leaving the previous parent.

        Args:
            parent: The parent; nothing happens for None.
        """
        if parent is None: return
        if self._parent_ is parent: return
        if self._parent_: self._parent_._children_.remove(self)
        self._parent_ = parent
        if self in parent._children_:
            index = parent._children_.index(self)
            parent._children_[index] = self
        else:
            parent._children_.append(self)
        self._log_.debug(lambda: f"Attach Operation: Attached ({self.endpoint}) · Parent {parent.endpoint}")

    def merge(self, page: Self) -> None:
        """
        Takes the place of another page at the same endpoint: its parent and children move to this page.

        Args:
            page: The page replaced.
        """
        parent = page._parent_
        self._parent_ = parent
        if parent:
            index = parent._children_.index(page)
            parent._children_[index] = self
        self._children_ = list(page._children_)
        for child in self._children_: child._parent_ = self
        page._parent_ = None
        page._children_.clear()
        self._log_.debug(lambda: f"Merge Operation: Merged ({self.endpoint}) · From {page.endpoint}")

    def __init_ids__(self) -> None:
        """Registers the page's own event stores, then the subclass's through `ids()`."""
        self.PAGE_ENTER_ASYNC_ID = self.register(type="asyncer", name="enter")
        self.PAGE_REENTER_ASYNC_ID = self.register(type="asyncer", name="reenter")
        self.PAGE_ROUTE_ASYNC_ID = self.register(type="asyncer", name="route")
        self.PAGE_LEAVE_ASYNC_ID = self.register(type="asyncer", name="leave")
        self.ids()

    def __init_hidden_layout__(self) -> list[Component]:
        """Builds the page's event stores."""
        hidden = []
        hidden.extend(StorageAPI(id=self.PAGE_ENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_REENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_ROUTE_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_LEAVE_ASYNC_ID, persistence="memory").build())
        return hidden

    def __init_content_layout__(self) -> list[Component]:
        """Builds the content with the hidden stores."""
        hidden = self.__init_hidden_layout__()
        content = self._content_ or self.normalize(self.content())
        return ComponentAPI.flatten([*content, *hidden])

    def __init_sidebar_layout__(self) -> list[Component]:
        """Builds the sidebar."""
        sidebar = self._sidebar_ or self.normalize(self.sidebar())
        return ComponentAPI.flatten([*sidebar])

    def __init_navigation_layout__(self) -> list[Component]:
        """Builds the header navigation."""
        navigation = self._navigation_ or self.normalize(self.navigation())
        return ComponentAPI.flatten([*navigation])

    def _init_layout_(self) -> None:
        """Builds the content, sidebar and navigation."""
        self._content_ = self.__init_content_layout__()
        self._sidebar_ = self.__init_sidebar_layout__()
        self._navigation_ = self.__init_navigation_layout__()
        self._log_.debug(lambda: f"Layout Operation: Composed ({self.endpoint})")

    def _init_(self) -> None:
        """Registers the ids and builds the layouts, once."""
        if self._initialized_: return
        self.__init_ids__()
        self._init_layout_()
        self._initialized_ = True
        self._log_.debug(lambda: f"Build Operation: Built ({self.endpoint})")

    def refresh(self) -> None:
        """Builds the layouts again, so content that depends on data is current."""
        self._content_, self._sidebar_, self._navigation_ = [], [], []
        self._init_layout_()

    def ids(self) -> None:
        """Hook for the subclass to register its own component ids."""
        pass

    def personalize(self, role) -> list[Component] | None:
        """
        Builds the content for a visitor's role.

        Args:
            role: The visitor's role; None without authentication.

        Returns:
            The content, or None to show the shared one.
        """
        return None

    def content(self) -> Component | list[Component]:
        """Returns the page content: the development layout until a subclass overrides it."""
        return self.normalize(self.app.GLOBAL_DEVELOPMENT_LAYOUT)

    def sidebar(self) -> Component | list[Component]:
        """Returns the page sidebar: empty until a subclass overrides it."""
        return []

    def navigation(self) -> Component | list[Component]:
        """Returns the page navigation: empty until a subclass overrides it, so the one derived from the tree applies."""
        return []

    def __repr__(self) -> str:
        """Returns the button label and the endpoint."""
        return repr(f"{self.button or self.__class__.__name__} @ {self.endpoint}")

class RefreshAPI:
    """
    Reload and polling for a page that shows data: a mixin for a `PageAPI`.

    A reload store changes whenever the data should be fetched again; `_fingerprint_` summarizes the data, and the page
    polls it every `_POLL_` milliseconds and reloads only when the summary changed.
    """

    RELOAD_STORE_ID: ComponentID | dict = ComponentID()
    FINGERPRINT_STORE_ID: ComponentID | dict = ComponentID()
    INTERVAL_ID: ComponentID | dict = ComponentID()
    REFRESH_BTN: ComponentID | dict = ComponentID()

    _POLL_ = 10000

    @staticmethod
    def token() -> str:
        """Returns a fresh token, to write into a reload store so its listeners fire."""
        return uuid.uuid4().hex

    def _refresh_ids_(self) -> None:
        """Registers the stores, the poll interval and the refresh button."""
        self.RELOAD_STORE_ID = self.register(type="store", name="reload")
        self.FINGERPRINT_STORE_ID = self.register(type="store", name="fingerprint")
        self.INTERVAL_ID = self.register(type="interval", name="poll")
        self.REFRESH_BTN = self.register(type="button", name="refresh")

    def _fingerprint_(self):
        """Returns a summary of the data that changes when it does; None when there is none, which makes every poll reload."""
        return None

    def _refresh_button_(self) -> ButtonAPI:
        """Builds the button that reloads from the database."""
        return ButtonAPI(id=self.REFRESH_BTN, label=self._icon_("bi bi-arrow-clockwise", "Refresh"), background="secondary", tooltip="Reload from the database")

    def _polling_(self, poll: bool = True) -> list[Component]:
        """
        Builds the reload and fingerprint stores and the poll interval.

        Args:
            poll: Whether to add the poll interval.
        """
        elements = [StorageAPI(id=self.RELOAD_STORE_ID, data=None), StorageAPI(id=self.FINGERPRINT_STORE_ID, data=None)]
        if poll and self._POLL_: elements.append(IntervalAPI(id=self.INTERVAL_ID, interval=self._POLL_, intervals=0))
        return elements

    @serverside_callback(
        Output(RELOAD_STORE_ID, "data"),
        Output(FINGERPRINT_STORE_ID, "data"),
        on_enter=InjectionType.Hidden,
    )
    def _enter_(self):
        """Reloads when the page is entered."""
        return self.token(), (self._fingerprint_() or dash.no_update)

    @serverside_callback(
        Output(RELOAD_STORE_ID, "data"),
        Input(REFRESH_BTN, "n_clicks"),
        on_click=InjectionType.Hidden,
    )
    def _refresh_(self, clicks):
        """
        Reloads when the refresh button is clicked.

        Args:
            clicks: The clicks on the button.
        """
        return self.token()

    @serverside_callback(
        Output(RELOAD_STORE_ID, "data"),
        Output(FINGERPRINT_STORE_ID, "data"),
        Input(INTERVAL_ID, "n_intervals"),
        State(FINGERPRINT_STORE_ID, "data"),
    )
    def _tick_(self, intervals, previous):
        """
        Reloads when the data's fingerprint changed since the last poll.

        Args:
            intervals: The poll count.
            previous: The fingerprint stored at the last poll.

        Raises:
            PreventUpdate: Before the first poll or when the fingerprint is unchanged.
        """
        if not intervals: raise PreventUpdate
        token = self._fingerprint_()
        # A page without a fingerprint reloads on every poll
        if token is not None and token == previous: raise PreventUpdate
        return self.token(), (dash.no_update if token is None else token)