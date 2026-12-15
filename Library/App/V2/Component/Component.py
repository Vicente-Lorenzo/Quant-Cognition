"""
Dash component wrappers for the V2 app: `ComponentAPI`, a dataclass that builds a Dash component and its companions, and its icon, text, input, button, container, dropdown, navigator, loading, notification and modal variants.

A wrapper's `build()` returns a list: the component, the hidden stores and downloads it needs, and its tooltip.
"""
import functools
from abc import ABC
from typing import Any
from dataclasses import dataclass, field, fields

from dash import html, dcc
import dash_bootstrap_components as dbc
from dash.development.base_component import Component

from Library.App.V2.Session import TriggerAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class ComponentAPI(ABC):
    """
    A Dash component described as a dataclass.

    Attributes:
        id: The dict id; the component has none when empty.
        basename: The first CSS class.
        classname: The class that names the component type, after the base.
        typename: A variant class, after the type.
        stylename: A style class, last.
        style: Inline CSS.
        hidden: True hides the component, False shows it as a flex box; unset leaves the display alone.
        tooltip: The tooltip text; none when unset or without an id.
        placement: The side the tooltip opens on.
        element: The children, Dash components or wrappers.
        builder: The Dash component class to build.

    Fields declared with `prop` are forwarded to the Dash component when they are set.
    """

    id: dict = MISSING
    basename: str = "component"
    classname: str = MISSING
    typename: str = MISSING
    stylename: str = MISSING
    style: dict = MISSING
    hidden: bool = MISSING
    tooltip: str = MISSING
    placement: str = MISSING
    element: Any = MISSING
    builder: type[Component] = html.Div

    def __post_init__(self):
        """Joins the CSS classes in order and defaults the id and the style to empty."""
        self.id = self.id or {}
        # The classes keep a fixed order, so the base, the type and the style always read the same in the markup
        self.classname = " ".join(p for p in (self.basename, self.classname, self.typename, self.stylename) if p) or None
        self.style = self.style or {}

    @staticmethod
    @functools.cache
    def _props_(cls) -> tuple:
        """
        Lists the fields declared with `prop` and the Dash property each one feeds.

        Args:
            cls: The wrapper class.
        """
        return tuple((f.name, f.metadata["prop"] or f.name) for f in fields(cls) if "prop" in f.metadata)

    @staticmethod
    def prop(name: str | None = None, default: Any = MISSING):
        """
        Declares a field that is forwarded to the Dash component.

        Args:
            name: The Dash property name; the field name when not given.
            default: The value; MISSING leaves the property out.
        """
        return field(default=default, metadata={"prop": name})

    def arguments(self) -> dict:
        """Collects the keyword arguments of the Dash component: id, classes, style and every `prop` field that is set."""
        kwargs = {}
        if self.id: kwargs["id"] = self.id
        if self.classname: kwargs["className"] = self.classname
        if self.style or self.hidden is not MISSING:
            style = dict(self.style)
            if self.hidden is not MISSING: style["display"] = "none" if self.hidden else "flex"
            if style: kwargs["style"] = style
        for name, key in self._props_(type(self)):
            value = getattr(self, name)
            if value is not MISSING: kwargs[key] = value
        return kwargs

    @staticmethod
    def flatten(element: Any) -> list[Component]:
        """
        Builds the wrappers inside an element and keeps everything else as it is.

        Args:
            element: One element or a list of them; MISSING and None give an empty list.
        """
        if element is MISSING or element is None: return []
        element = [element] if not isinstance(element, (tuple, list)) else element
        elements = []
        for e in element:
            if isinstance(e, ComponentAPI): elements.extend(e.build())
            else: elements.append(e)
        return elements

    @staticmethod
    def organize(elements: list[Component]) -> tuple[list[Component], list[Component]]:
        """
        Separates the components that render nothing from the others.

        Args:
            elements: The built components.

        Returns:
            The visible components and the stores and downloads.
        """
        other, hidden = [], []
        for c in elements:
            (hidden if isinstance(c, (dcc.Store, dcc.Download)) else other).append(c)
        return other, hidden

    @staticmethod
    def tip(target: dict, text: str, placement: str = MISSING) -> Component:
        """
        Builds a tooltip for a component.

        Args:
            target: The id of the component.
            text: The tooltip text.
            placement: The side the tooltip opens on; Dash's default when unset.
        """
        kwargs = {"target": target, "delay": {"show": 500, "hide": 100}}
        if placement is not MISSING: kwargs["placement"] = placement
        return dbc.Tooltip(text, **kwargs)

    def _tooltip_(self) -> list[Component]:
        """Builds the tooltip, none without a text or an id."""
        if self.tooltip is MISSING or not self.id: return []
        return [self.tip(self.id, self.tooltip, self.placement)]

    def serialize(self, elements: list[Component] = None, hidden: list[Component] = None) -> list[Component]:
        """
        Lays the built parts out in their return order.

        Args:
            elements: The visible components.
            hidden: The stores and downloads.

        Returns:
            The components, the hidden ones, then the tooltip.
        """
        return [*(elements or []), *(hidden or []), *self._tooltip_()]

    def build(self) -> list[Component]:
        """Builds the Dash component with its hidden companions and tooltip."""
        elements = self.flatten(self.element)
        elements, hidden = self.organize(elements)
        component = self.builder(elements, **self.arguments()) if elements else self.builder(**self.arguments())
        return self.serialize([component], hidden)

    def __repr__(self) -> str:
        """Returns the representation of the built components."""
        return repr(self.build())

@dataclass(kw_only=True)
class IconAPI(ComponentAPI):
    """An icon: the icon class goes on as a style class."""

    classname: str = "icon"
    builder: type[Component] = html.I

    icon: str = MISSING

    def __post_init__(self):
        """Uses the icon class as the style class."""
        if self.icon is not MISSING: self.stylename = self.icon
        super().__post_init__()

@dataclass(kw_only=True)
class TextAPI(ComponentAPI):
    """A span of text."""

    classname: str = "text"
    builder: type[Component] = html.Span

    text: str = MISSING

    def __post_init__(self):
        """Uses the text as the element."""
        if self.text is not MISSING: self.element = self.text
        super().__post_init__()

@dataclass(kw_only=True)
class LabelAPI(TextAPI):
    """A muted form caption."""

    classname: str = "label"
    builder: type[Component] = dbc.FormText

@dataclass(kw_only=True)
class MarkdownAPI(TextAPI):
    """Markdown text."""

    classname: str = "markdown"
    builder: type[Component] = dcc.Markdown

    allow_html: bool = ComponentAPI.prop("dangerously_allow_html")
    dedent: bool = ComponentAPI.prop()

@dataclass(kw_only=True)
class IntervalAPI(ComponentAPI):
    """A timer that fires its callbacks every `interval` milliseconds."""

    classname: str = "interval"
    builder: type[Component] = dcc.Interval

    interval: int = ComponentAPI.prop()
    intervals: int = ComponentAPI.prop("n_intervals")
    disabled: bool = ComponentAPI.prop()

    def __post_init__(self):
        """Builds without a CSS class, as it renders nothing."""
        super().__post_init__()
        # A non-visual component carries no CSS class
        self.classname = None

@dataclass(kw_only=True)
class StorageAPI(ComponentAPI):
    """A browser store: `persistence` is the Dash `storage_type`: memory, session or local."""

    classname: str = "store"
    builder: type[Component] = dcc.Store

    data: dict = ComponentAPI.prop()
    autoclear: bool = ComponentAPI.prop("clear_data")
    persistence: str = ComponentAPI.prop("storage_type")

    def __post_init__(self):
        """Builds without a CSS class, as it renders nothing."""
        super().__post_init__()
        self.classname = None

@dataclass(kw_only=True)
class DownloadAPI(ComponentAPI):
    """A file download target; a callback writes the file to its `data`."""

    classname: str = "download"
    builder: type[Component] = dcc.Download

    def __post_init__(self):
        """Builds without a CSS class, as it renders nothing."""
        super().__post_init__()
        self.classname = None

@dataclass(kw_only=True)
class UploadAPI(ComponentAPI):
    """A file upload area that wraps its element."""

    classname: str = "upload"
    builder: type[Component] = dcc.Upload

    accept: str = ComponentAPI.prop()
    multiple: bool = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()
    minsize: int = ComponentAPI.prop("min_size")
    maxsize: int = ComponentAPI.prop("max_size")

@dataclass(kw_only=True)
class InputAPI(ComponentAPI):
    """A text, number or password input."""

    classname: str = "input"
    builder: type[Component] = dbc.Input

    type: str = ComponentAPI.prop()
    name: str = ComponentAPI.prop()
    value: Any = ComponentAPI.prop()
    placeholder: str = ComponentAPI.prop()
    autocomplete: str = ComponentAPI.prop("autoComplete")
    submits: int = ComponentAPI.prop("n_submit")
    min: int | float = ComponentAPI.prop()
    max: int | float = ComponentAPI.prop()
    step: int | float = ComponentAPI.prop()
    debounce: bool | int = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()

@dataclass(kw_only=True)
class SelectAPI(ComponentAPI):
    """A dropdown select."""

    classname: str = "select"
    builder: type[Component] = dbc.Select

    options: list = ComponentAPI.prop()
    value: str = ComponentAPI.prop()
    placeholder: str = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()

    def __post_init__(self):
        """Defaults the placeholder to the label of the option with an empty value."""
        super().__post_init__()
        # The empty-valued option is the prompt: its label shows while nothing is selected
        if self.placeholder is MISSING or self.placeholder is None: self.placeholder = next((option["label"] for option in self.options or [] if isinstance(option, dict) and option.get("value") in ("", None)), MISSING)

@dataclass(kw_only=True)
class SwitchAPI(ComponentAPI):
    """A toggle switch."""

    classname: str = "switch"
    builder: type[Component] = dbc.Switch

    label: str = ComponentAPI.prop()
    value: bool = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()

@dataclass(kw_only=True)
class TextareaAPI(ComponentAPI):
    """A multi-line text input."""

    classname: str = "textarea"
    builder: type[Component] = dbc.Textarea

    value: str = ComponentAPI.prop()
    placeholder: str = ComponentAPI.prop()
    rows: int = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()

@dataclass(kw_only=True)
class ButtonAPI(ComponentAPI):
    """
    A button: `label` is its content, `href` makes it a link, and its add-ons are built beside it.

    Attributes:
        label: The content.
        external: Whether a link opens in a new tab.
        download: A download target for the button to drive, as an id or a wrapper.
        upload: An upload area the button is the trigger of, as an id or a wrapper.
        asyncer: A trigger store for callbacks to listen to, as an id or a wrapper.
        syncer: A second trigger store, as an id or a wrapper.
    """

    classname: str = "button"
    builder: type[Component] = dbc.Button

    label: list[Component] = MISSING
    title: str = ComponentAPI.prop()
    type: str = ComponentAPI.prop()
    clicks: int = ComponentAPI.prop("n_clicks")
    value: str = ComponentAPI.prop()
    active: bool = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()
    href: str = ComponentAPI.prop()
    size: str = ComponentAPI.prop()
    background: str = ComponentAPI.prop("color")
    external: bool = MISSING
    download: DownloadAPI | dict = MISSING
    upload: UploadAPI | dict = MISSING
    asyncer: StorageAPI | dict = MISSING
    syncer: StorageAPI | dict = MISSING

    def arguments(self) -> dict:
        """Collects the keyword arguments, adding the new-tab target of an external link."""
        kwargs = super().arguments()
        if self.external is not MISSING: kwargs.update(external_link=self.external, target="_blank")
        return kwargs

    def build(self) -> list[Component]:
        """Builds the button with its stores and download, wrapped in its upload area when it has one."""
        button = self.builder(self.flatten(self.label), **self.arguments())
        addons = []
        if self.asyncer is not MISSING:
            addons.append(StorageAPI(id=self.asyncer, data=TriggerAPI().dict()) if isinstance(self.asyncer, dict) else self.asyncer)
        if self.syncer is not MISSING:
            addons.append(StorageAPI(id=self.syncer, data=TriggerAPI().dict()) if isinstance(self.syncer, dict) else self.syncer)
        if self.download is not MISSING:
            addons.append(DownloadAPI(id=self.download) if isinstance(self.download, dict) else self.download)
        if self.upload is not MISSING:
            # The upload wraps the button so that a click opens the file picker
            if isinstance(self.upload, dict): button = UploadAPI(id=self.upload, element=button)
            else:
                self.upload.element = button
                button = self.upload
        button, hidden = self.organize(self.flatten([button]))
        return self.serialize(button, [*hidden, *self.flatten(addons)])

@dataclass(kw_only=True)
class ImageAPI(ComponentAPI):
    """An image."""

    classname: str = "image"
    builder: type[Component] = html.Img

    src: str = ComponentAPI.prop()
    alt: str = ComponentAPI.prop()

@dataclass(kw_only=True)
class IframeAPI(ComponentAPI):
    """An inline frame."""

    classname: str = "iframe"
    builder: type[Component] = html.Iframe

    src: str = ComponentAPI.prop()
    srcdoc: str = ComponentAPI.prop("srcDoc")

@dataclass(kw_only=True)
class ContainerAPI(ComponentAPI):
    """A layout box around `elements`; `invert` reverses their order."""

    basename: str = "container"

    elements: list[Component] = MISSING
    builder: type[Component] = dbc.Container

    fluid: str | bool = ComponentAPI.prop()
    invert: bool = MISSING

    def __post_init__(self):
        """Normalizes the elements into a list, reversed when `invert` is set."""
        if isinstance(self.elements, ComponentAPI): self.elements = [self.elements]
        elif not isinstance(self.elements, list): self.elements = []
        if self.invert is not MISSING and self.invert: self.elements = list(reversed(self.elements))
        super().__post_init__()

    def build(self) -> list[Component]:
        """Builds the box with its elements."""
        elements, hidden = self.organize(self.flatten(self.elements))
        group = self.builder(elements, **self.arguments())
        return self.serialize([group], hidden)

@dataclass(kw_only=True)
class RowContainerAPI(ContainerAPI):
    """A row of columns."""

    classname: str = "row"
    builder: type[Component] = dbc.Row

    align: str = ComponentAPI.prop()
    justify: str = ComponentAPI.prop()

@dataclass(kw_only=True)
class ColContainerAPI(ContainerAPI):
    """A column."""

    classname: str = "col"
    builder: type[Component] = dbc.Col

    align: str = ComponentAPI.prop()
    width: int | dict = ComponentAPI.prop()

@dataclass(kw_only=True)
class ButtonContainerAPI(ContainerAPI):
    """A group of buttons."""

    classname: str = "buttons"
    builder: type[Component] = dbc.ButtonGroup

    vertical: bool = ComponentAPI.prop()
    size: str = ComponentAPI.prop()

@dataclass(kw_only=True)
class DropdownAPI(ComponentAPI):
    """An entry of a dropdown menu: an item, a header or a divider."""

    classname: str = "dropdown"
    builder: type[Component] = dbc.DropdownMenuItem

    header: bool = ComponentAPI.prop()
    divider: bool = ComponentAPI.prop()
    active: bool = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()

@dataclass(kw_only=True)
class DropdownContainerAPI(ContainerAPI):
    """A dropdown menu of `DropdownAPI` entries."""

    classname: str = "dropdowns"

    direction: str = ComponentAPI.prop()
    disabled: bool = ComponentAPI.prop()
    align_end: bool = ComponentAPI.prop()
    in_navbar: bool = ComponentAPI.prop()
    in_nav: bool = ComponentAPI.prop("nav")
    in_group: bool = ComponentAPI.prop("group")
    size: str = ComponentAPI.prop()
    background: str = ComponentAPI.prop("color")

    elements: list[DropdownAPI] = MISSING
    builder: type[Component] = dbc.DropdownMenu

@dataclass(kw_only=True)
class PaginatorAPI(ButtonContainerAPI):
    """A button group that opens a page in place, in a new tab, or by a menu of other pages."""

    classname: str = "paginator"

    iid: dict = MISSING
    eid: dict = MISSING
    label: list[Component] = MISSING
    href: str = MISSING
    dropdown: DropdownContainerAPI = MISSING
    disabled: bool = MISSING

    def __post_init__(self):
        """Builds the internal and external buttons and the optional dropdown into the elements."""
        internal = ButtonAPI(id=self.iid, href=self.href, title="Open Page", external=False, label=self.label, typename="internal", disabled=self.disabled)
        external = ButtonAPI(id=self.eid, href=self.href, title="Open Page (New Tab)", external=True, typename="external", stylename="bi bi-box-arrow-up-right", disabled=self.disabled)
        self.elements = [internal, external, self.dropdown] if self.dropdown is not MISSING else [internal, external]
        super().__post_init__()

@dataclass(kw_only=True)
class NavigatorAPI(ComponentAPI):
    """An item of a navigation bar."""

    classname: str = "navigator"
    builder: type[Component] = dbc.NavItem

@dataclass(kw_only=True)
class NavigatorContainerAPI(ContainerAPI):
    """A navigation bar of `NavigatorAPI` items."""

    classname: str = "navigator"

    elements: list[NavigatorAPI] = MISSING
    builder: type[Component] = dbc.Nav

    vertical: str | bool = ComponentAPI.prop()
    horizontal: str = ComponentAPI.prop()
    justified: bool = ComponentAPI.prop()
    fill: bool = ComponentAPI.prop()
    in_card: bool = ComponentAPI.prop("card")
    in_navbar: bool = ComponentAPI.prop("navbar")

@dataclass(kw_only=True)
class LoadingAPI(ComponentAPI):
    """A spinner that covers its element; `hidden` shows or hides it."""

    classname: str = "loading"
    builder: type[Component] = html.Div

    color: str = "primary"
    type: str = "border"
    size: str = MISSING

    def build(self) -> list[Component]:
        """Builds the spinner around the element."""
        elements, hidden = self.organize(self.flatten(self.element))
        spinner_kwargs: dict[str, Any] = {"spinner_class_name": "spinner"}
        if self.color is not MISSING: spinner_kwargs["color"] = self.color
        if self.type is not MISSING: spinner_kwargs["type"] = self.type
        if self.size is not MISSING: spinner_kwargs["size"] = self.size
        spinner = dbc.Spinner(elements, **spinner_kwargs) if elements else dbc.Spinner(**spinner_kwargs)
        return self.serialize([self.builder(spinner, **self.arguments())], hidden)

@dataclass(kw_only=True)
class NotificationAPI(ComponentAPI):
    """A toast: `icon`, `header` and `background` shape its title and color."""

    classname: str = "notification"
    builder: type[Component] = dbc.Toast

    icon: str = MISSING
    header: str = MISSING
    background: str = MISSING
    duration: int | None = ComponentAPI.prop()
    dismissable: bool = ComponentAPI.prop(default=True)
    persistence: bool | str = ComponentAPI.prop()

    def __post_init__(self):
        """Adds the background color to the style classes."""
        if self.background is not MISSING: self.stylename = " ".join(p for p in (self.background, self.stylename) if p)
        super().__post_init__()

    def arguments(self) -> dict:
        """Collects the keyword arguments, adding the title with its icon and header text."""
        kwargs = super().arguments()
        header_elements = []
        if self.icon is not MISSING: header_elements.extend(IconAPI(icon=self.icon).build())
        if self.header is not MISSING: header_elements.extend(TextAPI(text=self.header).build())
        if header_elements: kwargs["header"] = html.Div(header_elements, className="title")
        return kwargs

@dataclass(kw_only=True)
class ModalAPI(ComponentAPI):
    """A modal built from a header, a body and a footer."""

    classname: str = "modal"
    builder: type[Component] = dbc.Modal

    header: list[Component] | str = MISSING
    body: list[Component] = MISSING
    footer: list[Component] = MISSING

    size: str = ComponentAPI.prop()
    fade: bool = ComponentAPI.prop()
    open: bool = ComponentAPI.prop("is_open")
    centered: bool = ComponentAPI.prop()
    keyboard: bool = ComponentAPI.prop()
    backdrop: bool | str = ComponentAPI.prop()
    scrollable: bool = ComponentAPI.prop()
    fullscreen: bool | str = ComponentAPI.prop()

    def build(self) -> list[Component]:
        """Builds the modal with the parts that were given."""
        elements = []
        if self.header is not MISSING:
            header_elem = [dbc.ModalTitle(self.header)] if isinstance(self.header, str) else self.flatten(self.header)
            elements.append(dbc.ModalHeader(header_elem))
        if self.body is not MISSING: elements.append(dbc.ModalBody(self.flatten(self.body)))
        if self.footer is not MISSING: elements.append(dbc.ModalFooter(self.flatten(self.footer)))
        elements, hidden = self.organize(elements)
        return self.serialize([self.builder(elements, **self.arguments())], hidden)