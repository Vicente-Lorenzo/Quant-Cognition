"""`FeedAPI`: one market of a live run, whose history comes from the stored ticks and whose next bars the platform tells or are built from its ticks."""
import time

from datetime import timedelta

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI
from Library.Market.Builder import BuilderAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Tape import TapeAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Typing import MISSING, Missing

class FeedAPI:
    """Goes on from the stored ticks with what the platform tells.

    The history ends at the moment it was read. The first live tick, or the first bar the platform closes, joins the two: the ticks stored in between are taken
    before it, so no bar is missed and none is told from its middle. A tick is a tuple as it travels on the wire (`BuilderAPI`).
    """

    def __init__(self, db, security: SecurityAPI, timeframe: TimeframeAPI, built: bool, pip: float | Missing = MISSING, patience: float = 30.0, pause: float = 0.25) -> None:
        """Starts without a history.

        Args:
            db: The open connection the stored ticks are read with.
            security: The security.
            timeframe: The timeframe.
            built: Whether the bars are built from the platform's ticks; otherwise the platform tells them.
            pip: The security's pip size, which only Renko needs.
            patience: How many seconds the tape may take to reach the first live tick.
            pause: How many seconds pass between two looks at the tape.
        """
        self.Security, self.Timeframe, self.Built, self.Joined = security, timeframe, built, False
        self._db_ = db
        self._builder_ = BuilderAPI(security, timeframe, pip)
        self._patience_, self._pause_ = patience, pause
        self._since_, self._last_ = None, None
        self._waiting_: list[tuple] = []
        self._began_, self._next_ = 0.0, 0.0

    def resume(self, tape: TapeAPI, bars: pl.DataFrame) -> None:
        """Goes on from the bars complete at a moment.

        Args:
            tape: The tape they were cut from.
            bars: The bars, as `TapeAPI.before` gives them.
        """
        self._builder_.resume(tape, bars, None, None)
        self._since_, self._last_ = epoch_to_datetime(tape.Bounds[1] + 1), bars["Timestamp"][-1] if bars.height else None

    def _join_(self, tick: tuple) -> list[BarAPI] | None:
        """Takes the ticks stored before the first live one.

        Args:
            tick: The first live tick; a start in a quiet moment stamps an older quote with its own time.

        Returns:
            The bars they complete, or `None` while the tape has not reached that tick.
        """
        # Asked before the ticks are read, so they hold everything up to it
        through = DownloadAPI.through(self._db_, self.Security.UID)
        tape = TapeAPI.read(self._db_, self.Security.UID, self._since_, max(self._since_, epoch_to_datetime(tick[0]) + timedelta(seconds=1)), workers=1)
        distances = np.abs(tape.Stamps - tick[0])
        # The platform and the tape may stamp one tick a little apart, so it is first looked for by its prices
        same = np.flatnonzero((distances <= 1000) & (np.abs(tape.Asks - tick[1]) < 1e-9) & (np.abs(tape.Bids - tick[2]) < 1e-9))
        if same.size: stop = int(same[np.argmin(distances[same])])
        elif (tape.Stamps.size and tape.Stamps[-1] >= tick[0]) or (through is not None and datetime_to_epoch(through) > tick[0] + 1000): stop = int(np.searchsorted(tape.Stamps, tick[0]))
        else: return None
        rates, self.Joined = tick[3:7], True
        self._builder_.convert(rates)
        stored = zip(tape.Stamps[:stop].tolist(), tape.Asks[:stop].tolist(), tape.Bids[:stop].tolist(), tape.Volumes[:stop].tolist())
        return [bar for stamp, ask, bid, volume in stored for bar in self._builder_.add((stamp, ask, bid, *rates, volume))[0]]

    def _look_(self, tick: tuple) -> list[BarAPI] | None:
        """Joins the tape if it has reached the first live tick, and gives up on one that does not come.

        Args:
            tick: The first live tick.

        Returns:
            As `_join_`.

        Raises:
            RuntimeError: If the tape took longer than the patience.
        """
        closed, now = self._join_(tick), time.monotonic()
        if closed is None and now - self._began_ > self._patience_:
            raise RuntimeError(f"Market Feed: Failed · {self.Timeframe.UID} · The stored ticks stop short of {epoch_to_datetime(tick[0]):%Y-%m-%d %H:%M:%S}")
        self._next_ = now + self._pause_
        return closed

    def take(self, tick: tuple) -> tuple[list[BarAPI], list[BarAPI]]:
        """Takes a live tick of a market built here; until the tape has reached the first one they wait.

        Args:
            tick: The tick.

        Returns:
            The bars it completes, in order, and the bar it opens if any.

        Raises:
            RuntimeError: If the stored ticks do not reach the first live one in time.
        """
        if self.Joined: return self._builder_.add(tick)
        if not self._waiting_: self._began_ = time.monotonic()
        self._waiting_.append(tick)
        if time.monotonic() < self._next_ or (closed := self._look_(self._waiting_[0])) is None: return [], []
        opened = []
        for each in self._waiting_:
            done, begun = self._builder_.add(each)
            closed += done
            # An open is only worth telling while that bar is still open
            if done or begun: opened = begun
        self._waiting_ = []
        return closed, opened

    def complete(self, label: int, ticks: list[tuple], volume: float) -> list[BarAPI]:
        """Takes the first bar the platform closes, of which it may have seen only the end.

        Args:
            label: The bar's open in epoch milliseconds.
            ticks: Its gap, open, high, low and close ticks, the close last.
            volume: Its volume.

        Returns:
            The bars to tell: those that closed before the platform began to look, then this one, completed; none when the history already holds it.

        Raises:
            RuntimeError: If the stored ticks do not reach the first one seen in time.
        """
        if self._last_ is not None and label <= self._last_: return []
        # The gap tick of a whole bar is the last of the bar before
        seen = sorted((tick for tick in dict.fromkeys(ticks) if tick[0] >= label), key=lambda tick: tick[0])
        self._began_ = time.monotonic()
        while (closed := self._look_(seen[0])) is None: time.sleep(self._pause_)
        for tick in seen: closed += self._builder_.add(tick)[0]
        return [*closed, self._builder_.bar(volume)]