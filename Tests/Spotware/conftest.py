"""Shared fixtures of the Spotware tests: a `SpotwareAPI` with a scripted connection."""
import pytest

import Library.Market
import Library.Book
from Library.Spotware import SpotwareAPI
from Library.Spotware.Messages import ProtoMessage

class FakeClient:
    """A connection stub that only reports itself as connected."""

    def __init__(self):
        """Marks the connection as connected."""
        self.Connected = True

class FakeSpotwareAPI(SpotwareAPI):
    """A `SpotwareAPI` that sends no network traffic: it records each request and answers from a scripted queue."""

    def __init__(self, account_id: int = 123, **kwargs):
        """Builds the API with test credentials, a fake connection and the ready flag set."""
        kwargs.setdefault("client_id", "test_client")
        kwargs.setdefault("client_secret", "test_secret")
        kwargs.setdefault("access_token", "test_token")
        kwargs.setdefault("account_id", account_id)
        kwargs.setdefault("environment", "demo")
        super().__init__(**kwargs)
        self._responses_: list = []
        self._sent_: list = []
        self._connection_ = FakeClient()
        self._ready_.set()

    def _connect_(self, **kwargs):
        """Skips the network connection."""
        pass

    def _send_(self, request, timeout=None):
        """Records the request and returns the next scripted response, calling it with the request and the API when it is callable.

        Args:
            request: The request message.
            timeout: Unused.

        Returns:
            The scripted response, or `None` when none is left.
        """
        self._sent_.append(request)
        if not self._responses_: return None
        response = self._responses_.pop(0)
        return response(request, self) if callable(response) else response

    def _disconnect_(self):
        """Drops the fake connection and clears the subscribers."""
        self._connection_ = None
        self._subscribers_.clear()

    def push(self, payload):
        """Delivers a payload to the API as if the server had sent it.

        Args:
            payload: The protobuf message to deliver.
        """
        message = ProtoMessage()
        message.payloadType = payload.payloadType
        message.payload = payload.SerializeToString()
        self._on_message_(self._connection_, message)

    def connected(self) -> bool:
        """Reports the API as connected."""
        return True

    def disconnected(self) -> bool:
        """Reports the API as not disconnected."""
        return False

@pytest.fixture
def spotware():
    """Yields a `FakeSpotwareAPI` and disconnects it afterward."""
    api = FakeSpotwareAPI()
    yield api
    api.disconnect()