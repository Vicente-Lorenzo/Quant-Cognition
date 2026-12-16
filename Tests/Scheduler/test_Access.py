"""Tests of role based access to tasks, workflows and runs, and of how the executor and the command line carry the acting user."""
import sys
import time
import threading

import psutil
import pytest

from Library.Auth import AccessLevel, AuthAPI, RoleAPI, UserAPI
from Library.Scheduler import WorkflowAPI, TaskAPI, RunAPI, TaskType, Kind, RunStatus, ExecutorAPI, ManagerAPI, SchedulerAPI
from Library.Scheduler.Main import SchedulerCommandAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Utility.Datetime import utc_now

DATABASE = "Tests"

ADMIN = "admin"
MODERATOR = "moderator"
EDITOR = "editor"
VIEWER = "viewer"

class RecordingManagerAPI(ManagerAPI):
    """Manager that records the tasks it would start instead of spawning them."""

    def __init__(self, **kwargs):
        """Create the manager with an empty list of spawned tasks."""
        super().__init__(**kwargs)
        self.spawned = []

    def _spawn_(self, tid, cycle=None, retry=0, manual=False, arguments=None, auditor=None):
        """Record the task and the auditor instead of starting a process."""
        self.spawned.append((tid, auditor))

@pytest.fixture(scope="module")
def manager(server):
    """Recreate the Scheduler and Auth schemas in the Tests database with one user per role and return a recording manager."""
    with PostgresDatabaseAPI(database=DATABASE) as conn:
        conn.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Scheduler" CASCADE'))
        conn.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Auth" CASCADE'))
        AuthAPI.migrate(conn)
        for uid, role in ((ADMIN, RoleAPI.Administrator), (MODERATOR, RoleAPI.Moderator), (EDITOR, RoleAPI.Editor), (VIEWER, RoleAPI.Viewer)):
            UserAPI(UID=uid, Email=f"{uid}@test.com", Name=uid, Role=role.name, Active=True, db=conn).save(by="Test")
        SchedulerAPI.migrate(conn)
    return RecordingManagerAPI(database=DATABASE)

@pytest.fixture
def clean(manager):
    """Delete every task and workflow after the test."""
    yield
    manager.spawned.clear()
    for row in manager.tasks(): manager.delete_task(row["UID"])
    for row in manager.workflows(): manager.delete_workflow(row["UID"])

def task(manager, uid, *, by, **fields):
    """Create a Python task through the manager on behalf of a user, with fields that can be overridden."""
    return manager.create_task(by=by, **{"UID": uid, "Name": uid, "Type": TaskType.Python, "Kind": Kind.Scheduled, "Path": "x", **fields})

def test_a_created_task_is_owned_and_owner_only(manager, clean):
    """A new task belongs to its creator and no other role than an Administrator may view or run it."""
    created = task(manager, "t-own", by=EDITOR)
    assert created.Owner == EDITOR and created.RunRole is None and created.EditRole is None
    row = manager.task("t-own")
    assert manager.access(row, manager.principal(EDITOR)) == AccessLevel.Edit
    assert manager.access(row, manager.principal(MODERATOR)) == AccessLevel.Denied
    assert manager.access(row, manager.principal(ADMIN)) == AccessLevel.Edit
    with pytest.raises(PermissionError, match="may not run"):
        manager.run_task("t-own", by=MODERATOR)

def test_a_threshold_opens_running_but_not_editing(manager, clean):
    """A run threshold lets a viewer run a task but not edit, disable or delete it, while a role at the edit threshold can."""
    task(manager, "t-run", by=EDITOR, RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    row = manager.task("t-run")
    assert manager.access(row, manager.principal(VIEWER)) == AccessLevel.Run
    manager.run_task("t-run", by=VIEWER)
    assert manager.spawned == [("t-run", VIEWER)]
    for action in (lambda: manager.update_task("t-run", by=VIEWER, Name="Renamed"), lambda: manager.disable_task("t-run", by=VIEWER), lambda: manager.delete_task("t-run", by=VIEWER)):
        with pytest.raises(PermissionError, match="may not edit"):
            action()
    assert manager.update_task("t-run", by=MODERATOR, Name="Renamed") is not None

def test_a_threshold_cannot_exceed_the_setter(manager, clean):
    """A user cannot set a threshold above their own role, and Public is not a valid threshold."""
    with pytest.raises(ValueError, match="above your own role Editor"):
        task(manager, "t-high", by=EDITOR, RunRole=RoleAPI.Editor.name, EditRole=RoleAPI.Moderator.name)
    with pytest.raises(ValueError, match="cannot be Public"):
        task(manager, "t-public", by=ADMIN, RunRole=RoleAPI.Public.name)

def test_an_unknown_user_is_refused_and_the_framework_is_trusted(manager, clean):
    """An unknown user cannot create or run a task, while a call without a user (the framework) is allowed."""
    with pytest.raises(PermissionError, match="signed-in user"):
        task(manager, "t-stranger", by="stranger")
    created = task(manager, "t-framework", by=None, Owner=ADMIN, RunRole=RoleAPI.Administrator.name, EditRole=RoleAPI.Administrator.name)
    assert RoleAPI.parse(created.RunRole) is RoleAPI.Administrator
    with pytest.raises(PermissionError):
        manager.run_task("t-framework", by="stranger")
    manager.run_task("t-framework")
    assert manager.spawned == [("t-framework", None)]

def test_a_non_administrator_may_not_plant_an_owner(manager, clean):
    """Only an Administrator can create a task owned by another user."""
    with pytest.raises(PermissionError, match="may only own what they create"):
        task(manager, "t-planted", by=EDITOR, Owner=VIEWER)
    assert task(manager, "t-assigned", by=ADMIN, Owner=VIEWER).Owner == VIEWER

def test_create_never_overwrites_a_task_the_caller_cannot_edit(manager, clean):
    """Creating a task with the UID of an existing one that the caller cannot edit is refused and leaves it unchanged."""
    task(manager, "t-mine", by=ADMIN)
    with pytest.raises(PermissionError, match="may not edit"):
        task(manager, "t-mine", by=EDITOR)
    assert manager.task("t-mine")["Owner"] == ADMIN

def test_only_the_owner_or_an_administrator_transfers(manager, clean):
    """Only the owner or an Administrator can change the owner of a task."""
    task(manager, "t-hand", by=MODERATOR, RunRole=RoleAPI.Editor.name, EditRole=RoleAPI.Editor.name)
    with pytest.raises(PermissionError, match="Only the owner or an Administrator"):
        manager.update_task("t-hand", by=EDITOR, Owner=EDITOR)
    assert manager.update_task("t-hand", by=MODERATOR, Owner=EDITOR) is not None
    assert manager.task("t-hand")["Owner"] == EDITOR

def test_joining_a_workflow_needs_edit_on_it(manager, clean):
    """Adding a task to a workflow, on creation or on update, requires edit access to that workflow."""
    manager.create_workflow(by=ADMIN, UID="w-admin", Name="Admin", Kind=Kind.Manual.name)
    with pytest.raises(PermissionError, match="Workflow Join: Failed"):
        task(manager, "t-join", by=EDITOR, WID="w-admin")
    manager.create_workflow(by=EDITOR, UID="w-editor", Name="Editor", Kind=Kind.Manual.name)
    assert task(manager, "t-join", by=EDITOR, WID="w-editor").WID == "w-editor"
    with pytest.raises(PermissionError, match="Workflow Join: Failed"):
        manager.update_task("t-join", by=EDITOR, WID="w-admin")

def test_a_workflow_is_linked_and_run_under_its_own_thresholds(manager, clean):
    """Linking and unlinking tasks and deleting a workflow require edit access, while a viewer can run a workflow whose run threshold allows it."""
    manager.create_workflow(by=EDITOR, UID="w-run", Name="Run", Kind=Kind.Manual.name, RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    for uid in ("t-a", "t-b"): task(manager, uid, by=EDITOR, WID="w-run")
    with pytest.raises(PermissionError, match="Workflow Link: Failed"):
        manager.link("w-run", "t-a", "t-b", by=VIEWER)
    assert manager.link("w-run", "t-a", "t-b", by=EDITOR) is not None
    cycle = manager.run_workflow("w-run", by=VIEWER)
    assert cycle and manager.spawned == [("t-a", VIEWER)]
    with pytest.raises(PermissionError, match="Workflow Unlink: Failed"):
        manager.unlink("w-run", "t-a", "t-b", by=VIEWER)
    with pytest.raises(PermissionError, match="Workflow Delete: Failed"):
        manager.delete_workflow("w-run", by=VIEWER)

def test_resolving_a_run_needs_run_on_its_task(manager, clean):
    """Approving, rejecting or deleting a run requires run access to its task, and an approval records the auditor."""
    task(manager, "t-gate", by=EDITOR, RunRole=RoleAPI.Editor.name, EditRole=RoleAPI.Editor.name, RequiresApproval=True)
    with PostgresDatabaseAPI(database=DATABASE) as conn:
        RunAPI(UID="r-approve", TID="t-gate", Status="Approving", db=conn).save(by="Test")
        RunAPI(UID="r-reject", TID="t-gate", Status="Reviewing", db=conn).save(by="Test")
    with pytest.raises(PermissionError, match="Task Approve: Failed"):
        manager.approve("r-approve", by=VIEWER)
    assert manager.approve("r-approve", by=EDITOR) is True
    assert manager.run("r-approve")["Auditor"] == EDITOR
    with pytest.raises(PermissionError, match="Task Reject: Failed"):
        manager.reject("r-reject", by=VIEWER)
    with pytest.raises(PermissionError, match="Task Delete: Failed"):
        manager.delete_run("r-approve", by=VIEWER)
    assert manager.delete_run("r-approve", by=EDITOR) is True

def test_skipping_records_the_principal(manager, clean):
    """Skipping a task is refused to an unknown user and records the acting user as the auditor."""
    task(manager, "t-skip", by=EDITOR, RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    with pytest.raises(PermissionError, match="Task Skip: Failed"):
        manager.skip("t-skip", by="stranger")
    assert manager.skip("t-skip", by=VIEWER).Auditor == VIEWER

def test_a_run_records_its_auditor_and_acts_as_its_owner(manager, clean, tmp_path):
    """A run records who started it and passes its owner and run folder to the script as arguments."""
    script = tmp_path / "argv.py"
    script.write_text("import sys\nprint('ARGV ' + ' '.join(sys.argv[1:]))\n", encoding="utf-8")
    created = task(manager, "t-argv", by=EDITOR, Path=str(script), RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    run = manager.run_task("t-argv", wait=True, arguments="--description probe", by=VIEWER)
    assert run.Status == RunStatus.Success.name and run.Auditor == VIEWER
    output = manager.log(run.UID)
    assert "--description probe" in output and f"--user {created.Owner}" in output and "--run" in output

def test_the_executor_appends_the_owner_only_to_argument_runs():
    """The executor adds the run folder and the owner to a command that has arguments, keeps a run folder already given, and leaves an empty command empty."""
    assert ExecutorAPI._scoped_("", "folder", "owner") == ""
    assert ExecutorAPI._scoped_("--x 1", "folder", None) == '--x 1 --run "folder"'
    assert ExecutorAPI._scoped_("--x 1", "folder", "owner") == '--x 1 --run "folder" --user "owner"'
    assert ExecutorAPI._scoped_('--x 1 --run "kept"', "folder", "owner") == '--x 1 --run "kept" --user "owner"'

def test_the_cli_carries_the_user_and_thresholds(monkeypatch):
    """The command line passes the user and only the fields it was given, including the role thresholds."""
    monkeypatch.setattr(sys, "argv", ["Scheduler", "--database", DATABASE, "--user", EDITOR, "task", "update", "--uid", "t", "--run-role", "Owner", "--edit-role", "Editor"])
    args = SchedulerCommandAPI().parse()
    assert args.user == EDITOR
    assert SchedulerCommandAPI._fields_(args, TaskAPI) == {"UID": "t", "RunRole": "Owner", "EditRole": "Editor"}
    monkeypatch.setattr(sys, "argv", ["Scheduler", "--database", DATABASE, "workflow", "update", "--uid", "w"])
    assert SchedulerCommandAPI._fields_(SchedulerCommandAPI().parse(), WorkflowAPI) == {"UID": "w"}

def test_the_cli_prints_the_status_a_skip_closed_with(manager, clean, capsys):
    """Skipping from the command line prints the final status of the skipped run."""
    task(manager, "t-cli-skip", by=EDITOR, RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    assert SchedulerCommandAPI().main(["--database", DATABASE, "--user", VIEWER, "task", "skip", "--uid", "t-cli-skip"]) == 0
    assert "Task 't-cli-skip' skipped · Success" in capsys.readouterr().out

def test_the_cli_prints_the_status_a_waited_run_finished_with(manager, clean, capsys, tmp_path):
    """Running from the command line with --wait prints the final status of the run."""
    script = tmp_path / "quiet.py"
    script.write_text("print('done')", encoding="utf-8")
    task(manager, "t-cli-run", by=EDITOR, Path=str(script), RunRole=RoleAPI.Viewer.name, EditRole=RoleAPI.Editor.name)
    assert SchedulerCommandAPI().main(["--database", DATABASE, "--user", VIEWER, "task", "run", "--uid", "t-cli-run", "--wait"]) == 0
    assert "finished · Success" in capsys.readouterr().out

def test_a_missed_heartbeat_does_not_end_the_run(manager, clean):
    """A heartbeat that cannot be written does not raise and still updates the run in memory."""
    executor = ExecutorAPI(database="NoSuchDatabase")
    run = RunAPI(UID="beat-probe", TID="none")
    executor._beat_(run)
    assert run.Heartbeat is not None

def test_a_runner_that_fails_takes_its_child_with_it(manager, clean, tmp_path, monkeypatch):
    """When the executor fails while following a run, its child process is terminated."""
    script, marker = tmp_path / "sleeper.py", tmp_path / "pid.txt"
    script.write_text("; ".join(["import os, time", f"open(r'{marker}', 'w').write(str(os.getpid()))", "time.sleep(120)"]), encoding="utf-8")
    created = task(manager, "t-sleeper", by=ADMIN, Path=str(script))
    executor = ExecutorAPI(database=DATABASE)
    def failing(log, cursor, run):
        """Raise once the child has written its process id, otherwise return the cursor."""
        if marker.exists() and marker.read_text(encoding="utf-8"): raise RuntimeError("Probe failure")
        return cursor
    monkeypatch.setattr(executor, "_follow_", failing)
    with pytest.raises(RuntimeError, match="Probe failure"):
        executor.run(created)
    child = int(marker.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while psutil.pid_exists(child) and time.monotonic() < deadline: time.sleep(0.1)
    assert not psutil.pid_exists(child)
def test_a_runner_whose_run_was_closed_elsewhere_stands_down(manager, clean, tmp_path):
    """When another process closes the run, the executor stops its child, finishes and leaves the closed status unchanged."""
    script, marker = tmp_path / "sleeper.py", tmp_path / "pid.txt"
    script.write_text("; ".join(["import os, time", f"open(r'{marker}', 'w').write(str(os.getpid()))", "time.sleep(120)"]), encoding="utf-8")
    created = task(manager, "t-stand-down", by=ADMIN, Path=str(script))
    executor, finished = ExecutorAPI(database=DATABASE, heartbeat=0.3), []
    runner = threading.Thread(target=lambda: finished.append(executor.run(created)), daemon=True)
    runner.start()
    deadline = time.monotonic() + 30
    while not (marker.exists() and marker.read_text(encoding="utf-8")) and time.monotonic() < deadline: time.sleep(0.1)
    stopped = utc_now()
    with PostgresDatabaseAPI(database=DATABASE) as db:
        db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Status": RunStatus.Failure.name, "StoppedAt": stopped}, condition='"TID" = :tid:', parameters={"tid": "t-stand-down"})
    runner.join(timeout=30)
    assert not runner.is_alive() and finished
    child = int(marker.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while psutil.pid_exists(child) and time.monotonic() < deadline: time.sleep(0.1)
    assert not psutil.pid_exists(child)
    with PostgresDatabaseAPI(database=DATABASE) as db:
        row = db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', parameters={"tid": "t-stand-down"})
    assert row["Status"] == RunStatus.Failure.name and row["StoppedAt"] == stopped and row["ExitCode"] is None