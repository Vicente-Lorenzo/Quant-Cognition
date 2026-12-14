"""Shared fixtures for the Utility tests: a log recorder, a fake notebook kernel, a fake Jupyter server and a clean writability probe.

`_RecorderAPI_` stands in for the logger so tests can assert on what was logged; `_ServersAPI_` stands in for both the
list of running Jupyter servers and the HTTP opener that queries them, so notebook-name resolution runs without a server.
"""
import io
import sys
import json
import types

import pytest

import Library.Logging
import Library.Utility.Path as paths
import Library.Utility.Runtime as runtime

class _RecorderAPI_:
    """A logger stand-in that appends every message, rendered, to a shared list as `(level, text)` pairs."""

    def __init__(self, records: list) -> None:
        """
        Args:
            records: The list every recorded message is appended to.
        """
        self._records_ = records

    def _record_(self, level: str, message) -> None:
        """Appends one message, calling it first when it is a lazy lambda."""
        self._records_.append((level, message() if callable(message) else message))

    def debug(self, message) -> None:
        """Records a Debug message."""
        self._record_("Debug", message)

    def info(self, message) -> None:
        """Records an Info message."""
        self._record_("Info", message)

    def warning(self, message) -> None:
        """Records a Warning message."""
        self._record_("Warning", message)

    def error(self, message) -> None:
        """Records an Error message."""
        self._record_("Error", message)

    def failure(self, message) -> None:
        """Records a Failure message."""
        self._record_("Failure", message)

    def critical(self, message) -> None:
        """Records a Critical message."""
        self._record_("Critical", message)

class _ServersAPI_:
    """A fake Jupyter server list and HTTP opener: serves canned JSON per URL and records every request it receives."""

    def __init__(self) -> None:
        """Starts with no servers, no answers and nothing recorded."""
        self.servers: list[dict] = []
        self.answers: dict = {}
        self.requests: list = []
        self.timeouts: list = []
        self.handlers: list = []

    def open(self, request, timeout):
        """Records the request and its timeout, then answers with the canned JSON for its URL.

        Raises:
            Exception: The canned answer itself, when the test stored an exception for that URL.
        """
        self.requests.append(request)
        self.timeouts.append(timeout)
        answer = self.answers[request.full_url]
        if isinstance(answer, Exception): raise answer
        return io.BytesIO(json.dumps(answer).encode())

    def build(self, *handlers):
        """Stands in for `urllib.request.build_opener`: records the handlers and returns itself as the opener."""
        self.handlers.extend(handlers)
        return self

@pytest.fixture
def records(monkeypatch):
    """Replaces the logger factory with a recorder and returns the list of `(level, text)` pairs it fills."""
    found: list = []
    monkeypatch.setattr(Library.Logging, "LoggingAPI", lambda *args, **kwargs: _RecorderAPI_(found))
    return found

@pytest.fixture
def notebook(monkeypatch):
    """Simulates a notebook kernel with no name resolver available and yields its user namespace.

    Every resolver starts empty: no session variable, no environment name and no importable `ipykernel`, so each test
    enables only the resolver it is about. The notebook-name cache is cleared on both sides so no result leaks between tests.
    """
    namespace: dict = {}
    monkeypatch.setattr(runtime, "is_notebook", lambda: True)
    monkeypatch.setattr(paths, "is_notebook", lambda: True)
    monkeypatch.setattr(runtime, "find_ipython", lambda: types.SimpleNamespace(user_ns=namespace))
    monkeypatch.delenv("JPY_SESSION_NAME", raising=False)
    monkeypatch.setitem(sys.modules, "ipykernel", None)
    runtime.find_notebook.cache_clear()
    yield namespace
    runtime.find_notebook.cache_clear()

@pytest.fixture
def server(notebook, monkeypatch):
    """Adds a fake kernel `k1` and a fake Jupyter server list to the notebook, and returns the `_ServersAPI_` behind them."""
    fake = _ServersAPI_()
    # The kernel id is read from the connection file name, so `k1` is the kernel a session must own to match
    kernel = types.ModuleType("ipykernel")
    kernel.get_connection_file = lambda: "/run/jupyter/kernel-k1.json"
    serverapp = types.ModuleType("jupyter_server.serverapp")
    serverapp.list_running_servers = lambda: iter(fake.servers)
    monkeypatch.setitem(sys.modules, "ipykernel", kernel)
    monkeypatch.setitem(sys.modules, "jupyter_server.serverapp", serverapp)
    monkeypatch.setattr("urllib.request.build_opener", fake.build)
    return fake

@pytest.fixture
def probe():
    """Clears the cached writability probe before and after the test, so a patched filesystem is probed afresh."""
    paths._writable_.cache_clear()
    yield
    paths._writable_.cache_clear()