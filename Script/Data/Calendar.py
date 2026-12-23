"""
Data.Calendar: keeps the economic calendar in the database.

Two processes share the work and never wait for each other: `Live` reads the current week again and again, and `History` fills in the figures that came out
since and names the weeks that are missing. They meet only in the database, so a crash or a refusal on one side never stops the other. The source gives the
current week only: a week in which the service never ran is loaded from its page, which a person saves in a browser (`--pages`).
"""
import sys
from pathlib import Path
from argparse import ArgumentParser
from datetime import date

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI, CalendarHistoryAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Datetime import utc_now
from Library.Utility.IO import read_text
from Library.Utility.Runtime import subordinate
from Script.Data.Service import DataServiceAPI, SupervisorAPI

class CalendarSideAPI(DataServiceAPI):
    """One side of the service: does its round again and again, sooner after one that failed, which is only logged."""

    def __init__(self, *, cycle: float, retry: float = 300.0, **kwargs) -> None:
        """
        Args:
            cycle: Seconds between two rounds.
            retry: Seconds until the next round after one that failed.
            **kwargs: Forwarded to `DataServiceAPI`.
        """
        super().__init__(**kwargs)
        self._cycle_ = cycle
        self._retry_ = retry

    @staticmethod
    def name() -> str:
        """Returns what the side calls its work in the log."""
        raise NotImplementedError

    def _round_(self, db: PostgresDatabaseAPI) -> None:
        """Does one round of the side's work.

        Args:
            db: The database, with the tables in place.
        """
        raise NotImplementedError

    def read(self) -> bool:
        """Does one round and tells whether it went through."""
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                CalendarAPI(db=db, migrate=True, autoload=False)
                CalendarHistoryAPI(db=db, migrate=True, autoload=False)
                self._round_(db)
        except Exception as error:
            self._log_.warning(lambda error=error: f"Calendar {self.name()}: Failed · {error}")
            return False
        return True

    def work(self) -> None:
        """Does its rounds until stopped."""
        while True:
            done = self.read()
            if done: self.ready()
            if self.stopped(self._cycle_ if done else self._retry_): return

class WeekServiceAPI(CalendarSideAPI):
    """The live side: stores the current week, whose releases move and whose forecasts change until they come out."""

    def __init__(self, *, cycle: float = 900.0, **kwargs) -> None:
        """
        Args:
            cycle: Seconds between two reads of the week.
            **kwargs: Forwarded to `CalendarSideAPI`.
        """
        super().__init__(cycle=cycle, **kwargs)

    @staticmethod
    def name() -> str:
        """Returns what the side calls its work in the log."""
        return "Refresh"

    def _round_(self, db: PostgresDatabaseAPI) -> None:
        """Reads the week and stores it.

        Args:
            db: The database, with the tables in place.
        """
        stored, changed = CalendarAPI.store(db, CalendarAPI.week(), "Calendar")
        if changed: self._log_.info(lambda: f"Calendar Refresh: Updated · {changed} Changed Of {stored} Releases")

class PastServiceAPI(CalendarSideAPI):
    """The history side: fills in the figures of the releases that are out, which the source's export never gives, and names the weeks the calendar lacks."""

    def __init__(self, *, cycle: float = 3600.0, **kwargs) -> None:
        """
        Args:
            cycle: Seconds between two looks at the history.
            **kwargs: Forwarded to `CalendarSideAPI`.
        """
        super().__init__(cycle=cycle, **kwargs)
        self._gaps_: list[date] = []

    @staticmethod
    def name() -> str:
        """Returns what the side calls its work in the log."""
        return "History"

    def _round_(self, db: PostgresDatabaseAPI) -> None:
        """Fills in what can be known by now and tells of the gaps that are new.

        Args:
            db: The database, with the tables in place.
        """
        now = utc_now()
        filled = CalendarAPI.settle(db, "Calendar", now)
        if filled: self._log_.info(lambda: f"Calendar History: Filled · {filled} Actual Values")
        before, self._gaps_ = self._gaps_, CalendarAPI.gaps(db, now)
        if self._gaps_ and self._gaps_ != before: self._log_.warning(lambda: f"Calendar History: Missing · {len(self._gaps_)} Weeks · {' · '.join(map(str, self._gaps_[-5:]))} · Load Their Saved Pages With --pages")

    @staticmethod
    def _text_(path: Path) -> str:
        """Reads a saved page, in either of the encodings a browser saves it in.

        Args:
            path: The file.
        """
        try: return read_text(path, safe=False)
        except UnicodeDecodeError: return read_text(path, safe=False, encoding="windows-1252", errors="replace")

    def load(self, paths: list[str]) -> bool:
        """Stores the weeks of saved pages, all of them or none.

        Args:
            paths: The files.

        Returns:
            Whether they were stored.
        """
        try:
            weeks = {path: CalendarAPI.page(self._text_(Path(path))) for path in paths}
            with PostgresDatabaseAPI(database=self._database_) as db:
                for path, rows in weeks.items():
                    stored, changed = CalendarAPI.store(db, rows, "Calendar")
                    self._log_.info(lambda path=path, rows=rows, stored=stored, changed=changed: f"Calendar Page: Stored ({Path(path).name}) · Week {CalendarAPI.sunday(rows[0]['Timestamp'])} · {changed} Changed Of {stored} Releases")
        except (OSError, ValueError) as error:
            self._log_.failure(lambda error=error: f"Calendar Page: Failed · {error}")
            return False
        return self.read()

class CalendarServiceAPI(SupervisorAPI):
    """The supervisor of the two processes, `Live` and `History`: one that crashes is started again and never delays the other."""

    def __init__(self, *, interval: float = 5.0, backoff: float = 5.0, **kwargs) -> None:
        """
        Args:
            interval: Seconds between two looks at the processes.
            backoff: Seconds a crashed process waits before it starts again, for every crash in a row.
            **kwargs: Forwarded to `SupervisorAPI`.
        """
        super().__init__(script=Path(__file__).resolve(), flag="--feed", name="Calendar", interval=interval, backoff=backoff, **kwargs)

    def tracked(self) -> dict:
        """Returns the two processes, live first."""
        return {"Live": "Live", "History": "History"}

def main() -> int:
    """Runs the supervisor, one of its two sides when `--feed` names it, each side once with `--once`, or stores saved pages.

    Returns:
        The exit code, 0 on success.
    """
    parser = ArgumentParser(prog="Calendar")
    parser.add_argument("--feed", default=None, choices=["Live", "History"])
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--pages", nargs="+", default=None)
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        live, history = WeekServiceAPI(database=args.database), PastServiceAPI(database=args.database)
        if args.pages: return 0 if history.load(args.pages) else 1
        if args.once: return 0 if all([live.read(), history.read()]) else 1
        if args.feed == "Live": return live.serve()
        if args.feed == "History":
            subordinate()
            return history.serve()
        return CalendarServiceAPI(database=args.database).serve()

if __name__ == "__main__":
    raise SystemExit(main())