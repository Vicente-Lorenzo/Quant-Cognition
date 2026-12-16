"""Tests for V1 page store logging."""
from types import SimpleNamespace

from Library.App.V1 import PageAPI
from Tests.App.V1.Harness import RecorderAPI

class CounterAPI:
    """Counts increments, standing in for a clean injection."""

    def __init__(self) -> None:
        """Starts the count at zero."""
        self.index = 0

    def increment(self, client: str = None) -> None:
        """Counts one emptied store, whichever browser emptied it."""
        self.index += 1

def stub() -> SimpleNamespace:
    """A page-like object with a recording logger and the injector counters."""
    injector = SimpleNamespace(on_clean_memory=CounterAPI(), on_clean_session=CounterAPI(), on_clean_local=CounterAPI())
    return SimpleNamespace(_log_=RecorderAPI(), app=SimpleNamespace(_injector_=injector, notify=SimpleNamespace(client=lambda: None)))

class TestStorageLogging:
    """Page stores log keys only, at Debug."""

    def test_values_never_reach_the_log(self):
        """Each of the three stores logs its keys at Debug, never a value and nothing at Info."""
        page = stub()
        for callback in (PageAPI._page_async_update_memory_callback_, PageAPI._page_async_update_session_callback_, PageAPI._page_async_update_local_callback_):
            callback(page, {"secret": "value"})
        assert page._log_.at("Info") == [] and "value" not in page._log_.text()
        assert page._log_.at("Debug") == ["Page Memory Storage: Updated (secret)", "Page Session Storage: Updated (secret)", "Page Local Storage: Updated (secret)"]

    def test_empty_store_counts_the_clean(self):
        """An emptied store counts as one completed clean and logs `Empty`."""
        page = stub()
        PageAPI._page_async_update_memory_callback_(page, {})
        assert page.app._injector_.on_clean_memory.index == 1 and page._log_.at("Debug") == ["Page Memory Storage: Empty"]