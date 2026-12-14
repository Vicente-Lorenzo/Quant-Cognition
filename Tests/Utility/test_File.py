"""Tests for `PruneAPI`: age-based removal of stale files and the `spare` predicate that protects chosen ones."""
import os
import time

from Library.Utility.File import PruneAPI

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