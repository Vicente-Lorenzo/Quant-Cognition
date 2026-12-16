"""Tests for `Script.Setup.Spotware`: extracting the authorization code from a redirect, and the one-shot loopback listener."""
import socket
import threading
import urllib.request

import pytest

from Script.Setup.Spotware import SignInCommandAPI

def _port_() -> int:
    """Returns a free loopback port."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]

def test_a_redirect_address_yields_its_code():
    """A redirect with a code yields it; a refusal raises `PermissionError` and an address without a code raises `ValueError`."""
    assert SignInCommandAPI._code_("http://127.0.0.1:8765/callback?code=abc&state=x") == "abc"
    with pytest.raises(PermissionError, match="access_denied"):
        SignInCommandAPI._code_("http://127.0.0.1:8765/callback?error=access_denied")
    with pytest.raises(ValueError, match="no code"):
        SignInCommandAPI._code_("http://127.0.0.1:8765/callback")

def test_the_loopback_listener_takes_one_redirect():
    """The listener returns the code of the one redirect it receives."""
    redirect = f"http://127.0.0.1:{_port_()}/callback"
    visit = threading.Timer(0.5, lambda: urllib.request.urlopen(f"{redirect}?code=xyz", timeout=5).read())
    visit.start()
    try: assert SignInCommandAPI._listen_(redirect, 10) == "xyz"
    finally: visit.join()

def test_the_loopback_listener_gives_up_after_its_timeout():
    """Without a redirect the listener raises `TimeoutError` at its timeout."""
    with pytest.raises(TimeoutError, match="No redirect"):
        SignInCommandAPI._listen_(f"http://127.0.0.1:{_port_()}/callback", 0.5)