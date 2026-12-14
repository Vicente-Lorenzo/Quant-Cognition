"""The base of every typed browser-store payload: `StorageAPI`.

It shares its name with the store component `Library.App.V1.Component.StorageAPI`, which is the one the package exports.
"""
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI

@dataclass(kw_only=True)
class StorageAPI(DataclassAPI):
    """
    A payload with an index, which changes the stored data so callbacks fire, and a counter out of a total.

    A callback reads one with `StorageAPI(**data)` and returns `.dict()`.
    """

    index: int = field(default=0, init=True, repr=True)
    counter: int = field(default=0, init=True, repr=True)
    total: int = field(default=0, init=True, repr=True)

    def trigger(self) -> Self:
        """Steps the index, so writing the payload back fires the callbacks listening to it."""
        self.index += 1
        return self

    def increment(self, value: int = 1) -> Self:
        """Adds to the counter."""
        self.counter += value
        return self

    def progress(self) -> float:
        """
        Returns the counter as a fraction of the total.

        Raises:
            ZeroDivisionError: The total is 0, its default.
        """
        return self.counter / self.total

    def reset(self) -> Self:
        """Sets the counter back to zero."""
        self.counter = 0
        return self