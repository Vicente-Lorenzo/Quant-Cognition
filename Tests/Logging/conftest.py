import io
import time
import logging
import threading

import pytest

from Library.Logging import LoggingAPI, LoggerAPI, VerboseLevel

@pytest.fixture(autouse=True)
def isolate(tmp_path):
    registry = list(LoggerAPI.Registry)
    sinks = [(sink, sink._level_, sink._default_, sink._enabled_, sink._locked_) for sink in registry]
    tags, head = LoggingAPI._shared_tags_, LoggingAPI._shared_head_
    depth = LoggingAPI._depth_
    shape = (LoggingAPI.file._volume_, LoggingAPI.file._name_, LoggingAPI.file._extension_, LoggingAPI.file._size_, LoggingAPI.file._count_, LoggingAPI.file._days_, LoggingAPI.file._distinct_)
    forced = LoggingAPI.console._forced_
    root = list(logging.getLogger().handlers)
    level = logging.getLogger().level
    for sink in registry: sink.unlock()
    LoggingAPI.file.close()
    LoggingAPI.file.set_path(tmp_path)
    LoggingAPI.file.set_name("Test")
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    LoggingAPI.clear_shared_tags()
    LoggingAPI._depth_ = 0
    yield
    for sink in registry: sink.unlock()
    LoggingAPI.file.close()
    for sink, sink_level, sink_default, sink_enabled, sink_locked in sinks:
        sink._level_, sink._default_, sink._enabled_, sink._locked_, sink._failed_ = sink_level, sink_default, sink_enabled, sink_locked, False
    LoggerAPI.Registry[:] = registry
    LoggerAPI.refresh()
    LoggingAPI.file._volume_, LoggingAPI.file._name_, LoggingAPI.file._extension_, LoggingAPI.file._size_, LoggingAPI.file._count_, LoggingAPI.file._days_, LoggingAPI.file._distinct_ = shape
    LoggingAPI.console._forced_ = forced
    LoggingAPI._shared_tags_, LoggingAPI._shared_head_ = tags, head
    LoggingAPI._depth_ = depth
    logging.getLogger().handlers[:] = root
    logging.getLogger().setLevel(level)

@pytest.fixture
def lines(tmp_path):
    def read():
        LoggingAPI.file.flush()
        path = LoggingAPI.file.Path
        if not path.exists(): return []
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    return read

@pytest.fixture
def diagnostics(monkeypatch):
    """Captures the diagnostics the logging system writes to the original standard error."""
    class StreamAPI:

        def __init__(self):
            self.lines = []

        def write(self, text):
            self.lines.extend(line for line in text.splitlines() if line)

        def flush(self):
            pass

        def matching(self, needle: str) -> list:
            return [line for line in self.lines if needle in line]
    stream = StreamAPI()
    monkeypatch.setattr("sys.__stderr__", stream)
    return stream

@pytest.fixture
def eventually():
    """Polls a condition until it holds or a timeout passes, returning its last answer."""
    def poll(condition, timeout: float = 5.0, step: float = 0.01) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition(): return True
            time.sleep(step)
        return bool(condition())
    return poll

class HandleAPI:
    """An in-memory filesystem-like store: records objects, writes per key, history, folders and removals, and can fail or delay."""

    def __init__(self):
        self.objects = {}
        self.writes = {}
        self.history = []
        self.folders = []
        self.removed = []
        self.exists_calls = 0
        self.failing = False
        self.delay = 0.0
        self.lock = threading.Lock()

    def _check_(self):
        if self.delay: time.sleep(self.delay)
        if self.failing: raise ConnectionError("Store unreachable")

    def exists(self, path):
        self._check_()
        self.exists_calls += 1
        return path in self.folders

    def makedirs(self, path):
        self._check_()
        self.folders.append(path)

    def open(self, path, mode):
        self._check_()
        handle = self

        class WriterAPI(io.BytesIO):

            def close(self):
                with handle.lock:
                    handle.objects[path] = self.getvalue()
                    handle.writes[path] = handle.writes.get(path, 0) + 1
                    handle.history.append(path)
                super().close()
        return WriterAPI()

    def listdir(self, path):
        self._check_()
        return [{"name": key} for key in list(self.objects) if key.startswith(f"{path}/")]

    def remove(self, path):
        self._check_()
        self.objects.pop(path, None)
        self.removed.append(path)

    def text(self, key) -> str:
        return self.objects[key].decode("utf-8")

@pytest.fixture
def handle():
    return HandleAPI()

class RecorderAPI(LoggerAPI):

    Name = "Recorder"

    def __init__(self, level=VerboseLevel.Debug):
        super().__init__(level=level)
        self.written = []
        self.formatted = []

    def _format_(self, level, moment, head, tail, message):
        line = f"{moment} - {head}{level.name} - {tail}{message}"
        self.formatted.append((level, moment, head, tail, message))
        return line

    def _write_(self, line):
        self.written.append(line)

    def matching(self, needle: str) -> list:
        return [line for line in self.written if needle in line]

@pytest.fixture
def recorder():
    sink = RecorderAPI()
    LoggerAPI.refresh()
    yield sink
    if sink in LoggerAPI.Registry: LoggerAPI.Registry.remove(sink)
    LoggerAPI.refresh()