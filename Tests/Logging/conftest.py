"""Shared fixtures for the logging tests: process-wide sink isolation, log readers, a stderr capture and in-memory fakes.

The logging system is process-wide (one console, one file, one registry of sinks), so `isolate` snapshots every piece
of shared state before each test and restores it afterwards. `HandleAPI` fakes the filesystem-like handle a
`MirrorAPI` uploads through; `RecorderAPI` is a sink that keeps every formatted line in memory.
"""
import io
import time
import logging
import threading

import pytest

from Library.Logging import LoggingAPI, LoggerAPI, VerboseLevel

@pytest.fixture(autouse=True)
def isolate(tmp_path):
    """
    Runs every test on clean logging state: snapshots it, silences every sink, the file one on a fresh folder, then restores it.

    Args:
        tmp_path: The per-test folder the file sink writes into.
    """
    # Snapshot every sink's level state, the shared tags, the context depth, the file sink's shape, the console's color and the stdlib root
    registry = list(LoggerAPI.Registry)
    sinks = [(sink, sink._level_, sink._default_, sink._enabled_, sink._locked_) for sink in registry]
    tags, head = LoggingAPI._shared_tags_, LoggingAPI._shared_head_
    depth = LoggingAPI._depth_
    shape = (LoggingAPI.file._volume_, LoggingAPI.file._name_, LoggingAPI.file._extension_, LoggingAPI.file._size_, LoggingAPI.file._count_, LoggingAPI.file._days_, LoggingAPI.file._distinct_)
    forced, color = LoggingAPI.console._forced_, LoggingAPI.console._color_
    root = list(logging.getLogger().handlers)
    level = logging.getLogger().level
    # install() turns the stdlib's handler-error reports off for the whole process
    raising = logging.raiseExceptions
    # Unlock first: an entry point earlier in the session may have locked the sinks
    for sink in registry: sink.unlock()
    LoggingAPI.file.close()
    LoggingAPI.file.set_path(tmp_path)
    LoggingAPI.file.set_name("Test")
    # Every sink, since a run earlier in the session leaves the storage sink at the level it was given
    for sink in registry: sink.set_level(VerboseLevel.Silent)
    LoggingAPI.clear_shared_tags()
    LoggingAPI._depth_ = 0
    yield
    # Restore in reverse: close the test's file, then put back every snapshotted value and drop sinks the test added
    for sink in registry: sink.unlock()
    LoggingAPI.file.close()
    for sink, sink_level, sink_default, sink_enabled, sink_locked in sinks:
        sink._level_, sink._default_, sink._enabled_, sink._locked_, sink._failed_ = sink_level, sink_default, sink_enabled, sink_locked, False
    LoggerAPI.Registry[:] = registry
    LoggerAPI.refresh()
    LoggingAPI.file._volume_, LoggingAPI.file._name_, LoggingAPI.file._extension_, LoggingAPI.file._size_, LoggingAPI.file._count_, LoggingAPI.file._days_, LoggingAPI.file._distinct_ = shape
    LoggingAPI.console._forced_, LoggingAPI.console._color_ = forced, color
    LoggingAPI._shared_tags_, LoggingAPI._shared_head_ = tags, head
    LoggingAPI._depth_ = depth
    logging.getLogger().handlers[:] = root
    logging.getLogger().setLevel(level)
    logging.raiseExceptions = raising

@pytest.fixture
def lines(tmp_path):
    """
    Provides a reader of the file sink's current log.

    Returns:
        A callable that flushes the file sink and returns its non-empty lines; an empty list before any file exists.
    """
    def read():
        """Flushes the file sink and returns the non-empty lines of its current file."""
        LoggingAPI.file.flush()
        path = LoggingAPI.file.Path
        if not path.exists(): return []
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    return read

@pytest.fixture
def diagnostics(monkeypatch):
    """Captures the diagnostics the logging system writes to the original standard error."""
    class StreamAPI:
        """A stand-in for `sys.__stderr__` that keeps every non-empty line written to it."""

        def __init__(self):
            """Starts with no captured lines."""
            self.lines = []

        def write(self, text):
            """Splits the text into lines and keeps the non-empty ones."""
            self.lines.extend(line for line in text.splitlines() if line)

        def flush(self):
            """Does nothing: the lines are already in memory."""
            pass

        def matching(self, needle: str) -> list:
            """Returns the captured lines that contain the needle."""
            return [line for line in self.lines if needle in line]
    stream = StreamAPI()
    monkeypatch.setattr("sys.__stderr__", stream)
    return stream

@pytest.fixture
def eventually():
    """Polls a condition until it holds or a timeout passes, returning its last answer."""
    def poll(condition, timeout: float = 5.0, step: float = 0.01) -> bool:
        """
        Calls the condition every step until it is true or the timeout passes.

        Args:
            condition: A callable returning a truthy value once the awaited state holds.
            timeout: The seconds to wait at most; bounded so a test never hangs.
            step: The seconds to sleep between calls.

        Returns:
            Whether the condition held, evaluated one last time at the deadline.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition(): return True
            time.sleep(step)
        return bool(condition())
    return poll

class HandleAPI:
    """An in-memory filesystem-like store: records objects, writes and payloads per key, history, folders and removals, and can fail or delay."""

    def __init__(self):
        """Starts empty, reachable and without delay."""
        self.objects = {}
        self.writes = {}
        self.history = []
        self.payloads = {}
        self.folders = []
        self.removed = []
        self.exists_calls = 0
        self.failing = False
        self.delay = 0.0
        self.lock = threading.Lock()

    def _check_(self):
        """
        Simulates the store's latency and availability before every call.

        Raises:
            ConnectionError: The store is set to fail.
        """
        if self.delay: time.sleep(self.delay)
        if self.failing: raise ConnectionError("Store unreachable")

    def exists(self, path):
        """Returns whether the folder was created, counting the call."""
        self._check_()
        self.exists_calls += 1
        return path in self.folders

    def makedirs(self, path):
        """Records the folder as created."""
        self._check_()
        self.folders.append(path)

    def open(self, path, mode):
        """
        Opens a key for writing.

        Args:
            path: The key.
            mode: The open mode; ignored, every open writes bytes.

        Returns:
            A writable buffer whose content is stored under the key when it closes, as an object store commits on close.
        """
        self._check_()
        handle = self

        class WriterAPI(io.BytesIO):
            """A bytes buffer that commits its content to the store on close."""

            def close(self):
                """Stores the content under the key, counts the write and records it in the history and the key's payloads."""
                # The upload thread and the test thread both touch the store, so the commit is atomic
                with handle.lock:
                    handle.objects[path] = self.getvalue()
                    handle.writes[path] = handle.writes.get(path, 0) + 1
                    handle.history.append(path)
                    handle.payloads.setdefault(path, []).append(self.getvalue())
                super().close()
        return WriterAPI()

    def listdir(self, path):
        """Returns the stored keys under the folder, as fsspec-style entries carrying a `name`."""
        self._check_()
        return [{"name": key} for key in list(self.objects) if key.startswith(f"{path}/")]

    def remove(self, path):
        """Deletes the key, if present, and records the removal."""
        self._check_()
        self.objects.pop(path, None)
        self.removed.append(path)

    def text(self, key) -> str:
        """Returns the stored object under the key, decoded as UTF-8."""
        return self.objects[key].decode("utf-8")

@pytest.fixture
def handle():
    """Provides a fresh in-memory store."""
    return HandleAPI()

class RecorderAPI(LoggerAPI):
    """A sink that keeps every formatted line and the parts it was built from, for assertions."""

    Name = "Recorder"

    def __init__(self, level=VerboseLevel.Debug):
        """
        Args:
            level: The sink's verbosity; Debug so every record is kept.
        """
        super().__init__(level=level)
        self.written = []
        self.formatted = []

    def _format_(self, level, moment, head, tail, message):
        """Builds the line in the file sink's layout and keeps the parts it came from."""
        line = f"{moment} - {head}{level.name} - {tail}{message}"
        self.formatted.append((level, moment, head, tail, message))
        return line

    def _write_(self, line):
        """Keeps the line in memory."""
        self.written.append(line)

    def matching(self, needle: str) -> list:
        """Returns the written lines that contain the needle."""
        return [line for line in self.written if needle in line]

@pytest.fixture
def recorder():
    """Provides a registered recorder sink and unregisters it afterwards."""
    sink = RecorderAPI()
    # Constructing a sink registers it; refresh recomputes the dispatch so the new sink receives records
    LoggerAPI.refresh()
    yield sink
    if sink in LoggerAPI.Registry: LoggerAPI.Registry.remove(sink)
    LoggerAPI.refresh()