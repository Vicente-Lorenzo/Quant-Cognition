from typing import Any, Union
from dataclasses import dataclass

from Library.Universe.Timeframe import Timeframe, TimeframeAPI

@dataclass(frozen=True, slots=True)
class MarketSpecAPI:

    Name: str
    Securities: tuple
    Timeframes: tuple

class MarketsAPI:

    DEFAULT = "Default"

    @staticmethod
    def _terms_(name: str, securities: Any) -> tuple:
        terms = tuple(securities) if isinstance(securities, (list, tuple)) else (securities,)
        if not all(isinstance(term, str) and term.strip() for term in terms): raise ValueError(f"Market {name}: Refused · Securities must be tickers or categories")
        return tuple(term.strip() for term in terms)

    @staticmethod
    def _timeframes_(name: str, timeframes: Any) -> tuple:
        found = []
        for given in (tuple(timeframes) if isinstance(timeframes, (list, tuple)) else (timeframes,)):
            timeframe = TimeframeAPI.normalize(given) if given is not None else ""
            if not isinstance(timeframe, Timeframe): raise ValueError(f"Market {name}: Refused · {given!r} is not one of cTrader's timeframes")
            if timeframe not in found: found.append(timeframe)
        if not found: raise ValueError(f"Market {name}: Refused · No timeframe")
        return tuple(found)

    @classmethod
    def declare(cls, section: Union[Any, None], timeframe: Union[str, Timeframe]) -> tuple[MarketSpecAPI, ...]:
        if not section: return (MarketSpecAPI(Name=cls.DEFAULT, Securities=(), Timeframes=cls._timeframes_(cls.DEFAULT, timeframe)),)
        specs = []
        for name, value in section.items():
            if not isinstance(name, str) or not name.isidentifier(): raise ValueError(f"Market {name!r}: Refused · A market name must read as an attribute")
            if isinstance(value, (list, tuple)):
                if len(value) != 2: raise ValueError(f"Market {name}: Refused · Expected [securities, timeframes] or one timeframe")
                specs.append(MarketSpecAPI(Name=name, Securities=cls._terms_(name, value[0]), Timeframes=cls._timeframes_(name, value[1])))
            else: specs.append(MarketSpecAPI(Name=name, Securities=(), Timeframes=cls._timeframes_(name, value)))
        return tuple(specs)

    @classmethod
    def select(cls, specs: dict, selector: Any) -> tuple:
        chosen = []
        for each in (selector if isinstance(selector, (list, tuple, set, frozenset)) else (selector,)):
            if not isinstance(each, Timeframe) and each in specs: names = [each]
            else:
                timeframe = each if isinstance(each, Timeframe) else TimeframeAPI.normalize(each) if isinstance(each, str) else None
                names = [name for name, spec in specs.items() if isinstance(timeframe, Timeframe) and timeframe in spec.Timeframes]
            if not names: raise ValueError(f"Strategy Wiring: Refused · No market matches {each!r} · Markets {' · '.join(specs) or 'None'}")
            chosen.extend(name for name in names if name not in chosen)
        return tuple(chosen)

__all__ = ["MarketSpecAPI", "MarketsAPI"]