"""Tests for the test session's own lock (`Tests/conftest.py`): a second pytest session on this machine waits while one runs.

Every session shares the one `Tests` database, so the second session is a real child process started while this one holds the lock.
"""
import sys
import threading
import subprocess

from Library.Utility.Path import traceback_root

def test_a_second_session_waits_while_this_one_runs():
    """A pytest session started while this one runs says once that it waits, and runs no test until it gets the lock."""
    # The child would run one quick test module if it did not wait; it is killed once its first lines are read
    child = subprocess.Popen([sys.executable, "-m", "pytest", "Tests/Utility/test_Math.py", "-q", "-p", "no:cacheprovider"], cwd=str(traceback_root()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    lines, waiting = [], threading.Event()
    def _read_() -> None:
        """Collects the child's lines until it ends, flagging the one that says it waits."""
        for line in child.stdout:
            lines.append(line)
            if "Test Session: Waiting" in line: waiting.set()
    reader = threading.Thread(target=_read_, daemon=True)
    reader.start()
    try:
        # A child that does not wait runs its tests and ends: the flag never comes and the time limit decides
        assert waiting.wait(timeout=120), "".join(lines)
        assert child.poll() is None and not any("passed" in line for line in lines)
    finally:
        child.kill()
        child.wait(timeout=30)
        reader.join(timeout=30)
    assert sum("Test Session: Waiting" in line for line in lines) == 1