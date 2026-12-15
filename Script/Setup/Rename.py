"""Setup.Rename: one-off migration that renames the Portfolio area to Book: the schema, and the Setup and Data tasks with their runs and dependencies."""
import sys
from pathlib import Path
from argparse import ArgumentParser

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Utility.Datetime import utc_now
from Library.Utility.Path import inspect_persistent
from Library.Utility.IO import read_json, write_json
from Library.Logging import LoggingAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Book.Book import BookAPI
from Library.Scheduler import TaskAPI, DependencyAPI, RunAPI, CoordinatorAPI
from Script.Install import WORKFLOWS

MARKER = inspect_persistent("Migrations") / "book-rename.json"
SCHEMA = ("Portfolio", BookAPI.Schema)
RENAMES = {"Setup.Portfolio": "Setup.Book", "Data.Portfolio": "Data.Book"}

def _declared_() -> dict:
    """Returns the declared tasks of the install, by UID."""
    return {task["uid"]: task for workflow in WORKFLOWS for task in workflow["tasks"]}

def _schemas_(db) -> set:
    """Returns the names of the schemas of the database."""
    rows = db.executeone(QueryAPI("SELECT nspname FROM pg_namespace")).fetchall(legacy=False)
    return set(rows["nspname"].to_list())

def _plan_(db) -> tuple:
    """Finds what is left to rename.

    Args:
        db: The open database.

    Returns:
        Whether the schema is still named `Portfolio`, and the `(old, new, runs)` of each task still under its old name.
    """
    schemas = _schemas_(db)
    schema = SCHEMA[0] in schemas and SCHEMA[1] not in schemas
    tasks = []
    for old, new in RENAMES.items():
        if db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": old}) is None: continue
        runs = db.select(schema=RunAPI.Schema, table=RunAPI.Table, columns=["UID"], condition='"TID" = :tid:', parameters={"tid": old}, legacy=False).height
        tasks.append((old, new, runs))
    return schema, tasks

def _apply_(database: str, schema: bool, tasks: list) -> None:
    """Renames the schema and moves each task under its new name, with its dependencies and runs.

    Args:
        database: The database to migrate.
        schema: Whether to rename the schema.
        tasks: The `(old, new, runs)` of each task.
    """
    declared = _declared_()
    with PostgresDatabaseAPI(database=database) as db:
        if schema: db.executeone(QueryAPI(f'ALTER SCHEMA "{SCHEMA[0]}" RENAME TO "{SCHEMA[1]}"'))
        for old, new, _ in tasks:
            row = db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": old})
            fields = {key: value for key, value in row.items() if key not in ("UpdatedAt", "UpdatedBy")}
            if db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": new}) is None: TaskAPI(**{**fields, "UID": new, "Path": declared[new]["path"], "Name": declared[new]["name"], "Description": declared[new]["description"]}, db=db).save(by="Migration")
            edges = db.select(schema=DependencyAPI.Schema, table=DependencyAPI.Table, condition='"Predecessor" = :old: OR "Successor" = :old:', parameters={"old": old}, legacy=False)
            for edge in edges.iter_rows(named=True): CoordinatorAPI.link(db, edge["WID"], new if edge["Predecessor"] == old else edge["Predecessor"], new if edge["Successor"] == old else edge["Successor"])
            db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"TID": new}, condition='"TID" = :old:', parameters={"old": old})
            db.remove(schema=DependencyAPI.Schema, table=DependencyAPI.Table, condition='"Predecessor" = :old: OR "Successor" = :old:', parameters={"old": old})
            db.remove(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :old:', parameters={"old": old})

def main(database: str = "Quant", apply: bool = False, force: bool = False) -> int:
    """Plans the rename and, with `apply`, runs it.

    Args:
        database: The database to migrate.
        apply: False for a dry run that only logs the plan.
        force: True to run again after a recorded run.

    Returns:
        The exit code: 1 when refused or failed, else 0.
    """
    with LoggingAPI() as log:
        applied = read_json(MARKER).get(database)
        if apply and not force and applied:
            log.error(lambda: f"Book Rename: Refused · Already Applied {applied}")
            return 1
        with PostgresDatabaseAPI(database=database) as db: schema, tasks = _plan_(db)
        if schema: log.info(lambda: f"Book Schema: {'Renaming' if apply else 'Planned'} ({SCHEMA[0]}) → {SCHEMA[1]}")
        for old, new, runs in tasks: log.info(lambda old=old, new=new, runs=runs: f"Book Task: {'Moving' if apply else 'Planned'} ({old}) → {new} · {runs} Runs")
        if not apply:
            log.info(lambda: f"Book Rename: Planned · {int(schema)} Schema · {len(tasks)} Tasks · Pass --apply to Write")
            return 0
        try: _apply_(database, schema, tasks)
        except Exception as error:
            log.failure(lambda error=error: f"Book Rename: Failed · Due to {error} · Rolled Back")
            return 1
        write_json(MARKER, {**read_json(MARKER), database: str(utc_now())})
        log.info(lambda: f"Book Rename: Completed · {int(schema)} Schema · {len(tasks)} Tasks · {sum(runs for _, _, runs in tasks)} Runs")
        return 0

if __name__ == "__main__":
    parser = ArgumentParser(prog="Rename", description="Renames the Portfolio area to Book: the schema, and the two tasks with their runs and dependencies")
    parser.add_argument("--database", default="Quant")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    arguments = parser.parse_args()
    raise SystemExit(main(arguments.database, arguments.apply, arguments.force))