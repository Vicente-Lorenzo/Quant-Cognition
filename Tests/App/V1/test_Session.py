"""Tests for the V1 session stores."""
from dataclasses import dataclass, field

from Library.App.V1.Session import StorageAPI, RoutingAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class DraftAPI(StorageAPI):
    """A store with a field left at `MISSING` until set."""

    note: str = field(default=MISSING)

class TestStorage:
    """A10: a partial store update never writes the `MISSING` sentinel."""

    def test_missing_fields_are_left_out(self):
        draft = DraftAPI()
        assert "note" not in draft.dict()
        draft.note = "Kept"
        assert draft.dict()["note"] == "Kept"

    def test_values_are_never_the_sentinel(self):
        assert all(value is not MISSING for value in RoutingAPI().dict().values())