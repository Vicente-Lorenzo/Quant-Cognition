"""Tests for `CommandAPI`: exit codes, refusal handling, table and detail printing, and the phase lines a command reports."""
import io
import sys
import json

import pytest

from Library.Utility.Command import CommandAPI
from Library.Utility.Progress import Phase, ProgressAPI

class _Probe_(CommandAPI):
    """A minimal command that returns `--value` as its exit code, or raises the failure it was built with."""

    def __init__(self, failure: Exception, **kwargs) -> None:
        """
        Args:
            failure: The exception `run` raises; None to return normally.
            kwargs: Forwarded to `CommandAPI`.
        """
        super().__init__(name="Probe", **kwargs)
        self._failure_ = failure

    def arguments(self, parser) -> None:
        """Declares the integer `--value` flag, 0 when absent."""
        parser.add_argument("--value", type=int, default=0)

    def run(self, args) -> int:
        """Raises the configured failure, or returns `--value` as the exit code."""
        if self._failure_ is not None: raise self._failure_
        return args.value

def test_a_command_returns_its_exit_code(capsys):
    """The value `run` returns is the exit code `main` hands back."""
    assert _Probe_(None).main(["--value", "3"]) == 3
    assert _Probe_(None).main([]) == 0

def test_a_refusal_prints_and_exits_one(capsys):
    """A refusal (here a PermissionError) prints one `Rejected` line and exits 1 instead of raising."""
    assert _Probe_(PermissionError("Denied")).main([]) == 1
    assert capsys.readouterr().out.strip() == "Rejected · Denied"

def test_without_refusals_every_error_propagates():
    """An empty refusal set turns every exception back into a raise."""
    with pytest.raises(ValueError, match="Broken"):
        _Probe_(ValueError("Broken"), refusals=()).main([])

def test_a_table_aligns_columns_and_blanks_nothing(capsys):
    """A table pads every column to its widest cell, prints None as blank, and prints `(none)` for no rows."""
    CommandAPI.table([{"Name": "a", "Value": None}, {"Name": "longer", "Value": 2}])
    assert capsys.readouterr().out.splitlines() == ["Name    Value", "a            ", "longer  2    "]
    CommandAPI.table([])
    assert capsys.readouterr().out.strip() == "(none)"

def test_a_detail_skips_missing_values(capsys):
    """A detail prints one `Key: value` line per present value and `(not found)` for no record."""
    CommandAPI.detail({"Name": "a", "Value": None})
    assert capsys.readouterr().out.strip() == "Name: a"
    CommandAPI.detail(None)
    assert capsys.readouterr().out.strip() == "(not found)"
def test_a_command_reports_running_then_terminating(monkeypatch):
    """A command writes exactly a Running then a Terminating phase line to the raw standard output."""
    # Phase lines go to `sys.__stdout__`, so replacing it captures them apart from the regular output
    stream = io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", stream)
    assert _Probe_(None).main(["--value", "2"]) == 2
    assert [json.loads(line[len(ProgressAPI.SENTINEL):])["phase"] for line in stream.getvalue().splitlines()] == [Phase.Running.name, Phase.Terminating.name]

def test_a_refused_command_still_reports_terminating(monkeypatch, capsys):
    """A refused command still ends with a Terminating phase line, so a watching parent sees it finish."""
    stream = io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", stream)
    assert _Probe_(LookupError("Missing")).main([]) == 1
    assert stream.getvalue().splitlines()[-1].endswith('{"phase":"Terminating"}')

def test_a_terminal_sees_no_phase_line(monkeypatch):
    """No phase line is written when standard output is an interactive terminal."""
    stream = io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", stream)
    # Simulates a terminal attached to the stream
    monkeypatch.setattr(ProgressAPI, "_attached_", staticmethod(lambda target: True))
    ProgressAPI.phase(Phase.Running)
    assert stream.getvalue() == ""