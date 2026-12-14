"""Tests for muting `ProgressAPI`: which phase lines, progress records and bars a mute silences, before, during and after it is set.

Progress has three outputs: phase lines on the original standard output, JSON progress records on the current standard
output, and a bar on standard error. Both line formats start with `ProgressAPI.SENTINEL`, followed by JSON.
"""
import io
import sys
import json

from Library.Utility.Command import CommandAPI
from Library.Utility.Progress import Phase, ProgressAPI

class _QuietAPI_(CommandAPI):
    """A command that does nothing except, when asked, mute progress in the middle of its run."""

    def __init__(self, mute: bool) -> None:
        """
        Args:
            mute: Whether `run` mutes progress.
        """
        super().__init__(name="Quiet")
        self._mute_ = mute

    def run(self, args) -> int:
        """Mutes progress if configured to, then succeeds."""
        if self._mute_: ProgressAPI.mute()
        return 0

def _streams_(monkeypatch) -> tuple[io.StringIO, io.StringIO, io.StringIO]:
    """Captures the three progress outputs and starts the test unmuted.

    Returns:
        The buffers receiving the phase lines, the progress records and the bar.
    """
    phases, lines, bar = io.StringIO(), io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", phases)
    monkeypatch.setattr(sys, "stdout", lines)
    monkeypatch.setattr(sys, "stderr", bar)
    # The mute is process-wide: patching it also restores it after the test, whatever the test mutes
    monkeypatch.setattr(ProgressAPI, "_MUTED_", False)
    return phases, lines, bar

def test_a_muted_command_prints_nothing(monkeypatch):
    """A command run while muted writes neither phase lines nor anything else on standard output."""
    phases, lines, _ = _streams_(monkeypatch)
    ProgressAPI.mute()
    assert _QuietAPI_(mute=False).main([]) == 0
    assert phases.getvalue() == "" and lines.getvalue() == ""

def test_muting_mid_run_stops_the_phase_lines(monkeypatch):
    """A command that mutes during its run has reported Running but never reports Terminating."""
    phases, _, _ = _streams_(monkeypatch)
    assert _QuietAPI_(mute=True).main([]) == 0
    assert [json.loads(line[len(ProgressAPI.SENTINEL):])["phase"] for line in phases.getvalue().splitlines()] == [Phase.Running.name]

def test_a_tracker_built_while_muted_writes_nothing(monkeypatch):
    """A tracker created under the mute writes no progress record and draws no bar."""
    _, lines, bar = _streams_(monkeypatch)
    ProgressAPI.mute()
    with ProgressAPI(10) as tracker:
        tracker.advance(10)
    assert lines.getvalue() == "" and bar.getvalue() == ""

def test_a_tracker_built_before_the_mute_keeps_reporting(monkeypatch):
    """A tracker reads the mute only when it is created, so one already running still writes its final record."""
    _, lines, _ = _streams_(monkeypatch)
    tracker = ProgressAPI(10)
    ProgressAPI.mute()
    tracker.close()
    assert json.loads(lines.getvalue().splitlines()[-1][len(ProgressAPI.SENTINEL):])["final"] is True