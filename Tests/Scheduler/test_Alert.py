"""Tests of scheduler alerts: messages on run status changes, audiences and severities, halting, service crash handling and recovery notices."""
import sys
import uuid
import subprocess
from datetime import timedelta

import pytest

from Library.Auth import AuthAPI, UserAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Notification import MessageAPI, NotificationAPI
from Library.Scheduler import AlertAPI, ExecutorAPI, Kind, ManagerAPI, RunAPI, RunEvent, RunStatus, SchedulerAPI, TaskAPI, TaskType
from Library.Utility.Datetime import utc_now

DATABASE = "Tests"

class FakeHandleAPI:
    """Stand-in for a process handle with a fixed return code and process id."""

    def __init__(self, code=None, pid=None) -> None:
        """Create the handle with its return code and process id."""
        self.returncode = code
        self.pid = pid

    def poll(self):
        """Return the return code, None while the process is running."""
        return self.returncode

@pytest.fixture(scope="module")
def manager(server):
    """Recreate the Scheduler, Auth and Notification schemas in the Tests database with an owner, a viewer, one workflow and three service tasks, and return a manager."""
    with PostgresDatabaseAPI(database=DATABASE) as db:
        db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Scheduler" CASCADE'))
        db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Auth" CASCADE'))
        db.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{MessageAPI.Schema}" CASCADE'))
        AuthAPI.migrate(db)
        UserAPI(UID="owner", Email="owner@test.com", Name="Administrator", Role="Administrator", Active=True, db=db).save(by="Test")
        UserAPI(UID="viewer", Email="viewer@test.com", Name="Viewer", Role="Viewer", Active=True, db=db).save(by="Test")
        SchedulerAPI.migrate(db)
    manager = ManagerAPI(database=DATABASE)
    manager.create_workflow(UID="wf-alert", Name="Alert Workflow", Owner="owner", Kind=Kind.Service, Enabled=True, Waits=True)
    for uid, wid in (("a-member", "wf-alert"), ("a-other", None), ("a-quiet", "wf-alert")):
        manager.create_task(UID=uid, Name=f"Task {uid}", Owner="owner", RunRole="Administrator", EditRole="Administrator", WID=wid, Type=TaskType.Python, Kind=Kind.Service, Path="Jobs/None.py", Enabled=True)
    return manager

@pytest.fixture(autouse=True)
def clean():
    """Empty the alert, message and run tables before every test."""
    with PostgresDatabaseAPI(database=DATABASE) as db:
        for schema, table in ((AlertAPI.Schema, AlertAPI.Table), (MessageAPI.Schema, MessageAPI.Table), (RunAPI.Schema, RunAPI.Table)):
            if db.exists(schema=schema, table=table): db.remove(schema=schema, table=table, condition="TRUE")

def _run_(tid: str, status: str) -> str:
    """Insert a service run with a status for a task and return its UID."""
    uid = uuid.uuid4().hex
    with PostgresDatabaseAPI(database=DATABASE) as db: RunAPI(UID=uid, TID=tid, Kind=Kind.Service.name, Status=status, StartedAt=utc_now(), Heartbeat=utc_now(), db=db).save(by="Test")
    return uid

def _status_(uid: str, status: str, exit_code=None) -> None:
    """Set the status and exit code of a run."""
    with PostgresDatabaseAPI(database=DATABASE) as db: db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Status": status, "ExitCode": exit_code}, condition='"UID" = :uid:', parameters={"uid": uid})

def _messages_() -> list[dict]:
    """Return every notification message, oldest first."""
    with PostgresDatabaseAPI(database=DATABASE) as db: return db.records(schema=MessageAPI.Schema, table=MessageAPI.Table, order='"CreatedAt" ASC')

def test_halted_is_an_end_state_reached_from_running():
    """A running run can be halted, and Halted is one of the ended statuses."""
    machine = RunAPI.machine()
    machine.perform(RunEvent.Start, None)
    machine.perform(RunEvent.Halt, None)
    assert machine.At.Name == RunStatus.Halted.name and RunStatus.Halted.name in RunAPI.Ended

def test_a_task_alert_writes_one_message_when_its_run_reaches_a_watched_status(manager):
    """A task alert writes one pending message, with the exit code, when a run reaches a watched status."""
    manager.create_alert(TID="a-member", Statuses="Failure, Halted", Audience="Operations", Severity="Critical")
    run = _run_("a-member", RunStatus.Running.name)
    assert _messages_() == []
    _status_(run, RunStatus.Failure.name, 3)
    messages = _messages_()
    assert [(row["Audience"], row["Severity"], row["Text"], row["Source"], row["Status"]) for row in messages] == [("Operations", "Critical", "Task a-member · Failure · Exit 3", run, "Pending")]

def test_a_workflow_alert_covers_its_tasks_and_an_alert_on_no_target_covers_every_task(manager):
    """A workflow alert covers the tasks of that workflow and an alert without a target covers every task."""
    manager.create_alert(WID="wf-alert", Statuses="Failure", Audience="Operations")
    manager.create_alert(Statuses="Halted", Audience="Owner", Severity="Critical")
    _run_("a-member", RunStatus.Failure.name)
    _run_("a-other", RunStatus.Failure.name)
    _run_("a-other", RunStatus.Halted.name)
    assert sorted((row["Audience"], row["Text"]) for row in _messages_()) == [("Operations", "Task a-member · Failure"), ("Owner", "Task a-other · Halted")]

def test_a_heartbeat_or_an_unchanged_status_writes_nothing(manager):
    """A heartbeat update with an unchanged status writes no new message."""
    manager.create_alert(TID="a-member", Statuses="Running", Audience="Operations")
    run = _run_("a-member", RunStatus.Running.name)
    assert len(_messages_()) == 1
    with PostgresDatabaseAPI(database=DATABASE) as db: db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Status": RunStatus.Running.name, "Heartbeat": utc_now()}, condition='"UID" = :uid:', parameters={"uid": run})
    assert len(_messages_()) == 1

def test_two_alerts_for_one_audience_send_one_message_at_the_higher_severity(manager):
    """Two alerts for the same audience and run produce one message at the higher severity."""
    manager.create_alert(WID="wf-alert", Statuses="Failure", Audience="Operations", Severity="Warning")
    manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations", Severity="Critical")
    _run_("a-member", RunStatus.Failure.name)
    assert [(row["Audience"], row["Severity"]) for row in _messages_()] == [("Operations", "Critical")]

def test_a_disabled_alert_is_silent_until_enabled(manager):
    """A disabled alert writes nothing until it is enabled."""
    alert = manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations", Enabled=False)
    _run_("a-member", RunStatus.Failure.name)
    assert _messages_() == []
    assert manager.enable_alert(alert.UID)
    _run_("a-member", RunStatus.Failure.name)
    assert len(_messages_()) == 1

def test_an_alert_never_blocks_a_run_write(manager):
    """A run is saved even when the message table cannot be written."""
    manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations")
    with PostgresDatabaseAPI(database=DATABASE) as db: db.executeone(QueryAPI(f'DROP TABLE "{MessageAPI.Schema}"."{MessageAPI.Table}" CASCADE'))
    try:
        run = _run_("a-member", RunStatus.Failure.name)
        assert manager.run(run)["Status"] == RunStatus.Failure.name
    finally:
        with PostgresDatabaseAPI(database=DATABASE) as db: NotificationAPI.migrate(db)

def test_alert_management_checks_its_input_and_who_may_watch(manager):
    """Creating an alert rejects unknown statuses, an empty audience, an unknown severity, an unknown task and a user without the right to watch, and a valid alert can be updated, disabled and deleted."""
    with pytest.raises(ValueError): manager.create_alert(TID="a-member", Statuses="Broken", Audience="Operations")
    with pytest.raises(ValueError): manager.create_alert(TID="a-member", Statuses="Failure", Audience=" ")
    with pytest.raises(ValueError): manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations", Severity="Loud")
    with pytest.raises(ValueError): manager.create_alert(TID="no-such-task", Statuses="Failure", Audience="Operations")
    with pytest.raises(PermissionError): manager.create_alert(Statuses="Failure", Audience="Operations", by="viewer")
    with pytest.raises(PermissionError): manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations", by="viewer")
    alert = manager.create_alert(TID="a-member", Statuses="Failure", Audience="Operations", by="owner")
    assert alert.Owner == "owner" and alert.Name == "a-member · Failure"
    assert manager.update_alert(alert.UID, Statuses="Halted,Failure").Statuses == "Halted,Failure"
    assert manager.disable_alert(alert.UID) and manager.alert(alert.UID)["Enabled"] is False
    assert [row["UID"] for row in manager.alerts(task="a-member")] == [alert.UID]
    assert manager.delete_alert(alert.UID) and manager.alert(alert.UID) is None

def test_an_alert_goes_with_its_task(manager):
    """Deleting a task deletes its alerts."""
    manager.create_task(UID="a-temporary", Name="Temporary", Owner="owner", WID=None, Type=TaskType.Python, Kind=Kind.Service, Path="Jobs/None.py", Enabled=True)
    alert = manager.create_alert(TID="a-temporary", Statuses="Failure", Audience="Operations")
    assert manager.delete_task("a-temporary")
    assert manager.alert(alert.UID) is None

def test_halt_closes_the_live_run_as_halted_and_turns_the_task_off(manager):
    """Halting a task closes its live run as Halted, disables the task and sends the halted alert."""
    manager.create_alert(TID="a-quiet", Statuses="Halted", Audience="Operations", Severity="Critical")
    run = _run_("a-quiet", RunStatus.Running.name)
    assert manager.halt("a-quiet", "Unexplained position")
    row = manager.run(run)
    assert row["Status"] == RunStatus.Halted.name and row["StoppedAt"] is not None
    assert manager.task("a-quiet")["Enabled"] is False
    assert [row["Text"] for row in _messages_()] == ["Task a-quiet · Halted"]
    manager.enable_task("a-quiet")

def test_halt_marks_a_failed_last_run_and_leaves_an_older_success_alone(manager):
    """Halting marks a failed last run as Halted and keeps a successful one, and a user without rights cannot halt."""
    failed = _run_("a-quiet", RunStatus.Failure.name)
    assert manager.halt("a-quiet", "Crashed")
    assert manager.run(failed)["Status"] == RunStatus.Halted.name
    manager.enable_task("a-quiet")
    succeeded = _run_("a-quiet", RunStatus.Success.name)
    assert manager.halt("a-quiet", "Killed")
    assert manager.run(succeeded)["Status"] == RunStatus.Success.name
    manager.enable_task("a-quiet")
    with pytest.raises(PermissionError): manager.halt("a-quiet", "Mine", by="viewer")

def test_the_executor_keeps_a_run_a_task_halted_itself(manager, tmp_path):
    """A run that halts its own task is left as Halted by the executor and the task stays disabled."""
    script = tmp_path / "Halting.py"
    script.write_text("from Library.Scheduler.Manager import ManagerAPI\nManagerAPI(database='Tests').halt('a-halting', 'Asked to stop')\n", encoding="utf-8")
    manager.create_task(UID="a-halting", Name="Halting", Owner="owner", WID=None, Type=TaskType.Python, Kind=Kind.Service, Path=str(script), Enabled=True)
    run = ExecutorAPI(database=DATABASE).run(TaskAPI.parse(manager.task("a-halting")))
    assert manager.run(run.UID)["Status"] == RunStatus.Halted.name
    assert manager.task("a-halting")["Enabled"] is False

def test_a_crashed_service_fails_and_is_never_retried_by_the_executor(manager, tmp_path):
    """A service that exits with an error is recorded as a failure by the executor, which does not retry it."""
    script = tmp_path / "Crashing.py"
    script.write_text("raise SystemExit(1)\n", encoding="utf-8")
    manager.create_task(UID="a-crashing", Name="Crashing", Owner="owner", WID=None, Type=TaskType.Python, Kind=Kind.Service, Path=str(script), Enabled=True, MaxRetry=3)
    run = ExecutorAPI(database=DATABASE).run(TaskAPI.parse(manager.task("a-crashing")))
    assert manager.run(run.UID)["Status"] == RunStatus.Failure.name

def test_a_service_past_its_crash_limit_is_halted_and_stays_off(manager):
    """A service that keeps crashing beyond its retry limit is halted, disabled and no longer supervised."""
    manager.create_task(UID="a-looping", Name="Looping", Owner="owner", WID=None, Type=TaskType.Python, Kind=Kind.Service, Path="Jobs/None.py", Enabled=True, MaxRetry=2)
    scheduler = SchedulerAPI(database=DATABASE)
    scheduler._spawn_ = lambda tid, cycle=None, retry=0: FakeHandleAPI(code=1)
    with PostgresDatabaseAPI(database=DATABASE) as db:
        for _ in range(4):
            _run_("a-looping", RunStatus.Failure.name)
            scheduler._service_(db, [manager.task("a-looping")], utc_now())
        assert manager.task("a-looping")["Enabled"] is False
        assert manager.runs(task="a-looping", limit=1)[0]["Status"] == RunStatus.Halted.name
        scheduler._service_(db, [task for task in [manager.task("a-looping")] if task["Enabled"]], utc_now())
    assert "a-looping" not in scheduler._services_

def test_a_service_turned_off_is_stopped_after_its_grace(manager):
    """A service that is turned off is stopped once its grace period ends and its run is closed as a success."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        run = _run_("a-other", RunStatus.Running.name)
        scheduler = SchedulerAPI(database=DATABASE, retire=0)
        scheduler._services_["a-other"] = process
        with PostgresDatabaseAPI(database=DATABASE) as db: scheduler._service_(db, [], utc_now() + timedelta(seconds=1))
        assert process.wait(timeout=10) is not None
        assert manager.run(run)["Status"] == RunStatus.Success.name
        assert "a-other" not in scheduler._services_
    finally:
        if process.poll() is None: process.kill()

def test_a_run_closed_before_its_child_is_claimed_keeps_its_closing(manager, tmp_path, monkeypatch):
    """A run closed by someone else before the child starts keeps its closed status and ends at once."""
    script = tmp_path / "Sleeping.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    manager.create_task(UID="a-closed-early", Name="Closed Early", Owner="owner", WID=None, Type=TaskType.Python, Kind=Kind.Service, Path=str(script), Enabled=True)
    def closing(self, run, task, path):
        """Close the run as Halted instead of opening the log."""
        with PostgresDatabaseAPI(database=DATABASE) as db: db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Status": RunStatus.Halted.name, "StoppedAt": utc_now()}, condition='"UID" = :uid:', parameters={"uid": run.UID})
        return None
    monkeypatch.setattr(ExecutorAPI, "_open_log_", closing)
    run = ExecutorAPI(database=DATABASE).run(TaskAPI.parse(manager.task("a-closed-early")))
    assert manager.run(run.UID)["Status"] == RunStatus.Halted.name and run.Duration < 30

def _ended_(tid: str, status: str, *, ago: int, lived: int) -> str:
    """Insert a service run that started, then ended with a status, and return its UID.

    Args:
        ago: Seconds since the run started.
        lived: Seconds the run lasted.
    """
    uid, started = uuid.uuid4().hex, utc_now() - timedelta(seconds=ago)
    with PostgresDatabaseAPI(database=DATABASE) as db:
        RunAPI(UID=uid, TID=tid, Kind=Kind.Service.name, Status=RunStatus.Running.name, StartedAt=started, Heartbeat=started, db=db).save(by="Test")
        RunAPI(UID=uid, TID=tid, Kind=Kind.Service.name, Status=status, StartedAt=started, StoppedAt=started + timedelta(seconds=lived), Heartbeat=started, db=db).save(by="Test")
    return uid

def test_a_service_that_keeps_crashing_is_announced_once(manager):
    """Repeated quick failures of a service send one alert, and a failure after a long run sends a new one."""
    manager.create_alert(UID="al-loop", TID="a-member", Statuses="Failure", Audience="Operations", Owner="owner")
    for ago in (5000, 4900, 4800): _ended_("a-member", RunStatus.Failure.name, ago=ago, lived=45)
    assert len(_messages_()) == 1
    _ended_("a-member", RunStatus.Failure.name, ago=4000, lived=3000)
    assert len(_messages_()) == 2

def test_a_service_that_runs_steadily_again_is_announced_once(manager):
    """A service that failed and then runs steadily sends one recovery notice, to the audiences that watch its failures."""
    manager.create_alert(UID="al-back", TID="a-member", Statuses="Failure,Halted", Audience="Operations", Owner="owner")
    manager.create_alert(UID="al-other", TID="a-member", Statuses="Halted", Audience="Elsewhere", Owner="owner")
    _ended_("a-member", RunStatus.Failure.name, ago=500, lived=45)
    _run_("a-member", RunStatus.Running.name)
    scheduler = SchedulerAPI(database=DATABASE, settle=0)
    scheduler._services_["a-member"] = FakeHandleAPI()
    with PostgresDatabaseAPI(database=DATABASE) as db:
        for _ in range(3): scheduler._recover_(db, manager.task("a-member"), 1.0)
    assert [(row["Audience"], row["Severity"], row["Text"]) for row in _messages_()][1:] == [("Operations", "Info", "Task a-member · Recovered")]

def test_a_service_that_never_failed_is_not_announced_as_recovered(manager):
    """A service whose last run succeeded sends no recovery notice."""
    manager.create_alert(UID="al-fine", TID="a-member", Statuses="Failure", Audience="Operations", Owner="owner")
    _ended_("a-member", RunStatus.Success.name, ago=500, lived=45)
    _run_("a-member", RunStatus.Running.name)
    scheduler = SchedulerAPI(database=DATABASE, settle=0)
    scheduler._services_["a-member"] = FakeHandleAPI()
    with PostgresDatabaseAPI(database=DATABASE) as db: scheduler._recover_(db, manager.task("a-member"), 1.0)
    assert _messages_() == []