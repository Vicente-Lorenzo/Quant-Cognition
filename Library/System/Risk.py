"""What a run could lose on what it holds, measured on the days behind it.

Main class: `RiskAPI`, which the strategies and the portfolio read as `update.Portfolio.Risk` and the hard limit `VaR` asks.
"""
from __future__ import annotations

import math

from bisect import bisect_right
from datetime import datetime, time, timedelta, timezone
from typing import Callable, Iterable, Union, TYPE_CHECKING
from zoneinfo import ZoneInfo

from Library.Database.Dataframe import np
from Library.Market.Price import Direction
from Library.Utility.Datetime import datetime_to_epoch

if TYPE_CHECKING:
    from Library.System.View import ViewAPI

class RiskAPI:
    """The value at risk and the expected shortfall of what a run holds, and what a move of the markets would do to it.

    Nothing is modeled: the holdings of this moment go again through the price changes of each of the last days, a day being a session that ends at 17:00 in New
    York and in which one of the products traded. A waiting order counts only on the days it would have lost, since it may fill or not. A day counts from a
    minute after its end, when its last ticks are stored in a live run too. Amounts are in the account's currency and losses are above zero.

    The closes are read when a measure is first asked for. What cannot be measured, for want of a rate or of days, is not a number, which no limit lets through.
    """

    def __init__(self, view: ViewAPI, read: Callable, now: Callable, extent: Callable, confidence: float = 95.0, days: int = 250) -> None:
        """Keeps what it measures and how to read the days.

        Args:
            view: The portfolio.
            read: Reads the last bid of each span of a product, given its ticker and the spans' edges in epoch milliseconds.
            now: Returns the moment of the run, naive and in UTC.
            extent: Returns the first and the last moment the days may be asked at, so a backtest reads them once.
            confidence: The percentage of the days whose loss `VaR` is not exceeded on.
            days: How many days count.
        """
        self._view_, self._read_, self._now_, self._extent_ = view, read, now, extent
        self.Confidence, self.Days = confidence, days
        self._edges_: list[int] = []
        self._next_: int = 0
        self._reach_: int = 0
        self._changes_: dict[str, np.ndarray] = {}
        self._tables_: dict[tuple, np.ndarray] = {}

    @staticmethod
    def _closing_(day: datetime) -> int:
        """Returns when the session that ends on a day does, in epoch milliseconds.

        Args:
            day: The day in New York.
        """
        return datetime_to_epoch(datetime.combine(day, time(17), tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc).replace(tzinfo=None))

    def _ended_(self, days: int) -> int:
        """Returns how many of the known sessions have ended by now, after making sure that enough of them are known.

        Args:
            days: How many days will be asked for.
        """
        now = self._now_()
        # Seven days hold five sessions, and the few more make up for the holidays
        reach, stamp = max(self._reach_, math.ceil(days * 1.5) + 10), datetime_to_epoch(now) - 60_000
        if reach > self._reach_ or not self._edges_ or stamp >= self._next_ or stamp < self._edges_[self._reach_]:
            first, last = self._extent_()
            local = lambda moment: moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
            start, stop = local(min(first, now)) - timedelta(days=reach + 1), local(max(last, now)) + timedelta(days=1)
            edges = [self._closing_(start + timedelta(days=place)) for place in range((stop - start).days + 1)]
            # A session that has not ended is left out, or what it did so far would pass for its close once it has
            known = bisect_right(edges, max(stamp, datetime_to_epoch(last) - 60_000))
            self._edges_, self._next_, self._reach_ = edges[:known], edges[known], reach
            self._changes_, self._tables_ = {}, {}
        return int(np.searchsorted(self._edges_[1:], stamp, side="right"))

    def _change_(self, ticker: str) -> np.ndarray:
        """Returns by how much a product moved in each known session, as a part of its price; not a number where it did not trade.

        Args:
            ticker: The product.
        """
        if ticker not in self._changes_:
            closes = self._read_(ticker, self._edges_)
            traded = np.flatnonzero(~np.isnan(closes))
            changes = np.full(closes.size, np.nan)
            # The first close known has none before it to have moved from
            changes[traded[1:]] = closes[traded[1:]] / closes[traded[:-1]] - 1.0
            self._changes_[ticker] = changes
        return self._changes_[ticker]

    def _table_(self, tickers: tuple, days: int) -> Union[np.ndarray, None]:
        """Returns how much each of some products moved on each of the last days one of them traded.

        Args:
            tickers: The products.
            days: How many days.

        Returns:
            One row per day and one column per product, zero where that product did not trade; `None` when one of them has too few days.
        """
        ended = self._ended_(days)
        key = tickers, days, ended
        if key not in self._tables_:
            changes = np.stack([self._change_(ticker)[:ended] for ticker in tickers], axis=1)
            known = ~np.isnan(changes)
            enough = bool((known.sum(axis=0) >= days).all())
            # Only the days up to now are asked for, so what an earlier day used can go
            if any(each[2] != ended for each in self._tables_): self._tables_ = {}
            self._tables_[key] = np.nan_to_num(changes[known.any(axis=1)][-days:]) if enough else None
        return self._tables_[key]

    def known(self, ticker: str, days: int) -> int:
        """Returns how many of the days before now a product has.

        Args:
            ticker: The product.
            days: How many are asked for.
        """
        ended = self._ended_(days)
        return min(days, int((~np.isnan(self._change_(ticker)[:ended])).sum()))

    @staticmethod
    def tail(results: Iterable[float], confidence: float) -> tuple[float, float]:
        """Measures the worst of some results.

        Args:
            results: The results.
            confidence: The percentage of them that are not in the tail.

        Returns:
            The value at risk, which is the smallest loss of the tail, and the expected shortfall, which is its mean, both zero when it is a gain. Where the tail ends within a result, that part of it counts.
        """
        results = np.asarray(results, dtype=np.float64)
        if np.isnan(results).any(): return math.nan, math.nan
        size = results.size * (100.0 - confidence) / 100.0
        place = max(1, math.ceil(size - 1e-9))
        worst = np.sort(np.partition(results, place - 1)[:place])
        mean = worst[0] if place == 1 else (worst[:-1].sum() + (size - place + 1) * worst[-1]) / size
        return max(0.0, -float(worst[-1])), max(0.0, -float(mean))

    def values(self) -> dict[str, tuple[float, float, float]]:
        """Returns the value of what is held of each product, a short below zero, and of what waits to buy and to sell."""
        found = {}
        for name, mandate in self._view_.Mandates.items():
            book = mandate.Book
            sides = [sum(item.Volume for item in items) for items in (book.BuyPositions, book.SellPositions, book.BuyOrders, book.SellOrders)]
            if not any(sides): continue
            before, rate = found.get(mandate.Ticker, (0.0, 0.0, 0.0)), self._view_.value(name, 1.0)
            found[mandate.Ticker] = tuple(each + volume * rate for each, volume in zip(before, (sides[0] - sides[1], sides[2], sides[3])))
        return found

    def assess(self, values: dict, confidence: Union[float, None] = None, days: Union[int, None] = None) -> tuple[float, float]:
        """Measures some holdings.

        Args:
            values: What `values` returns.
            confidence: The confidence in percent; the run's when `None`.
            days: How many days count; the run's when `None`.

        Returns:
            The value at risk and the expected shortfall.

        Raises:
            ValueError: If the confidence is no percentage between zero and a hundred, or the days no whole number from two on.
        """
        confidence, days = self.Confidence if confidence is None else confidence, self.Days if days is None else days
        if not 0.0 < confidence < 100.0 or days != int(days) or days < 2: raise ValueError(f"Risk Measure: Refused · {confidence:g} percent of {days:g} days")
        if not values: return 0.0, 0.0
        table = self._table_(tuple(sorted(values)), int(days))
        if table is None: return math.nan, math.nan
        held, buying, selling = np.array([values[ticker] for ticker in sorted(values)]).T
        return self.tail(table @ held + np.minimum(table * buying, 0.0).sum(axis=1) + np.minimum(-table * selling, 0.0).sum(axis=1), confidence)

    def measure(self, confidence: float, days: int) -> tuple[float, float]:
        """Measures what is held at a confidence and over days of one's own.

        Args:
            confidence: The confidence in percent.
            days: How many days count.

        Returns:
            The value at risk and the expected shortfall.
        """
        return self.assess(self.values(), confidence, days)

    @property
    def VaR(self) -> float:
        """The value at risk: what one day does not lose more than, at the run's confidence."""
        return self.assess(self.values())[0]

    @property
    def Shortfall(self) -> float:
        """The expected shortfall: what the days beyond the value at risk lose on average."""
        return self.assess(self.values())[1]

    def stress(self, moves: dict[str, float]) -> float:
        """Returns what moves of the markets would add to the equity, or take from it, all at once; waiting orders do not count.

        Args:
            moves: The move in percent of each currency, against all that is not named, or of a product by its ticker, which then moves by that alone.

        Raises:
            ValueError: If something would lose all it is worth, or more.
        """
        if any(not move > -100.0 for move in moves.values()): raise ValueError(f"Risk Stress: Refused · {' · '.join(f'{name} {move:g}%' for name, move in moves.items())}")
        part = lambda name: 1.0 + moves.get(name, 0.0) / 100.0
        def price(base: str, quote: str) -> float:
            """Returns what the price of one asset in another is multiplied by.

            Args:
                base: The asset.
                quote: The other one.
            """
            if f"{base}{quote}" in moves: return part(f"{base}{quote}")
            return 1.0 / part(f"{quote}{base}") if f"{quote}{base}" in moves else part(base) / part(quote)
        change = 0.0
        for name, mandate in self._view_.Mandates.items():
            positions = (*mandate.Book.BuyPositions, *mandate.Book.SellPositions)
            if not positions: continue
            (base, _), (quote, _) = self._view_.sides(name, Direction.Buy)
            tick, rate = self._view_.quoted(name)
            moved = part(mandate.Ticker) if mandate.Ticker in moves else price(base, quote)
            converted = 1.0 if quote == self._view_.Asset else price(quote, self._view_.Asset)
            for position in positions:
                now, entry = tick.Bid.Price if position.IsLong else tick.Ask.Price, position.EntryPrice.Price
                change += (1.0 if position.IsLong else -1.0) * position.Volume * rate * ((now * moved - entry) * converted - (now - entry))
        return change

__all__ = ["RiskAPI"]