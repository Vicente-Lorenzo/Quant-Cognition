"""Full-page layouts for the V2 app: `LayoutAPI`, the abstract base, and `DefaultLayoutAPI`, the icon-and-text screen used for the not-found, loading, maintenance, development and forbidden pages."""
from dash import html
from abc import ABC, abstractmethod

from Library.App.V2.Component.Component import Component, ContainerAPI, IconAPI, TextAPI

class LayoutAPI(ABC):
    """A whole-page layout: `build` returns its component tree."""

    @abstractmethod
    def build(self) -> list[Component]:
        """
        Returns the layout's component tree.

        Raises:
            NotImplementedError: Always on the base class.
        """
        raise NotImplementedError

    def __repr__(self) -> str:
        """Returns the representation of the built component tree."""
        return repr(self.build())

class DefaultLayoutAPI(LayoutAPI):
    """A centered icon above a title, a description and a line of details."""

    def __init__(self, *,
                 icon: str = None,
                 title: str = None,
                 description: str = None,
                 details: str = None,
                 classname: str = None) -> None:
        """
        Args:
            icon: The icon class.
            title: The heading.
            description: The main paragraph.
            details: The secondary paragraph.
            classname: Extra CSS classes added to the base `status` class.
        """
        self._icon_ = icon
        self._title_ = title
        self._description_ = description
        self._details_ = details
        self._classname_ = classname

    def build(self) -> list[Component]:
        """Builds the container with the parts that were given."""
        elements = []
        if self._icon_: elements.append(IconAPI(icon=self._icon_, classname="status-icon"))
        if self._title_: elements.append(TextAPI(text=self._title_, classname="status-title", builder=html.H2))
        if self._description_: elements.append(TextAPI(text=self._description_, classname="status-description", builder=html.P))
        if self._details_: elements.append(TextAPI(text=self._details_, classname="status-details", builder=html.P))
        return ContainerAPI(fluid=True, classname="status", stylename=self._classname_, elements=elements).build()