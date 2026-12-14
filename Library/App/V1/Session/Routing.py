"""A navigation request kept in the routing store: `RoutingAPI`, which `Routing.js` carries out in the browser."""
from typing import Union
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.App.V1.Session.Storage import StorageAPI

@dataclass(kw_only=True)
class RoutingAPI(StorageAPI):
    """Where to send the browser: `external` opens a new tab, `refresh` loads the address anew, neither stays in the app."""

    href: Union[str, None] = field(default=None, init=True, repr=True)
    refresh: bool = field(default=False, init=True, repr=True)
    external: bool = field(default=False, init=True, repr=True)
    replace: bool = field(default=False, init=True, repr=True)

    def redirect(self, href: str, *, refresh: bool = False, external: bool = False) -> Self:
        """
        Requests a navigation.

        Args:
            href: The address to open.
            refresh: Whether to load it anew rather than navigate inside the app.
            external: Whether to open it in a new tab.

        Returns:
            This request, to be written to the routing store.
        """
        # A stepped index changes the stored data, so asking for the same address twice still fires the callback
        self.trigger()
        self.href = href
        self.refresh = refresh
        self.external = external
        return self

    def clear(self) -> Self:
        """Resets the request to its defaults, keeping the index, and returns it."""
        self.href = None
        self.refresh = False
        self.external = False
        self.replace = False
        return self