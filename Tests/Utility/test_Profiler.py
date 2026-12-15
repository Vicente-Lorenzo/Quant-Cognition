"""Tests for `Library.Utility.Profiler`: the timer, the timing decorator and `profiler`, whose call always returns its result and whose snapshot lands in its destination or nowhere."""
import time
import pytest

from Library.Utility.Profiler import PROFILE, Timer, profiler, timer

# Every test records the log instead of writing it
pytestmark = pytest.mark.usefixtures("records")

def _work_(value: int) -> int:
    """The profiled function: doubles its argument."""
    return value * 2

def test_a_timer_measures_and_renders_its_delta():
    """A started then stopped timer measures at least the time slept and renders it in words."""
    clock = Timer().start()
    time.sleep(0.01)
    clock.stop()
    assert clock.delta() >= 0.01 and "milliseconds" in clock.result()

def test_the_timer_decorator_returns_the_result(records):
    """The timing decorator returns the call's result and logs its duration at Debug."""
    assert timer(_work_)(21) == 42
    assert records[-1][0] == "Debug" and records[-1][1].startswith("Time @ _work_: ")

def test_a_valid_destination_receives_one_snapshot(tmp_path, records):
    """One profiled call returns its result, leaves exactly one snapshot in the destination folder and logs its path."""
    assert profiler(_work_, tmp_path)(21) == 42
    assert [path.suffix for path in tmp_path.iterdir()] == [PROFILE]
    assert records[-1][0] == "Warning" and records[-1][1].startswith("Profile @ _work_: Snapshot ")

def test_an_unwritable_destination_still_returns_the_result(tmp_path, records):
    """A snapshot that cannot be saved never costs the caller the result of the work already done, and the failure is logged."""
    # A folder cannot be created under a regular file, which makes the destination unwritable on every platform
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert profiler(_work_, tmp_path / "file" / "x")(21) == 42
    assert records[-1][0] == "Warning" and records[-1][1].startswith("Profile Snapshot: Failed · ")

@pytest.mark.parametrize("destination", (False, None))
def test_no_destination_skips_the_snapshot(destination, records):
    """With the destination off, the call returns its result and nothing is written or logged."""
    assert profiler(_work_, destination)(21) == 42
    assert records == []