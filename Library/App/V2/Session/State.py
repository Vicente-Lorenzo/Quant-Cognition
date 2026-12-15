"""The base of every typed browser-store payload: `StateAPI`."""
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI

@dataclass(kw_only=True)
class StateAPI(DataclassAPI):
    """
    A payload with an index, which changes the stored data so callbacks fire, and a counter out of a total.

    A callback reads one with `StateAPI(**data)` and returns `.dict()`.
    """

    index: int = field(default=0)
    counter: int = field(default=0)
    total: int = field(default=0)

    def trigger(self) -> Self:
        """Steps the index, so writing the payload back fires the callbacks listening to it."""
        self.index += 1
        return self

    def increment(self, value: int = 1) -> Self:
        """Adds to the counter."""
        self.counter += value
        return self

    def progress(self) -> float:
        """Returns the counter as a fraction of the total, or 0.0 while the total is 0."""
        return self.counter / self.total if self.total else 0.0

    def reset(self) -> Self:
        """Sets the counter back to zero."""
        self.counter = 0
        return self