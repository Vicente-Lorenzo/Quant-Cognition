"""
The history side of the Market service: downloads every past day, fills the gaps the live side recorded, and compares what the
stream saved with what the broker's history holds.
"""
import time
from collections import deque
from typing import Union
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Database.Query import QueryAPI
from Library.Market.Download import DownloadAPI, DownloadStatus
from Library.Market.Gap import GapAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Utility.Datetime import datetime_to_epoch, utc_now
from Script.Data.Feed import FeedAPI, FeedServiceAPI

@dataclass
class BackfillAPI:
    """The past days one security still has to download, oldest first."""

    Days: deque
    Total: int = 0
    Failed: int = 0
    Month: Union[int, None] = None
    Clock: float = field(default_factory=time.monotonic)

class HistoryFeedAPI(FeedAPI):
    """
    One broker's history, read by a few connections that share the work: a gap first, then a comparison that is due, then a day.

    The broker answers the tick requests of two connections at a time for one account and refuses a third, and takes 600 of
    them a minute; two connections at the pace of `ClientAPI` stay under both.
    """

    def __init__(self, *args, horizon: datetime, check: float = 30.0, settle: float = 15.0, retry: float = 3_600.0, **kwargs) -> None:
        """
        Args:
            *args: Forwarded to `FeedAPI`.
            horizon: The earliest day to hold.
            check: Seconds between two comparisons with the history; the securities take turns, so the cost does not grow
                with their number.
            settle: Seconds after midnight before the finished day is downloaded, for clocks that disagree.
            retry: Seconds between two attempts at the days that failed.
            **kwargs: Forwarded to `FeedAPI`.
        """
        super().__init__(*args, **kwargs)
        self._horizon_ = horizon
        self._check_ = check
        self._settle_ = timedelta(seconds=settle)
        self._retry_ = retry
        self._day_ = self.today()
        self._pending_: dict = dict.fromkeys(self._securities_)
        self._backfills_: dict = {}
        self._busy_: set = set()
        self._checked_: dict = {}
        self._compared_ = self._retried_ = time.monotonic()
        self._gaps_: Union[list, None] = None
        self._reached_: dict = {}
        self._started_ = utc_now()

    def today(self) -> datetime:
        """Returns the start of the current day, which begins only once the last one's ticks are all in the history."""
        return self.midnight(utc_now() - self._settle_)

    def update(self, securities: dict) -> None:
        """Replaces the securities of the feed and queues the new ones' past."""
        fresh = [security for security in securities if security not in self._securities_]
        super().update(securities)
        with self._lock_:
            for security in fresh: self._pending_.setdefault(security)

    def ready(self, required: set) -> bool:
        """
        Tells whether every required security is caught up: no past day left to download, and live ticks complete past the
        moment this process started — a coverage that never passes an open gap, so a gap the live side has not recorded yet
        still counts.
        """
        with self._lock_:
            if self._gaps_ is None: return False
            required = required & set(self._securities_)
            behind = {security for security in required if self._reached_.get(security, datetime.min) < self._started_}
            return not required & ({security for security, _, _ in self._gaps_} | set(self._pending_) | behind)

    def backlog(self) -> int:
        """Returns how many securities still have past days to download."""
        with self._lock_: return len(self._pending_)

    @staticmethod
    def fetch(api, symbol: int, start: datetime, stop: datetime) -> tuple[pl.DataFrame, pl.DataFrame]:
        """Reads both sides of a window, its end excluded, from the broker's history."""
        return api.market.ticks(symbol, start, stop, quote="Ask", legacy=False), api.market.ticks(symbol, start, stop, quote="Bid", legacy=False)

    @classmethod
    def rewrite(cls, api, db: PostgresDatabaseAPI, security: int, symbol: int, day: datetime) -> DownloadStatus:
        """Downloads one finished day and replaces it whole, recording what it holds."""
        following = day + timedelta(days=1)
        ticks = TapeAPI.write(db, security, TapeAPI.merge(*cls.fetch(api, symbol, day, following), TapeAPI.previous(db, security, day)), day, following, cls.by())
        status = DownloadStatus.Complete if ticks else DownloadStatus.Empty
        DownloadAPI(Security=security, Timestamp=day, Ticks=ticks, Status=status, Through=following, db=db).save(by=cls.by())
        return status

    def _rewrite_(self, api, db: PostgresDatabaseAPI, security: int, day: datetime) -> DownloadStatus:
        """Downloads one finished day, recording a failure instead of raising it."""
        symbol, ticker = self._securities_[security]
        try: return self.rewrite(api, db, security, symbol, day)
        except Exception as error:
            if self.ended(): raise
            self._log_.warning(lambda error=error: f"History Download: Failed ({ticker} {day:%Y-%m-%d}) · {error}")
            DownloadAPI(Security=security, Timestamp=day, Ticks=None, Status=DownloadStatus.Failed, Through=None, db=db).save(by=self.by())
            return DownloadStatus.Failed

    def _missing_(self, db: PostgresDatabaseAPI, security: int) -> list[datetime]:
        """Returns the finished days not settled yet, oldest first."""
        settled = {day for day, status in DownloadAPI.settled(db, security).items() if status in (DownloadStatus.Complete.name, DownloadStatus.Empty.name)}
        days, day = [], self.midnight(self._horizon_)
        while day < self._day_:
            if day not in settled: days.append(day)
            day += timedelta(days=1)
        return days

    def _backfill_(self, api, db: PostgresDatabaseAPI, security: int) -> None:
        """Downloads the next missing day of a security, one at a time so that a gap never waits for years of history."""
        ticker, backfill = self._securities_[security][1], self._backfills_.get(security)
        if backfill is None:
            missing = self._missing_(db, security)
            backfill = self._backfills_[security] = BackfillAPI(Days=deque(missing), Total=len(missing))
            if missing: self._log_.info(lambda: f"History Backfill: Started ({ticker}) · {len(missing)} Days · {missing[0]:%Y-%m-%d} to {missing[-1]:%Y-%m-%d}")
        if backfill.Days:
            day = backfill.Days.popleft()
            if self._rewrite_(api, db, security, day) is DownloadStatus.Failed: backfill.Failed += 1
            elif not backfill.Days or backfill.Days[0] != day + timedelta(days=1):
                # The day after it was written earlier, with a side carried from an older day than this one
                following = DownloadAPI.successor(db, security, day, self._day_)
                if following is not None and self._rewrite_(api, db, security, following) is DownloadStatus.Failed: backfill.Failed += 1
            if backfill.Month is not None and day.month != backfill.Month: TapeAPI.compress(db, security, day)
            backfill.Month, done = day.month, backfill.Total - len(backfill.Days)
            if done % 250 == 0: self._log_.info(lambda: f"History Backfill: Progress ({ticker}) · {done}/{backfill.Total} Days · {day:%Y-%m-%d} · {time.monotonic() - backfill.Clock:.0f}s")
        if backfill.Days: return
        with self._lock_:
            self._backfills_.pop(security, None)
            self._pending_.pop(security, None)
        if not backfill.Total: return
        self._log_.info(lambda: f"History Backfill: Completed ({ticker}) · {backfill.Total - backfill.Failed} Days · {backfill.Failed} Failed · {time.monotonic() - backfill.Clock:.0f}s")
        TapeAPI.compress(db, security, self._day_)

    def _fill_(self, api, db: PostgresDatabaseAPI, security: int, start: datetime, stop: datetime) -> None:
        """Fills one gap of the live ticks; the part of it in a finished day is downloaded with that day."""
        first = max(start, self._day_)
        if first < stop: TapeAPI.extend(db, security, TapeAPI.merge(*self.fetch(api, self._securities_[security][0], first, stop), TapeAPI.previous(db, security, first)), first, self.by())
        GapAPI.close(db, security, start, stop)
        self._log_.info(lambda: f"History Gap: Filled ({self._securities_[security][1]}) · {start:%H:%M:%S} to {stop:%H:%M:%S}")

    def _compare_(self, api, db: PostgresDatabaseAPI, security: int) -> int:
        """Compares what the stream saved since the last comparison with the history, saves what differs and returns how much."""
        symbol, ticker = self._securities_[security]
        start, stop = max(self._checked_.get(security, self._day_), self._day_), next((row["Through"] for row in DownloadAPI.reached(db, self._day_) if row["Security"] == security), None)
        if stop is None or start >= stop: return 0
        frame = TapeAPI.merge(*self.fetch(api, symbol, start, stop), TapeAPI.previous(db, security, start)).filter(pl.col("Stamp") >= datetime_to_epoch(start))
        rows = db.records(schema="Market", table="Tick", columns=["UID", "Ask", "Bid"], condition='"UID" BETWEEN :low: AND :high:', parameters={"low": TickAPI.encode(security, start), "high": TickAPI.encode(security, stop)})
        stored, base = {row["UID"]: (row["Ask"], row["Bid"]) for row in rows}, security << TickAPI.bits()
        wrong = [index for index, (stamp, ask, bid) in enumerate(frame.select("Stamp", "Ask", "Bid").iter_rows()) if stored.get(base + stamp) != (ask, bid)]
        if wrong:
            TapeAPI.extend(db, security, frame[wrong], start, self.by())
            self._log_.warning(lambda: f"History Check: Repaired ({ticker}) · {len(wrong)} of {frame.height} Ticks · Since {start:%H:%M:%S}")
        self._checked_[security] = stop
        return len(wrong)

    def _idle_(self, securities) -> Union[int, None]:
        """Returns the first of the securities that no other connection is working on."""
        return next((security for security in securities if security in self._securities_ and security not in self._busy_), None)

    def _next_(self, db: PostgresDatabaseAPI) -> Union[tuple, None]:
        """Picks and reserves the next piece of work; two connections never share a security."""
        gaps, now = GapAPI.pending(db), utc_now()
        reached = {row["Security"]: row["Through"] for row in DownloadAPI.reached(db, self.midnight(now))}
        with self._lock_:
            self._gaps_, self._reached_ = gaps, reached
            today, clock = self.today(), time.monotonic()
            if today > self._day_ or clock - self._retried_ >= self._retry_:
                # A new day: the backfills under way count their days again, so that it is among them
                if today > self._day_: self._backfills_.clear()
                self._day_, self._retried_ = today, clock
                for security in self._securities_: self._pending_.setdefault(security)
            # A gap reaches a little past the stream's return, so its end has to pass before the history holds it all
            due = [gap for gap in gaps if gap[2] <= now]
            security = self._idle_(security for security, _, _ in due)
            if security is not None:
                self._busy_.add(security)
                return (self._fill_, *next(gap for gap in due if gap[0] == security))
            if clock - self._compared_ >= self._check_:
                self._compared_, open_ = clock, {security for security, _, _ in gaps}
                security = self._idle_(sorted((security for security in self._securities_ if security not in open_), key=lambda security: self._checked_.get(security, datetime.min)))
                if security is not None:
                    self._busy_.add(security)
                    return self._compare_, security
            # The shortest backlog first: yesterday of every security never waits for the years of a new one
            security = self._idle_(sorted(self._pending_, key=lambda security: len(self._backfills_[security].Days) if security in self._backfills_ else 0))
            if security is None: return None
            self._busy_.add(security)
            return self._backfill_, security

    def _work_(self, api, db: PostgresDatabaseAPI) -> None:
        """Does one piece of work after another until the feed ends."""
        while not self.ended():
            chosen = self._next_(db)
            if chosen is None:
                self.ended(self._poll_)
                continue
            work, security, *window = chosen
            try: work(api, db, security, *window)
            except Exception as error:
                if self.ended(): return
                self._log_.warning(lambda error=error: f"History Request: Failed (Security {security}) · {error}")
                self.ended(self._pause_)
            finally:
                with self._lock_: self._busy_.discard(security)

class HistoryServiceAPI(FeedServiceAPI):
    """Runs one history feed per broker: downloads the past, fills the gaps the live side records and checks the live ticks against the broker."""

    def __init__(self, *, horizon: datetime, lanes: int = 2, report: float = 300.0, **kwargs) -> None:
        """
        Args:
            horizon: The earliest day to hold.
            lanes: The connections each broker's history is read by.
            report: Seconds between two progress lines.
            **kwargs: Forwarded to `FeedServiceAPI`.
        """
        super().__init__(**kwargs)
        self._horizon_ = horizon
        self._lanes_ = lanes
        self._every_ = report
        self._reported_: Union[float, None] = None

    def _create_(self, provider: str, securities: dict) -> HistoryFeedAPI:
        """Returns a started history feed for a broker."""
        feed = HistoryFeedAPI(self, provider, securities, horizon=self._horizon_, database=self._database_)
        feed.start(self._lanes_)
        self._log_.info(lambda: f"History Feed: Started ({provider}) · {len(securities)} Securities · {self._lanes_} Connections")
        return feed

    def _required_(self, db: PostgresDatabaseAPI) -> set:
        """Returns the securities that were live before: the service is ready without waiting for the years a new one needs."""
        frame = db.executeone(QueryAPI('SELECT DISTINCT "Security" FROM "Market"."Download" WHERE "Status" IN (:complete:, :empty:)'), complete=DownloadStatus.Complete.name, empty=DownloadStatus.Empty.name).fetchall(legacy=False)
        return super()._required_(db) & (set(frame["Security"].to_list()) if frame.height else set())

    def _report_(self, db: PostgresDatabaseAPI) -> None:
        """Logs now and then how much of the tracked securities' past is held."""
        if self._reported_ is not None and time.monotonic() - self._reported_ < self._every_: return
        self._reported_ = time.monotonic()
        tracked = {security for securities in self.tracked(db).values() for security in securities}
        rows = [row for row in DownloadAPI.summary(db).iter_rows(named=True) if row["Security"] in tracked]
        settled, failed, gaps = sum(row["Complete"] + row["Empty"] for row in rows), sum(row["Failed"] for row in rows), len(GapAPI.pending(db))
        days = (utc_now() - self._horizon_).days
        self._log_.info(lambda: f"History Progress: {settled:,} of {days * len(tracked):,} Days · {failed} Failed · {gaps} Gaps · {sum(feed.backlog() for feed in self._feeds_.values())} Securities Backfilling")