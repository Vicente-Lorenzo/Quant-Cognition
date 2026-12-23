"""Entry point: keeps the economic calendar in the database by reading the current week again every hour; with `--once` it reads it once."""
import sys
import argparse
from pathlib import Path
from typing import Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI, CalendarHistoryAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI

class CalendarServiceAPI(DataServiceAPI):
    """The long-running service that stores the economic calendar.

    Its source gives the current week only, so a week in which the service never ran is not in the calendar and cannot be read later.
    """

    def __init__(self, *, database: str = "Quant", vault: Union[str, Missing] = MISSING, cycle: float = 3600.0, retry: float = 300.0) -> None:
        """
        Args:
            database: The database to store into.
            vault: The database holding the credential vault; the same as `database` when missing.
            cycle: Seconds between two reads of the week.
            retry: Seconds until the next read after one that failed.
        """
        super().__init__(database=database, vault=vault)
        self._cycle_ = cycle
        self._retry_ = retry

    @staticmethod
    def by() -> str:
        """Returns the name this service stores calendar rows under."""
        return "Calendar"

    def read(self) -> bool:
        """Reads the current week and stores it; a failure is only logged.

        Returns:
            Whether the week was stored.
        """
        try:
            rows = CalendarAPI.week()
            with PostgresDatabaseAPI(database=self._database_) as db:
                CalendarAPI(db=db, migrate=True, autoload=False)
                CalendarHistoryAPI(db=db, migrate=True, autoload=False)
                stored, changed = CalendarAPI.store(db, rows, self.by())
        except Exception as error:
            self._log_.warning(lambda error=error: f"Calendar Refresh: Failed · {error}")
            return False
        if changed: self._log_.info(lambda: f"Calendar Refresh: Updated · {changed} Changed Of {stored} Releases")
        return True

    def work(self) -> None:
        """Reads the week again and again until stopped."""
        while True:
            stored = self.read()
            if stored: self.ready()
            if self.stopped(self._cycle_ if stored else self._retry_): return

def main() -> int:
    """Serves the calendar, or reads the current week once.

    Returns:
        The exit code, 0 on success.
    """
    parser = argparse.ArgumentParser(prog="Calendar")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        service = CalendarServiceAPI(database=args.database)
        return service.serve() if not args.once else 0 if service.read() else 1

if __name__ == "__main__":
    raise SystemExit(main())