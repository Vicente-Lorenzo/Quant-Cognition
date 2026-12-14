"""Pages of the V1 app: `PageAPI`, one route with its content, sidebar, navigation, stores and place in the page tree."""
from typing import Union, Generic
from typing_extensions import Self

from Library.App.V1 import AppType
from Library.Logging import LoggingAPI
from Library.App.V1.Component import Component, StorageAPI
from Library.App.V1.Callback import ComponentID, Output, Input, InjectionType, clientside_callback, serverside_callback

class PageAPI(Generic[AppType]):
    """
    One page of an app: its address, its three layouts, its own stores and its parent and children.

    Subclasses override `ids()`, `content()`, `sidebar()` and `navigation()` and add decorated callbacks; content given to
    the constructor replaces the matching method. `AppAPI.link` places the page in the tree and initializes it, once. The
    layouts are built at that moment and shared by every visitor, so per-user state belongs in the stores.
    """

    # Placeholders the decorators below name at class-body time; each instance shadows them with real ids in __init_ids__
    PAGE_ENTER_ASYNC_ID: Union[ComponentID, dict] = ComponentID()
    PAGE_REENTER_ASYNC_ID: Union[ComponentID, dict] = ComponentID()
    PAGE_ROUTE_ASYNC_ID: Union[ComponentID, dict] = ComponentID()
    PAGE_LEAVE_ASYNC_ID: Union[ComponentID, dict] = ComponentID()

    PAGE_MEMORY_STORAGE_ID: Union[ComponentID, dict] = ComponentID()
    PAGE_SESSION_STORAGE_ID: Union[ComponentID, dict] = ComponentID()
    PAGE_LOCAL_STORAGE_ID: Union[ComponentID, dict] = ComponentID()

    def __init__(self, *,
                 app: AppType,
                 path: str,
                 anchor: str = None,
                 endpoint: str = None,
                 redirect: str = None,
                 button: str = None,
                 description: str = None,
                 content: Union[Component, list[Component]] = None,
                 sidebar: Union[Component, list[Component]] = None,
                 navigation: Union[Component, list[Component]] = None,
                 add_backward_parent: bool = True,
                 add_backward_children: bool = False,
                 add_current_parent: bool = False,
                 add_current_children: bool = True,
                 add_forward_parent: bool = False,
                 add_forward_children: bool = True) -> None:
        """
        Args:
            app: The app the page belongs to.
            path: The page path, relative to the app anchor.
            anchor: The address shown in the browser; derived from the path by `AppAPI.link` when not given.
            endpoint: The key the page is indexed under; derived from the path by `AppAPI.link` when not given.
            redirect: The path this page forwards to instead of showing its own content.
            button: The label of the page's navigation buttons.
            description: The header description while the page is shown.
            content: The page content; `content()` when not given.
            sidebar: The sidebar content; `sidebar()` when not given.
            navigation: The header navigation; `navigation()`, then the one derived from the page tree, when not given.
            add_backward_parent: Whether the navigation has a back button to the parent.
            add_backward_children: Whether the navigation has back buttons to the parent's children.
            add_current_parent: Whether the navigation has a button for this page.
            add_current_children: Whether the navigation has buttons for this page's children.
            add_forward_parent: Whether each button's dropdown lists the button's own page.
            add_forward_children: Whether each button's dropdown lists the children of the button's page.
        """

        self._log_ = LoggingAPI()

        self.app: AppType = app
        self.path: str = path
        self.button: str = button
        self.description: str = description

        self._add_backward_parent_: bool = add_backward_parent
        self._add_backward_children_: bool = add_backward_children
        self._add_current_parent_: bool = add_current_parent
        self._add_current_children_: bool = add_current_children
        self._add_forward_parent_: bool = add_forward_parent
        self._add_forward_children_: bool = add_forward_children

        self._anchor_: str = self.app.anchorize(path=anchor, relative=True) if anchor else anchor
        self._endpoint_: str = self.app.endpointize(path=endpoint, relative=True) if endpoint else endpoint
        self._redirect_: str = self.app.endpointize(path=redirect, relative=True) if redirect else redirect

        self._sidebar_: list[Component] = self.normalize(sidebar)
        self._content_: list[Component] = self.normalize(content)
        self._navigation_: list[Component] = self.normalize(navigation)

        self._parent_: Union[PageAPI, None] = None
        self._children_: list[PageAPI] = []

        self._initialized_: bool = False

    @staticmethod
    def normalize(element: Union[Component, list[Component]]) -> list[Component]:
        """Returns the element as a list: empty for None, wrapped for one component, copied for any other iterable."""
        if element is None: return []
        return [element] if isinstance(element, Component) else list(element)

    def identify(self, *, page: str = None, type: str, name: str, portable: str = "", **kwargs) -> dict:
        """Builds a component's dict id under this page unless another is named; see `AppAPI.identify`."""
        page = page or self.endpoint or "global"
        return self.app.identify(page=page, type=type, name=name, portable=portable, **kwargs)

    def register(self, *, page: str = None, type: str, name: str, portable: str = "", **kwargs) -> dict:
        """Builds and reserves a component's dict id under this page unless another is named; see `AppAPI.register`."""
        page = page or self.endpoint or "global"
        return self.app.register(page=page, type=type, name=name, portable=portable, **kwargs)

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
        """Returns the key the page is indexed under, with a trailing slash."""
        return self._endpoint_
    @endpoint.setter
    def endpoint(self, endpoint: str) -> None:
        """Sets the endpoint unless the page already has one: the one given to the constructor wins over the derived one."""
        self._endpoint_ = self._endpoint_ or endpoint
    @property
    def redirect(self) -> str:
        """Returns the endpoint the page forwards to, its own when it does not redirect."""
        return self._redirect_ or self.endpoint

    @property
    def parent(self) -> Self:
        """Returns the parent page, or None at the top of the tree."""
        return self._parent_
    @property
    def children(self) -> list[Self]:
        """Returns the pages directly below this one."""
        return self._children_
    @property
    def family(self) -> list[Self]:
        """Returns this page followed by its children."""
        return [self] + self.children

    def backwards(self) -> list[Self]:
        """Returns the pages of the navigation's back buttons: the parent, its children, both or none, by the flags."""
        if not self.parent: return []
        if self._add_backward_parent_: return self.parent.family if self._add_backward_children_ else [self.parent]
        else: return self.parent.children if self._add_backward_children_ else []
    def currents(self) -> list[Self]:
        """Returns the pages of the navigation's main buttons: this page, its children, both or none, by the flags."""
        if self._add_current_parent_: return self.family if self._add_current_children_ else [self]
        else: return self.children if self._add_current_children_ else []
    def forwards(self, current: Self) -> list[Self]:
        """
        Returns the pages of one main button's dropdown: the button's page, its children, both or none, by the flags.

        Args:
            current: The page of the main button.
        """
        if self._add_forward_parent_: return current.family if self._add_forward_children_ else [current]
        else: return current.children if self._add_forward_children_ else []

    def attach(self, parent: Self) -> None:
        """
        Moves this page under a parent, leaving its previous one; does nothing without a parent or when already there.

        Args:
            parent: The new parent page, or None.
        """
        if parent is None:
            return
        if self._parent_ is parent:
            return
        if self._parent_:
            self._parent_._children_.remove(self)
        self._parent_ = parent
        if self in parent._children_:
            idx = parent._children_.index(self)
            parent._children_[idx] = self
        else:
            parent._children_.append(self)
        self._log_.info(lambda: f"Attached {parent} (Parent) to {self} (Child)")

    def merge(self, page: Self) -> None:
        """
        Takes over another page's place in the tree, its parent, position and children, and detaches it.

        Args:
            page: The page to replace, usually a placeholder for a missing level.
        """
        parent = page._parent_
        self._parent_ = parent
        if parent:
            idx = parent._children_.index(page)
            parent._children_[idx] = self
        self._children_ = list(page._children_)
        for child in self._children_:
            child._parent_ = self
        page._parent_ = None
        page._children_.clear()
        self._log_.info(lambda: f"Merged {page} (Old) into {self} (New)")

    @clientside_callback(
        Output(PAGE_MEMORY_STORAGE_ID, "data"),
        on_clean_memory=InjectionType.Hidden
    )
    def _page_async_clean_memory_callback_(self):
        """Empties the page's memory store."""
        return self.app.asset(path="Callbacks/Clear.js", url=False)

    @clientside_callback(
        Output(PAGE_SESSION_STORAGE_ID, "data"),
        on_clean_session=InjectionType.Hidden
    )
    def _page_async_clean_session_callback_(self):
        """Empties the page's session store."""
        return self.app.asset(path="Callbacks/Clear.js", url=False)

    @clientside_callback(
        Output(PAGE_LOCAL_STORAGE_ID, "data"),
        on_clean_local=InjectionType.Hidden
    )
    def _page_async_clean_local_callback_(self):
        """Empties the page's local store."""
        return self.app.asset(path="Callbacks/Clear.js", url=False)

    @serverside_callback(
        Input(PAGE_MEMORY_STORAGE_ID, "data")
    )
    def _page_async_update_memory_callback_(self, data):
        """Counts an emptied page memory store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials or form state: its values never reach a log
        self._log_.debug(lambda: f"Page Memory Storage: {StorageAPI.describe(data)}")
        if not data: self.app._injector_.on_clean_memory.increment()

    @serverside_callback(
        Input(PAGE_SESSION_STORAGE_ID, "data")
    )
    def _page_async_update_session_callback_(self, data):
        """Counts an emptied page session store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials or form state: its values never reach a log
        self._log_.debug(lambda: f"Page Session Storage: {StorageAPI.describe(data)}")
        if not data: self.app._injector_.on_clean_session.increment()

    @serverside_callback(
        Input(PAGE_LOCAL_STORAGE_ID, "data")
    )
    def _page_async_update_local_callback_(self, data):
        """Counts an emptied page local store for the clean-and-reset sync, logging only the store's keys, at Debug."""
        # The store may hold credentials or form state: its values never reach a log
        self._log_.debug(lambda: f"Page Local Storage: {StorageAPI.describe(data)}")
        if not data: self.app._injector_.on_clean_local.increment()

    def __init_ids__(self) -> None:
        """Registers the page's component ids over their class placeholders, then the subclass's own through `ids()`."""
        self.PAGE_ENTER_ASYNC_ID: dict = self.register(type="asyncer", name="enter")
        self.PAGE_REENTER_ASYNC_ID: dict = self.register(type="asyncer", name="reenter")
        self.PAGE_ROUTE_ASYNC_ID: dict = self.register(type="asyncer", name="route")
        self.PAGE_LEAVE_ASYNC_ID: dict = self.register(type="asyncer", name="leave")

        self.PAGE_MEMORY_STORAGE_ID: dict = self.register(type="storage", name="memory", portable="data")
        self.PAGE_SESSION_STORAGE_ID: dict = self.register(type="storage", name="session", portable="data")
        self.PAGE_LOCAL_STORAGE_ID: dict = self.register(type="storage", name="local", portable="data")
        self.ids()

    def __init_hidden_layout__(self) -> list[Component]:
        """Returns the page's invisible stores: the four lifecycle triggers, then the memory, session and local data."""
        hidden: list = []
        hidden.extend(StorageAPI(id=self.PAGE_ENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_REENTER_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_ROUTE_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_LEAVE_ASYNC_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_MEMORY_STORAGE_ID, persistence="memory").build())
        hidden.extend(StorageAPI(id=self.PAGE_SESSION_STORAGE_ID, persistence="session").build())
        hidden.extend(StorageAPI(id=self.PAGE_LOCAL_STORAGE_ID, persistence="local").build())
        return self.normalize(hidden)

    def __init_content_layout__(self) -> list[Component]:
        """Returns the given content or the subclass's `content()`, followed by the hidden stores."""
        hidden = self.__init_hidden_layout__()
        self._log_.debug(lambda: f"Loaded Hidden Layout")
        content = self.normalize(self._content_ or self.content())
        return self.normalize([*content, *hidden])

    def __init_sidebar_layout__(self) -> list[Component]:
        """Returns the given sidebar or the subclass's `sidebar()`."""
        sidebar = self.normalize(self._sidebar_ or self.sidebar())
        return self.normalize([*sidebar])

    def __init_navigation_layout__(self) -> list[Component]:
        """Returns the given navigation or the subclass's `navigation()`; empty lets the app derive one from the page tree."""
        navigation = self.normalize(self._navigation_ or self.navigation())
        return self.normalize([*navigation])

    def _init_layout_(self) -> None:
        """Builds the content, sidebar and navigation layouts."""
        self._content_ = self.__init_content_layout__()
        self._log_.debug(lambda: f"Loaded Content Layout")
        self._sidebar_ = self.__init_sidebar_layout__()
        self._log_.debug(lambda: f"Loaded Sidebar Layout")
        self._navigation_ = self.__init_navigation_layout__()
        self._log_.debug(lambda: f"Loaded Navigation Layout")

    def _init_(self) -> None:
        """Registers the ids, then builds the layouts; later calls do nothing, since the ids may be registered only once."""
        if self._initialized_: return
        self.__init_ids__()
        self._log_.info(lambda: f"Initialized IDs: {self}")
        self._init_layout_()
        self._log_.info(lambda: f"Initialized Layout: {self}")
        self._initialized_ = True

    def ids(self) -> None:
        """
        Override this method to register custom Dash IDs.
        """
        pass

    def content(self) -> Union[Component, list[Component]]:
        """
        Override this method to provide the page content.
        """
        return self.normalize(self.app.GLOBAL_NOT_INDEXED_LAYOUT)

    def sidebar(self) -> Union[Component, list[Component]]:
        """
        Override this method to provide the page sidebar.
        """
        return self.normalize(self.app.GLOBAL_NOT_INDEXED_LAYOUT)

    def navigation(self) -> Union[Component, list[Component]]:
        """
        Override this method to provide the page navigation.
        """
        pass

    def __repr__(self) -> str:
        """Returns the page description with its endpoint."""
        return repr(f"{self.description} @ {self.endpoint}")