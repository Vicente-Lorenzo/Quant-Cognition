"""One mandate of a run: `MandateAPI` bundles what a system holds for each strategy on a security."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Union, TYPE_CHECKING

from Library.System.Limit import LimitAPI

if TYPE_CHECKING:
    from Library.Book.Book import BookAPI
    from Library.Indicator.Indicator import IndicatorAPI
    from Library.Indicator.Fundamental import FundamentalAPI
    from Library.Indicator.Sentimental import SentimentalAPI
    from Library.Indicator.Technical import TechnicalAPI
    from Library.Market.Market import MarketAPI
    from Library.Market.Tick import TickAPI
    from Library.Strategy.Strategy import StrategyAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Utility.Parameter import Parameter

@dataclass(slots=True)
class MandateAPI:
    """The parts of a run that belong to one strategy on one security: its parameters, strategy, markets, indicators and book.

    `Index` is the mandate's position in the run (mandate 0 is the chart's security) and `Name` what the run knows it by. `Timeframes` holds each
    market's by its name, the main market's first, and `Reads` the product of each market that belongs to another one, which the mandate reads and
    never trades. The optional fields are the mandate's main market and indicators, the technical, fundamental and
    sentimental ones, which a run fills in once built, the last tick an update brought and the hard limits of the mandate alone. `Weight` multiplies the
    volumes it opens and sets its share of the portfolio's limits. `Suspended` is why the portfolio lets it open nothing, `None` while it may, and `Stopped` whether a
    person has suspended it too, which the portfolio cannot lift.
    """

    Index: int
    Name: str
    Ticker: str
    Security: SecurityAPI
    Parameters: Parameter
    Strategy: StrategyAPI
    Markets: dict
    Timeframes: dict
    Indicators: dict
    Book: BookAPI
    Market: Union[MarketAPI, None] = None
    Indicator: Union[IndicatorAPI, None] = None
    Technical: Union[TechnicalAPI, None] = None
    Fundamental: Union[FundamentalAPI, None] = None
    Sentimental: Union[SentimentalAPI, None] = None
    Tick: Union[TickAPI, None] = None
    Limit: LimitAPI = field(default_factory=lambda: LimitAPI({}))
    Reads: dict = field(default_factory=dict)
    Weight: float = 1.0
    Suspended: Union[str, None] = None
    Stopped: bool = False

    @property
    def Assets(self) -> tuple[str, str]:
        """The two assets of its product, the base first."""
        return self.Security.Ticker.BaseAsset, self.Security.Ticker.QuoteAsset

    @property
    def Halt(self) -> Union[str, None]:
        """Why it may open nothing for now, because of a person or of the portfolio; `None` while it may."""
        return "By a Person" if self.Stopped else self.Suspended

__all__ = ["MandateAPI"]