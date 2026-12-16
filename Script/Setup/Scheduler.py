"""Setup.Scheduler: creates the Scheduler schema (Workflow, Task, Dependency, Cycle, Run and Alert) with its indexes, the triggers that wake the daemon and raise alerts, and moves the run logs of older runs into the Logging table."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging.Log import LogAPI
from Library.Scheduler.Run import RunAPI
from Library.Scheduler.Scheduler import SchedulerAPI
from Library.Logging import LoggingAPI
from Library.Utility.IO import read_text
from Script.Setup.Auth import setup_auth
from Script.Task import provision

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
    SchedulerAPI.migrate(db)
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