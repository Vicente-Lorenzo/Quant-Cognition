"""Tests for `RemoteAPI`: the shared token every remote call must carry, a served call end to end, and the interface a server binds.

The tests marked `live` run a real ZeroMQ server on a loopback port and skip where ZeroMQ is unavailable.
"""
import sys
import types
import threading
from unittest.mock import patch

import pytest

from Library.Utility.Remote import RemoteAPI
from Library.Utility.Runtime import find_host_port
from Library.Utility.Typing import MISSING

def _zeromq_() -> bool:
    """Tells whether ZeroMQ is installed and can open a context on this machine."""
    try:
        import zmq
        zmq.Context.instance()
        return True
    except Exception:
        return False

live = pytest.mark.skipif(not _zeromq_(), reason="ZeroMQ cannot open a context here")

class _EchoAPI_(RemoteAPI):
    """A remote service that answers every call with the call itself, so a test sees exactly what reached the server."""

    def _dispatch_(self, name: str, args: list, kwargs: dict) -> bytes:
        """Returns the call's name and arguments as JSON."""
        import json
        return json.dumps([name, args, kwargs]).encode()

def _serve_(token) -> int:
    """Starts an echo server on a free loopback port, in a daemon thread that ends with the test process.

    Args:
        token: The token the server demands.

    Returns:
        The port it serves on.
    """
    port = find_host_port(host="127.0.0.1", port_min=20000, timeout=0.5)
    threading.Thread(target=lambda: _EchoAPI_().serve(port=port, token=token), daemon=True).start()
    return port

def test_the_right_token_is_authorized(records):
    """The matching token passes, a non-ASCII one included, and a server without a token accepts any envelope."""
    RemoteAPI._authorize_({"token": "Secret·Token"}, "Secret·Token")
    RemoteAPI._authorize_({"token": None}, MISSING)
    RemoteAPI._authorize_({}, MISSING)

@pytest.mark.parametrize("envelope", [{"token": "Secret·Tokem"}, {"token": "Secret"}, {"token": ""}, {"token": None}, {}])
def test_a_wrong_or_missing_token_is_refused(records, envelope):
    """A token one letter off, cut short, empty, None or absent raises PermissionError."""
    with pytest.raises(PermissionError, match="Invalid Token"):
        RemoteAPI._authorize_(envelope, "Secret·Token")

def test_the_token_is_compared_in_constant_time(records):
    """Tokens are compared as bytes by `hmac.compare_digest`, so response times reveal nothing about the secret."""
    with patch("hmac.compare_digest", return_value=True) as compare:
        RemoteAPI._authorize_({"token": "Secret"}, "Secret")
    compare.assert_called_once_with(b"Secret", b"Secret")

@live
def test_a_served_call_round_trips_with_the_right_token(records):
    """A client holding the token reaches the server, and its call name and arguments arrive unchanged."""
    import json
    port = _serve_("Secret")
    client = _EchoAPI_(host="127.0.0.1", port=port, token="Secret", timeout=5)
    try: assert json.loads(client.connect()._request_("echo", 1, key="value")) == ["echo", [1], {"key": "value"}]
    finally: client.disconnect()

@live
@pytest.mark.parametrize("token", ["Secret·Tokem", "", MISSING])
def test_a_server_refuses_a_wrong_or_missing_token(records, token):
    """A client with a wrong, empty or no token is refused as soon as it connects, with the server's reason."""
    port = _serve_("Secret·Token")
    client = _EchoAPI_(host="127.0.0.1", port=port, token=token, timeout=5)
    try:
        with pytest.raises(RuntimeError, match="Invalid Token"):
            client.connect()
    finally: client.disconnect()

class _Stop_(Exception):
    """Raised by the fake socket to leave the endless serving loop."""
    pass

def _fake_(bound: list) -> types.ModuleType:
    """Builds a stand-in `zmq` module whose sockets only record the address they bind.

    Args:
        bound: The list every bound address is appended to.

    Returns:
        The module, holding only the names `serve` uses.
    """
    class Socket:
        """A socket that records its address and raises `_Stop_` on the first receive, so `serve` returns right after binding."""

        def bind(self, address):
            """Records the address instead of opening a port."""
            bound.append(address)

        def recv(self, copy=True):
            """Ends the serving loop in place of waiting for a request."""
            raise _Stop_()

        def close(self):
            """Does nothing: there is no real socket to close."""
            pass
    class Context:
        """The fake ZeroMQ context that hands out the fake sockets."""

        @staticmethod
        def instance():
            """Returns a context, as `zmq.Context.instance()` does."""
            return Context()

        def socket(self, kind):
            """Returns a fake socket, whatever kind is asked for."""
            return Socket()
    fake = types.ModuleType("zmq")
    fake.Context = Context
    # The value of the real `zmq.REP` constant
    fake.REP = 4
    return fake

@pytest.mark.parametrize("bind, address", [(MISSING, "tcp://127.0.0.1:20001"), ("0.0.0.0", "tcp://0.0.0.0:20001")])
def test_a_server_binds_to_localhost_unless_told_otherwise(records, monkeypatch, bind, address):
    """A server is reachable from this machine only by default, and from the network only when `bind` asks for it."""
    bound: list = []
    monkeypatch.setitem(sys.modules, "zmq", _fake_(bound))
    server = _EchoAPI_()
    with pytest.raises(_Stop_):
        # Leaving `bind` out of the call is what exercises its default
        if bind is MISSING: server.serve(port=20001)
        else: server.serve(port=20001, bind=bind)
    assert bound == [address]

class _BrokenAPI_(RemoteAPI):
    """A remote service whose every stream fails to start."""

    def _publish_(self, name: str, args: list, kwargs: dict):
        """Fails as a stream with bad arguments would, before it yields anything."""
        raise ValueError("Unknown Stream")

class _PublisherAPI_:
    """An XPUB socket stand-in that records whether it was closed."""

    def __init__(self) -> None:
        """Starts open."""
        self.closed = False

    def close(self) -> None:
        """Records the close."""
        self.closed = True

def test_a_stream_that_fails_to_start_is_logged_and_its_socket_closed(records):
    """A failing `_publish_` never escapes the stream thread: it is logged as a failure and the stream's socket is closed."""
    publisher = _PublisherAPI_()
    _BrokenAPI_()._broadcast_(publisher, {"call": "Ticks", "args": [], "kwargs": {}, "stream": None})
    assert publisher.closed
    assert ("Failure", "Stream Operation: Failed · Unknown Stream") in records