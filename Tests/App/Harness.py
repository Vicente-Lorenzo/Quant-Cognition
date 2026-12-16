"""A minimal V2 app for the App tests: `HarnessAppAPI` registers a few pages, one parametric and one redirected, and `build` returns it."""
from dash import html

from Library.App.V2 import AppAPI, PageAPI

class HarnessPageAPI(PageAPI):
    """A page with one empty content block."""

    def content(self) -> list:
        """Returns the page's content block."""
        return [html.Div("content", className="harness-content")]

class HarnessAppAPI(AppAPI):
    """An app with the pages `/alpha`, `/alpha/:uid`, `/beta` and `/gamma` (which redirects to `/alpha`), without authentication."""

    def __init__(self, **kwargs) -> None:
        """
        Builds the app on a fixed identity.

        Args:
            **kwargs: Forwarded to `AppAPI`.
        """
        super().__init__(name="Harness", title="Harness", team="Team", contact="team@harness.test", host="127.0.0.1", port=8099, motto=["Keep going"], auth=None, **kwargs)

    def pages(self) -> None:
        """Registers the four pages."""
        self.link(HarnessPageAPI(app=self, path="/alpha", button="Alpha", icon="bi bi-a-circle"))
        self.link(HarnessPageAPI(app=self, path="/alpha/:uid", button="Alpha Detail", parametric=True))
        self.link(HarnessPageAPI(app=self, path="/beta", button="Beta", icon="bi bi-b-circle"))
        self.link(HarnessPageAPI(app=self, path="/gamma", button="Gamma", redirect="/alpha"))

def build() -> HarnessAppAPI:
    """Returns a new harness app."""
    return HarnessAppAPI()