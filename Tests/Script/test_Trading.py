"""Tests for the trading scripts: a deployment hands the Connector its settings and runs only through its Scheduler task, and the kill switch halts every deployment and closes only what each one opened."""
import os
import subprocess
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from Library.Auth.Role import RoleAPI
from Library.Database.Dataframe import pl
from Library.Scheduler.Manager import ManagerAPI
from Library.Scheduler.Run import RunStatus
from Library.System.Deployment import DeploymentAPI
from Library.Utility.Path import inspect_application, traceback_root
import Library.System.Deployment as Settings
import Script.Trading.Deployment as Deployment
import Script.Trading.Kill as Kill
from Script.Trading.Deployment import DeploymentServiceAPI

ARGUMENTS = "--strategy Test --ticker EURUSD,GBPUSD --chart GBPUSD --timeframe Minute --account 123456 --parameters \"Tests/Golden/Matrix/Golden 21.yml\" --timeout 120"

class FakeManagerAPI:
    """A Scheduler manager double holding tasks and runs in memory and recording the halts."""

    def __init__(self, tasks: list[dict], runs: dict = None) -> None:
        """
        Args:
            tasks: The task rows.
            runs: The newest run row of each task UID.
        """
        self.Tasks = {task["UID"]: task for task in tasks}
        self.Runs = runs or {}
        self.Halted = []

    def task(self, uid):
        """Returns a task by UID, or None."""
        return self.Tasks.get(uid)

    def tasks(self, *, workflow=None, enabled=None):
        """Returns the tasks of a workflow."""
        return [task for task in self.Tasks.values() if task.get("WID") == workflow]

    def runs(self, *, task=None, limit=None):
        """Returns the newest run of a task as a list, or an empty list."""
        return [self.Runs[task]] if task in self.Runs else []

    def run(self, uid):
        """Returns the run `abc`, which belongs to the `Trading.Drill` task, or None for any other UID."""
        return {"UID": uid, "TID": "Trading.Drill"} if uid == "abc" else None

    def halt(self, uid, reason, by=None):
        """Records the halt and disables the task."""
        self.Halted.append((uid, reason, by))
        self.Tasks[uid]["Enabled"] = False
        return True

class FakeClientAPI:
    """A broker client double with fixed positions and orders that records what is closed."""

    def __init__(self, positions: list[dict], orders: list[dict], closed: list) -> None:
        """
        Args:
            positions: The open positions.
            orders: The pending orders.
            closed: The list that collects the `(kind, ids)` of each close.
        """
        self.book = SimpleNamespace(positions=lambda legacy=False: pl.DataFrame(positions), orders=lambda legacy=False: pl.DataFrame(orders))
        self.execution = SimpleNamespace(close_position=lambda ids, legacy=False: closed.append(("Positions", ids)), close_order=lambda ids, legacy=False: closed.append(("Orders", ids)))

class FakeBrokerAPI:
    """A broker access double that opens `FakeClientAPI` for any account."""

    def __init__(self, positions: list[dict], orders: list[dict]) -> None:
        """
        Args:
            positions: The open positions.
            orders: The pending orders.
        """
        self.Closed = []
        self._positions_, self._orders_ = positions, orders

    @contextmanager
    def client(self, account):
        """Yields a client over the fixed positions and orders."""
        yield FakeClientAPI(self._positions_, self._orders_, self.Closed)

def _deployment_(uid: str, name: str, arguments: str = ARGUMENTS) -> dict:
    """Builds the row of a deployment task of the Trading workflow.

    Args:
        uid: The task UID.
        name: The task name.
        arguments: The deployment's command line.
    """
    return {"UID": uid, "Name": name, "WID": "Trading", "Path": DeploymentServiceAPI.path(), "Arguments": arguments, "Enabled": True}

def test_the_runner_hands_the_connector_its_settings_and_its_task_as_the_label():
    """The runner finds its task from its run, and builds the Connector's parameters from the settings: the strategy, the tickers but the chart, the task as the deployment label and the timeouts."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(ARGUMENTS + ' --run "C:/Runs/abc"'))
    service._manager_ = FakeManagerAPI([_deployment_("Trading.Drill", "Drill")])
    assert service._identify_()["Name"] == "Drill"
    parameters = service._parameters_(traceback_root())
    assert (parameters["Strategy"], parameters["SymbolText"], parameters["Deployment"], parameters["Root"], parameters["Timeout"], parameters["Handshake"]) == ("Test", "EURUSD", "Trading.Drill", "", 120, 180)
    assert parameters["Parameters"].endswith("Golden 21.yml")

FLOOR = "Mandates:\n  Fast: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30}\n"

def _floor_(folder: Path, text: str = FLOOR, risk: float = 1.0) -> str:
    """Writes a file of mandates and their parameters as a run leaves them, and returns the arguments of a deployment that takes them.

    Args:
        folder: The folder that receives them.
        text: The file.
        risk: The risk percentage of the second mandate.
    """
    (folder / "Parameters").mkdir(parents=True)
    (folder / "Portfolio.yml").write_text(text, encoding="utf-8")
    for name, value in (("Fast EURUSD", 1.0), ("Fast USDJPY", risk)): (folder / "Parameters" / f"{name}.yml").write_text(f"MoneyManagement: {{RiskPercentage: {value}}}", encoding="utf-8")
    return f'--portfolio "{(folder / "Portfolio.yml").as_posix()}" --parameters "{(folder / "Parameters").as_posix()}" --account 123456'

def test_the_runner_hands_the_connector_the_file_of_several_strategies(tmp_path):
    """With a file of mandates the Connector gets its path and the folder of parameters, and neither a strategy nor symbols, which the file names."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(_floor_(tmp_path)))
    service._uid_ = "Trading.Drill"
    parameters = service._parameters_(traceback_root())
    assert Path(parameters["Portfolio"]) == tmp_path / "Portfolio.yml" and Path(parameters["Parameters"]) == tmp_path / "Parameters" and not {"Strategy", "SymbolText"} & set(parameters)

@pytest.mark.parametrize("change, tested", [({}, True), ({"text": FLOOR.replace("M30", "H1")}, False), ({"risk": 2.0}, False),
                                            ({"text": FLOOR + "  Late: {Strategy: Trend, Products: [GBPUSD], Timeframe: H1, Trial: 2023-01-04}\n"}, True)])
def test_a_file_of_several_strategies_counts_as_tested_when_a_backtest_ran_the_same(monkeypatch, tmp_path, change, tested):
    """A backtest of the same file with the same parameters of every mandate lets it run, whatever mandates are on trial; another timeframe in the file, or other parameters of one mandate, does not."""
    monkeypatch.setattr(Deployment, "inspect_temporary", lambda *folders: tmp_path / "Runs")
    monkeypatch.setattr(Deployment, "inspect_persistent", lambda *folders: tmp_path / "None")
    _floor_(tmp_path / "Runs" / "One" / "Input", **change)
    (tmp_path / "Runs" / "One" / "Run.json").write_text('{"System": "Backtesting", "Strategy": "Test"}', encoding="utf-8")
    assert DeploymentServiceAPI(settings=DeploymentAPI.parse(_floor_(tmp_path)))._tested_() is tested

def test_a_single_strategy_is_not_tested_by_a_run_of_several(monkeypatch, tmp_path):
    """The parameters of one mandate of a file say nothing of a deployment that names the strategy itself."""
    monkeypatch.setattr(Deployment, "inspect_temporary", lambda *folders: tmp_path / "Runs")
    monkeypatch.setattr(Deployment, "inspect_persistent", lambda *folders: tmp_path / "None")
    _floor_(tmp_path / "Runs" / "One" / "Input")
    (tmp_path / "Runs" / "One" / "Run.json").write_text('{"System": "Backtesting", "Strategy": "Test"}', encoding="utf-8")
    single = (tmp_path / "Runs" / "One" / "Input" / "Parameters" / "Fast EURUSD.yml").as_posix()
    assert DeploymentServiceAPI(settings=DeploymentAPI.parse(f'--strategy Test --ticker EURUSD --timeframe M30 --account 1 --parameters "{single}"'))._tested_() is False

@pytest.mark.parametrize("break_, reason", [(lambda folder: (folder / "Portfolio.yml").unlink(), "No file of mandates at"), (lambda folder: (folder / "Portfolio.yml").write_text("Mandates: {A: {Strategy: Nobody}}", encoding="utf-8"), "Portfolio File: Refused"),
                                            (lambda folder: (folder / "Parameters" / "Fast USDJPY.yml").unlink(), "No parameters of Fast USDJPY in")])
def test_a_deployment_of_a_broken_file_is_refused_with_the_reason(monkeypatch, tmp_path, break_, reason):
    """A missing or wrong file, or a mandate without its parameters, is told before anything starts."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(_floor_(tmp_path)))
    break_(tmp_path)
    service._uid_, service._vault_ = "Trading.Drill", SimpleNamespace(administrator=lambda: None, resolve=lambda **kwargs: "password")
    netted = {"AccountType": "Netted"}
    monkeypatch.setattr(Deployment, "PostgresDatabaseAPI", lambda database: nullcontext(SimpleNamespace(first=lambda **kwargs: netted)))
    for name, value in {"_tested_": True, "_matched_": True, "_behind_": [], "_orphans_": 0, "_neighbors_": []}.items(): monkeypatch.setattr(service, name, lambda *args, value=value: value)
    problems = service._preflight_(_deployment_("Trading.Drill", "Drill"), {"Live": False, "Login": 1}, tmp_path)
    assert len(problems) == 1 and problems[0].startswith(reason)

def test_a_neighbor_on_a_netting_account_whose_products_are_unknown_refuses_the_start(monkeypatch, tmp_path):
    """On a netting account two deployments may not trade one product, so one whose file cannot be read could be trading it."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(_floor_(tmp_path)))
    service._uid_, service._vault_ = "Trading.Drill", SimpleNamespace(administrator=lambda: None, resolve=lambda **kwargs: "password")
    monkeypatch.setattr(Deployment, "PostgresDatabaseAPI", lambda database: nullcontext(SimpleNamespace(first=lambda **kwargs: {"AccountType": "Netted"})))
    others = [({"Name": "Same"}, DeploymentAPI.parse(ARGUMENTS)), ({"Name": "Broken"}, DeploymentAPI.parse("--portfolio None.yml --parameters None --account 1"))]
    for name, value in {"_tested_": True, "_matched_": True, "_behind_": [], "_orphans_": 0, "_neighbors_": others}.items(): monkeypatch.setattr(service, name, lambda *args, value=value: value)
    first, second = service._preflight_(_deployment_("Trading.Drill", "Drill"), {"Live": False, "Login": 1}, traceback_root())
    assert first == "Same trades EURUSD on the same netting account" and second.startswith("Broken may trade the same on the same netting account · Portfolio File: Refused")

def test_a_file_that_only_newer_code_reads_is_refused_before_anything_starts(monkeypatch, tmp_path):
    """The run reads the file with the code it is pinned to, so the start asks that code too and not only its own."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(_floor_(tmp_path)))
    monkeypatch.setattr(service, "_tested_", lambda: True)
    assert service._inputs_(traceback_root()) == []
    assert [problem.startswith("The pinned code cannot read the file") for problem in service._inputs_(tmp_path)] == [True]

def test_the_runner_runs_only_through_its_scheduler_task_and_stops_when_it_is_turned_off():
    """The runner refuses to start without a Scheduler run, and stops once its task is disabled."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(ARGUMENTS))
    service._manager_ = FakeManagerAPI([_deployment_("Trading.Drill", "Drill")])
    with pytest.raises(LookupError): service._identify_()
    service._uid_ = "Trading.Drill"
    assert service._stopping_() is False
    service._manager_.Tasks["Trading.Drill"]["Enabled"] = False
    assert service._stopping_() is True

def _waiting_(monkeypatch, rounds: list, patience: float = 60.0, enabled: bool = True):
    """Builds a deployment whose data services are behind as `rounds` says, one entry for each look, the last one repeating.

    Returns:
        The service and the list of the sleeps it took between two looks.
    """
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(ARGUMENTS), patience=patience)
    service._manager_, service._uid_ = FakeManagerAPI([{**_deployment_("Trading.Drill", "Drill"), "Enabled": enabled}]), "Trading.Drill"
    looks, slept = list(rounds), []
    monkeypatch.setattr(service, "_behind_", lambda: looks.pop(0) if len(looks) > 1 else looks[0])
    monkeypatch.setattr(service, "stopped", lambda timeout=None: bool(slept.append(timeout)) if timeout else False)
    return service, slept

def test_a_deployment_waits_for_the_data_services_that_started_with_it(monkeypatch):
    """A deployment that starts before its data services have caught up waits for them instead of being refused, and one that finds them running does not wait."""
    service, slept = _waiting_(monkeypatch, [["Data.Market", "Data.Book"], ["Data.Market"], []])
    assert service._await_() is True and len(slept) == 2
    service, slept = _waiting_(monkeypatch, [[]])
    assert service._await_() is True and slept == []

def test_the_wait_for_the_data_services_ends_with_its_patience_or_with_the_task(monkeypatch):
    """Services that never catch up are left to the pre-flight once the patience is over, and turning the task off ends the wait at once."""
    service, slept = _waiting_(monkeypatch, [["Data.Market"]], patience=0.0)
    assert service._await_() is True and slept == []
    service, slept = _waiting_(monkeypatch, [["Data.Market"]], enabled=False)
    assert service._await_() is False and slept == []

@pytest.mark.parametrize("status, pid, running", [("Running", "own", True), ("Initializing", "own", False), ("Running", "gone", False), ("Running", None, False), (None, None, False)])
def test_a_service_counts_as_running_only_while_its_process_lives(status, pid, running):
    """The row of a service killed with the Scheduler still says `Running` until its lease ends, so its process is checked too."""
    number = {"own": os.getpid(), "gone": 2 ** 31 - 8, None: None}[pid]
    manager = SimpleNamespace(runs=lambda task, limit: [{"Status": status, "PID": number}] if status is not None else [])
    assert ManagerAPI.running(manager, "Data.Market") is running

@pytest.mark.parametrize("live, refused, reasons, judged", [(False, False, [], 0), (True, False, ["5.0 of 14 days on demo"], 1), (True, True, ["No backtest of these parameters among the run folders"], 0)])
def test_only_a_live_account_needs_a_demo_first(monkeypatch, tmp_path, live, refused, reasons, judged):
    """A live deployment starts only when its demo passed, a demo one is never asked, and the replay is not run for a start that something else already refuses."""
    (tmp_path / "Parameters.yml").write_text("{}", encoding="utf-8")
    service, calls = DeploymentServiceAPI(settings=DeploymentAPI.parse(f"--strategy Test --ticker EURUSD --timeframe Minute --account 123456 --parameters \"{(tmp_path / 'Parameters.yml').as_posix()}\"")), []
    administrator = (None, RoleAPI.Administrator)
    service._uid_, service._manager_ = "Trading.Drill", SimpleNamespace(principal=lambda owner: administrator)
    service._vault_ = SimpleNamespace(administrator=lambda: None, resolve=lambda **kwargs: "password")
    service._rehearsal_ = SimpleNamespace(judge=lambda settings, root: calls.append(root) or ["5.0 of 14 days on demo"])
    monkeypatch.setattr(Deployment, "PostgresDatabaseAPI", lambda database: nullcontext(SimpleNamespace(first=lambda **kwargs: None)))
    for name, value in {"_tested_": not refused, "_matched_": True, "_behind_": [], "_orphans_": 0}.items(): monkeypatch.setattr(service, name, lambda *args, value=value: value)
    task = {**_deployment_("Trading.Drill", "Drill"), "Owner": "User", "RunRole": RoleAPI.Administrator.name, "EditRole": RoleAPI.Administrator.name}
    assert service._preflight_(task, {"Live": live, "Login": 1}, tmp_path) == reasons and len(calls) == judged

@pytest.fixture
def repository(tmp_path, monkeypatch):
    """Points the runner at a throwaway repository of two commits and its own data folder, with the cBot's build replaced by a file naming the code it was built from."""
    folder = tmp_path / "Repository"
    folder.mkdir()
    def git(*arguments: str) -> str:
        """Runs git in the repository and returns its output."""
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *arguments], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    commits = []
    for content in ("first", "second"):
        (folder / "Code.txt").write_text(content, encoding="utf-8")
        git("add", "Code.txt")
        git("commit", "-q", "-m", content)
        commits.append(git("rev-parse", "HEAD"))
    def build(code) -> None:
        """Writes the cBot of a copy."""
        (code / "Sources" / "Robots").mkdir(parents=True)
        (code / "Sources" / "Robots" / "Connector.algo").write_text((code / "Code.txt").read_text(encoding="utf-8"), encoding="utf-8")
    for module in (Deployment, Settings): monkeypatch.setattr(module, "traceback_root", lambda: folder)
    monkeypatch.setattr(Settings, "inspect_persistent", lambda *folders: (tmp_path / "Data").joinpath(*folders))
    monkeypatch.setattr(DeploymentServiceAPI, "_build_", staticmethod(build))
    return SimpleNamespace(Folder=folder, Commits=commits)

def pinned(commit: str):
    """Returns the code folder of a deployment pinned to a commit."""
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(f"{ARGUMENTS} --commit {commit}"))
    service._uid_ = "Trading.Drill"
    return service._root_()

def test_a_pinned_copy_keeps_its_code_and_shares_the_data_folder_of_the_repository(repository):
    """Editing the repository leaves the copy as it was, and the copy carries the application's name, which is what names the data folder."""
    code = pinned(repository.Commits[0])
    (repository.Folder / "Code.txt").write_text("edited", encoding="utf-8")
    assert pinned(repository.Commits[0]) == code and code.name == inspect_application()
    assert (code / "Code.txt").read_text(encoding="utf-8") == "first"

def test_a_changed_commit_runs_the_new_code(repository):
    """A deployment pinned to another commit runs that commit's code and cBot, never the copy made for the earlier one."""
    earlier, later = pinned(repository.Commits[0]), pinned("HEAD")
    assert earlier != later and pinned(repository.Commits[1][:8]) == later
    assert [(code / "Sources" / "Robots" / "Connector.algo").read_text(encoding="utf-8") for code in (earlier, later)] == ["first", "second"]

def test_an_unknown_commit_is_refused_by_name(repository):
    """A commit the repository does not have is an error that names it."""
    with pytest.raises(LookupError, match="nowhere"): pinned("nowhere")

def test_a_pinned_cbot_is_built_without_publishing(tmp_path, monkeypatch):
    """The build keeps the cBot in the copy, since publishing would replace the repository's, and a failed one reports the compiler's output."""
    commands = []
    def run(command, **options):
        """Records the build and writes its cBot."""
        commands.append([str(argument) for argument in command])
        output = Path(command[command.index("--output") + 1])
        output.mkdir(parents=True)
        (output / "Connector.algo").write_bytes(b"algo")
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    (tmp_path / "Sources" / "Robots").mkdir(parents=True)
    monkeypatch.setattr(Deployment.subprocess, "run", run)
    DeploymentServiceAPI._build_(tmp_path)
    assert "-p:AlgoPublish=False" in commands[0] and (tmp_path / "Sources" / "Robots" / "Connector.algo").read_bytes() == b"algo"
    monkeypatch.setattr(Deployment.subprocess, "run", lambda command, **options: SimpleNamespace(returncode=1, stdout="error CS1002", stderr=""))
    with pytest.raises(RuntimeError, match="CS1002"): DeploymentServiceAPI._build_(tmp_path)

def test_a_cbot_is_compared_with_the_enums_of_its_own_code(tmp_path):
    """A pinned copy stays valid after the repository's enums change, and a cBot behind its own Python is still caught."""
    assert DeploymentServiceAPI._matched_(traceback_root())
    (tmp_path / "Script" / "Setup").mkdir(parents=True)
    (tmp_path / "Script" / "Setup" / "Enum.py").write_text("def render_all(): return 'earlier · enums'", encoding="utf-8")
    generated = tmp_path / "Sources" / "Robots" / "Connector" / "Connector" / "Enum.cs"
    generated.parent.mkdir(parents=True)
    generated.write_text("earlier · enums", encoding="utf-8")
    assert DeploymentServiceAPI._matched_(tmp_path)
    generated.write_text("stale", encoding="utf-8")
    assert not DeploymentServiceAPI._matched_(tmp_path)

def test_the_kill_switch_halts_every_deployment_and_closes_only_what_each_one_opened(monkeypatch):
    """The switch halts every deployment, closes the positions and orders carrying each task's label and nothing else, skips a task with unreadable arguments, and reports each kill to Operations."""
    manager = FakeManagerAPI([_deployment_("Trading.A", "A"), _deployment_("Trading.B", "B"), _deployment_("Trading.Broken", "Broken", "--strategy Test"), {"UID": "Data.Market", "WID": "Data", "Path": "Script/Data/Market.py"}], runs={"Trading.A": {"PID": None, "Status": RunStatus.Running.name}})
    broker = FakeBrokerAPI([{"PositionID": 1, "Label": "Trading.A"}, {"PositionID": 2, "Label": "Manual"}, {"PositionID": 3, "Label": "Trading.B"}], [{"OrderID": 7, "Label": "Trading.A"}])
    sent = []
    monkeypatch.setattr(Kill, "ManagerAPI", lambda database: manager)
    monkeypatch.setattr(Kill, "BrokerAPI", lambda database: broker)
    monkeypatch.setattr(Kill, "NotificationAPI", lambda database: SimpleNamespace(notify=lambda audience, severity, text, source=None: sent.append((audience, severity.name, text))))
    assert Kill.KillCommandAPI(wait=0.0).main(["--user", "owner"]) == 0
    assert manager.Halted == [("Trading.A", "Killed", "owner"), ("Trading.B", "Killed", "owner")]
    assert ("Positions", [1]) in broker.Closed and ("Orders", [7]) in broker.Closed and ("Positions", [3]) in broker.Closed
    assert all(2 not in ids for _, ids in broker.Closed)
    assert sent[0][:2] == ("Operations", "Critical") and "A · Killed · 2 positions closed · 2 orders cancelled" in sent[0][2]

def test_the_kill_switch_still_closes_the_others_when_one_broker_fails(monkeypatch):
    """A broker that fails leaves the other deployments closed; the failure is reported, the exit code is 1 and the other deployment is reported as killed."""
    class HalfBrokerAPI(FakeBrokerAPI):
        """A broker double that cannot reach one account."""

        @contextmanager
        def client(self, account):
            """Yields a client, or raises `ConnectionError` for the unreachable account."""
            if str(account) == "111111": raise ConnectionError("Broker unreachable")
            yield FakeClientAPI(self._positions_, self._orders_, self.Closed)

    manager = FakeManagerAPI([_deployment_("Trading.A", "A", ARGUMENTS.replace("123456", "111111")), _deployment_("Trading.B", "B")])
    broker = HalfBrokerAPI([{"PositionID": 1, "Label": "Trading.A"}, {"PositionID": 3, "Label": "Trading.B"}], [{"OrderID": 7, "Label": "Trading.A"}])
    sent = []
    monkeypatch.setattr(Kill, "ManagerAPI", lambda database: manager)
    monkeypatch.setattr(Kill, "BrokerAPI", lambda database: broker)
    monkeypatch.setattr(Kill, "NotificationAPI", lambda database: SimpleNamespace(notify=lambda audience, severity, text, source=None: sent.append((source, text))))
    assert Kill.KillCommandAPI(wait=0.0).main(["--user", "owner"]) == 1
    assert [uid for uid, _, _ in manager.Halted] == ["Trading.A", "Trading.B"] and ("Positions", [3]) in broker.Closed
    assert [(source, " · ".join(text.split(" · ")[:2])) for source, text in sent] == [("Trading.A", "A · Kill Failed"), ("Trading.B", "B · Killed")]