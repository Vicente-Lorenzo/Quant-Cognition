import sys
import types
import threading
from unittest.mock import patch

import pytest

from Library.Utility.Remote import RemoteAPI
from Library.Utility.Runtime import find_host_port
from Library.Utility.Typing import MISSING

def _zmq_() -> bool:
    try:
        import zmq
        zmq.Context.instance()
        return True
    except Exception:
        return False

live = pytest.mark.skipif(not _zmq_(), reason="ZeroMQ cannot open a context")

class _EchoAPI_(RemoteAPI):

    def _dispatch_(self, name: str, args: list, kwargs: dict) -> bytes:
        import json
        return json.dumps([name, args, kwargs]).encode()

def _serve_(token) -> int:
    port = find_host_port(host="127.0.0.1", port_min=20000, timeout=0.5)
    threading.Thread(target=lambda: _EchoAPI_().serve(port=port, token=token), daemon=True).start()
    return port

def test_the_right_token_is_authorized(records):
    RemoteAPI._authorize_({"token": "Secret·Token"}, "Secret·Token")
    RemoteAPI._authorize_({"token": None}, MISSING)
    RemoteAPI._authorize_({}, MISSING)

@pytest.mark.parametrize("envelope", [{"token": "Secret·Tokem"}, {"token": "Secret"}, {"token": ""}, {"token": None}, {}])
def test_a_wrong_or_missing_token_is_refused(records, envelope):
    with pytest.raises(PermissionError, match="Invalid Token"):
        RemoteAPI._authorize_(envelope, "Secret·Token")

def test_the_token_is_compared_in_constant_time(records):
    with patch("hmac.compare_digest", return_value=True) as compare:
        RemoteAPI._authorize_({"token": "Secret"}, "Secret")
    compare.assert_called_once_with(b"Secret", b"Secret")

@live
def test_a_served_call_round_trips_with_the_right_token(records):
    import json
    port = _serve_("Secret")
    client = _EchoAPI_(host="127.0.0.1", port=port, token="Secret", timeout=5)
    try: assert json.loads(client.connect()._request_("echo", 1, key="value")) == ["echo", [1], {"key": "value"}]
    finally: client.disconnect()

@live
@pytest.mark.parametrize("token", ["Secret·Tokem", "", MISSING])
def test_a_server_refuses_a_wrong_or_missing_token(records, token):
    port = _serve_("Secret·Token")
    client = _EchoAPI_(host="127.0.0.1", port=port, token=token, timeout=5)
    try:
        with pytest.raises(RuntimeError, match="Invalid Token"):
            client.connect()
    finally: client.disconnect()

class _Stop_(Exception):
    pass

def _fake_(bound: list) -> types.ModuleType:
    class Socket:

        def bind(self, address):
            bound.append(address)

        def recv(self, copy=True):
            raise _Stop_()

        def close(self):
            pass
    class Context:

        @staticmethod
        def instance():
            return Context()

        def socket(self, kind):
            return Socket()
    fake = types.ModuleType("zmq")
    fake.Context = Context
    fake.REP = 4
    return fake

@pytest.mark.parametrize("bind, address", [(MISSING, "tcp://127.0.0.1:20001"), ("0.0.0.0", "tcp://0.0.0.0:20001")])
def test_a_server_binds_to_localhost_unless_told_otherwise(records, monkeypatch, bind, address):
    bound: list = []
    monkeypatch.setitem(sys.modules, "zmq", _fake_(bound))
    server = _EchoAPI_()
    with pytest.raises(_Stop_):
        if bind is MISSING: server.serve(port=20001)
        else: server.serve(port=20001, bind=bind)
    assert bound == [address]