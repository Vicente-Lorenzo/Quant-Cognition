from __future__ import annotations

from dataclasses import dataclass
from typing import Union, TYPE_CHECKING

if TYPE_CHECKING:
    from Library.Book.Book import BookAPI
    from Library.Indicator.Indicator import IndicatorAPI
    from Library.Indicator.Fundamental import FundamentalAPI
    from Library.Indicator.Sentimental import SentimentalAPI
    from Library.Indicator.Technical import TechnicalAPI
    from Library.Market.Market import MarketAPI
    from Library.Strategy.Strategy import StrategyAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Utility.Parameter import Parameter

@dataclass(slots=True)
class LaneAPI:

    Index: int
    Ticker: str
    Security: SecurityAPI
    Parameters: Parameter
    Strategy: StrategyAPI
    Markets: dict
    Indicators: dict
    Book: BookAPI
    Market: Union[MarketAPI, None] = None
    Indicator: Union[IndicatorAPI, None] = None
    Technical: Union[TechnicalAPI, None] = None
    Fundamental: Union[FundamentalAPI, None] = None
    Sentimental: Union[SentimentalAPI, None] = None

__all__ = ["LaneAPI"]