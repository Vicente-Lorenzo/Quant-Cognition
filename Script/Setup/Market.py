"""Setup.Market: creates the Market schema (the Tick hypertable, the Download record and the Gap record)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Gap import GapAPI
from Library.Market.Tape import TapeAPI
from Script.Task import migrate, provision

def populate_market(db):
    """Creates the tick hypertable and the download and gap tables.

    Args:
        db: The open database.
    """
    TapeAPI.create(db)
    migrate(db, DownloadAPI)
    migrate(db, GapAPI)

def main(database="Quant"):
    """Creates the Market schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Market", populate_market, database=database, detail="Schema + Tick Hypertable + Download + Gap")

if __name__ == "__main__":
    raise SystemExit(main())