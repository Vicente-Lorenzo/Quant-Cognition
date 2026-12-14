"""Database.Record: deletes the expired rows of the Logging schema."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Logging.Log import LogAPI
from Library.Database import PostgresDatabaseAPI
from Library.Utility.File import PruneAPI
from Script.Task import attempt

def prune_records(database: str = "Quant", days: int = PruneAPI.DAYS) -> int:
    """Deletes the log rows older than the horizon in days and returns how many went."""
    with PostgresDatabaseAPI(database=database) as db: return LogAPI.prune(db=db, days=days)

def main(database: str = "Quant", days: int = PruneAPI.DAYS) -> int:
    """Runs the cleanup and returns the task's exit code."""
    with LoggingAPI() as log: return attempt(log, "Record", lambda: f"{prune_records(database, days)} Rows · {days} Days", operation="Cleanup")

if __name__ == "__main__":
    raise SystemExit(main())