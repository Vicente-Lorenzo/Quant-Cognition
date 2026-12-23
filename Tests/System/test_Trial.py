"""Tests of the daily run of the mandates on trial: which ones, on what terms and with whose code they run, what is told of them, and one whole run through a process of its own."""
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import Library.System.Deployment as Deployment
import Library.System.Trial as Trial
from Library.Notification import Severity
from Library.System.Deployment import DeploymentAPI
from Library.System.Main import SystemCommandAPI
from Library.System.Trial import TrialAPI
from Library.Utility.Path import traceback_root
from Tests.System.test_Plan import _different_

FLOOR = """
Mandates:
  Fast: {Strategy: Test, Products: [EURUSD], Timeframe: H1}
  Late: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30, Trial: 2023-01-04}
"""

ACCOUNT = {"UID": 7, "Provider": "Spotware", "Asset": "USD", "Balance": 9000.0, "AccountType": "Hedged", "Leverage": 30.0, "AssetDigits": 2, "MarginMode": None, "MarginStopLevel": None}

def _floor_(folder: Path, text: str = FLOOR, more: str = "") -> str:
    """Write a file of mandates and its folder of parameters, and return the arguments of a deployment of it.

    Args:
        folder: The folder that receives them.
        text: The file's content.
        more: Further arguments.
    """
    (folder / "Parameters").mkdir(parents=True, exist_ok=True)
    (folder / "Floor.yml").write_text(text, encoding="utf-8")
    return f'--portfolio "{(folder / "Floor.yml").as_posix()}" --parameters "{(folder / "Parameters").as_posix()}" --account 123456 {more}'

@pytest.fixture
def trials(tmp_path, monkeypatch):
    """Return a function that builds the runner over some tasks, with what it told in `Told` and its folders under the test's own."""
    monkeypatch.setattr(Trial, "PostgresDatabaseAPI", lambda database: nullcontext(SimpleNamespace(first=lambda **where: dict(ACCOUNT))))
    monkeypatch.setattr(Trial, "inspect_persistent", lambda *folders: (tmp_path / "Data").joinpath(*folders))
    monkeypatch.setattr(Trial, "utc_now", lambda: datetime(2023, 1, 6, 12))
    monkeypatch.setattr(Trial.ReplayAPI, "facts", staticmethod(lambda db, account: [(datetime(2023, 1, 1), 0.0, 5000.0), (datetime(2023, 1, 5), 5000.0, 9000.0)]))
    def build(*arguments) -> TrialAPI:
        """Build it over one task for each text of arguments."""
        runner = TrialAPI(database="Tests", patience=60.0)
        runner.Told = []
        runner._manager_ = SimpleNamespace(running=lambda uid: True, tasks=lambda workflow, enabled: [{"UID": f"Trading.T{place}", "Name": f"Deployment {place}", "Arguments": text} for place, text in enumerate(arguments)])
        runner._broker_ = SimpleNamespace(account=lambda number: {"Login": number})
        runner._notification_ = SimpleNamespace(notify=lambda audience, severity, text, source: runner.Told.append((audience, severity, text, source)))
        return runner
    return build

def test_every_trial_of_every_deployment_runs_on_its_own(trials, tmp_path, monkeypatch):
    """Each mandate on trial of a deployment of a file runs from its first day to now, on the balance its account had then, into a folder of its own, and one message tells them all; a deployment without trials and a task that is no deployment say nothing."""
    asked = []
    def replay(settings, root, account, start, stop, folder, *, description, timeout, trial) -> Path:
        """Record what was asked for and leave an empty folder."""
        asked.append((trial, account["Balance"], start, stop))
        folder.mkdir(parents=True)
        return folder
    monkeypatch.setattr(Trial.DeploymentAPI, "replay", staticmethod(replay))
    monkeypatch.setattr(TrialAPI, "_told_", staticmethod(lambda folder, balance, asset: "Made 1"))
    runner = trials(_floor_(tmp_path / "A"), None, "--strategy Test --ticker EURUSD --timeframe H1 --account 1 --parameters P.yml", _floor_(tmp_path / "B", FLOOR.replace(", Trial: 2023-01-04", "")))
    assert runner.run() == "2 Trials · 0 Failed"
    span = (5000.0, datetime(2023, 1, 4), datetime(2023, 1, 6, 12))
    assert asked == [("Late EURUSD", *span), ("Late USDJPY", *span)]
    assert sorted(folder.name for folder in (tmp_path / "Data" / "Runs").iterdir()) == ["Trading.T0 Late EURUSD", "Trading.T0 Late USDJPY"]
    assert runner.Told == [("Operations", Severity.Info, "Deployment 0 · On Trial | Late EURUSD since 2023-01-04 · Made 1 | Late USDJPY since 2023-01-04 · Made 1", "Trading.Trial")]

def test_a_trial_that_fails_or_has_not_begun_does_not_stop_the_others(trials, tmp_path, monkeypatch):
    """The message is a warning when a trial failed, says why and still tells the rest; one whose first day is to come says when that is, and a file that cannot be read is told too."""
    def replay(settings, root, account, start, stop, folder, *, description, timeout, trial) -> Path:
        """Fail for one product, half done."""
        folder.mkdir(parents=True)
        if "EURUSD" in trial: raise RuntimeError("No tape")
        return folder
    monkeypatch.setattr(Trial.DeploymentAPI, "replay", staticmethod(replay))
    monkeypatch.setattr(TrialAPI, "_told_", staticmethod(lambda folder, balance, asset: "Made 1"))
    text = FLOOR + "  Next: {Strategy: Trend, Products: [EURUSD], Timeframe: H1, Trial: 2023-02-01}\n"
    before = tmp_path / "Data" / "Runs" / "Trading.T0 Late EURUSD"
    before.mkdir(parents=True)
    (before / "Yesterday.txt").write_text("", encoding="utf-8")
    runner = trials(_floor_(tmp_path / "A", text), _floor_(tmp_path / "B", FLOOR.replace("Test", "Tset")), _floor_(tmp_path / "C", "Portfolio: {Strategy: [Exposure]}" + FLOOR), _floor_(tmp_path / "D"), _floor_(tmp_path / "E", more="--commit nonsense"))
    assert runner.run() == "5 Trials · 5 Failed"
    assert (before / "Yesterday.txt").is_file() and not before.with_name(f"{before.name} Next").exists(), "A day that fails leaves the figures of the day before and nothing of its own"
    assert runner.Told[0][1:3] == (Severity.Warning, "Deployment 0 · On Trial | Late EURUSD · Failed · No tape | Late USDJPY since 2023-01-04 · Made 1 | Next EURUSD begins on 2023-02-01")
    assert runner.Told[1][1] is Severity.Warning and runner.Told[1][2].startswith("Deployment 1 · On Trial | Failed · Portfolio File: Refused · Mandate Fast · Tset")
    assert "is not a name" in runner.Told[2][2] and "Late USDJPY since 2023-01-04 · Made 1" in runner.Told[3][2] and "No commit nonsense" in runner.Told[4][2]

@pytest.mark.parametrize("facts, balance, expected", [
    ([(datetime(2023, 1, 4, 9), 0.0, 5000.0), (datetime(2023, 1, 5), 5000.0, 9000.0)], 9000.0, 5000.0),
    ([(datetime(2023, 1, 2), 0.0, 5000.0), (datetime(2023, 1, 3), 5000.0, 0.0), (datetime(2023, 1, 5), 0.0, 700.0)], 700.0, 700.0),
    ([], 9000.0, 9000.0), ([(datetime(2023, 1, 2), 5000.0, 0.0)], 0.0, None)
], ids=["opened that day", "emptied and filled again", "no history", "nothing left"])
def test_a_trial_begins_with_money(trials, monkeypatch, facts, balance, expected):
    """An account that held nothing as the first day began gives the first balance it had after it, and one that never held anything since is refused."""
    monkeypatch.setattr(Trial.ReplayAPI, "facts", staticmethod(lambda db, account: facts))
    monkeypatch.setattr(Trial, "PostgresDatabaseAPI", lambda database: nullcontext(SimpleNamespace(first=lambda **where: {**ACCOUNT, "Balance": balance})))
    runner, settings = trials(), SimpleNamespace(account=123456)
    if expected is not None: assert runner._account_(settings, datetime(2023, 1, 4))["Balance"] == expected
    else:
        with pytest.raises(LookupError, match="holds nothing"): runner._account_(settings, datetime(2023, 1, 4))

@pytest.mark.parametrize("ready, waited", [(3, 20.0), (99, 60.0)], ids=["catches up", "never does"])
def test_the_trials_wait_for_the_ticks_once(trials, tmp_path, monkeypatch, ready, waited):
    """They run once the service that stores the ticks has caught up, or when the patience is spent, which two deployments share."""
    clock, looks = [0.0], []
    monkeypatch.setattr(Trial, "monotonic", lambda: clock[0])
    monkeypatch.setattr(Trial, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(TrialAPI, "_try_", lambda self, task, settings, root, entry: "Made 1")
    runner = trials(_floor_(tmp_path / "A"), _floor_(tmp_path / "B"))
    runner._manager_.running = lambda uid: looks.append(uid) or len(looks) >= ready
    assert runner.run() == "4 Trials · 0 Failed" and clock[0] == waited and set(looks) == {"Data.Market"}

def test_a_file_the_pinned_code_cannot_read_is_told_in_its_words(trials, tmp_path):
    """The deployment runs code of its own, which may be older than what the file says; the code of this process is not asked twice."""
    package = tmp_path / "Pinned" / "Library" / "System"
    package.mkdir(parents=True)
    for folder in (package.parent, package): (folder / "__init__.py").write_text("", encoding="utf-8")
    (package / "Plan.py").write_text("class PlanAPI:\n    def __init__(self, path):\n        if 'Trial' in open(path).read(): raise ValueError('Trial is not known')\n", encoding="utf-8")
    _floor_(tmp_path)
    with pytest.raises(ValueError, match="The pinned code cannot read the file · Trial is not known"): DeploymentAPI.understands(tmp_path / "Pinned", str(tmp_path / "Floor.yml"))
    with pytest.raises(ValueError, match="No pinned code at"): DeploymentAPI.understands(tmp_path / "Nowhere", str(tmp_path / "Floor.yml"))
    (tmp_path / "Floor.yml").write_text("{}", encoding="utf-8")
    DeploymentAPI.understands(tmp_path / "Pinned", str(tmp_path / "Floor.yml"))
    DeploymentAPI.understands(traceback_root(), "Missing.yml")

def test_a_trial_takes_its_own_parameters_and_limits(tmp_path, monkeypatch):
    """The command names the mandate, leaves out the limits of the deployment, and gives the pinned folder only when that holds a file for it, since the backtest that made the folder left it out."""
    calls = []
    monkeypatch.setattr(Deployment.subprocess, "run", lambda command, **options: calls.append(command) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    settings = DeploymentAPI.parse(_floor_(tmp_path, more="--max-positions 3"))
    for _ in range(2):
        DeploymentAPI.replay(settings, tmp_path, ACCOUNT, datetime(2023, 1, 4), datetime(2023, 1, 6), tmp_path / "Run", description="Trial", timeout=1.0, trial="Late EURUSD")
        (tmp_path / "Parameters" / "Late EURUSD.yml").write_text("{}", encoding="utf-8")
    assert all("--trial=Late EURUSD" in command and "--max-positions" not in command for command in calls)
    assert ["--parameters" in command for command in calls] == [False, True]

def test_what_a_trial_made_is_read_from_its_exports(tmp_path):
    """The net result counts what is still open, the fall is the one of the run's own report, a position closed in parts is one, and the last bar tells how old the figures are."""
    (tmp_path / "Net.csv").write_text("Statistical Metrics,Unit,Buy,Sell,Total\nTotal Trades,Count,1,,1\nMax. Equity Drawdown Rel.,%,1.0,2.0,5.25\n", encoding="utf-8")
    (tmp_path / "Equity.csv").write_text("Timestamp,Equity (USD)\n2023-01-04T01:00:00,5100.0\n2023-01-04T02:00:00,4845.0\n2023-01-04T03:00:00,5050.0\n", encoding="utf-8")
    assert TrialAPI._told_(tmp_path, 5000.0, "USD") == "Net +50.00 USD (+1.00%) · Fall 5.25% · 0 Positions · 0 Open · Last Bar 2023-01-04 03:00"
    (tmp_path / "Trades.csv").write_text("Security,UID,Position\nEURUSD,-2,-1\nEURUSD,-3,-1\nEURUSD,-5,-4\n", encoding="utf-8")
    (tmp_path / "Positions.csv").write_text("Security,UID\nEURUSD,-4\nEURUSD,-7\n", encoding="utf-8")
    assert TrialAPI._told_(tmp_path, 5000.0, "USD") == "Net +50.00 USD (+1.00%) · Fall 5.25% · 3 Positions · 2 Open · Last Bar 2023-01-04 03:00"
    (tmp_path / "Equity.csv").unlink()
    assert TrialAPI._told_(tmp_path, 5000.0, "USD") == "No Bar Yet"

def test_a_trial_run_by_a_process_of_its_own_equals_its_backtest(tmp_path, monkeypatch, trials):
    """A whole run: the mandate, in a process with the deployment's code, exports what the same backtest typed by hand does, and a second day replaces the first."""
    runner = trials(_floor_(tmp_path, FLOOR.replace("EURUSD, USDJPY", "EURUSD")))
    monkeypatch.setattr(Trial.DeploymentAPI, "code", staticmethod(lambda uid, commit: traceback_root()))
    folder = tmp_path / "Data" / "Runs" / "Trading.T0 Late EURUSD"
    folder.mkdir(parents=True)
    (folder / "Old.txt").write_text("yesterday", encoding="utf-8")
    assert runner.run() == "1 Trials · 0 Failed" and "Net " in runner.Told[0][2] and not (folder / "Old.txt").exists()
    hand = ["Backtesting", "--portfolio", str(tmp_path / "Floor.yml"), "--trial", "Late EURUSD", "--start", "2023-01-04", "--stop", "2023-01-06 12:00:00", "--account-asset", "USD", "--account-balance", "5000", "--account-type", "Hedged", "--account-leverage", "30", "--account-digits", "2"]
    assert SystemCommandAPI().main([*hand, "--export", "--console", "Error", "--file", "Error", "--run", str(tmp_path / "Hand")]) == 0
    assert _different_(folder, tmp_path / "Hand") == []