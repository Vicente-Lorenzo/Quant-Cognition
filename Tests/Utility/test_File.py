"""Tests for `Library.Utility.File`: `PruneAPI`, age-based removal of stale files and the `spare` predicate that protects chosen ones, and `LockAPI`, an exclusive file lock between processes.

Every lock holder is a real child process, since the lock exists to keep processes apart.
"""
import os
import sys
import time
import subprocess

from Library.Utility.Path import traceback_root
from Library.Utility.File import LockAPI, PruneAPI

# A child script, called with a lock file: takes the lock, prints whether it got it, then holds it until killed (two minutes at most)
HOLDER = "import sys, time; from Library.Utility.File import LockAPI; lock = LockAPI(sys.argv[1]); print(lock.start(timeout=30), flush=True); time.sleep(120)"

def _aged_(path, days):
    """Writes a file and backdates its access and modification times.

    Args:
        path: The file to create.
        days: How many days old the file should look.

    Returns:
        The path, for one-line setup.
    """
    path.write_text("x")
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path

def test_sweep_removes_only_stale_candidates(tmp_path):
    """A sweep removes a 40-day-old file and keeps a 1-day-old one, reporting one removal."""
    stale, fresh = _aged_(tmp_path / "Stale.txt", 40), _aged_(tmp_path / "Fresh.txt", 1)
    assert PruneAPI.sweep((stale, fresh), PruneAPI.horizon())[0] == 1
    assert not stale.exists() and fresh.exists()

def test_sweep_spares_what_the_predicate_protects(tmp_path):
    """A stale file the `spare` predicate accepts survives the sweep."""
    kept, dropped = _aged_(tmp_path / "Kept.txt", 40), _aged_(tmp_path / "Dropped.txt", 40)
    assert PruneAPI.sweep((kept, dropped), PruneAPI.horizon(), spare=lambda candidate: candidate.name == "Kept.txt")[0] == 1
    assert kept.exists() and not dropped.exists()

def test_prune_forwards_the_spare_predicate(tmp_path):
    """Pruning a folder passes `spare` down to the sweep, so the protected file survives."""
    kept, dropped = _aged_(tmp_path / "Kept.txt", 40), _aged_(tmp_path / "Dropped.txt", 40)
    assert PruneAPI.prune((tmp_path,), spare=lambda candidate: candidate == kept)[0] == 1
    assert kept.exists() and not dropped.exists()

def test_a_folder_just_created_and_still_empty_is_not_stale(tmp_path):
    """An empty folder is judged by its own time, so one created a moment ago survives and one 40 days old does not."""
    fresh, old = tmp_path / "Fresh", tmp_path / "Old"
    fresh.mkdir()
    old.mkdir()
    stamp = time.time() - 40 * 86400
    os.utime(old, (stamp, stamp))
    assert not PruneAPI.stale(fresh, PruneAPI.horizon())
    assert PruneAPI.stale(old, PruneAPI.horizon())

def _hold_(path) -> subprocess.Popen:
    """Starts a child process that takes the lock on `path` and keeps it, and returns once it holds it.

    Returns:
        The child; the caller kills it.
    """
    # The child imports the package from the project root, its working folder
    process = subprocess.Popen([sys.executable, "-c", HOLDER, str(path)], cwd=str(traceback_root()), stdout=subprocess.PIPE, text=True)
    # The line comes once the child holds the lock or gave up after its own 30 seconds, so the read is bounded
    assert process.stdout.readline().strip() == "True"
    return process

def test_a_lock_held_by_another_process_is_refused_and_the_wait_reported_once(tmp_path):
    """While another process holds the lock a second taker waits, is told so exactly once, and gives up at its timeout."""
    holder = _hold_(tmp_path / "Session.lock")
    try:
        waits = []
        lock = LockAPI(tmp_path / "Session.lock")
        assert lock.start(timeout=1.0, waiting=lambda: waits.append(True)) is False
        assert waits == [True] and not lock.locked()
    finally:
        holder.kill()
        holder.wait(timeout=30)

def test_a_lock_is_released_when_its_holder_dies(tmp_path):
    """Killing the holding process outright frees the lock for the next taker, without any cleanup by the holder."""
    holder = _hold_(tmp_path / "Session.lock")
    holder.kill()
    holder.wait(timeout=30)
    lock = LockAPI(tmp_path / "Session.lock")
    try: assert lock.start(timeout=10.0) and lock.locked()
    finally: lock.stop()

def test_a_released_lock_is_free_for_another_process(tmp_path):
    """A lock taken and released in this process is then taken by a child process at once."""
    lock = LockAPI(tmp_path / "Session.lock")
    assert lock.start(timeout=1.0)
    lock.stop()
    assert not lock.locked()
    holder = _hold_(tmp_path / "Session.lock")
    holder.kill()
    holder.wait(timeout=30)