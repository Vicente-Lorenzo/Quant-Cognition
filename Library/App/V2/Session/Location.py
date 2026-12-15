"""The navigation history of a tab: `LocationAPI`."""
from dataclasses import dataclass, field

from Library.App.V2.Session.State import StateAPI

@dataclass(kw_only=True)
class LocationAPI(StateAPI):
    """A tab's visited paths, oldest first; `cursor` points at the current one, with the forward pages after it."""

    history: list[str] = field(default_factory=list)
    cursor: int = field(default=-1)

    def current(self) -> str | None:
        """Returns the current path, or None while the history is empty."""
        if 0 <= self.cursor < len(self.history):
            return self.history[self.cursor]
        return None

    def register(self, *, path: str) -> None:
        """
        Adds a visited path and makes it current; does nothing when it already is.

        Args:
            path: The path.
        """
        if self.cursor == -1:
            self.history = [path]
            self.cursor = 0
            return
        if self.current() == path:
            return
        if self.cursor < len(self.history) - 1:
            self.history = self.history[: self.cursor + 1]
        self.history.append(path)
        self.cursor = len(self.history) - 1

    def backward(self, *, step: bool = False) -> str | None:
        """
        Finds the previous path.

        Args:
            step: Whether to make it the current one, rather than only look at it.

        Returns:
            The path, or None at the start of the history.
        """
        if self.cursor <= 0:
            return None
        if not step:
            return self.history[self.cursor - 1]
        self.cursor -= 1
        return self.history[self.cursor]

    def forward(self, *, step: bool = False) -> str | None:
        """
        Finds the next path, left by going back.

        Args:
            step: Whether to make it the current one, rather than only look at it.

        Returns:
            The path, or None at the end of the history.
        """
        if self.cursor < 0 or self.cursor >= len(self.history) - 1:
            return None
        if not step:
            return self.history[self.cursor + 1]
        self.cursor += 1
        return self.history[self.cursor]