"""Tests for `Script.Setup.Workflows`: renaming the old workflows and tasks to the declared layout with their runs and cycles, and the registration that follows, against the `Tests` database."""
import pytest

import Script.Setup.Workflows as Workflows
from Library.Auth import UserAPI
from Library.Utility.Datetime import utc_now
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Scheduler import WorkflowAPI, TaskAPI, DependencyAPI, CycleAPI, RunAPI, ManagerAPI, CoordinatorAPI, Kind, TaskType
from Script.Install import OWNER, register
from Script.Setup.Auth import setup_auth
from Script.Setup.Scheduler import setup_scheduler

DATABASE = "Tests"
LAYOUT = ("Environment", "Web", "Database", "Python", "Machine", "App", "Setup")

def _clear_(db) -> None:
    """Removes the tasks, runs, edges, cycles and workflows that the tests create, under both the old and the new names.

    Args:
        db: The open database.
    """
    tasks = db.select(schema=TaskAPI.Schema, table=TaskAPI.Table, columns=["UID"], condition=f'"WID" IN ({", ".join(repr(uid) for uid in LAYOUT)})', legacy=False)["UID"].to_list()
    for uid in tasks + list(Workflows.RENAMES) + list(Workflows.RENAMES.values()):
        db.remove(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :uid:', parameters={"uid": uid})
        db.remove(schema=DependencyAPI.Schema, table=DependencyAPI.Table, condition='"Predecessor" = :uid: OR "Successor" = :uid:', parameters={"uid": uid})
        db.remove(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
    for uid in LAYOUT:
        db.remove(schema=CycleAPI.Schema, table=CycleAPI.Table, condition='"WID" = :uid:', parameters={"uid": uid})
        db.remove(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})

@pytest.fixture
def layout():
    """Builds the old layout of the Environment, Web and Setup workflows with their tasks, edges, a cycle and runs, with the tunnel disabled; yields, then removes everything."""
    with PostgresDatabaseAPI(database=DATABASE) as db:
        setup_auth(db)
        setup_scheduler(db)
        if db.first(schema=UserAPI.Schema, table=UserAPI.Table, condition='"UID" = :uid:', parameters={"uid": OWNER}) is None: UserAPI(UID=OWNER, Email=OWNER, Name="Administrator", Role="Administrator", Active=True, db=db).save(by="Test")
        _clear_(db)
        for uid, schedule in (("Environment", "0 4 * * *"), ("Web", "0 4 * * *"), ("Setup", None)): WorkflowAPI(UID=uid, Name=uid, Owner=OWNER, Kind=(Kind.Scheduled if schedule else Kind.Manual).name, Schedule=schedule, Enabled=True, Waits=True, db=db).save(by="Test")
        for uid in Workflows.RENAMES:
            service = uid in ("Web.Server", "Web.Tunnel")
            TaskAPI(UID=uid, Name=uid, Owner=OWNER, WID=uid.split(".")[0], Type=TaskType.Python.name, Kind=(Kind.Service if service else Kind.Scheduled).name, Path=f"Script/{uid.replace('.', '/')}.py", Enabled=uid != "Web.Tunnel", Waits=True, Tolerates=True, MaxRetry=0, RetryDelay=15 if service else 0, db=db).save(by="Test")
        for wid, predecessor, successor in (("Environment", "Environment.Update", "Environment.Cache"), ("Environment", "Environment.Cache", "Environment.Retention"), ("Web", "Web.Version", "Web.Tunnel"), ("Web", "Web.Tunnel", "Web.Server")): CoordinatorAPI.link(db, wid, predecessor, successor)
        CycleAPI(UID="web-cycle", WID="Web", Kind=Kind.Scheduled.name, Status="Success", StartedAt=utc_now(), StoppedAt=utc_now(), db=db).save(by="Test")
        RunAPI(UID="version-run", TID="Web.Version", CID="web-cycle", Status="Success", Retry=0, StartedAt=utc_now(), db=db).save(by="Test")
        RunAPI(UID="retention-run", TID="Environment.Retention", Status="Success", Retry=0, StartedAt=utc_now(), db=db).save(by="Test")
    yield
    with PostgresDatabaseAPI(database=DATABASE) as db: _clear_(db)

def test_the_rename_moves_every_task_with_its_runs_and_retires_the_old_workflows(layout):
    """Every task moves under its new name and workflow with its run, the cycle follows, the old workflows are retired and nothing is left to plan."""
    with PostgresDatabaseAPI(database=DATABASE) as db: plan = Workflows._plan_(db)
    assert [(old, new) for old, new, _ in plan] == list(Workflows.RENAMES.items())
    Workflows._apply_(DATABASE, plan)
    manager = ManagerAPI(database=DATABASE)
    assert all(manager.task(old) is None and manager.task(new) is not None for old, new in Workflows.RENAMES.items())
    assert manager.workflow("Environment") is None and manager.workflow("Web") is None
    assert manager.task("App.Server")["WID"] == "App" and manager.task("App.Server")["Path"] == "Script/App/Server.py"
    assert manager.task("Python.Upgrade")["Name"] == "Python Upgrade" and manager.task("Machine.Log")["WID"] == "Machine"
    assert manager.run("version-run")["TID"] == "App.Version" and manager.run("retention-run")["TID"] == "Machine.Log"
    assert manager.cycle("web-cycle")["WID"] == "App" and manager.workflow("App")["Name"] == "App Services"
    with PostgresDatabaseAPI(database=DATABASE) as db: assert Workflows._plan_(db) == []

def test_registration_after_the_rename_leaves_exactly_the_declared_layout(layout):
    """After the rename, registering leaves the declared edges and the order between the maintenance workflows."""
    with PostgresDatabaseAPI(database=DATABASE) as db: Workflows._apply_(DATABASE, Workflows._plan_(db))
    manager = ManagerAPI(database=DATABASE)
    register(manager)
    edges = {uid: sorted((row["Predecessor"], row["Successor"]) for row in manager.dependencies(uid)) for uid in ("Machine", "Database", "Python", "App")}
    assert edges == {"Machine": [("Machine.Disk", "Machine.Health"), ("Machine.Log", "Machine.Disk")], "Database": [("Database.Record", "Database.Backup"), ("Database.Record", "Database.Optimize")], "Python": [("Python.Upgrade", "Python.Cache")], "App": [("App.Server", "App.Tunnel"), ("App.Version", "App.Server")]}
    assert {uid: manager.workflow(uid)["After"] for uid in ("Machine", "Database", "Python", "App", "Data")} == {"Machine": None, "Database": "Machine", "Python": "Database", "App": None, "Data": None}

def test_registration_keeps_off_what_was_switched_off(layout):
    """Registering never re-enables a task or a workflow someone disabled."""
    with PostgresDatabaseAPI(database=DATABASE) as db: Workflows._apply_(DATABASE, Workflows._plan_(db))
    manager = ManagerAPI(database=DATABASE)
    register(manager)
    assert manager.task("App.Tunnel")["Enabled"] is False and manager.task("App.Server")["Enabled"] is True
    manager.disable_workflow("Python")
    register(manager)
    assert manager.workflow("Python")["Enabled"] is False and manager.workflow("App")["Enabled"] is True