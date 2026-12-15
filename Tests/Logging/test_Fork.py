"""Fork tests for the logging sinks, run only where the platform can fork (Linux, macOS).

A forked child inherits the parent's open file, locks and upload state but none of its threads. These tests prove the
child rebuilds that state: it uploads under its own key and never deadlocks on a lock held at the fork. Every child
leaves through `os._exit` with a code the parent checks, so it never runs the rest of the test session.
"""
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
        """
        Args:
            root: The folder standing for the store; every path is relative to it.
        """
        self.root = root

    def exists(self, path):
        """Returns whether the path exists in the store."""
        return (self.root / path).exists()

    def makedirs(self, path):
        """Creates the folder, parents included."""
        (self.root / path).mkdir(parents=True, exist_ok=True)

    def open(self, path, mode):
        """Opens a file of the store in the given mode, creating its folder first."""
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        return target.open(mode)

    def listdir(self, path):
        """Returns the paths directly under a folder, or an empty list when the folder does not exist."""
        folder = self.root / path
        return [f"{path}/{entry.name}" for entry in folder.iterdir()] if folder.exists() else []

    def remove(self, path):
        """Deletes a file, if present."""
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
    """The child's records go to a new key holding only what it logged, and the parent's key keeps the parent's records."""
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
            # 0 is success, 2 a wrong key or content, 1 an exception before this line
            code = 0 if child != parent and "Child Record" in (store.root / child).read_text(encoding="utf-8") and "Before Fork" not in (store.root / child).read_text(encoding="utf-8") else 2
        finally: os._exit(code)
    assert _wait_(pid) == 0
    log.info(lambda: "After Fork")
    LoggingAPI.file.close()
    content = (store.root / parent).read_text(encoding="utf-8")
    assert "Before Fork" in content and "After Fork" in content

def test_a_forked_child_uploads_on_its_cadence_without_closing(tmp_path):
    """A child that never closes its sinks still uploads on the interval: its first paced flush restarts the upload thread."""
    store = DiskHandleAPI(tmp_path / "Store")
    volume = MirrorAPI(lambda: store, "Logs", directory=tmp_path / "Local", interval=0.05, timeout=5.0)
    LoggingAPI.file.set_volume(volume)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Fork")
    log.info(lambda: "Before Fork")
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            log.warning(lambda: "Child Cadence")
            target = store.root / volume.Key
            arrived = lambda: target.exists() and "Child Cadence" in target.read_text(encoding="utf-8")
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not arrived(): time.sleep(0.02)
            # 0 is success, 2 no upload in time, 1 an exception before this line; the child never closes, like a pool worker
            code = 0 if arrived() else 2
        finally: os._exit(code)
    assert _wait_(pid) == 0
    LoggingAPI.file.close()

def test_a_fork_during_writes_never_deadlocks_the_child(tmp_path):
    """A child forked while another thread is writing can still log and flush."""
    LoggingAPI.file.set_path(tmp_path)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Writer")
    halt = threading.Event()
    def write():
        """Logs without pause until told to stop, so the fork very likely lands during a write."""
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
        # A deadlocked child never exits: _wait_ kills it and fails the test
        assert _wait_(pid) == 0
    finally:
        halt.set()
        writer.join(timeout=5)