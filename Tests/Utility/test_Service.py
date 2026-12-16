"""Tests for `Library.Utility.Service`: idempotent connection with its guard, the context manager, and the fetch and execute wrappers."""
import pytest

from Library.Utility.Service import ServiceAPI

# Every test records the log instead of writing it
pytestmark = pytest.mark.usefixtures("records")

class DummyServiceAPI(ServiceAPI):
    """A service whose connection is a flag, counting how often it really connected."""

    def __init__(self):
        """Starts disconnected, with no connection made."""
        super().__init__()
        self.Open = False
        self.Starts = 0

    def _connect_(self, **kwargs):
        """Counts the connection and sets the flag."""
        self.Starts += 1
        self.Open = True

    def _disconnect_(self):
        """Clears the flag."""
        self.Open = False

    def connected(self):
        """Tells whether the flag is set."""
        return self.Open

    def disconnected(self):
        """Tells whether the flag is clear."""
        return not self.Open

def test_connect_is_idempotent_and_guarded():
    """A second connect does not reconnect, and the guard holds exactly while connected."""
    service = DummyServiceAPI()
    service.connect()
    service.connect()
    assert service.Starts == 1 and service.guarded()
    service.disconnect()
    assert service.disconnected() and not service.guarded()

def test_the_context_manager_connects_and_disconnects():
    """Entering connects and leaving disconnects."""
    with DummyServiceAPI() as service:
        assert service.connected()
    assert service.disconnected()

def test_fetch_returns_the_timer_and_the_result():
    """A fetch connects, returns its result and a stopped timer."""
    service = DummyServiceAPI()
    clock, result = service._fetch_(lambda: "Rows")
    assert result == "Rows" and clock.delta() >= 0
    service.disconnect()

def test_execute_aborts_and_raises():
    """A failing write calls its abort once and re-raises the error."""
    service = DummyServiceAPI()
    aborted = []
    def broken():
        """Fails as a write would."""
        raise RuntimeError("Write Failed")
    with pytest.raises(RuntimeError):
        service._execute_(broken, abort=lambda: aborted.append(1))
    assert aborted == [1]
    service.disconnect()

def test_the_base_refuses_an_unimplemented_check():
    """A subclass that implements nothing raises on `connected()`."""
    class Bare(ServiceAPI):
        """A service implementing nothing."""
    with pytest.raises(NotImplementedError):
        Bare().connected()

def test_collecting_a_child_leaves_the_shared_connection_open():
    """A child that delegates to a parent is collected without closing the connection the parent and its other children share."""
    import gc
    parent = DummyServiceAPI()
    parent.connect()
    child = ServiceAPI(api=parent)
    assert child.connected()
    del child
    gc.collect()
    assert parent.connected()
    parent.disconnect()

def test_collecting_an_open_parent_closes_it_without_a_log_line(records):
    """The finalizer closes a connection left open and writes nothing, since it may run while a sink is locked."""
    closed = []
    service = DummyServiceAPI()
    service.Open = True
    service._disconnect_ = lambda: closed.append(True)
    records.clear()
    service.__del__()
    assert closed == [True] and len(records) == 0