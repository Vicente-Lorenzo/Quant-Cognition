"""Setup.Scheduler: creates the Scheduler schema (Workflow, Task, Dependency, Cycle, Run and Alert) with its indexes, the triggers that wake the daemon and raise alerts, and moves the run logs of older runs into the Logging table."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging.Log import LogAPI
from Library.Scheduler.Workflow import Kind, WorkflowAPI
from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Dependency import DependencyAPI
from Library.Scheduler.Cycle import CycleAPI
from Library.Scheduler.Run import RunAPI, RunStatus
from Library.Scheduler.Alert import AlertAPI
from Library.Scheduler.Scheduler import SchedulerAPI
from Library.Database import QueryAPI
from Library.Logging import LoggingAPI
from Library.Notification import MessageAPI, NotificationAPI
from Library.Utility.IO import read_text
from Script.Setup.Auth import setup_auth
from Script.Setup.Logging import setup_logging
from Script.Task import migrate, provision

def setup_notify(db):
    """Creates the triggers that notify the Scheduler's channel when workflows, tasks or dependencies change, or a cycle or run is added, removed or changes status, so the daemon wakes at once.

    Args:
        db: The open database.
    """
    schema, channel = WorkflowAPI.Schema, SchedulerAPI.channel()
    db.executeone(QueryAPI(f'CREATE OR REPLACE FUNCTION "{schema}"."Notify"() RETURNS TRIGGER AS $$ BEGIN PERFORM pg_notify(\'{channel}\', \'\'); RETURN NULL; END $$ LANGUAGE plpgsql'))
    for table in (WorkflowAPI.Table, TaskAPI.Table, DependencyAPI.Table):
        db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Notify" ON "{schema}"."{table}"'))
        db.executeone(QueryAPI(f'CREATE TRIGGER "Notify" AFTER INSERT OR UPDATE OR DELETE ON "{schema}"."{table}" FOR EACH STATEMENT EXECUTE FUNCTION "{schema}"."Notify"()'))
    for table in (CycleAPI.Table, RunAPI.Table):
        db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Notify" ON "{schema}"."{table}"'))
        db.executeone(QueryAPI(f'CREATE TRIGGER "Notify" AFTER INSERT OR DELETE ON "{schema}"."{table}" FOR EACH STATEMENT EXECUTE FUNCTION "{schema}"."Notify"()'))
        db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "NotifyStatus" ON "{schema}"."{table}"'))
        db.executeone(QueryAPI(f'CREATE TRIGGER "NotifyStatus" AFTER UPDATE ON "{schema}"."{table}" FOR EACH ROW WHEN (OLD."Status" IS DISTINCT FROM NEW."Status") EXECUTE FUNCTION "{schema}"."Notify"()'))

def setup_alert(db):
    """Creates the trigger that turns a run's status into the messages its alerts ask for; a service that keeps failing is announced once, until it has run steadily again."""
    schema, message = WorkflowAPI.Schema, f'"{MessageAPI.Schema}"."{MessageAPI.Table}"'
    alert, task, now = f'"{schema}"."{AlertAPI.Table}"', f'"{schema}"."{TaskAPI.Table}"', "timezone('UTC', clock_timestamp())"
    text = 'concat_ws(\' · \', coalesce(t."Name", NEW."TID"), NEW."Status", CASE WHEN NEW."ExitCode" IS NOT NULL THEN \'Exit \' || NEW."ExitCode" END)'
    rank = 'CASE a."Severity" WHEN \'Critical\' THEN 2 WHEN \'Warning\' THEN 1 ELSE 0 END'
    matched = 'a."Enabled" AND NEW."Status" = ANY(string_to_array(a."Statuses", \',\')) AND (a."TID" = NEW."TID" OR (a."TID" IS NULL AND (a."WID" IS NULL OR a."WID" = t."WID")))'
    previous = f'SELECT r."Status" FROM "{schema}"."{RunAPI.Table}" r WHERE r."TID" = NEW."TID" AND r."UID" <> NEW."UID" AND r."StartedAt" <= NEW."StartedAt" ORDER BY r."StartedAt" DESC NULLS LAST LIMIT 1'
    repeated = f'NEW."Kind" = \'{Kind.Service.name}\' AND NEW."Status" = \'{RunStatus.Failure.name}\' AND COALESCE(NEW."StoppedAt" - NEW."StartedAt" < interval \'5 minutes\', FALSE) AND COALESCE(({previous}) = \'{RunStatus.Failure.name}\', FALSE)'
    # A service that keeps failing within five minutes of the previous failure is announced only once
    body = (f'IF {repeated} THEN RETURN NULL; END IF; '
            f'INSERT INTO {message} ("UID", "Audience", "Severity", "Text", "Source", "CreatedAt", "Status", "UpdatedAt", "UpdatedBy") '
            f'SELECT DISTINCT ON (a."Audience") replace(CAST(gen_random_uuid() AS text), \'-\', \'\'), a."Audience", a."Severity", {text}, NEW."UID", {now}, \'Pending\', {now}, \'Scheduler\' '
            f'FROM {alert} a LEFT JOIN {task} t ON t."UID" = NEW."TID" WHERE {matched} ORDER BY a."Audience", {rank} DESC; '
            f'IF FOUND THEN PERFORM pg_notify(\'{NotificationAPI.channel()}\', \'\'); END IF;')
    db.executeone(QueryAPI(f'CREATE OR REPLACE FUNCTION "{schema}"."Alert"() RETURNS TRIGGER AS $$ BEGIN BEGIN {body} EXCEPTION WHEN OTHERS THEN RAISE WARNING \'Alert Failed · %\', SQLERRM; END; RETURN NULL; END $$ LANGUAGE plpgsql'))
    db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Alert" ON "{schema}"."{RunAPI.Table}"'))
    db.executeone(QueryAPI(f'CREATE TRIGGER "Alert" AFTER INSERT ON "{schema}"."{RunAPI.Table}" FOR EACH ROW EXECUTE FUNCTION "{schema}"."Alert"()'))
    db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "AlertStatus" ON "{schema}"."{RunAPI.Table}"'))
    db.executeone(QueryAPI(f'CREATE TRIGGER "AlertStatus" AFTER UPDATE OF "Status" ON "{schema}"."{RunAPI.Table}" FOR EACH ROW WHEN (OLD."Status" IS DISTINCT FROM NEW."Status") EXECUTE FUNCTION "{schema}"."Alert"()'))

def setup_index(db):
    """Creates the indexes on runs and cycles; the newest-first ones serve the latest-run lookups.

    Args:
        db: The open database.
    """
    schema = WorkflowAPI.Schema
    db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Run_TID_StartedAt_idx"'))
    db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_TID_StartedAt_Latest_idx" ON "{schema}"."{RunAPI.Table}" ("TID", "StartedAt" DESC NULLS LAST)'))
    db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_CID_idx" ON "{schema}"."{RunAPI.Table}" ("CID")'))
    db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_Status_idx" ON "{schema}"."{RunAPI.Table}" ("Status")'))
    db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Cycle_WID_StartedAt_idx"'))
    db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Cycle_WID_StartedAt_Latest_idx" ON "{schema}"."{CycleAPI.Table}" ("WID", "StartedAt" DESC NULLS LAST)'))

def migrate_runs(db):
    """Moves the log files of runs without a Logging row into the Logging table; files that are gone or unreadable are skipped.

    Args:
        db: The open database.

    Returns:
        The number of runs migrated.
    """
    schema, table = RunAPI.Schema, RunAPI.Table
    pending = db.select(schema=schema, table=table, columns=["UID", "TID", "Log", "StartedAt", "StoppedAt", "Status"], condition='"LID" IS NULL AND "Log" IS NOT NULL')
    if pending.is_empty(): return 0
    migrated = 0
    for row in pending.iter_rows(named=True):
        source = Path(row["Log"])
        if not source.is_file(): continue
        try: content = read_text(source, safe=False, errors="replace")
        except OSError: continue
        record = LogAPI.start(db, source=row["TID"], level=row["Status"], path=source, started=row["StartedAt"], by="Migration")
        record.stop(content, records=content.count("\n"), dropped=0, truncated=False, by="Migration", stopped=row["StoppedAt"])
        db.update(schema=schema, table=table, data={"LID": record.UID}, condition='"UID" = :uid:', parameters={"uid": row["UID"]})
        migrated += 1
    db.commit()
    return migrated

def setup_scheduler(db):
    """Creates the whole Scheduler schema, with the Logging and Notification schemas it depends on.

    Args:
        db: The open database.
    """
    setup_logging(db)
    NotificationAPI.migrate(db)
    db.create(schema=WorkflowAPI.Schema)
    migrate(db, WorkflowAPI, TaskAPI, DependencyAPI, CycleAPI, RunAPI, AlertAPI)
    setup_index(db)
    setup_notify(db)
    setup_alert(db)
    migrate_runs(db)

def setup_all(db):
    """Creates the Auth and Scheduler schemas.

    Args:
        db: The open database.
    """
    setup_auth(db)
    setup_scheduler(db)

def main(database="Quant"):
    """Creates the Scheduler schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Scheduler", setup_all, database=database, detail="Schema + 6 Tables")

if __name__ == "__main__":
    raise SystemExit(main())