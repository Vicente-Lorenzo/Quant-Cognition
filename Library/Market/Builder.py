"""`BuilderAPI`: the bars of one timeframe built from ticks as they come, the same ones `TapeAPI.bars` cuts out of a whole tape.

A live run uses it for the bars its platform does not make, or makes by a rule of its own.
"""
from __future__ import annotations

import math

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI
from Library.Market.Bars import BarsAPI
from Library.Market.Tape import TapeAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Typing import MISSING, Missing

class BuilderAPI:
    """Takes ticks one at a time and tells, at each, the bars it completes and the bar it opens.

    A tick is a tuple as it travels on the wire: its time in epoch milliseconds, ask, bid, the ask and bid rates of the base currency, those of
    the quote currency, and its volume. A bar of time or ticks is complete at the first tick after it, a brick at the tick that reaches its level.
    """

    def __init__(self, security: SecurityAPI, timeframe: TimeframeAPI, pip: float | Missing = MISSING, zone: str = "America/New_York", roll: int = 17) -> None:
        """Starts with no bar.

        Args:
            security: The security.
            timeframe: The timeframe.
            pip: The security's pip size, which only Renko needs.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.

        Raises:
            ValueError: If the timeframe is Renko and there is no pip size.
        """
        if timeframe.IsRenko and not pip: raise ValueError(f"Timeframe {timeframe.UID}: Refused · No Pip Size")
        self._security_ = security
        self._timeframe_ = timeframe
        self._clock_ = zone, roll
        # A session day starts on a quarter of an hour, and a bar of time on a multiple of its own length after it
        self._step_ = 1000 * math.gcd(900, round(timeframe.Seconds or 900))
        self._box_ = TapeAPI.box(timeframe, pip) if timeframe.IsRenko else 0
        self._limit_ = (timeframe.Value or 1) if timeframe.IsTick else math.inf
        self._states_: set[tuple[int, int]] = set()
        self._certain_ = False
        self._slot_, self._label_, self._heading_ = -1, 0, 0
        self._last_: tuple | None = None
        self._ticks_: list[tuple] = []
        self._volume_, self._count_ = 0.0, 0

    @staticmethod
    def ticks(tape: TapeAPI, base: tuple | None, quote: tuple | None) -> list[tuple]:
        """Reads a tape as ticks.

        Args:
            tape: The tape.
            base: The conversion source of the base currency, `None` for rates of 1.
            quote: The conversion source of the quote currency, with the same meaning.
        """
        rates = [side.tolist() for source in (base, quote) for side in TapeAPI.rates(tape.Stamps, source)]
        return list(zip(tape.Stamps.tolist(), tape.Asks.tolist(), tape.Bids.tolist(), *rates, tape.Volumes.tolist()))

    def _labeled_(self, stamp: int) -> int:
        """Gives the open of the bar of time that holds a moment, or of the session day for a bar of ticks.

        Args:
            stamp: The moment in epoch milliseconds.
        """
        # An open falls on a multiple of the step, so it is looked for once in each
        if (slot := stamp // self._step_) != self._slot_:
            self._slot_, self._label_ = slot, datetime_to_epoch(TapeAPI.floor(epoch_to_datetime(stamp), self._timeframe_, *self._clock_))
        return self._label_

    def _start_(self, tick: tuple) -> None:
        """Starts a bar at a tick, all nine of whose ticks it is but the gap.

        Args:
            tick: The tick.
        """
        self._ticks_ = [self._last_ or tick, *[tick] * 8]
        self._volume_, self._count_ = 0.0, 0

    def _extend_(self, tick: tuple) -> None:
        """Adds a tick to the bar being built; an extreme stays where it was first seen.

        Args:
            tick: The tick.
        """
        ticks, (_, ask, bid, *_) = self._ticks_, tick
        if ask > ticks[2][1]: ticks[2] = tick
        if ask + bid > ticks[3][1] + ticks[3][2]: ticks[3] = tick
        if bid > ticks[4][2]: ticks[4] = tick
        if ask < ticks[5][1]: ticks[5] = tick
        if ask + bid < ticks[6][1] + ticks[6][2]: ticks[6] = tick
        if bid < ticks[7][2]: ticks[7] = tick
        ticks[8] = tick
        self._volume_ += tick[7]
        self._count_ += 1

    @staticmethod
    def _leveled_(tick: tuple, level: int) -> tuple:
        """Moves a tick to a brick's level, with the spread it has.

        Args:
            tick: The tick.
            level: The level in points.
        """
        stamp, ask, bid, *rest = tick
        return stamp, level / 100_000 + (ask - bid), level / 100_000, *rest

    def _table_(self, label: int, ticks: list[tuple]) -> BarsAPI:
        """Writes the bar being built as a table of one bar, the form every bar of a backtest has.

        Args:
            label: The bar's open in epoch milliseconds.
            ticks: Its nine ticks.
        """
        stamps, asks, bids, *rates, sizes = (np.array(values)[:, None] for values in zip(*ticks))
        return BarsAPI(self._security_, self._timeframe_, np.array([label]), np.array([self._volume_]), stamps, asks, bids, sizes, tuple(rates[:2]), tuple(rates[2:]))

    def _opened_(self) -> BarAPI:
        """Gives the bar being built as it stands when it opens."""
        table = self._table_(self._ticks_[1][0] if self._timeframe_.Seconds is None else self._heading_, self._ticks_)
        return table.opening(0, table.point("OpenPoint", 0).BidTick)

    def convert(self, rates: tuple) -> None:
        """Gives the ticks held the rates of another, for ticks that were stored without any.

        Args:
            rates: The ask and bid rates of the base currency, then those of the quote currency.
        """
        self._ticks_ = [(*tick[:3], *rates, tick[7]) for tick in self._ticks_]
        if self._last_ is not None: self._last_ = (*self._last_[:3], *rates, self._last_[7])

    def bar(self, volume: float) -> BarAPI:
        """Gives the bar being built as it stands.

        Args:
            volume: The volume to give it.
        """
        self._volume_ = volume
        return self._closed_()

    def _closed_(self) -> BarAPI:
        """Gives the bar of time or ticks being built, complete."""
        return self._table_(self._ticks_[1][0] if self._timeframe_.IsTick else self._heading_, self._ticks_)[0]

    def _reached_(self, tick: tuple) -> range:
        """Finds the levels at which a tick closes bricks.

        What came before the first tick leaves a few states that fit it. All are followed until they agree, and the bricks count from there.

        Args:
            tick: The tick.

        Returns:
            The levels in boxes, in order; empty when the tick closes none or the state is not known yet.
        """
        point = round(tick[2] * 100_000)
        under, over = point // self._box_, -(-point // self._box_)
        if not self._states_:
            self._states_ = TapeAPI.states(under, over)
            return range(0)
        found = [(level, side, TapeAPI.closes(level, side, under, over)) for level, side in self._states_]
        self._states_ = {(closes[-1], closes.step) if closes else (level, side) for level, side, closes in found}
        return found[0][2] if len(found) == 1 else range(0)

    def _bricks_(self, tick: tuple) -> list[BarAPI]:
        """Gives the bricks a tick completes: the first holds the ticks since the last one, any other that tick alone.

        Args:
            tick: The tick, already added to the bar being built.
        """
        bricks, levels = [], self._reached_(tick)
        for level in levels:
            gap, first, *extremes, last = self._ticks_
            opening, closing = self._leveled_(first, (level - levels.step) * self._box_), self._leveled_(last, level * self._box_)
            # The first brick found may have opened before the ticks did
            if self._certain_: bricks.append(self._table_(first[0], [gap, opening, *extremes, closing])[0])
            self._certain_ = True
            self._start_(tick)
            self._extend_(tick)
        # The next brick opens at the next tick
        if levels: self._ticks_ = []
        return bricks

    def add(self, tick: tuple) -> tuple[list[BarAPI], list[BarAPI]]:
        """Takes a tick.

        Args:
            tick: The tick.

        Returns:
            The bars it completes, in order, and the bar it opens if any; a brick that opens and closes at one tick is only told complete.
        """
        closed, heading = [], 0 if self._timeframe_.IsRenko else self._labeled_(tick[0])
        if self._ticks_ and (heading != self._heading_ or self._count_ == self._limit_): closed, self._ticks_ = [self._closed_()], []
        if fresh := not self._ticks_:
            self._heading_ = heading
            self._start_(tick)
        self._extend_(tick)
        if self._timeframe_.IsRenko: closed = self._bricks_(tick)
        # Before the first brick found nothing tells where the one being drawn opened
        opened = [self._opened_()] if fresh and self._ticks_ and (self._certain_ or not self._timeframe_.IsRenko) else []
        self._last_ = tick
        return closed, opened

    def resume(self, tape: TapeAPI, bars: pl.DataFrame, base: tuple | None, quote: tuple | None) -> None:
        """Goes on from a stored tape: after the last of its complete bars, with the ticks that follow it.

        Args:
            tape: The tape; the next tick to add is the first one after it.
            bars: The bars complete at its end, as `TapeAPI.before` gives them.
            base: The conversion source of the base currency, `None` for rates of 1.
            quote: The conversion source of the quote currency, with the same meaning.
        """
        start = 0
        if bars.height:
            last = bars.row(-1, named=True)
            start, self._last_ = last["Close"] + 1, self.ticks(tape.slice(last["Close"], last["Close"]), base, quote)[0]
            if self._timeframe_.IsRenko:
                self._states_ = {(round(last["CloseLevel"] * 100_000) // self._box_, 1 if last["CloseLevel"] > last["OpenLevel"] else -1)}
                self._certain_ = True
        if start < tape.Stamps.size:
            for tick in self.ticks(tape.slice(start, tape.Stamps.size - 1), base, quote): self.add(tick)