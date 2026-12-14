"""Full-page layouts for the V1 app: `LayoutAPI`, the abstract base, and `DefaultLayoutAPI`, the image-and-text page used for the not-found, maintenance and development screens."""
from dash import html
from abc import ABC, abstractmethod

from Library.App.V1.Component import Component, parse_classname

class LayoutAPI(Component, ABC):
    """A whole-page layout: a Dash component whose content comes from `build`."""

    @abstractmethod
    def build(self) -> Component:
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
    """A centered image above a title, a description and a line of details."""

    def __init__(self, *,
                 image: str = None,
                 title: str = None,
                 description: str = None,
                 details: str = None,
                 classname: str = None) -> None:
        """
        Args:
            image: The image URL, shown with the title as its alt text.
            title: The heading.
            description: The main paragraph.
            details: The secondary paragraph.
            classname: Extra CSS classes added to the base `layout` class.
        """
        super().__init__()
        self._image_: str = image
        self._title_: str = title
        self._description_: str = description
        self._details_: str = details
        self._classname_: str = classname

    def build(self) -> Component:
        """Returns the image, title, description and details stacked in one `layout` container."""
        return html.Div([
            html.Img(src=self._image_, alt=self._title_, className="image"),
            html.H2(self._title_, className="title"),
            html.P(self._description_, className="description"),
            html.P(self._details_, className="details"),
        ], className=parse_classname(basename="layout", classname=self._classname_))