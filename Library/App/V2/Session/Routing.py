"""A navigation request: `RoutingAPI`, the address to open and how to open it."""
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.App.V2.Session.State import StateAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class RoutingAPI(StateAPI):
    """Where to send the browser: `external` opens a new tab, `refresh` loads the address anew, `replace` overwrites the current history entry, none of them navigates inside the app."""

    href: str | None = field(default=MISSING)
    refresh: bool = field(default=False)
    external: bool = field(default=False)
    replace: bool = field(default=False)

    def redirect(self, href: str, *, refresh: bool = False, external: bool = False, replace: bool = False) -> Self:
        """
        Requests a navigation.

        Args:
            href: The address to open.
            refresh: Whether to load it anew rather than navigate inside the app.
            external: Whether to open it in a new tab.
            replace: Whether to replace the current history entry rather than add one.

        Returns:
            This request, to be written to the routing store.
        """
        self.trigger()
        self.href = href
        self.refresh = refresh
        self.external = external
        self.replace = replace
        return self

    def clear(self) -> Self:
        """Resets the request to its defaults, keeping the index, and returns it."""
        self.href = MISSING
        self.refresh = False
        self.external = False
        self.replace = False
        return self