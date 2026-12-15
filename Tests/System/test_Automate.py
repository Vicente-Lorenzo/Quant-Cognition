"""Tests for `Library.System.Automate`: command-line argument building, parameter sweeps, output decoding, run discovery and the demo-only account guard."""
import json
import time
from pathlib import Path
from datetime import date, datetime, timedelta

import pytest

from Library.System.Automate import AutomateAPI, OutcomeAPI
from Library.System.System import SystemType
from Library.Utility.Datetime import utc_now

@pytest.fixture
def api(tmp_path) -> AutomateAPI:
    """An `AutomateAPI` bound to the `Tests` database with throwaway executable, algo and runs paths."""
    return AutomateAPI(database="Tests", executable=tmp_path / "ctrader-cli.exe", algo=tmp_path / "Connector.algo", runs=tmp_path / "Runs")

def _manifest_(root: Path, name: str, description: str, started: datetime, iid: str = "abc") -> Path:
    """Create a run folder under `root` holding a `Run.json` manifest and return the folder.

    Args:
        root: Folder that holds the runs.
        name: Name of the run folder.
        description: Description written to the manifest and to its command.
        started: Start moment written to the manifest.
        iid: Channel identifier written into the command.

    Returns:
        The created run folder.
    """
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "Run.json").write_text(json.dumps({"Description": description, "StartedAt": started.isoformat(), "Command": f'Simulation --strategy Test --iid {iid} --description "{description}"'}), encoding="utf-8")
    return folder

def test_values_take_the_form_the_command_line_parses():
    """Booleans, enums, lists and floats are rendered as the command line parses them."""
    assert AutomateAPI._value_(True) == "true" and AutomateAPI._value_(False) == "false"
    assert AutomateAPI._value_(SystemType.Live) == "Live"
    assert AutomateAPI._value_(["GBPUSD", "USDJPY"]) == "GBPUSD,USDJPY"
    assert AutomateAPI._value_(10000.0) == "10000.0"

def test_an_empty_parameter_is_left_to_the_cbot_default():
    """Empty text and empty list parameters are dropped so the cBot keeps its own default."""
    assert AutomateAPI._parameters_({"Strategy": "Test", "SymbolText": "", "SymbolPicker": [], "Benchmark": False}) == ["--Strategy=Test", "--Benchmark=false"]

def test_dates_are_written_day_first_and_keep_a_time_only_when_there_is_one():
    """Dates are written day first, and a time is appended only when it is not midnight."""
    assert AutomateAPI._date_(date(2023, 1, 2)) == "02/01/2023"
    assert AutomateAPI._date_(datetime(2023, 1, 2)) == "02/01/2023"
    assert AutomateAPI._date_(datetime(2023, 1, 2, 13, 30)) == "02/01/2023 13:30"
    assert AutomateAPI._date_("01/01/2024") == "01/01/2024"

def test_the_cbot_runs_windowless_with_full_access_and_its_description_last(api):
    """The backtest arguments run the cBot windowless with full access, and the description parameter comes last."""
    arguments = api._arguments_("backtest", account=123456, symbol="US 500", period="h1", description="Golden 5", parameters={"Strategy": "Test", "Description": "Ignored"})
    assert arguments[:7] == ["backtest", api._algo_, "--full-access", "--exit-on-stop", "--account=123456", "--symbol=US 500", "--period=h1"]
    assert arguments[7:] == ["--Terminal=false", "--TimeframePicker=h1", "--Strategy=Test", "--Description=Golden 5"]

def test_the_timeframe_picker_defaults_to_the_chart_so_the_command_line_writes_its_report(api):
    """The timeframe picker defaults to the chart period, and an explicit `Terminal` parameter is passed through."""
    arguments = api._arguments_("backtest", account=1, symbol="EURUSD", period="m1", description="Layout 1", parameters={"SymbolPicker": ["GBPUSD", "USDJPY"]})
    assert "--SymbolPicker=GBPUSD,USDJPY" in arguments and "--TimeframePicker=m1" in arguments
    assert "--Terminal=true" in api._arguments_("run", account=1, symbol="EURUSD", period="m1", description="Live", parameters={"Terminal": True})

def test_an_optimization_lists_every_setting_fixed_and_sweeps_ranges_and_choices():
    """An optimization lists every setting as fixed and turns ranges and choices into swept parameters."""
    settings = AutomateAPI._settings_("h1", "Golden 1 Optimization", {"Strategy": "Test", "SymbolText": "", "Profile": False})
    sweep = AutomateAPI._sweep_(settings, {"Profile": [False, True], "Period": (5, 50, 5)})
    assert sweep["parameters"] == [
        {"Name": "Terminal", "Value": "false", "Optimize": False},
        {"Name": "TimeframePicker", "Value": "h1", "Optimize": False},
        {"Name": "Strategy", "Value": "Test", "Optimize": False},
        {"Name": "Description", "Value": "Golden 1 Optimization", "Optimize": False},
        {"Name": "Period", "Optimize": True, "Min": "5", "Max": "50", "Step": "5"},
        {"Name": "Profile", "Optimize": True, "Values": ["false", "true"]}]

def test_the_json_is_read_after_any_preamble():
    """The JSON payload is decoded after any banner lines, and output without one raises `ValueError`."""
    assert AutomateAPI._decoded_('cTrader CLI\n[2026-10-13] build x\n\n{"success": true, "errors": []}\n') == {"success": True, "errors": []}
    assert AutomateAPI._decoded_('Logged in.\n[{"Number": 1}]') == [{"Number": 1}]
    with pytest.raises(ValueError): AutomateAPI._decoded_("Unable to determine destination for argument value")

def test_only_the_runs_started_by_this_launch_are_found(api, tmp_path):
    """Run discovery keeps only the runs of this description started after the launch, oldest first."""
    launched, started = time.time(), utc_now()
    _manifest_(tmp_path / "Runs", "old", "Golden 1", started - timedelta(days=1))
    _manifest_(tmp_path / "Runs", "other", "Golden 2", started + timedelta(seconds=1))
    second = _manifest_(tmp_path / "Runs", "second", "Golden 1", started + timedelta(seconds=2))
    first = _manifest_(tmp_path / "Runs", "first", "Golden 1", started + timedelta(seconds=1))
    assert api._runs_("Golden 1", started, launched - 1) == [first, second]

def test_the_python_process_of_a_run_is_named_by_its_channel(tmp_path):
    """A run's channel is read from its manifest command, and no process is alive for an unknown channel."""
    assert AutomateAPI._identifier_(_manifest_(tmp_path, "run", "Golden 1", utc_now(), iid="c479f26e")) == "c479f26e"
    assert AutomateAPI._alive_(f"no process carries this {time.time()}") == []

def test_a_live_or_unknown_account_is_refused_and_a_demo_admitted(api):
    """A live account is refused and an unknown one raises `LookupError`, unless live trading is explicitly allowed; a demo is admitted."""
    mirror = {111222: {"Number": 111222, "Environment": "Demo"}, 333444: {"Number": 333444, "Environment": "Live"}}
    api._listed_ = mirror.get
    api._admit_(111222)
    with pytest.raises(PermissionError, match="…444"): api._admit_(333444)
    with pytest.raises(LookupError, match="…999"): api._admit_(555999)
    api._live_ = True
    api._admit_(333444)

def test_the_outcome_names_the_last_run():
    """The outcome's `Run` is the last of its runs, or `None` when there are none."""
    assert OutcomeAPI(Code=0, Log=Path("a.log"), Report=None, Runs=(Path("1"), Path("2"))).Run == Path("2")
    assert OutcomeAPI(Code=1, Log=Path("a.log"), Report=None, Runs=()).Run is None