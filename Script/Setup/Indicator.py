"""Setup.Indicator: creates the Indicator schema (Calendar) and backfills the economic calendar from the horizon when it is empty."""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI
from Library.Utility.Datetime import utc_now
from Script.Data.Horizon import HORIZON
from Script.Task import migrate, provision

def moment(value, fallback=None):
    """Parses a date.

    Args:
        value: A datetime, a `YYYY-MM-DD` string or None.
        fallback: Returned when the value is None.
    """
    if value is None: return fallback
    if isinstance(value, datetime): return value
    return datetime.strptime(value, "%Y-%m-%d")

def setup_indicator(db, start=HORIZON, stop=None, delay: float = 3.0):
    """Creates the Calendar table and, when it holds no events, downloads the calendar for a range.

    Args:
        db: The open database.
        start: The first day to backfill; None skips the backfill.
        stop: The last day; now when None.
        delay: Seconds between two downloads.

    Returns:
        The number of events downloaded.
    """
    log = LoggingAPI()
    db.create(schema=CalendarAPI.Schema)
    migrate(db, CalendarAPI)
    if start is None: return 0
    since, until = moment(start), moment(stop, utc_now())
    if db.count(schema=CalendarAPI.Schema, table=CalendarAPI.Table) > 0:
        log.info(lambda: "Indicator Setup: Skipped Backfill · Calendar already holds events")
        return 0
    log.info(lambda: f"Indicator Setup: Backfilling Calendar ({since:%Y-%m-%d} · {until:%Y-%m-%d})")
    total = CalendarAPI.download(db, since, until, by="Backfill", delay=delay)
    log.info(lambda: f"Indicator Setup: Backfilled Calendar ({total} Events)")
    return total

def main(database="Quant", start=HORIZON, stop=None):
    """Creates the Indicator schema.

    Args:
        database: The database to set up.
        start: The first day to backfill.
        stop: The last day to backfill.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Indicator", lambda db: setup_indicator(db, start=start, stop=stop), database=database, detail="Schema + 1 Table")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(prog="Indicator")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--start", default=HORIZON.strftime("%Y-%m-%d"))
    parser.add_argument("--stop", default=None)
    arguments = parser.parse_args()
    raise SystemExit(main(database=arguments.database, start=arguments.start, stop=arguments.stop))