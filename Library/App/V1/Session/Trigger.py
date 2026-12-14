"""An event kept in a trigger store: `TriggerAPI`, written to fire the callbacks that listen to it."""
from typing_extensions import Self
from dataclasses import dataclass

from Library.App.V1.Session.Storage import StorageAPI

@dataclass(kw_only=True)
class TriggerAPI(StorageAPI):
    """An event with no data of its own; its counter is the number of times it fired."""

    def trigger(self) -> Self:
        """Steps the index and counts the event."""
        super().trigger()
        self.increment()
        return self