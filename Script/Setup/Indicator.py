"""Setup.Indicator: creates the Indicator schema (Calendar · CalendarHistory); the `Data.Calendar` service fills it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI, CalendarHistoryAPI
from Script.Task import migrate, provision

def setup_indicator(db):
    """Creates the calendar's tables.

    Args:
        db: The open database.
    """
    db.create(schema=CalendarAPI.Schema)
    migrate(db, CalendarAPI, CalendarHistoryAPI)

def main(database="Quant"):
    """Creates the Indicator schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log: return provision(log, "Indicator", setup_indicator, database=database, detail="Schema + 2 Tables")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(prog="Indicator")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    raise SystemExit(main(database=parser.parse_args().database))