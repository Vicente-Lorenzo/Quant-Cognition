"""An event kept in a trigger store: `TriggerAPI`, written to fire the callbacks that listen to it."""
from typing_extensions import Self
from dataclasses import dataclass

from Library.App.V2.Session.State import StateAPI

@dataclass(kw_only=True)
class TriggerAPI(StateAPI):
    """A payload whose every step also counts, so the counter tallies the firings."""

    def trigger(self) -> Self:
        """Steps the index and adds one to the counter."""
        super().trigger()
        self.increment()
        return self