"""Setup.Recovery: creates the Recovery schema, whose Snapshot table holds the state each live deployment saves after every change."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Recovery import SnapshotAPI
from Script.Task import migrate, provision

def setup_recovery(db):
    """Creates the Snapshot table.

    Args:
        db: The open database.
    """
    migrate(db, SnapshotAPI)

def main(database="Quant"):
    """Creates the Recovery schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Recovery", setup_recovery, database=database, detail="Schema + 1 Table")

if __name__ == "__main__":
    raise SystemExit(main())