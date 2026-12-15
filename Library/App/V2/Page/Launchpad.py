"""
Launchpad pages of the V2 app: `LaunchpadAPI`, the tile grid of a page's children, `SectionPageAPI` for a section's own page and `LaunchpadPageAPI` for the root.

Tiles are drawn per visitor: a child the visitor's role may not open is shown locked.
"""
from dataclasses import dataclass

from dash import html

from Library.App.V2.Component.Component import ButtonAPI, ComponentAPI, ContainerAPI, IconAPI, TextAPI
from Library.App.V2.Page.Page import PageAPI

@dataclass(kw_only=True)
class LinkAPI:
    """A tile that opens another application in a new tab."""

    name: str
    url: str
    icon: str = None
    description: str = None

class LaunchpadAPI:
    """
    The tile grid of a page's children, for a page class to mix in.

    `_EXTERNAL_` adds the links of `AppAPI.apps()`, and `_MATRIX_` fixes the grid as (columns, rows).
    """

    _EXTERNAL_ = False
    _MATRIX_: tuple = ()

    @classmethod
    def _matrix_(cls) -> dict:
        """Returns the CSS grid style of `_MATRIX_`, empty when it is not set."""
        if not cls._MATRIX_: return {}
        columns, rows = (list(cls._MATRIX_) + [None])[:2]
        style = {"gridTemplateColumns": f"repeat({columns}, minmax(0, 1fr))"} if columns else {}
        if rows: style["gridTemplateRows"] = f"repeat({rows}, minmax(0, 1fr))"
        return style

    def _launchpad_(self, role=None) -> ContainerAPI:
        """
        Builds the grid of tiles.

        Args:
            role: The visitor's role, which locks the tiles it may not open; None locks nothing.
        """
        tiles = [self._tile_(child, role) for child in self.children if child.button and not child._parametric_]
        if self._EXTERNAL_: tiles.extend(self._link_(link) for link in self.app.apps())
        heading = TextAPI(text=self.button, classname="app-launchpad-title", builder=html.H1)
        grid = ContainerAPI(builder=html.Div, classname="app-launchpad-grid", style=self._matrix_(), elements=tiles) if tiles else TextAPI(text="No applications registered", classname="app-launchpad-empty")
        return ContainerAPI(fluid=True, classname="app-launchpad", elements=[heading, grid])

    def _tile_(self, page: PageAPI, role) -> ButtonAPI:
        """
        Builds the tile of a child page.

        Args:
            page: The child page.
            role: The visitor's role; None locks nothing.
        """
        locked = role is not None and not role.grants(self.app._required_(page))
        label = [IconAPI(icon=page.icon or "bi bi-app", classname="app-tile-icon"), TextAPI(text=page.button, classname="app-tile-name")]
        if page.description: label.append(TextAPI(text=page.description, classname="app-tile-desc"))
        if locked:
            label.insert(0, IconAPI(icon="bi bi-lock-fill", classname="app-tile-lock"))
            return ButtonAPI(background="link", classname="app-tile app-tile-locked", disabled=True, label=label)
        return ButtonAPI(href=self.app.destination(page), background="link", classname="app-tile", label=label)

    @staticmethod
    def _link_(link: LinkAPI) -> ButtonAPI:
        """
        Builds the tile of an external application.

        Args:
            link: The application.
        """
        label = [IconAPI(icon="bi bi-box-arrow-up-right", classname="app-tile-badge"), IconAPI(icon=link.icon or "bi bi-app", classname="app-tile-icon"), TextAPI(text=link.name, classname="app-tile-name")]
        if link.description: label.append(TextAPI(text=link.description, classname="app-tile-desc"))
        return ButtonAPI(href=link.url, external=True, background="link", classname="app-tile", label=label)

class SectionPageAPI(LaunchpadAPI, PageAPI):
    """A page that shows its children as a launchpad."""

    def personalize(self, role) -> list:
        """
        Builds the tiles for the visitor's role.

        Args:
            role: The visitor's role.
        """
        return ComponentAPI.flatten([*self.normalize(self._launchpad_(role)), *self.__init_hidden_layout__()])

    def content(self) -> ContainerAPI:
        """Builds the tiles for no particular visitor, so every child is open."""
        return self._launchpad_(None)

class LaunchpadPageAPI(SectionPageAPI):
    """The root page of the app: the launchpad of its sections and of the external applications."""

    _EXTERNAL_ = True

    def __init__(self, *, app) -> None:
        """
        Args:
            app: The app.
        """
        super().__init__(app=app, path="/", button="Launchpad", icon="bi bi-grid-3x3-gap", add_backward_parent=False, add_current_parent=False, add_current_children=True, add_forward_parent=False, add_forward_children=False)