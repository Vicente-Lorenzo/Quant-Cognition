"""
Data.Calendar: keeps the economic calendar in the database.

Two processes share the work and never wait for each other: `Live` reads the current week again and again, and `History` fills in the figures that came out
since and downloads the weeks that are missing. They meet only in the database, so a crash or a refusal on one side never stops the other.
"""
import sys
from pathlib import Path
from argparse import ArgumentParser
from datetime import date, datetime, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI, CalendarHistoryAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Datetime import utc_now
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
    """The history side: downloads the weeks the calendar lacks up to the coming one, and again those with a release that is out and has no figure yet, which the live side's export never gives."""

    def __init__(self, *, cycle: float = 3600.0, pause: float = 5.0, **kwargs) -> None:
        """
        Args:
            cycle: Seconds between two looks at the history.
            pause: Seconds between two pages.
            **kwargs: Forwarded to `CalendarSideAPI`.
        """
        super().__init__(cycle=cycle, **kwargs)
        self._pause_ = pause
        self._asked_: set[date] = set()
        self._failed_: set[date] = set()
        self._gaps_: list[date] = []

    @staticmethod
    def name() -> str:
        """Returns what the side calls its work in the log."""
        return "History"

    def _download_(self, db: PostgresDatabaseAPI, now: datetime) -> None:
        """Stores the pages of the weeks that miss something, the running and the coming one included, oldest first; one that fails ends it until the next round, in which it waits behind the others.

        Args:
            db: The database, with the tables in place.
            now: The moment.

        Raises:
            Exception: A page could not be read or stored.
        """
        # An older week that still misses a figure after its page was read will never have it, while those of the last days come one by one
        recent = CalendarAPI.sunday(now - timedelta(days=7))
        wanted = [week for week in sorted({*CalendarAPI.gaps(db, now + timedelta(days=14)), *CalendarAPI.owing(db, now)}) if week >= recent or week not in self._asked_]
        for place, week in enumerate(sorted(wanted, key=lambda week: (week in self._failed_, week))):
            if place and self.stopped(self._pause_): return
            self._failed_.add(week)
            stored, changed = CalendarAPI.store(db, CalendarAPI.page(week), "Calendar")
            self._failed_.remove(week)
            self._asked_.add(week)
            if changed: self._log_.info(lambda week=week, stored=stored, changed=changed: f"Calendar History: Downloaded · Week {week} · {changed} Changed Of {stored} Releases")

    def _round_(self, db: PostgresDatabaseAPI) -> None:
        """Downloads what is missing, fills in what can be known without the source, and tells of the gaps that stay.

        Args:
            db: The database, with the tables in place.
        """
        now = utc_now()
        try: self._download_(db, now)
        except (OSError, ValueError) as error: self._log_.warning(lambda error=error: f"Calendar History: Not Downloaded · {error}")
        filled = CalendarAPI.settle(db, "Calendar", now)
        if filled: self._log_.info(lambda: f"Calendar History: Filled · {filled} Actual Values From The Next Release")
        before, self._gaps_ = self._gaps_, CalendarAPI.gaps(db, now)
        if self._gaps_ and self._gaps_ != before: self._log_.warning(lambda: f"Calendar History: Missing · {len(self._gaps_)} Weeks · {' · '.join(map(str, self._gaps_[-5:]))}")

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
    """Runs the supervisor, one of its two sides when `--feed` names it, or each side once with `--once`.

    Returns:
        The exit code, 0 on success.
    """
    parser = ArgumentParser(prog="Calendar")
    parser.add_argument("--feed", default=None, choices=["Live", "History"])
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        live, history = WeekServiceAPI(database=args.database), PastServiceAPI(database=args.database)
        if args.once: return 0 if all([live.read(), history.read()]) else 1
        if args.feed == "Live": return live.serve()
        if args.feed == "History":
            subordinate()
            return history.serve()
        return CalendarServiceAPI(database=args.database).serve()

if __name__ == "__main__":
    raise SystemExit(main())