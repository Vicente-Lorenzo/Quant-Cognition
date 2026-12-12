import os
import time
import threading
from pathlib import Path

import pytest

from Library.Logging import LoggingAPI, MirrorAPI, VerboseLevel

pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="The platform cannot fork")

class DiskHandleAPI:
    """A filesystem-like handle on a local folder, which a forked child shares with its parent."""

    def __init__(self, root: Path):
        self.root = root

    def exists(self, path):
        return (self.root / path).exists()

    def makedirs(self, path):
        (self.root / path).mkdir(parents=True, exist_ok=True)

    def open(self, path, mode):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        return target.open(mode)

    def listdir(self, path):
        folder = self.root / path
        return [f"{path}/{entry.name}" for entry in folder.iterdir()] if folder.exists() else []

    def remove(self, path):
        (self.root / path).unlink(missing_ok=True)

def _wait_(pid: int, timeout: float = 30.0) -> int:
    """Waits for a child with a timeout, killing it on expiry, and returns its exit code."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done: return os.waitstatus_to_exitcode(status)
        time.sleep(0.01)
    os.kill(pid, 9)
    os.waitpid(pid, 0)
    pytest.fail("Forked child did not exit in time")

def test_a_forked_child_uploads_under_its_own_key(tmp_path):
    store = DiskHandleAPI(tmp_path / "Store")
    volume = MirrorAPI(lambda: store, "Logs", directory=tmp_path / "Local", interval=30.0, timeout=5.0)
    LoggingAPI.file.set_volume(volume)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Fork")
    log.info(lambda: "Before Fork")
    parent = volume.Key
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            log.info(lambda: "Child Record")
            child = volume.Key
            LoggingAPI.file.close()
            code = 0 if child != parent and "Child Record" in (store.root / child).read_text(encoding="utf-8") and "Before Fork" not in (store.root / child).read_text(encoding="utf-8") else 2
        finally: os._exit(code)
    assert _wait_(pid) == 0
    log.info(lambda: "After Fork")
    LoggingAPI.file.close()
    content = (store.root / parent).read_text(encoding="utf-8")
    assert "Before Fork" in content and "After Fork" in content

def test_a_fork_during_writes_never_deadlocks_the_child(tmp_path):
    LoggingAPI.file.set_path(tmp_path)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Writer")
    halt = threading.Event()
    def write():
        while not halt.is_set(): log.info(lambda: "Busy Writer")
    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        time.sleep(0.05)
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                log.info(lambda: "Child Alive")
                LoggingAPI.file.flush()
                code = 0
            finally: os._exit(code)
        assert _wait_(pid) == 0
    finally:
        halt.set()
        writer.join(timeout=5)