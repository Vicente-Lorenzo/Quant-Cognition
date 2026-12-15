"""
The live side of the Market service: receives every tick from the broker's price stream and saves it, and does nothing else.

The stream gives the same ticks as the broker's history, so a tick is missed only while the connection is down. The live side
never reads the history to make up for it: it records the stretch as a gap (`GapAPI`), which the history side fills from its
own process and connections.
"""
import time
import threading
from typing import Union
from collections import deque
from datetime import datetime, timedelta

from Library.Database import PostgresDatabaseAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Gap import GapAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Utility.Datetime import datetime_to_epoch, utc_now
from Script.Data.Feed import FeedAPI, FeedServiceAPI

class LiveFeedAPI(FeedAPI):
    """Streams one broker's ticks into the database as they arrive, and records as a gap every stretch the stream may have missed."""

    def __init__(self, *args, poll: float = 0.25, record: float = 10.0, overlap: float = 10.0, **kwargs) -> None:
        """
        Args:
            *args: Forwarded to `FeedAPI`.
            poll: Seconds between two writes of the ticks the stream delivered.
            record: Seconds between two records of how far the live ticks reach.
            overlap: Seconds the coverage stays behind the last message, and a gap reaches past the stream's return, for
                clocks that disagree.
            **kwargs: Forwarded to `FeedAPI`.
        """
        super().__init__(*args, poll=poll, **kwargs)
        self._record_ = record
        self._overlap_ = timedelta(seconds=overlap)
        self._stream_: deque = deque()
        self._openings_: deque = deque()
        self._receivers_: dict = {}
        self._quotes_: dict = {}
        self._day_ = self.midnight(utc_now())
        self._covered_: Union[datetime, None] = None
        self._joined_: set = set()

    def ready(self, required: set) -> bool:
        """Tells whether every required security of this broker is streaming."""
        return self._covered_ is not None and required & set(self._securities_) <= self._joined_

    def _subscribe_(self, api) -> None:
        """Streams every security not streamed yet on a thread that only queues ticks; the running streams are left alone."""
        for securities in [securities for securities, thread in self._receivers_.items() if not thread.is_alive()]: self._receivers_.pop(securities)
        streamed = {security for securities in self._receivers_ for security in securities}
        fresh = {security: symbol for security, (symbol, _) in self._securities_.items() if security not in streamed}
        if not fresh: return
        def _receive_() -> None:
            """Holds the stream open on its own thread; a failure ends it and the next pass subscribes again."""
            try: api.streaming.ticks(list(fresh.values()), self._stream_.append, opened=lambda: self._openings_.append(frozenset(fresh)))
            except Exception as error:
                if self.ended() or not api.connected(): return
                self._log_.warning(lambda error=error: f"Live Stream: Failed ({self._provider_}) · {error}")
                self.ended(self._pause_)
        thread = self._receivers_[frozenset(fresh)] = threading.Thread(target=_receive_, name=f"Live Stream {self._provider_}", daemon=True)
        thread.start()

    def _drain_(self, db: PostgresDatabaseAPI) -> int:
        """
        Writes the ticks the stream queued since the last call, every security in one transaction.

        A streamed tick carries only the side that moved, so the other comes from the security's last quote; the first tick of
        every subscription carries both.

        Args:
            db: The open connection.

        Returns:
            The number of rows written.
        """
        rows = [self._stream_.popleft() for _ in range(len(self._stream_))]
        if not rows: return 0
        symbols = {symbol: security for security, (symbol, _) in self._securities_.items()}
        stamp, first, quotes, states = str(TickAPI.ID.Timestamp), datetime_to_epoch(self._day_), {}, {}
        for row in rows:
            security = symbols.get(row["Symbol"])
            if security is None or row[stamp] is None: continue
            ask, bid = quotes.get(security) or self._quotes_.get(security) or (None, None)
            if row["Ask"] is not None: ask = round(row["Ask"] * 100_000)
            if row["Bid"] is not None: bid = round(row["Bid"] * 100_000)
            quotes[security] = (ask, bid)
            moment = datetime_to_epoch(row[stamp])
            # A finished day is downloaded again whole by the history side, so a tick that arrives late is left to it
            if ask is not None and bid is not None and moment >= first: states[security, moment] = (ask, bid)
        try: written = TapeAPI.append(db, states, self.by())
        except Exception:
            # Back in their place, ahead of what arrived meanwhile: the next round writes them
            self._stream_.extendleft(reversed(rows))
            raise
        self._quotes_.update(quotes)
        return written

    def _interrupt_(self, db: PostgresDatabaseAPI, securities: set) -> None:
        """
        Records a gap in every given security, from where its ticks are known to be complete to now.

        Args:
            db: The open connection.
            securities: The securities whose stream has just started or come back.
        """
        stored = {row["Security"]: row["Through"] for row in DownloadAPI.reached(db, self._day_)}
        starts = {}
        for security in securities:
            reached = self._covered_ if security in self._joined_ else stored.get(security)
            starts[security] = max(reached or self._day_, self._day_)
        GapAPI.open(db, starts, utc_now() + self._overlap_, self.by())
        self._joined_ = self._joined_ | securities

    def _work_(self, api, db: PostgresDatabaseAPI) -> None:
        """
        Saves the streamed ticks until the feed ends.

        Args:
            api: The connected broker client.
            db: The open connection.
        """
        # A new connection starts every stream again
        self._receivers_.clear()
        known, recorded, returned = api.session(), 0.0, set()
        while not self.ended(self._poll_):
            self._subscribe_(api)
            # Read before the queue is written: whatever was sent up to then is in it
            heard, session = utc_now() - timedelta(seconds=api.heard()), api.session()
            try:
                self._drain_(db)
                # Broken right now: the coverage stands still until the session is back
                if session is None: continue
                # Kept until the gaps are recorded, so a failed write never forgets an interruption
                if session != known: returned |= self._joined_
                known = session
                for _ in range(len(self._openings_)): returned |= self._openings_.popleft()
                if returned:
                    interrupted = len(returned & self._joined_)
                    self._interrupt_(db, returned)
                    if interrupted: self._log_.warning(lambda: f"Live Stream: Interrupted ({self._provider_}) · {interrupted} Securities · Since {self._covered_:%H:%M:%S}")
                    recorded, returned = 0.0, set()
                if not self._joined_: continue
                self._covered_ = max(heard - self._overlap_, self._covered_ or heard - self._overlap_)
                self._day_ = max(self._day_, self.midnight(self._covered_))
                if time.monotonic() - recorded >= self._record_:
                    DownloadAPI.cover(db, sorted(self._joined_ & set(self._securities_)), self._day_, self._covered_, self.by())
                    recorded = time.monotonic()
            except Exception as error:
                if self.ended(): break
                self._log_.warning(lambda error=error: f"Live Write: Failed ({self._provider_}) · {len(self._stream_)} Ticks Held · {error}")
                self.ended(self._pause_)
        self._drain_(db)

class LiveServiceAPI(FeedServiceAPI):
    """Runs one live feed per broker over the tracked securities."""

    def _create_(self, provider: str, securities: dict) -> LiveFeedAPI:
        """Returns a started live feed for a broker."""
        feed = LiveFeedAPI(self, provider, securities, database=self._database_)
        feed.start()
        self._log_.info(lambda: f"Live Feed: Started ({provider}) · {len(securities)} Securities")
        return feed