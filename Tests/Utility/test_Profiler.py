"""Tests for `profiler`: the profiled call always returns its result, and a writable destination receives one snapshot file."""
from Library.Utility.Profiler import PROFILE, profiler

def _work_(value: int) -> int:
    """The profiled function: doubles its argument."""
    return value * 2

def test_an_unwritable_destination_still_returns_the_result(tmp_path):
    """A snapshot that cannot be saved never costs the caller the result of the work already done."""
    # A folder cannot be created under a regular file, which makes the destination unwritable on every platform
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert profiler(_work_, tmp_path / "file" / "x")(21) == 42

def test_a_valid_destination_receives_one_snapshot(tmp_path):
    """One profiled call returns its result and writes exactly one snapshot into the destination folder."""
    assert profiler(_work_, tmp_path)(21) == 42
    assert len(list(tmp_path.glob(f"*{PROFILE}"))) == 1