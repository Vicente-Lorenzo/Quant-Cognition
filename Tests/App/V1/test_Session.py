"""Tests for the V1 session stores."""
from dataclasses import dataclass, field

from Library.App.V1.Session import StorageAPI, RoutingAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class DraftAPI(StorageAPI):
    """A store with a field left at `MISSING` until set."""

    note: str = field(default=MISSING)

class TestStorage:
    """Store payloads: a partial update never writes the `MISSING` sentinel, and a request survives a round trip."""

    def test_missing_fields_are_left_out(self):
        """An unset field is absent from the dict and appears once it is set."""
        draft = DraftAPI()
        assert "note" not in draft.dict()
        draft.note = "Kept"
        assert draft.dict()["note"] == "Kept"

    def test_values_are_never_the_sentinel(self):
        """A default payload's dict holds no `MISSING` value."""
        assert all(value is not MISSING for value in RoutingAPI().dict().values())

    def test_routing_redirect_round_trips(self):
        """A redirect read back from a stored dict keeps its address and steps the index."""
        routing = RoutingAPI(**RoutingAPI().dict()).redirect(href="/next/", external=False)
        assert routing.dict()["href"] == "/next/" and routing.index == 1

    def test_progress_without_a_total_is_zero(self):
        """The progress is the counted share of the total, and 0 while no total is set."""
        assert StorageAPI().increment().progress() == 0.0
        assert StorageAPI(counter=1, total=4).progress() == 0.25