"""The navigation history kept in the location store: `LocationAPI`."""
from dataclasses import dataclass, field

from Library.App.V1.Session.Storage import StorageAPI

@dataclass(kw_only=True)
class LocationAPI(StorageAPI):
    """
    A tab's visited endpoints, oldest first; `index` points at the current one, with the forward pages after it.

    `moved` is set while a back or forward step is already in the history but the browser has not arrived yet.
    """

    history: list[str] = field(default_factory=list, init=True, repr=True)
    moved: bool = field(default=False, init=True, repr=True)

    def current(self) -> str | None:
        """Returns the current endpoint, or None while the history is empty."""
        if 0 <= self.index < len(self.history):
            return self.history[self.index]
        return None

    def register(self, *, path: str) -> None:
        """
        Adds a visited endpoint and makes it current; does nothing when it already is.

        Args:
            path: The endpoint.
        """
        if self.index == -1:
            self.history = [path]
            self.index = 0
            return
        if self.current() == path:
            return
        # As in a browser, a new visit after going back drops the forward pages
        if self.index < len(self.history) - 1:
            self.history = self.history[: self.index + 1]
        self.history.append(path)
        self.index = len(self.history) - 1

    def backward(self, *, step: bool = False) -> str | None:
        """
        Finds the previous endpoint.

        Args:
            step: Whether to make it the current one, rather than only look at it.

        Returns:
            The endpoint, or None at the start of the history.
        """
        if self.index <= 0:
            return None
        if not step:
            return self.history[self.index - 1]
        self.index -= 1
        return self.history[self.index]

    def forward(self, *, step: bool = False) -> str | None:
        """
        Finds the next endpoint, left by going back.

        Args:
            step: Whether to make it the current one, rather than only look at it.

        Returns:
            The endpoint, or None at the end of the history.
        """
        if self.index < 0 or self.index >= len(self.history) - 1:
            return None
        if not step:
            return self.history[self.index + 1]
        self.index += 1
        return self.history[self.index]