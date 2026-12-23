"""The market declaration of a strategy: named markets, each a set of securities and timeframes.

Main classes: `MarketSpecAPI` (one declared market) and `MarketsAPI` (parsing a declaration and selecting markets).
"""
import re
from typing import Any, Union
from dataclasses import dataclass

from Library.Universe.Ticker import TickerAPI
from Library.Universe.Timeframe import Timeframe, TimeframeAPI

@dataclass(frozen=True, slots=True)
class MarketSpecAPI:
    """
    One declared market.

    `Name` is the attribute the strategy reaches it by, `Securities` the tickers or categories it covers (empty for the security the strategy trades)
    and `Timeframes` the timeframes it reads.
    """

    Name: str
    Securities: tuple
    Timeframes: tuple

class MarketsAPI:
    """
    Parses market declarations and resolves selectors against them.

    `DEFAULT` is the name of the single market a strategy gets when it declares none.
    """

    DEFAULT = "Default"

    @staticmethod
    def _terms_(name: str, securities: Any) -> tuple:
        """
        Normalizes the securities of a market declaration.

        Args:
            name: The market name, for error messages.
            securities: One ticker or category, or a sequence of them.

        Returns:
            The stripped terms as a tuple.

        Raises:
            ValueError: A term is not a non-empty string.
        """
        terms = tuple(securities) if isinstance(securities, (list, tuple)) else (securities,)
        if not all(isinstance(term, str) and term.strip() for term in terms): raise ValueError(f"Market {name}: Refused · Securities must be tickers or categories")
        return tuple(term.strip() for term in terms)

    @staticmethod
    def _timeframes_(name: str, timeframes: Any) -> tuple:
        """
        Normalizes the timeframes of a market declaration.

        Args:
            name: The market name, for error messages.
            timeframes: One timeframe, or a sequence of them.

        Returns:
            The distinct timeframes in declaration order.

        Raises:
            ValueError: A value is not a unit and a count, or none is given.
        """
        found = []
        for given in (tuple(timeframes) if isinstance(timeframes, (list, tuple)) else (timeframes,)):
            timeframe = TimeframeAPI.normalize(given) if given is not None else ""
            if not re.fullmatch(r"(T|R|S|M|H|D|W|MN)[1-9]\d*", timeframe): raise ValueError(f"Market {name}: Refused · {given!r} is not a timeframe")
            if timeframe not in found: found.append(timeframe)
        if not found: raise ValueError(f"Market {name}: Refused · No timeframe")
        return tuple(found)

    @classmethod
    def declare(cls, section: Union[Any, None], timeframe: Union[str, Timeframe]) -> tuple[MarketSpecAPI, ...]:
        """
        Builds the market specs of a strategy from its declaration.

        Args:
            section: The market parameter section mapping a name to one timeframe, alone or in a list, or to `[securities, timeframes]`; empty for no declaration.
            timeframe: The run's timeframe, used for the default market.

        Returns:
            One spec per declared market, or a single default market on the run's timeframe when nothing is declared.

        Raises:
            ValueError: A name is not an identifier, or a value is malformed.
        """
        if not section: return (MarketSpecAPI(Name=cls.DEFAULT, Securities=(), Timeframes=cls._timeframes_(cls.DEFAULT, timeframe)),)
        specs = []
        for name, value in section.items():
            if not isinstance(name, str) or not name.isidentifier(): raise ValueError(f"Market {name!r}: Refused · A market name must read as an attribute")
            # One value in a list is a timeframe written as every other parameter is, which is how a search writes it
            if isinstance(value, (list, tuple)) and len(value) == 1 and not isinstance(value[0], (list, tuple)): value = value[0]
            if isinstance(value, (list, tuple)):
                if len(value) != 2: raise ValueError(f"Market {name}: Refused · Expected [securities, timeframes] or one timeframe")
                specs.append(MarketSpecAPI(Name=name, Securities=cls._terms_(name, value[0]), Timeframes=cls._timeframes_(name, value[1])))
            else: specs.append(MarketSpecAPI(Name=name, Securities=(), Timeframes=cls._timeframes_(name, value)))
        return tuple(specs)

    @classmethod
    def finest(cls, section: Union[Any, None], timeframe: Union[str, Timeframe], ticker: str) -> TimeframeAPI:
        """
        Returns the finest timeframe a strategy hears of the security it trades, which is the one it acts on.

        Args:
            section: As in `declare`.
            timeframe: As in `declare`.
            ticker: The security it trades.

        Raises:
            ValueError: As `declare`.
        """
        return min(TimeframeAPI(UID=uid) for market in cls.declare(section, timeframe) if not market.Securities or {TickerAPI.normalize(each) for each in market.Securities} == {ticker} for uid in market.Timeframes)

    @classmethod
    def select(cls, specs: dict, selector: Any) -> tuple:
        """
        Resolves a selector to market names.

        Args:
            specs: The declared markets by name.
            selector: A market name or a timeframe, or a collection of them; a timeframe selects every market reading it.

        Returns:
            The distinct market names in selector order.

        Raises:
            ValueError: A selector matches no market.
        """
        chosen = []
        for each in (selector if isinstance(selector, (list, tuple, set, frozenset)) else (selector,)):
            if not isinstance(each, Timeframe) and each in specs: names = [each]
            else:
                timeframe = each if isinstance(each, Timeframe) else TimeframeAPI.normalize(each) if isinstance(each, str) else None
                names = [name for name, spec in specs.items() if timeframe in spec.Timeframes]
            if not names: raise ValueError(f"Strategy Wiring: Refused · No market matches {each!r} · Markets {' · '.join(specs) or 'None'}")
            chosen.extend(name for name in names if name not in chosen)
        return tuple(chosen)

__all__ = ["MarketSpecAPI", "MarketsAPI"]