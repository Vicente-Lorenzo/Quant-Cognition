import io
import sys
import json
import types

import pytest

import Library.Logging
import Library.Utility.Path as paths
import Library.Utility.Runtime as runtime

class _RecorderAPI_:

    def __init__(self, records: list) -> None:
        self._records_ = records

    def _record_(self, level: str, message) -> None:
        self._records_.append((level, message() if callable(message) else message))

    def debug(self, message) -> None: self._record_("Debug", message)

    def info(self, message) -> None: self._record_("Info", message)

    def warning(self, message) -> None: self._record_("Warning", message)

    def error(self, message) -> None: self._record_("Error", message)

    def failure(self, message) -> None: self._record_("Failure", message)

    def critical(self, message) -> None: self._record_("Critical", message)

class _ServersAPI_:

    def __init__(self) -> None:
        self.servers: list[dict] = []
        self.answers: dict = {}
        self.requests: list = []
        self.timeouts: list = []
        self.handlers: list = []

    def open(self, request, timeout):
        self.requests.append(request)
        self.timeouts.append(timeout)
        answer = self.answers[request.full_url]
        if isinstance(answer, Exception): raise answer
        return io.BytesIO(json.dumps(answer).encode())

    def build(self, *handlers):
        self.handlers.extend(handlers)
        return self

@pytest.fixture
def records(monkeypatch):
    found: list = []
    monkeypatch.setattr(Library.Logging, "LoggingAPI", lambda *args, **kwargs: _RecorderAPI_(found))
    return found

@pytest.fixture
def notebook(monkeypatch):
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
    fake = _ServersAPI_()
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
    paths._writable_.cache_clear()
    yield
    paths._writable_.cache_clear()