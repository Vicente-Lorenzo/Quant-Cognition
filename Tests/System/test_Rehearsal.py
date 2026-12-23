"""Tests of the demo a strategy must pass before it trades a live account."""
import json
import subprocess
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import Library.System.Deployment as Deployment
import Library.System.Rehearsal as Rehearsal
from Library.Book.Account import AccountAPI
from Library.Book.Position import PositionAPI
from Library.Book.Trade import TradeAPI
from Library.Database.Dataframe import pl
from Library.System.Deployment import DeploymentAPI
from Library.System.Rehearsal import RehearsalAPI
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import datetime_to_epoch

ARGUMENTS = "--strategy Test --ticker EURUSD,GBPUSD --chart GBPUSD --timeframe Minute --account 123456 --parameters Parameters.yml"
LAUNCHED = datetime(2026, 12, 1, 2, 59, 43)

def _position_(minutes: float, security: str = "EURUSD", direction: str = "Buy") -> dict:
    """Build a position opened some minutes after the launch."""
    return {"Security": security, "Direction": direction, "EntryTimestamp": LAUNCHED + timedelta(minutes=minutes)}

def _run_(start: float, stop: float = None, arguments: str = ARGUMENTS) -> dict:
    """Build the row of a deployment's run, from one day after the launch to another; a run without an end is still going."""
    return {"Arguments": arguments, "StartedAt": LAUNCHED + timedelta(days=start), "StoppedAt": None if stop is None else LAUNCHED + timedelta(days=stop)}

def _rehearsal_(runs: dict) -> RehearsalAPI:
    """Build a judge over the given runs of each deployment."""
    judge = RehearsalAPI(database="Tests")
    judge._manager_ = SimpleNamespace(tasks=lambda workflow: [{"UID": uid} for uid in runs], runs=lambda task: runs[task])
    return judge

@pytest.fixture
def judged(monkeypatch):
    """Return a function that judges 20 days of demo from the positions the demo and its replay opened."""
    monkeypatch.setattr(Rehearsal, "PostgresDatabaseAPI", lambda database: nullcontext())
    def judge(demo: list[dict], twin: list[dict], arguments: str = ARGUMENTS) -> list[str]:
        """Judge the positions of the demo against the ones of the replay."""
        rehearsal = _rehearsal_({"Trading.Demo": [_run_(0, 20)]})
        monkeypatch.setattr(rehearsal, "_opened_", lambda db, task, start, stop: ({"Balance": 1.0} if demo else None, demo))
        monkeypatch.setattr(rehearsal, "_start_", lambda db, settings, account, moment: moment)
        monkeypatch.setattr(rehearsal, "_twin_", lambda settings, root, account, start, stop: twin)
        return rehearsal.judge(DeploymentAPI.parse(arguments), Path("."))
    return judge

def test_a_demo_its_replay_agrees_with_lets_the_strategy_go_live(judged):
    """Positions the replay opens within seconds of the demo's pass, and so does a position only the replay opened."""
    assert judged([_position_(1), _position_(5, "GBPUSD", "Sell")], [_position_(1 - 0.4 / 60), _position_(3), _position_(5, "GBPUSD", "Sell")]) == []

def test_a_position_the_replay_did_not_open_refuses_it(judged):
    """Another minute, side or security, or one twin for two positions, is no match, and the first position without one is named."""
    for twin in ([_position_(2)], [_position_(1, direction="Sell")], [_position_(1, security="GBPUSD")], []):
        assert judged([_position_(1)], twin) == ["1 of 1 demo positions were not opened by the replay (Trading.Demo) · the first is a Buy of EURUSD at 2026-12-01 03:00:43"]
    assert judged([_position_(1), _position_(1.1)], [_position_(1)])[0].startswith("1 of 2 demo positions")

def test_a_demo_too_short_or_without_a_position_refuses_it(judged):
    """The demo must last the days asked for and have opened something; the days come from the task's own arguments."""
    assert judged([_position_(1)], [_position_(1)], f"{ARGUMENTS} --rehearsal 30") == ["20.0 of 30 days on demo (Trading.Demo)"]
    assert judged([_position_(1)], [_position_(1)], f"{ARGUMENTS} --rehearsal 20") == []
    assert judged([], []) == ["No demo of this strategy opened a position · run it on a demo account for 14 days first"]

def test_only_deployments_of_the_same_strategy_count():
    """A demo counts from its first run to its last whatever the order of the securities and its account, and another strategy, chart, timeframe or security is another demo."""
    others = [ARGUMENTS.replace("Test", "Trend"), ARGUMENTS.replace("--chart GBPUSD", ""), ARGUMENTS.replace("Minute", "Hour"), ARGUMENTS.replace("EURUSD,", ""), "--broken", None]
    same = ARGUMENTS.replace("EURUSD,GBPUSD", '"GBPUSD; EURUSD"').replace("123456", "654321").replace("Minute", "M1")
    judge = _rehearsal_({"Trading.Short": [_run_(0, 3)], "Trading.Long": [_run_(6, 9), _run_(2, 5, same), _run_(0, 1, others[0])], "Trading.Other": [_run_(0, 90, other) for other in others]})
    assert judge._spans_(DeploymentAPI.parse(ARGUMENTS)) == [("Trading.Long", LAUNCHED + timedelta(days=2), LAUNCHED + timedelta(days=9)), ("Trading.Short", LAUNCHED, LAUNCHED + timedelta(days=3))]

def test_a_demo_still_running_lasts_until_now(monkeypatch):
    """The span of a deployment whose last run goes on ends now."""
    monkeypatch.setattr(Rehearsal, "utc_now", lambda: LAUNCHED + timedelta(days=8))
    assert _rehearsal_({"Trading.Demo": [_run_(0)]})._spans_(DeploymentAPI.parse(ARGUMENTS))[0][2] == LAUNCHED + timedelta(days=8)

@pytest.fixture
def floor(tmp_path) -> str:
    """The arguments of a deployment of two strategies from a file."""
    (tmp_path / "Parameters").mkdir()
    (tmp_path / "Portfolio.yml").write_text("Mandates:\n  Fast: {Strategy: Test, Products: [EURUSD, GBPUSD], Timeframe: M30}\n  Slow: {Strategy: Trend, Products: [EURUSD], Timeframe: H4}\n", encoding="utf-8")
    return f'--portfolio "{(tmp_path / "Portfolio.yml").as_posix()}" --parameters "{(tmp_path / "Parameters").as_posix()}" --account 123456'

def test_a_file_of_the_same_mandates_is_the_same_strategy(floor, tmp_path):
    """A demo of a file counts for the mandates in it, wherever the file is and whatever chart the cBot stood on, and not for other mandates or for one strategy of them."""
    (tmp_path / "Other.yml").write_text((tmp_path / "Portfolio.yml").read_text(encoding="utf-8").replace("H4", "H1"), encoding="utf-8")
    (tmp_path / "Copy.yml").write_text((tmp_path / "Portfolio.yml").read_text(encoding="utf-8"), encoding="utf-8")
    judge = _rehearsal_({"Trading.Same": [_run_(0, 3, floor.replace("Portfolio.yml", "Copy.yml") + " --chart GBPUSD")], "Trading.Other": [_run_(0, 90, floor.replace("Portfolio.yml", "Other.yml")), _run_(0, 90, ARGUMENTS), _run_(0, 90, floor.replace("Portfolio.yml", "None.yml"))]})
    assert [task for task, *_ in judge._spans_(DeploymentAPI.parse(floor))] == ["Trading.Same"]

@pytest.mark.parametrize("since, days", [(None, 20), (15, 5), (25, None)])
def test_the_days_of_a_demo_count_from_its_last_change_of_mandates(monkeypatch, floor, tmp_path, since, days):
    """Twenty days of a file that took a mandate in on the fifteenth are five days of the file as it is, and a run that ended before the change is none."""
    monkeypatch.setattr(DeploymentAPI, "taken", staticmethod(lambda uid: tmp_path if uid == "Trading.Demo" else tmp_path / "None"))
    if since is not None: (tmp_path / "Judged.json").write_text(json.dumps({"Since": (LAUNCHED + timedelta(days=since)).isoformat()}), encoding="utf-8")
    spans = _rehearsal_({"Trading.Demo": [_run_(0, 12, floor), _run_(12, 20, floor)]})._spans_(DeploymentAPI.parse(floor))
    assert [(stop - start).days for _, start, stop in spans] == ([days] if days else [])

def test_a_demo_is_judged_by_the_file_it_runs_and_not_by_the_one_it_waits_for(monkeypatch, floor, tmp_path):
    """The task names a file with another mandate, which a check still keeps from being taken, so its days are not days of that file."""
    (tmp_path / "Taken").mkdir()
    (tmp_path / "Taken" / "Portfolio.yml").write_text((tmp_path / "Portfolio.yml").read_text(encoding="utf-8").replace("H4", "H1"), encoding="utf-8")
    monkeypatch.setattr(DeploymentAPI, "taken", staticmethod(lambda uid: tmp_path / "Taken"))
    assert _rehearsal_({"Trading.Demo": [_run_(0, 20, floor)]})._spans_(DeploymentAPI.parse(floor)) == []

def test_the_replay_starts_where_the_deployment_did(monkeypatch, floor):
    """A live run goes on from the last bar its finest market had when it was launched, so the replay starts at that bar, the earliest of them when there are several strategies."""
    asked = []
    def before(cls, db, security, timeframe, stop, count, pip) -> tuple:
        """Give the last bar of a clock without sessions."""
        asked.append((security, timeframe.UID, stop, count, pip))
        opened = datetime(1970, 1, 1) + (stop - datetime(1970, 1, 1)) // timedelta(minutes=timeframe.Minutes) * timedelta(minutes=timeframe.Minutes) - timedelta(minutes=timeframe.Minutes)
        return None, pl.DataFrame({"Timestamp": [datetime_to_epoch(opened)]})
    monkeypatch.setattr(Rehearsal.TapeAPI, "before", classmethod(before))
    monkeypatch.setattr(Rehearsal, "SecurityAPI", lambda Provider, Ticker, db, autoload: SimpleNamespace(UID=f"{Provider} {Ticker}", Contract=SimpleNamespace(PipSize=0.0001)))
    account = {"Provider": "Broker"}
    assert RehearsalAPI._start_(None, DeploymentAPI.parse(ARGUMENTS), account, LAUNCHED) == datetime(2026, 12, 1, 2, 58)
    assert asked == [("Broker EURUSD", "M1", LAUNCHED, 1, 0.0001), ("Broker GBPUSD", "M1", LAUNCHED, 1, 0.0001)]
    assert RehearsalAPI._start_(None, DeploymentAPI.parse(floor), account, LAUNCHED) == datetime(2026, 11, 30, 20)

def test_the_replay_of_a_file_takes_the_file(monkeypatch, tmp_path, floor):
    """The replay is given the file and the folder of parameters the deployment is, with the deployment's own limits beside them."""
    monkeypatch.setattr(Deployment.subprocess, "run", lambda command, **kwargs: calls.append(command) or subprocess.CompletedProcess(command, 0, "", ""))
    monkeypatch.setattr(Rehearsal, "inspect_temporary", lambda *parts: tmp_path.joinpath(*parts))
    calls = []
    assert RehearsalAPI(database="Tests")._twin_(DeploymentAPI.parse(f"{floor} --max-positions 3"), tmp_path, dict.fromkeys(("Provider", "Asset", "Balance", "AccountType", "Leverage", "AssetDigits", "MarginMode", "MarginStopLevel")), LAUNCHED, LAUNCHED) == []
    command = calls[0]
    assert Path(command[command.index("--portfolio") + 1]) == tmp_path / "Portfolio.yml" and Path(command[command.index("--parameters") + 1]) == tmp_path / "Parameters" and command[command.index("--max-positions") + 1] == "3"
    assert not {"--strategy", "--ticker", "--chart", "--timeframe"} & set(command)

def test_only_positions_on_a_demo_account_are_read_and_a_partly_closed_one_counts_once():
    """The trades of one position and its open rest are one position, and what the same deployment did on a live account is left out."""
    row = {"Security": 1, "Direction": "Buy", "EntryTimestamp": LAUNCHED, "EntryBalance": 5000.0}
    rows = {TradeAPI.Table: [{**row, "UID": 1, "Position": 10, "Account": "Demo"}, {**row, "UID": 2, "Position": 10, "Account": "Demo"}, {**row, "UID": 3, "Position": 11, "Account": "Live"}], PositionAPI.Table: [{**row, "UID": 10, "Account": "Demo"}, {**row, "UID": 12, "Account": "Demo", "Direction": "Sell", "EntryTimestamp": LAUNCHED + timedelta(minutes=1)}]}
    tables = {AccountAPI.Table: lambda uid: {"UID": uid, "Environment": uid, "Balance": 9.0}, SecurityAPI.Table: lambda uid: {"Ticker": "EURUSD"}}
    db = SimpleNamespace(records=lambda schema, table, condition, parameters: rows[table], first=lambda schema, table, condition, parameters: tables[table](parameters["uid"]))
    account, positions = RehearsalAPI._opened_(db, "Trading.Demo", LAUNCHED, LAUNCHED + timedelta(days=1))
    assert account["UID"] == "Demo" and account["Balance"] == 5000.0
    assert [(position["Security"], position["Direction"]) for position in positions] == [("EURUSD", "Buy"), ("EURUSD", "Sell")]

def test_the_replay_runs_the_code_about_to_go_live_on_the_demo_accounts_terms(monkeypatch, tmp_path):
    """The replay runs in the given folder with the account's terms, leaves out the ones the book does not know, reads closed and open positions, and a failure is raised with its reason."""
    calls = []
    def execute(command: list, cwd: Path, **kwargs) -> subprocess.CompletedProcess:
        """Record the command and write what a backtest exports."""
        calls.append((command, cwd))
        export = Path(command[command.index("--run") + 1]) / "Output" / "Export"
        export.mkdir(parents=True)
        (export / "Trades.csv").write_text("Security,UID,Position,Direction,EntryTimestamp\nEURUSD,-2,-1,Buy,2026-12-01T03:01:00.5\nEURUSD,-3,-1,Buy,2026-12-01T03:01:00.5\nGBPUSD,-2,-1,Sell,2026-12-01T03:02:00.5\n", encoding="utf-8")
        (export / "Positions.csv").write_text("Security,UID,Direction,EntryTimestamp\nEURUSD,-1,Buy,2026-12-01T03:01:00.5\nEURUSD,-4,Sell,2026-12-01T03:03:00.5\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")
    monkeypatch.setattr(Deployment.subprocess, "run", execute)
    monkeypatch.setattr(Rehearsal, "inspect_temporary", lambda *parts: tmp_path.joinpath(*parts))
    account = {"Provider": "Broker", "Asset": "EUR", "Balance": 5000.0, "AccountType": "Hedged", "Leverage": 100, "AssetDigits": 2, "MarginMode": "Max", "MarginStopLevel": None}
    judge, settings = RehearsalAPI(database="Tests"), DeploymentAPI.parse(ARGUMENTS)
    twin = judge._twin_(settings, tmp_path, account, LAUNCHED, LAUNCHED + timedelta(days=1))
    assert [(position["Security"], position["Direction"], position["EntryTimestamp"].minute) for position in twin] == [("EURUSD", "Buy", 1), ("GBPUSD", "Sell", 2), ("EURUSD", "Sell", 3)]
    command, folder = calls[0]
    assert folder == tmp_path and [command[command.index(name) + 1] for name in ("--ticker", "--chart", "--account-balance", "--provider")] == ["EURUSD,GBPUSD", "GBPUSD", "5000.0", "Broker"]
    assert "--account-stop-out-level" not in command
    monkeypatch.setattr(Deployment.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", "No tape"))
    with pytest.raises(RuntimeError, match="No tape"): judge._twin_(settings, tmp_path, account, LAUNCHED, LAUNCHED + timedelta(days=1))