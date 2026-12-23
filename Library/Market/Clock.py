"""`ClockAPI`: the moments of an offline run, made of the bars of all its timeframes.

A run looks at its markets when one of their bars is complete. The clock merges those moments over every timeframe, whatever its bars
are made of, and cuts the tape into the steps between them.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Union

from Library.Database.Dataframe import np, pl
from Library.Market.Tape import TapeAPI
from Library.Utility.Typing import MISSING, Missing

class ClockAPI:
    """The moments at which a bar of a run becomes known to be complete, in order and each once.

    A bar of time or ticks is known at the first tick after it and a brick at the tick that completes it, so bars of several timeframes, or
    several bricks, that are known at the same tick share a moment. `Moments` are in epoch milliseconds, `Known` holds the moment of every
    bar by timeframe, `Revealed` how many bars of each timeframe are known at each moment, and `Quiet` the timeframes that make none.
    `Read` lists the bars of other products that a machine waits for (`join`).
    """

    def __init__(self, tape: TapeAPI, bars: dict[str, pl.DataFrame], start: int, quiet: Collection[str] = (), first: Union[Collection[str], Missing] = MISSING) -> None:
        """Merges the moments, from the first at which a bar that opens at the start or later is known.

        Args:
            tape: The tape the bars were built from.
            bars: The bars of `TapeAPI.bars` by timeframe, the run's own first, whose bars name the steps.
            start: The run's start in epoch milliseconds.
            quiet: The timeframes that make no moment, because no machine waits for their bars.
            first: The timeframes whose first bar begins the walk; every one that makes moments when missing.
        """
        never = self.never()
        self.Quiet, self.Read = frozenset(quiet), frozenset()
        self.Known: dict[str, np.ndarray] = {timeframe: self.completed(tape, frame) for timeframe, frame in bars.items()}
        heard = [timeframe for timeframe in bars if timeframe not in quiet]
        opened = {timeframe: int(np.searchsorted(bars[timeframe]["Timestamp"].to_numpy(), start)) for timeframe in heard if first is MISSING or timeframe in first}
        begun = min((int(self.Known[timeframe][place]) for timeframe, place in opened.items() if place < self.Known[timeframe].size), default=never)
        merged = np.unique(np.concatenate([self.Known[timeframe] for timeframe in heard]))
        self.Moments = merged[(merged >= begun) & (merged < never)]
        self.Revealed = {timeframe: np.searchsorted(moments, self.Moments, side="right") for timeframe, moments in self.Known.items()}
        self._labels_ = self._label_(next(iter(bars)), next(iter(bars.values()))["Timestamp"].to_numpy(), never)

    @staticmethod
    def never() -> int:
        """Returns the moment that never comes."""
        return int(np.iinfo(np.int64).max)

    @classmethod
    def completed(cls, tape: TapeAPI, bars: pl.DataFrame) -> np.ndarray:
        """Finds the moment each bar becomes known to be complete; one that the tape's end leaves unfinished never does.

        Args:
            tape: The tape the bars were built from.
            bars: The bars of `TapeAPI.bars`.
        """
        ticks = bars["Known"].to_numpy()
        moments, ended = np.full(ticks.size, cls.never(), dtype=np.int64), ticks < tape.Stamps.size
        moments[ended] = tape.Stamps[ticks[ended]]
        return moments

    def join(self, name: str, moments: np.ndarray, quiet: bool) -> None:
        """Adds the bars of another product, which come between the ticks of the tape and so cut no step.

        Args:
            name: What the bars are known by.
            moments: When each becomes known.
            quiet: Whether no machine waits for them.
        """
        self.Known[name], self.Revealed[name] = moments, np.searchsorted(moments, self.Moments, side="right")
        if quiet: self.Quiet |= {name}
        else: self.Read |= {name}

    def _label_(self, timeframe: str, opens: np.ndarray, never: int) -> np.ndarray:
        """Names each step by the open of the run's bar it lies in.

        Args:
            timeframe: The run's timeframe.
            opens: The opens of its bars.
            never: The moment that never comes.

        Returns:
            The opens in epoch milliseconds. A bar of time opens on its grid; any other begins where the one before it was completed.
        """
        place = self.Revealed[timeframe]
        return np.minimum(np.minimum(np.append(opens, never)[place], np.insert(self.Known[timeframe], 0, never)[place]), self.Moments)

    def known(self, timeframe: str) -> int:
        """Counts the bars of a timeframe known when the walk starts; all of them when the clock has no moment.

        Args:
            timeframe: The timeframe.
        """
        return int(self.Revealed[timeframe][0]) if self.Moments.size else self.Known[timeframe].size

    def steps(self, tape: TapeAPI) -> pl.DataFrame:
        """Cuts the tape into the steps between one moment and the next; the last goes to the tape's end.

        Args:
            tape: The tape the clock was built from.

        Returns:
            One row per moment, with the columns of `TapeAPI.bars`.
        """
        return tape.split(np.searchsorted(tape.Stamps, self.Moments), self._labels_)

__all__ = ["ClockAPI"]