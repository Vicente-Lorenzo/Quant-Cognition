"""Tests for `Script.Install`: the declared workflows are acyclic, point to runnable scripts, report their phases and follow the declared order, and `register` is idempotent."""
import pytest

from Library.Scheduler import CoordinatorAPI, ManagerAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Utility.Path import traceback_root
from Script.Install import bootstrap, register, ALERTS, RETIRED, STANDALONE, WORKFLOWS

DATABASE = "Tests"
ROOT = traceback_root()

def test_definitions_are_acyclic_dags():
    """Task UIDs are unique, every edge joins two tasks of its workflow and no workflow has a cycle."""
    uids = [task["uid"] for workflow in WORKFLOWS for task in workflow["tasks"]]
    assert len(uids) == len(set(uids))
    for workflow in WORKFLOWS:
        members = [task["uid"] for task in workflow["tasks"]]
        for predecessor, successor in workflow["edges"]:
            assert predecessor in members and successor in members
        assert CoordinatorAPI.acyclic(members, workflow["edges"])

def test_task_artifacts_exist_and_are_runnable():
    """Every declared task points to an existing script with a main guard."""
    for workflow in WORKFLOWS:
        for task in workflow["tasks"]:
            source = ROOT / task["path"]
            assert source.is_file()
            text = source.read_text(encoding="utf-8")
            assert 'if __name__ == "__main__":' in text

def test_every_registered_task_reports_its_phases_through_the_shared_plumbing():
    """Every script reports its lifecycle phases through the shared wrappers, and every standalone task is a command."""
    plumbing = ("attempt(", "provision(", "CommandAPI", ".serve()", "ProgressAPI.phase")
    for workflow in WORKFLOWS:
        for task in workflow["tasks"]:
            text = (ROOT / task["path"]).read_text(encoding="utf-8")
            assert any(marker in text for marker in plumbing), task["uid"]
    for task in STANDALONE: assert "CommandAPI" in (ROOT / task["path"]).read_text(encoding="utf-8")

def test_the_data_services_start_in_the_order_each_one_needs():
    """The Data workflow's edges and services are exactly the declared ones."""
    data = next(workflow for workflow in WORKFLOWS if workflow["uid"] == "Data")
    assert set(data["edges"]) == {("Data.Credential", "Data.Universe"), ("Data.Universe", "Data.Market"), ("Data.Market", "Data.Book"), ("Data.Credential", "Data.Calendar")}
    assert {task["uid"] for task in data["tasks"] if task["kind"].name == "Service"} == {"Data.Universe", "Data.Market", "Data.Book", "Data.Calendar"}

def test_the_maintenance_workflows_run_one_after_the_other_and_no_service_waits_for_them():
    """Only the maintenance workflows follow each other; the services and the setup wait for nothing."""
    assert {workflow["uid"]: workflow.get("after") for workflow in WORKFLOWS} == {"Setup": None, "Machine": None, "Database": "Machine", "Python": "Database", "Data": None, "App": None, "Notification": None, "Trading": None}

def test_every_task_is_named_in_two_words_and_lives_where_its_identifier_says():
    """Each workflow and task has a two-word name, and each task's path follows from its UID."""
    for workflow in WORKFLOWS:
        assert len(workflow["name"].split()) == 2, workflow["uid"]
        for task in workflow["tasks"]: assert len(task["name"].split()) == 2 and task["path"] == f"Script/{task['uid'].replace('.', '/')}.py", task["uid"]

@pytest.fixture(scope="module")
def prepared():
    """Creates the Tests database when absent, resets its Credential schema and bootstraps it; returns its name."""
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database=DATABASE): admin.create(database=DATABASE)
    finally:
        admin.disconnect()
    with PostgresDatabaseAPI(database=DATABASE) as db: db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Credential" CASCADE'))
    bootstrap(DATABASE)
    return DATABASE

def test_register_is_idempotent(prepared):
    """Registering twice yields exactly the declared workflows, tasks, edges and alerts and none of the retired tasks; the test then deletes what it registered."""
    manager = ManagerAPI(database=DATABASE)
    with manager.scope():
        register(manager)
        register(manager)
    for workflow in WORKFLOWS:
        assert manager.workflow(workflow["uid"]) is not None
        assert len(manager.tasks(workflow=workflow["uid"])) == len(workflow["tasks"])
        assert len(manager.dependencies(workflow["uid"])) == len(workflow["edges"])
    for alert in ALERTS: assert manager.alert(alert["uid"])["WID"] == alert["wid"]
    for uid in RETIRED: assert manager.task(uid) is None
    for workflow in WORKFLOWS:
        for task in workflow["tasks"]: manager.delete_task(task["uid"])
        manager.delete_workflow(workflow["uid"])