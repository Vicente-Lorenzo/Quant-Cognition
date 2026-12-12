from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, ClassVar, TYPE_CHECKING, Union

from typing_extensions import Self

from Library.Database.Dataframe import pl
from Library.Indicator.Indicator import IndicatorMode
from Library.Market.Series import SeriesAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Market.Market import MarketAPI

class TechnicalType(EnumerationAPI):

    Baseline = 0
    Overlap = 1
    Momentum = 2
    Volume = 3
    Volatility = 4
    Pattern = 5
    Other = 6

@dataclass(frozen=True, kw_only=True)
class SlotAPI:

    name: str
    default: Any = None
    parser: Union[Callable, None] = None
    ladder: tuple = ()

    def cast(self, value: Any) -> Any:
        return self.parser(value) if self.parser is not None else value

    def revised(self, **changes) -> Self:
        return replace(self, **changes)

class TechnicalAPI:

    Type: ClassVar[TechnicalType] = TechnicalType.Other
    Parameters: ClassVar[tuple] = ()

    WINDOW = SlotAPI(name="window", default=14, ladder=((5, 100, 5), (-8, 8, 2), (-3, 3, 1)))
    PERIOD = SlotAPI(name="window", default=14, ladder=((5, 50, 5), (-4, 4, 2), (-2, 2, 1)))
    FAST = SlotAPI(name="fast_window", default=5, ladder=((2, 30, 2), (-4, 4, 1)))
    SLOW = SlotAPI(name="slow_window", default=20, ladder=((10, 100, 5), (-8, 8, 2), (-3, 3, 1)))
    MODE = SlotAPI(name="mode", default=IndicatorMode.Off, parser=IndicatorMode.parse)

    @classmethod
    def admits(cls, values: dict) -> bool:
        return True

    @classmethod
    def compose(cls, name: str, config: list) -> TechnicalAPI:
        values = {slot.name: slot.cast(config[position] if len(config) > position else slot.default)
                  for position, slot in enumerate(cls.Parameters, start=1)}
        return cls(name=name, **values)

    def __init__(self, name: str, window: int, mode: IndicatorMode, **indicators) -> None:
        self.Name: str = name
        self.Mode: IndicatorMode = mode
        self.Result: SeriesAPI = SeriesAPI(self.Name)
        self._data_: Union[pl.DataFrame, None] = None
        self._composite_: bool = type(self).batch is TechnicalAPI.batch and type(self).stream is TechnicalAPI.stream
        self._indicators_: list = list(indicators.values())
        self._named_: dict = {}
        self._market_: Union[MarketAPI, None] = None
        for k, v in indicators.items():
            setattr(self, k, v)
        self.Window: int = self._window_() or window

    def __getattr__(self, name: str) -> Any:
        named = self.__dict__.get("_named_")
        if named is not None and name in named: return named[name]
        raise AttributeError(f"{type(self).__name__} has no attribute or market {name!r}")

    def _window_(self) -> int:
        return max((ind.Window for ind in self._indicators_ if hasattr(ind, "Window")), default=0)

    def _extract_(self, market: MarketAPI) -> Union[pl.Series, pl.DataFrame]:
        return market.ClosePoints.Price.tail()

    @staticmethod
    def _nulls_(length: int) -> pl.Series:
        return pl.Series([None] * length, dtype=pl.Float64)

    @staticmethod
    def _mask_(series: pl.Series, count: int) -> pl.Series:
        if len(series) > count: return pl.Series([None] * count + series.to_list()[count:])
        return TechnicalAPI._nulls_(len(series))

    def _scalar_(self, value: Union[float, None]) -> pl.DataFrame:
        return pl.Series(self.Name, [value], dtype=pl.Float64).to_frame()

    def _pad_(self) -> pl.DataFrame:
        return self._scalar_(None)

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        return self._pad_()

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        return self._pad_()

    def calculate(self, data: Union[pl.Series, pl.DataFrame], batch: bool = False) -> pl.DataFrame:
        return self.batch(data) if batch else self.stream(data)

    def init_data(self, market: MarketAPI) -> None:
        self._market_ = market
        if not self._composite_:
            self._data_ = self.calculate(self._extract_(market), batch=True)
            self.Result.init_data(self._data_)
        for ind in self._indicators_:
            if hasattr(ind, "init_data"): ind.init_data(market)

    def update_data(self, market: MarketAPI) -> None:
        if not self._composite_:
            if self._data_ is None:
                self._data_ = self.calculate(self._extract_(market), batch=True)
            else:
                self._data_.extend(self.calculate(self._extract_(market), batch=False))
            self.Result.init_data(self._data_)
        for ind in self._indicators_:
            if hasattr(ind, "update_data"): ind.update_data(market)

    def update_offset(self, offset: int = 1) -> None:
        self.Result.update_offset(offset)
        for ind in self._indicators_:
            if hasattr(ind, "update_offset"): ind.update_offset(offset)

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

class PriceSignalAPI(TechnicalAPI):

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.over(self.Result))

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.under(self.Result))

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.crossover(self.Result))

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.crossunder(self.Result))

class NeutralSignalAPI(TechnicalAPI):

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return True

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return True

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return False

class ConstantAPI(TechnicalAPI):

    Type = TechnicalType.Other
    Parameters = (TechnicalAPI.MODE,)
    _FILTER_ = False
    _SIGNAL_ = False

    def __init__(self, name: str, mode: IndicatorMode) -> None:
        super().__init__(name=name, window=0, mode=mode)

    def init_data(self, market: MarketAPI) -> None:
        pass

    def update_data(self, market: MarketAPI) -> None:
        pass

    def update_offset(self, offset: int = 1) -> None:
        pass

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return self._FILTER_

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return self._FILTER_

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return self._SIGNAL_

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        return self._SIGNAL_

class BaselineAPI(PriceSignalAPI):

    Type = TechnicalType.Baseline
    Parameters = (TechnicalAPI.WINDOW, TechnicalAPI.MODE)
    _TAIL_ = 1

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        if data.is_empty(): return self._pad_()
        return pl.DataFrame({self.Name: self._batch_(data, self.Window)})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        series = data.tail(self.Window * self._TAIL_)
        if len(series) < self.Window: return self._pad_()
        return self._scalar_(self._batch_(series, self.Window)[-1])