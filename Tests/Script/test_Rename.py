"""Tests for `Script.Setup.Rename`: the Portfolio to Book migration of the schema and of two tasks with their runs and edges, against the `Tests` database."""
import pytest

import Script.Setup.Rename as Rename
from Library.Auth import UserAPI
from Library.Utility.Datetime import utc_now
from Library.Database.Query import QueryAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Scheduler import WorkflowAPI, TaskAPI, DependencyAPI, RunAPI, ManagerAPI, CoordinatorAPI, Kind, TaskType
from Script.Install import OWNER
from Script.Setup.Auth import setup_auth
from Script.Setup.Scheduler import setup_scheduler

DATABASE = "Tests"
SCHEMAS = ("Rename Old", "Rename New")
TASKS = ("Setup.Universe", "Setup.Portfolio", "Setup.Book", "Setup.Indicator", "Data.Market", "Data.Portfolio", "Data.Book")

def _clear_(db, created: list) -> None:
    """Removes the test tasks with their runs and edges, the workflows the fixture created and the test schemas.

    Args:
        db: The open database.
        created: The UIDs of the workflows to delete.
    """
    for uid in TASKS:
        db.remove(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :uid:', parameters={"uid": uid})
        db.remove(schema=DependencyAPI.Schema, table=DependencyAPI.Table, condition='"Predecessor" = :uid: OR "Successor" = :uid:', parameters={"uid": uid})
        db.remove(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
    for uid in created: db.remove(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
    for schema in SCHEMAS: db.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))

@pytest.fixture
def layout(monkeypatch):
    """Builds the old layout: Setup and Data workflows with the Portfolio tasks, their edges, a run, and a schema with a row; yields, then removes everything.

    Args:
        monkeypatch: The pytest patcher; points the module at two test schemas.
    """
    monkeypatch.setattr(Rename, "SCHEMA", SCHEMAS)
    created = []
    with PostgresDatabaseAPI(database=DATABASE) as db:
        setup_auth(db)
        setup_scheduler(db)
        if db.first(schema=UserAPI.Schema, table=UserAPI.Table, condition='"UID" = :uid:', parameters={"uid": OWNER}) is None: UserAPI(UID=OWNER, Email=OWNER, Name="Administrator", Role="Administrator", Active=True, db=db).save(by="Test")
        _clear_(db, [])
        for uid, kind in (("Setup", Kind.Manual), ("Data", Kind.Scheduled)):
            if db.first(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid}) is not None: continue
            WorkflowAPI(UID=uid, Name=uid, Owner=OWNER, Kind=kind.name, Enabled=True, Waits=True, db=db).save(by="Test")
            created.append(uid)
        for uid, kind in (("Setup.Universe", Kind.Scheduled), ("Setup.Portfolio", Kind.Scheduled), ("Setup.Indicator", Kind.Scheduled), ("Data.Market", Kind.Service), ("Data.Portfolio", Kind.Service)):
            TaskAPI(UID=uid, Name=uid, Owner=OWNER, WID=uid.split(".")[0], Type=TaskType.Python.name, Kind=kind.name, Path=f"Script/{uid.replace('.', '/')}.py", Enabled=False, Waits=True, Tolerates=False, MaxRetry=0, RetryDelay=15, db=db).save(by="Test")
        for workflow, predecessor, successor in (("Setup", "Setup.Universe", "Setup.Portfolio"), ("Setup", "Setup.Portfolio", "Setup.Indicator"), ("Data", "Data.Market", "Data.Portfolio")): CoordinatorAPI.link(db, workflow, predecessor, successor)
        RunAPI(UID="rename-run", TID="Data.Portfolio", Status="Success", Retry=0, StartedAt=utc_now(), StoppedAt=utc_now(), db=db).save(by="Test")
        db.executeone(QueryAPI(f'CREATE SCHEMA "{SCHEMAS[0]}"'))
        db.executeone(QueryAPI(f'CREATE TABLE "{SCHEMAS[0]}"."Account" ("UID" integer)'))
        db.executeone(QueryAPI(f'INSERT INTO "{SCHEMAS[0]}"."Account" VALUES (7)'))
    yield
    with PostgresDatabaseAPI(database=DATABASE) as db: _clear_(db, created)

def test_the_rename_moves_the_schema_and_both_tasks_with_their_runs_and_edges(layout):
    """The schema keeps its rows under the new name, both tasks move with their declared path and name, their disabled state, runs and edges, and the plan is empty afterwards."""
    with PostgresDatabaseAPI(database=DATABASE) as db: schema, tasks = Rename._plan_(db)
    assert schema and [(old, new, runs) for old, new, runs in tasks] == [("Setup.Portfolio", "Setup.Book", 0), ("Data.Portfolio", "Data.Book", 1)]
    Rename._apply_(DATABASE, schema, tasks)
    manager = ManagerAPI(database=DATABASE)
    assert manager.task("Setup.Portfolio") is None and manager.task("Data.Portfolio") is None
    assert manager.task("Data.Book")["Path"] == "Script/Data/Book.py" and manager.task("Data.Book")["Kind"] == Kind.Service.name and manager.task("Data.Book")["Enabled"] is False
    assert manager.task("Setup.Book")["Path"] == "Script/Setup/Book.py" and manager.run("rename-run")["TID"] == "Data.Book"
    assert sorted((row["Predecessor"], row["Successor"]) for row in manager.dependencies("Setup") if "Setup.Book" in (row["Predecessor"], row["Successor"])) == [("Setup.Book", "Setup.Indicator"), ("Setup.Universe", "Setup.Book")]
    assert [(row["Predecessor"], row["Successor"]) for row in manager.dependencies("Data") if "Data.Book" in (row["Predecessor"], row["Successor"])] == [("Data.Market", "Data.Book")]
    with PostgresDatabaseAPI(database=DATABASE) as db:
        assert db.executeone(QueryAPI(f'SELECT "UID" FROM "{SCHEMAS[1]}"."Account"')).fetchall(legacy=False)["UID"].to_list() == [7]
        assert Rename._plan_(db) == (False, [])

def test_a_rename_already_applied_plans_nothing(layout):
    """Applying twice leaves nothing to plan."""
    with PostgresDatabaseAPI(database=DATABASE) as db: Rename._apply_(DATABASE, *Rename._plan_(db))
    with PostgresDatabaseAPI(database=DATABASE) as db: assert Rename._plan_(db) == (False, [])