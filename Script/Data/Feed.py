"""What the live and the history sides of the Market service share: one feed per broker, kept up to date with the tracked securities."""
import time
import threading
from typing import Callable, Union
from datetime import datetime

from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Library.Universe.Security import SecurityAPI, SecurityStatus
from Script.Data.Service import DataServiceAPI

class FeedAPI:
    """One broker's share of a side: its threads, each holding its own connection to the broker and to the database."""

    def __init__(self, service: DataServiceAPI, provider: str, securities: dict, *, database: str = "Quant", poll: float = 1.0, pause: float = 5.0) -> None:
        """
        Args:
            service: The service the feed belongs to, which gives the broker's connections and the order to stop.
            provider: The broker's provider.
            securities: The broker's symbol number and the ticker of each security.
            database: The database holding the tape.
            poll: Seconds between two rounds of a thread with nothing to do.
            pause: Seconds before a failed connection or request is tried again.
        """
        self._service_ = service
        self._provider_ = provider
        self._securities_ = securities
        self._database_ = database
        self._poll_ = poll
        self._pause_ = pause
        self._ended_ = threading.Event()
        self._lock_ = threading.Lock()
        self._threads_: list = []
        self._log_ = LoggingAPI(database)

    @staticmethod
    def by() -> str:
        """Returns the writer's name on every row."""
        return "Market"

    @staticmethod
    def midnight(moment: datetime) -> datetime:
        """Returns the start of a moment's day."""
        return moment.replace(hour=0, minute=0, second=0, microsecond=0)

    def update(self, securities: dict) -> None:
        """Replaces the securities of the feed while it runs."""
        with self._lock_: self._securities_ = securities

    def ready(self, required: set) -> bool:
        """Tells whether the required securities are caught up."""
        raise NotImplementedError

    def _work_(self, api, db: PostgresDatabaseAPI) -> None:
        """Does one pass of the feed's work; a subclass implements it."""
        raise NotImplementedError

    def start(self, threads: int = 1) -> None:
        """Starts the feed's threads."""
        self._threads_ = [threading.Thread(target=self._hold_, args=(self._work_,), name=f"{type(self).__name__} {self._provider_} {index}", daemon=True) for index in range(threads)]
        for thread in self._threads_: thread.start()

    def stop(self) -> None:
        """Ends every thread and waits for it."""
        self._ended_.set()
        for thread in self._threads_: thread.join(timeout=30)

    def ended(self, timeout: Union[float, None] = None) -> bool:
        """Tells whether the feed was stopped, waiting up to the timeout for it."""
        return self._ended_.wait(timeout) if timeout else self._ended_.is_set()

    def _hold_(self, work: Callable) -> None:
        """Keeps one connection to the broker and one to the database open around the work until the feed ends."""
        while not self.ended():
            try:
                account = self._service_.account_at(self._provider_)
                with self._service_.client(int(account["AccountId"])) as api, PostgresDatabaseAPI(database=self._database_) as db: work(api, db)
            except Exception as error:
                if self.ended(): return
                self._log_.warning(lambda error=error: f"Feed Connection: Failed ({self._provider_}) · {error}")
                self.ended(self._pause_)

class FeedServiceAPI(DataServiceAPI):
    """Runs one feed per broker and hands each the securities tracked at the moment."""

    def __init__(self, *, interval: float = 30.0, **kwargs) -> None:
        """
        Args:
            interval: Seconds between two reads of the tracked securities.
            **kwargs: Forwarded to `DataServiceAPI`.
        """
        super().__init__(**kwargs)
        self._interval_ = interval
        self._feeds_: dict = {}

    def _create_(self, provider: str, securities: dict) -> FeedAPI:
        """Returns a started feed for a broker."""
        raise NotImplementedError

    @staticmethod
    def tracked(db: PostgresDatabaseAPI) -> dict:
        """Returns each broker's tracked securities, with their symbol number and ticker."""
        rows = db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, columns=["UID", "Provider", "Symbol", "Ticker"], condition='"Tracked" = :tracked: AND "Status" <> :archived: AND "Symbol" IS NOT NULL', parameters={"tracked": True, "archived": SecurityStatus.Archived.name})
        found = {}
        for row in rows: found.setdefault(row["Provider"], {})[row["UID"]] = (int(row["Symbol"]), row["Ticker"])
        return found

    def _required_(self, db: PostgresDatabaseAPI) -> set:
        """Returns the securities the service must catch up with before it reports running."""
        return {security for securities in self.tracked(db).values() for security in securities}

    def _refresh_(self, db: PostgresDatabaseAPI) -> None:
        """Starts, updates and stops the feeds so that they follow the tracked securities."""
        tracked = self.tracked(db)
        for provider in [provider for provider in self._feeds_ if provider not in tracked]: self._feeds_.pop(provider).stop()
        for provider, securities in tracked.items():
            if provider in self._feeds_: self._feeds_[provider].update(securities)
            else: self._feeds_[provider] = self._create_(provider, securities)

    def _report_(self, db: PostgresDatabaseAPI) -> None:
        """Logs the service's progress; called on every refresh."""

    def work(self) -> None:
        """Keeps the feeds running until the service stops."""
        required = refreshed = None
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                while True:
                    try:
                        if required is None: required = self._required_(db)
                        if refreshed is None or time.monotonic() - refreshed >= self._interval_:
                            self._refresh_(db)
                            refreshed = time.monotonic()
                            self._report_(db)
                        if all(feed.ready(required) for feed in self._feeds_.values()): self.ready(f"{len(required)} Securities")
                    except Exception as error: self._log_.warning(lambda error=error: f"Feed Supervision: Failed · {error}")
                    if self.stopped(1.0): break
        finally:
            for feed in self._feeds_.values(): feed.stop()