import io
import sys
import json

from Library.Utility.Command import CommandAPI
from Library.Utility.Progress import Phase, ProgressAPI

class _QuietAPI_(CommandAPI):

    def __init__(self, mute: bool) -> None:
        super().__init__(name="Quiet")
        self._mute_ = mute

    def run(self, args) -> int:
        if self._mute_: ProgressAPI.mute()
        return 0

def _streams_(monkeypatch) -> tuple[io.StringIO, io.StringIO, io.StringIO]:
    phases, lines, bar = io.StringIO(), io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", phases)
    monkeypatch.setattr(sys, "stdout", lines)
    monkeypatch.setattr(sys, "stderr", bar)
    monkeypatch.setattr(ProgressAPI, "_MUTED_", False)
    return phases, lines, bar

def test_a_muted_command_prints_nothing(monkeypatch):
    phases, lines, _ = _streams_(monkeypatch)
    ProgressAPI.mute()
    assert _QuietAPI_(mute=False).main([]) == 0
    assert phases.getvalue() == "" and lines.getvalue() == ""

def test_muting_mid_run_stops_the_phase_lines(monkeypatch):
    phases, _, _ = _streams_(monkeypatch)
    assert _QuietAPI_(mute=True).main([]) == 0
    assert [json.loads(line[len(ProgressAPI.SENTINEL):])["phase"] for line in phases.getvalue().splitlines()] == [Phase.Running.name]

def test_a_tracker_built_while_muted_writes_nothing(monkeypatch):
    _, lines, bar = _streams_(monkeypatch)
    ProgressAPI.mute()
    with ProgressAPI(10) as tracker:
        tracker.advance(10)
    assert lines.getvalue() == "" and bar.getvalue() == ""

def test_a_tracker_built_before_the_mute_keeps_reporting(monkeypatch):
    _, lines, _ = _streams_(monkeypatch)
    tracker = ProgressAPI(10)
    ProgressAPI.mute()
    tracker.close()
    assert json.loads(lines.getvalue().splitlines()[-1][len(ProgressAPI.SENTINEL):])["final"] is True