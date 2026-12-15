"""Database.Record: deletes the expired rows of the Logging schema, and the run and notification history past its own horizon."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Logging.Log import LogAPI
from Library.Database import PostgresDatabaseAPI
from Library.Notification.Message import MessageAPI
from Library.Scheduler.Run import RunAPI
from Library.Utility.File import PruneAPI
from Script.Task import attempt

def prune_records(database: str = "Quant", days: int = PruneAPI.DAYS, history: int = 90) -> str:
    """
    Deletes the expired rows and returns what went, as the task's outcome.

    Args:
        database: The database to clean.
        days: The horizon of the log rows, in days.
        history: The horizon of the finished temporary runs, their empty cycles and the sent notifications, in days;
            a kept run (`Persistent` or `Favorite`) is never deleted.

    Returns:
        The counts removed and both horizons.
    """
    with PostgresDatabaseAPI(database=database) as db:
        logs = LogAPI.prune(db=db, days=days)
        runs, cycles = RunAPI.prune(db, history)
        messages = MessageAPI.prune(db, history)
    return f"{logs} Log Rows · {days} Days · {runs} Runs · {cycles} Cycles · {messages} Notifications · {history} Days"

def main(database: str = "Quant", days: int = PruneAPI.DAYS, history: int = 90) -> int:
    """Runs the cleanup and returns the task's exit code."""
    with LoggingAPI() as log: return attempt(log, "Record", lambda: prune_records(database, days, history), operation="Cleanup")

if __name__ == "__main__":
    raise SystemExit(main())