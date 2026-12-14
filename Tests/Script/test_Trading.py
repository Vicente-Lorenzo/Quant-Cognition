from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from Library.Database.Dataframe import pl
from Library.Scheduler.Run import RunStatus
from Library.System.Deployment import DeploymentAPI
from Library.Utility.Path import traceback_root
import Script.Trading.Kill as Kill
from Script.Trading.Deployment import DeploymentServiceAPI

ARGUMENTS = "--strategy Test --ticker EURUSD,GBPUSD --chart GBPUSD --timeframe Minute --account 123456 --parameters \"Tests/Golden/Matrix/Golden 21.yml\" --timeout 120"

class FakeManagerAPI:

    def __init__(self, tasks: list[dict], runs: dict = None) -> None:
        self.Tasks = {task["UID"]: task for task in tasks}
        self.Runs = runs or {}
        self.Halted = []

    def task(self, uid):
        return self.Tasks.get(uid)

    def tasks(self, *, workflow=None, enabled=None):
        return [task for task in self.Tasks.values() if task.get("WID") == workflow]

    def runs(self, *, task=None, limit=None):
        return [self.Runs[task]] if task in self.Runs else []

    def run(self, uid):
        return {"UID": uid, "TID": "Trading.Drill"} if uid == "abc" else None

    def halt(self, uid, reason, by=None):
        self.Halted.append((uid, reason, by))
        self.Tasks[uid]["Enabled"] = False
        return True

class FakeClientAPI:

    def __init__(self, positions: list[dict], orders: list[dict], closed: list) -> None:
        self.book = SimpleNamespace(positions=lambda legacy=False: pl.DataFrame(positions), orders=lambda legacy=False: pl.DataFrame(orders))
        self.execution = SimpleNamespace(close_position=lambda ids, legacy=False: closed.append(("Positions", ids)), close_order=lambda ids, legacy=False: closed.append(("Orders", ids)))

class FakeBrokerAPI:

    def __init__(self, positions: list[dict], orders: list[dict]) -> None:
        self.Closed = []
        self._positions_, self._orders_ = positions, orders

    @contextmanager
    def client(self, account):
        yield FakeClientAPI(self._positions_, self._orders_, self.Closed)

def _deployment_(uid: str, name: str, arguments: str = ARGUMENTS) -> dict:
    return {"UID": uid, "Name": name, "WID": "Trading", "Path": DeploymentServiceAPI.path(), "Arguments": arguments, "Enabled": True}

def test_the_runner_hands_the_connector_its_settings_and_its_task_as_the_label():
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(ARGUMENTS + ' --run "C:/Runs/abc"'))
    service._manager_ = FakeManagerAPI([_deployment_("Trading.Drill", "Drill")])
    assert service._identify_()["Name"] == "Drill"
    parameters = service._parameters_(traceback_root())
    assert (parameters["Strategy"], parameters["SymbolText"], parameters["Deployment"], parameters["Root"], parameters["Timeout"], parameters["Handshake"]) == ("Test", "EURUSD", "Trading.Drill", "", 120, 180)
    assert parameters["Parameters"].endswith("Golden 21.yml")

def test_the_runner_runs_only_through_its_scheduler_task_and_stops_when_it_is_turned_off():
    service = DeploymentServiceAPI(settings=DeploymentAPI.parse(ARGUMENTS))
    service._manager_ = FakeManagerAPI([_deployment_("Trading.Drill", "Drill")])
    with pytest.raises(LookupError): service._identify_()
    service._uid_ = "Trading.Drill"
    assert service._stopping_() is False
    service._manager_.Tasks["Trading.Drill"]["Enabled"] = False
    assert service._stopping_() is True

def test_the_kill_switch_halts_every_deployment_and_closes_only_what_each_one_opened(monkeypatch):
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
    class HalfBrokerAPI(FakeBrokerAPI):

        @contextmanager
        def client(self, account):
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