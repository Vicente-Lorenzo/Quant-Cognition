"""The whole portfolio as every update shows it, and the one measure of what it holds.

Main classes: `ViewAPI`, which the strategies, the portfolio and the hard limits all read; `AmountAPI`, what is held of one product or currency; `MemberAPI`,
what one mandate shows of itself.
"""
from __future__ import annotations

import math

from dataclasses import dataclass
from typing import Callable, Union, TYPE_CHECKING

from Library.Book.Position import PositionAPI
from Library.Market.Price import Direction
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Book.Book import BookAPI
    from Library.Book.Order import OrderAPI
    from Library.Market.Tick import TickAPI
    from Library.System.Mandate import MandateAPI
    from Library.System.Risk import RiskAPI

@dataclass(slots=True)
class AmountAPI:
    """What is held of one product or currency, longs and shorts apart, in the account's currency; waiting orders count as if they had filled.

    `Long` and `Short` are the value of the volume, `LongRisk` and `ShortRisk` what is lost at the stops, counted from the entries.
    """

    Long: float = 0.0
    Short: float = 0.0
    LongRisk: float = 0.0
    ShortRisk: float = 0.0

    @property
    def Total(self) -> float:
        """The longs and the shorts added."""
        return self.Long + self.Short

    @property
    def Net(self) -> float:
        """The longs less the shorts."""
        return self.Long - self.Short

    def risk(self, direction: Direction) -> float:
        """Returns what one side loses at its stops.

        Args:
            direction: The side.
        """
        return self.LongRisk if direction is Direction.Buy else self.ShortRisk

    def grow(self, direction: Direction, value: float, risk: float) -> None:
        """Adds to one side.

        Args:
            direction: The side.
            value: The value of the volume.
            risk: What it loses at its stop.
        """
        if direction is Direction.Buy:
            self.Long += value
            self.LongRisk += risk
        else:
            self.Short += value
            self.ShortRisk += risk

@dataclass(slots=True, frozen=True)
class MemberAPI:
    """What one mandate shows of itself: its name, the product it trades, its book, its weight and why it is suspended, `None` when it is not. Its parameters and memory stay its own."""

    Name: str
    Ticker: str
    Book: BookAPI
    Weight: float
    Suspended: Union[str, None]

class ViewAPI:
    """The portfolio as it stands, read only: the total book, the mandates and what is held per product and per currency.

    Everything is worked out when it is read, so it is never stale and costs nothing to whoever does not look. A product without a quote,
    or without a rate to the account's currency, measures as not a number, which no limit lets through. `Risk` measures what could be lost (`RiskAPI`);
    the run sets it.
    """

    __slots__ = ("_mandates_", "_book_", "Risk")

    def __init__(self, mandates: list[MandateAPI], book: BookAPI) -> None:
        """Keeps what it shows.

        Args:
            mandates: The run's mandates.
            book: The total of their books.
        """
        self._mandates_ = {mandate.Name: mandate for mandate in mandates}
        self._book_ = book
        self.Risk: Union[RiskAPI, Missing] = MISSING

    @staticmethod
    def quote(mandate: MandateAPI) -> Union[TickAPI, None]:
        """Returns the last quote a mandate has seen: that of its last tick update or of the last bar that closed on any market of its security.

        Args:
            mandate: The mandate.
        """
        seen = [market.Bar.ClosePoint.BidTick for name, market in mandate.Markets.items() if market.Bar is not None and name not in mandate.Reads]
        if mandate.Tick is not None: seen.append(mandate.Tick)
        return max(seen, key=lambda tick: tick.Timestamp.DateTime, default=None)

    @staticmethod
    def levels(item: Union[PositionAPI, OrderAPI]) -> tuple[Union[float, None], Union[float, None]]:
        """Returns the entry and the stop of a position or order, each `None` when it has none; an order enters at its stop price, else at its limit.

        Args:
            item: The position or order.
        """
        entry = item.EntryPrice if isinstance(item, PositionAPI) else item.StopPrice if item.StopPrice is not None else item.LimitPrice
        return None if entry is None else entry.Price, None if item.StopLossPrice is None else item.StopLossPrice.Price

    def _rates_(self, name: str) -> tuple[float, float]:
        """Returns the rates from the base and the quote currency of a mandate's product to the account's, each not a number while unknown.

        Args:
            name: The mandate.
        """
        tick = self.quote(self._mandates_[name])
        base, quote = (getattr(tick, side, None) for side in ("BidBaseConversion", "BidQuoteConversion"))
        return getattr(base, "Price", base) or math.nan, getattr(quote, "Price", quote) or math.nan

    def quoted(self, name: str) -> tuple[Union[TickAPI, None], float]:
        """Returns the last quote of a mandate's product and the rate from its quote currency to the account's, not a number while unknown.

        Args:
            name: The mandate.
        """
        return self.quote(self._mandates_[name]), self._rates_(name)[1]

    def _lost_(self, name: str, direction: Direction, entry: Union[float, None], stop: Union[float, None], volume: float, rates: tuple[float, float]) -> float:
        """Works out what a volume loses at its stop, at rates already read.

        Args:
            name: The mandate.
            direction: The side.
            entry: The entry price, or `None`.
            stop: The stop, or `None`.
            volume: The volume.
            rates: What `_rates_` returned.
        """
        if entry is None or stop is None: return self._mandates_[name].Security.Contract.margin(volume, rates[0], self._book_.Account.Leverage)
        return max(0.0, entry - stop if direction is Direction.Buy else stop - entry) * volume * rates[1]

    def value(self, name: str, volume: float) -> float:
        """Returns the value of a volume of a mandate's product in the account's currency.

        Args:
            name: The mandate.
            volume: The volume.
        """
        return volume * self._rates_(name)[0]

    def held(self, name: str, direction: Direction) -> float:
        """Returns the volume the account holds of a mandate's product on one side, whichever mandates hold it.

        Args:
            name: The mandate.
            direction: The side.
        """
        books = [mandate.Book for mandate in self._mandates_.values() if mandate.Ticker == self._mandates_[name].Ticker]
        return sum(position.Volume for book in books for position in (book.BuyPositions if direction is Direction.Buy else book.SellPositions))

    def margin(self, name: str, volume: float, held: Union[float, Missing] = MISSING) -> float:
        """Returns the margin a further volume of a mandate's product takes, in the account's currency: that of the leverage tiers beyond a volume already held.

        Args:
            name: The mandate.
            volume: The volume.
            held: The volume to go on from; when missing, the larger side the account holds of the product.
        """
        if held is MISSING: held = max(self.held(name, Direction.Buy), self.held(name, Direction.Sell))
        return self._mandates_[name].Security.Contract.margin(volume, self._rates_(name)[0], self._book_.Account.Leverage, held)

    def risk(self, name: str, direction: Direction, entry: Union[float, None], stop: Union[float, None], volume: float) -> float:
        """Returns what a volume of a mandate's product loses at its stop, in the account's currency: never below zero, and its margin when it has no entry or no stop.

        Args:
            name: The mandate.
            direction: The side.
            entry: The entry price, or `None`.
            stop: The stop, or `None`.
            volume: The volume.
        """
        return self._lost_(name, direction, entry, stop, volume, self._rates_(name))

    def sides(self, name: str, direction: Direction) -> tuple[tuple[str, Direction], tuple[str, Direction]]:
        """Splits a trade of a mandate's product into the side it takes on the base currency and the one it takes on the quote currency.

        Args:
            name: The mandate.
            direction: The trade's side.
        """
        ticker = self._mandates_[name].Security.Ticker
        return (ticker.BaseAsset, direction), (ticker.QuoteAsset, Direction.Sell if direction is Direction.Buy else Direction.Buy)

    def _amounts_(self, keys: Callable) -> dict[str, AmountAPI]:
        """Adds up what every mandate holds.

        Args:
            keys: Returns what a mandate's name and a side count against, each with its side.
        """
        found = {}
        for name, mandate in self._mandates_.items():
            held = (*mandate.Book.BuyPositions, *mandate.Book.SellPositions, *mandate.Book.BuyOrders, *mandate.Book.SellOrders)
            if not held: continue
            rates = self._rates_(name)
            for item in held:
                value, risk = item.Volume * rates[0], self._lost_(name, item.Direction, *self.levels(item), item.Volume, rates)
                for key, side in keys(name, item.Direction): found.setdefault(key, AmountAPI()).grow(side, value, risk)
        return found

    @property
    def Currencies(self) -> dict[str, AmountAPI]:
        """What is held of each currency: a long EURUSD is long EUR and short USD, both at the value of its volume."""
        return self._amounts_(self.sides)

    @property
    def Products(self) -> dict[str, AmountAPI]:
        """What is held of each product, by ticker."""
        return self._amounts_(lambda name, direction: ((self._mandates_[name].Ticker, direction),))

    @property
    def Mandates(self) -> dict[str, MemberAPI]:
        """What each mandate shows of itself, by name."""
        return {name: MemberAPI(Name=name, Ticker=mandate.Ticker, Book=mandate.Book, Weight=mandate.Weight, Suspended=mandate.Halt) for name, mandate in self._mandates_.items()}

    @property
    def Asset(self) -> str:
        """The account's currency."""
        return self._book_.Account.Asset

    @property
    def Book(self) -> BookAPI:
        """The total of the mandates' books, which with one mandate is that mandate's own."""
        return self._book_

__all__ = ["AmountAPI", "MemberAPI", "ViewAPI"]