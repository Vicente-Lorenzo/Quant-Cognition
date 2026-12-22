"""The technical indicator base classes: `TechnicalAPI` computes a result series in batch, by streaming or ahead of a run, and its subclasses supply the signal rules.

Main classes: `TechnicalType`, `SlotAPI` (a parameter slot), `TechnicalAPI`, `PriceSignalAPI`, `NeutralSignalAPI`, `ConstantAPI` and `BaselineAPI`.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, ClassVar, TYPE_CHECKING, Union

from typing_extensions import Self

from Library.Database.Dataframe import pl
from Library.Indicator.Indicator import IndicatorMode
from Library.Market.Cursor import CursorAPI
from Library.Market.Series import SeriesAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Market.Market import MarketAPI

class TechnicalType(EnumerationAPI):
    """
    The category of a technical indicator.

    The categories group the indicator modules and tell the observation encoder how to use an indicator.
    """

    Baseline = 0
    Overlap = 1
    Momentum = 2
    Volume = 3
    Volatility = 4
    Pattern = 5
    Other = 6

@dataclass(frozen=True, kw_only=True)
class SlotAPI:
    """
    One configurable parameter of an indicator.

    `name` is the constructor argument, `default` its value when the configuration gives none, `parser` converts the configured value
    and `ladder` the `(low, high, step)` rounds of the parameter's search.
    """

    name: str
    default: Any = None
    parser: Union[Callable, None] = None
    ladder: tuple = ()

    def cast(self, value: Any) -> Any:
        """
        Converts a configured value.

        Args:
            value: The configured value.

        Returns:
            The parsed value, or the value itself without a parser.
        """
        return self.parser(value) if self.parser is not None else value

    def revised(self, **changes) -> Self:
        """
        Copies the slot with some fields changed.

        Args:
            **changes: The fields to replace.

        Returns:
            The new slot.
        """
        return replace(self, **changes)

class TechnicalAPI:
    """
    The base of the technical indicators.

    A leaf indicator implements `batch` (the whole history) and `stream` (one new value) and fills `Result`; an indicator that implements neither is a composite
    that only refreshes its members. `scan` may add a fast pass over many new values, which must equal `stream` to the last bit. `Type` is the category and `Parameters` the slots read from the configuration, in order after the acronym.
    The `WINDOW`, `PERIOD`, `FAST`, `SLOW` and `MODE` slots are the shared ones.
    """

    Type: ClassVar[TechnicalType] = TechnicalType.Other
    Parameters: ClassVar[tuple] = ()

    WINDOW = SlotAPI(name="window", default=14, ladder=((5, 100, 5), (-8, 8, 2), (-3, 3, 1)))
    PERIOD = SlotAPI(name="window", default=14, ladder=((5, 50, 5), (-4, 4, 2), (-2, 2, 1)))
    FAST = SlotAPI(name="fast_window", default=5, ladder=((2, 30, 2), (-4, 4, 1)))
    SLOW = SlotAPI(name="slow_window", default=20, ladder=((10, 100, 5), (-8, 8, 2), (-3, 3, 1)))
    MODE = SlotAPI(name="mode", default=IndicatorMode.Off, parser=IndicatorMode.parse)

    @classmethod
    def admits(cls, values: dict) -> bool:
        """
        Tells whether a set of parameter values is allowed.

        Args:
            values: The parameter values by slot name.

        Returns:
            True when the combination is valid (for example a fast window below the slow one).
        """
        return True

    @classmethod
    def compose(cls, name: str, config: list) -> TechnicalAPI:
        """
        Builds an indicator from its configuration.

        Args:
            name: The indicator's name.
            config: The configured values: the acronym, then one value per slot (the slot default when missing).

        Returns:
            The indicator.
        """
        values = {slot.name: slot.cast(config[position] if len(config) > position else slot.default)
                  for position, slot in enumerate(cls.Parameters, start=1)}
        indicator = cls(name=name, **values)
        indicator.Settings = f"{cls.__name__} {name} {values}"
        return indicator

    def __init__(self, name: str, window: int, mode: IndicatorMode, **indicators) -> None:
        """
        Creates the indicator and sets its window.

        Args:
            name: The indicator's name, which also names its result.
            window: The window used when no member has one.
            mode: The indicator mode.
            **indicators: The member indicators by attribute name.
        """
        self.Name: str = name
        self.Mode: IndicatorMode = mode
        self.Settings: Union[str, Missing] = MISSING
        self.Result: SeriesAPI = SeriesAPI(self.Name)
        self._data_: Union[pl.DataFrame, CursorAPI, None] = None
        self._composite_: bool = type(self).batch is TechnicalAPI.batch and type(self).stream is TechnicalAPI.stream
        self._indicators_: list = list(indicators.values())
        self._named_: dict = {}
        self._market_: Union[MarketAPI, None] = None
        for k, v in indicators.items():
            setattr(self, k, v)
        self.Window: int = self._window_() or window

    def __getattr__(self, name: str) -> Any:
        """
        Resolves an attribute that is not a plain member, by the names registered in the indicator.

        Raises:
            AttributeError: The name is not registered.
        """
        named = self.__dict__.get("_named_")
        if named is not None and name in named: return named[name]
        raise AttributeError(f"{type(self).__name__} has no attribute or market {name!r}")

    def _window_(self) -> int:
        """
        Computes the indicator's window.

        Returns:
            The largest member window, or 0 when no member has one.
        """
        return max((ind.Window for ind in self._indicators_ if hasattr(ind, "Window")), default=0)

    def _extract_(self, market: MarketAPI) -> Union[pl.Series, pl.DataFrame]:
        """
        Reads the input of the calculation from a market.

        Args:
            market: The market.

        Returns:
            The close prices; a subclass may return more series.
        """
        return market.ClosePoints.Price.tail()

    @staticmethod
    def _nulls_(length: int) -> pl.Series:
        """
        Builds a column of nulls.

        Args:
            length: The column length.

        Returns:
            A float series of nulls.
        """
        return pl.Series([None] * length, dtype=pl.Float64)

    @staticmethod
    def _mask_(series: pl.Series, count: int) -> pl.Series:
        """
        Blanks the warm-up values of a series.

        Args:
            series: The series.
            count: The number of leading values to blank.

        Returns:
            The series with its first `count` values null, or all nulls when it is not longer than `count`.
        """
        if len(series) > count: return pl.Series([None] * count + series.to_list()[count:])
        return TechnicalAPI._nulls_(len(series))

    def _scalar_(self, value: Union[float, None]) -> pl.DataFrame:
        """
        Wraps one value as a one-row frame named after the indicator.

        Args:
            value: The value, or None.

        Returns:
            The frame.
        """
        return pl.Series(self.Name, [value], dtype=pl.Float64).to_frame()

    def _pad_(self) -> pl.DataFrame:
        """
        Builds the row appended when no value can be computed yet.

        Returns:
            A one-row frame of nulls.
        """
        return self._scalar_(None)

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the indicator over a whole history.

        Args:
            data: The input series.

        Returns:
            One row per input value; the base returns a padding row.
        """
        return self._pad_()

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the indicator for the newest value only.

        Args:
            data: The input series ending with the new value.

        Returns:
            The one-row frame of the new value; the base returns a padding row.
        """
        return self._pad_()

    def scan(self, data: Union[pl.Series, pl.DataFrame], first: int) -> Union[pl.DataFrame, Missing]:
        """
        Computes every value from a bar on in one pass, continuing from the history held so far, whose last row has no null.

        Args:
            data: The input series of the whole run.
            first: The first bar to compute.

        Returns:
            The rows `stream` would add for those bars, equal to the last bit; `MISSING` when the indicator has no pass of its own.
        """
        return MISSING

    def calculate(self, data: Union[pl.Series, pl.DataFrame], batch: bool = False) -> pl.DataFrame:
        """
        Computes the indicator in one of its two modes.

        Args:
            data: The input series.
            batch: True to compute the whole history, False for the newest value.

        Returns:
            The result frame.
        """
        return self.batch(data) if batch else self.stream(data)

    def _bind_(self, data: Union[pl.DataFrame, CursorAPI]) -> None:
        """
        Holds the values and binds the result to them; an indicator with other series binds those.

        Args:
            data: The values, or the cursor that reveals them.
        """
        self._data_ = data
        self.Result.init_data(data)

    @staticmethod
    def _until_(data: Union[pl.Series, pl.DataFrame, dict], count: int) -> Union[pl.Series, pl.DataFrame, dict]:
        """
        Cuts the input of the calculation to its first bars.

        Args:
            data: The input, one series or several by name.
            count: The bars to keep.
        """
        return {name: series.head(count) for name, series in data.items()} if isinstance(data, dict) else data.head(count)

    def _ahead_(self, data: Union[pl.Series, pl.DataFrame, dict], warmup: int, size: int) -> pl.DataFrame:
        """
        Computes the values of a whole run: the warmup in batch and every later bar as streaming gives it.

        Args:
            data: The input of the whole run.
            warmup: The bars of the warmup.
            size: The bars of the run, the warmup included.

        Returns:
            The values, the last one belonging to the last bar.
        """
        self._bind_(self.batch(self._until_(data, warmup)))
        first = warmup
        # A pass continues from a full row, so the stream runs until the indicator has one
        while first < size and None in self._data_.row(-1):
            first += 1
            self._data_.extend(self.stream(self._until_(data, first)))
        rest = self.scan(data, first) if first < size else self._data_.clear()
        if rest is not MISSING: return pl.concat([self._data_, rest], rechunk=True)
        for count in range(first + 1, size + 1): self._data_.extend(self.stream(self._until_(data, count)))
        return self._data_.rechunk()

    def load(self, market: MarketAPI, whole: MarketAPI, size: int, results: dict) -> None:
        """
        Computes the indicator over a whole run and reads it up to the market's cursor, then the members.

        Args:
            market: The market, revealed up to its warmup.
            whole: The same market with every bar revealed, which only the calculation reads.
            size: The bars of the whole run.
            results: The values computed so far by name, for indicators with these settings; a missing one is computed and added.
        """
        self._market_ = market
        if not self._composite_:
            if self.Name not in results: results[self.Name] = self._ahead_(self._extract_(whole), market.Cursor.height, size)
            self._bind_(market.Cursor.beside(results[self.Name]))
        for ind in self._indicators_: ind.load(market, whole, size, results)

    def init_data(self, market: MarketAPI) -> None:
        """
        Computes the whole history and initializes the result, then the members.

        Args:
            market: The market.
        """
        self._market_ = market
        if not self._composite_:
            self._bind_(self.calculate(self._extract_(market), batch=True))
        for ind in self._indicators_:
            if hasattr(ind, "init_data"): ind.init_data(market)

    def update_data(self, market: MarketAPI) -> None:
        """
        Appends the newest value to the history, or computes the whole history on the first call, then updates the members; does nothing for values computed ahead.

        Args:
            market: The market.
        """
        if not self._composite_:
            if isinstance(self._data_, CursorAPI): return
            if self._data_ is None: self._bind_(self.calculate(self._extract_(market), batch=True))
            else: self._data_.extend(self.calculate(self._extract_(market), batch=False))
        for ind in self._indicators_:
            if hasattr(ind, "update_data"): ind.update_data(market)

    def update_offset(self, offset: int = 1) -> None:
        """
        Shifts the result and the members back in time.

        Args:
            offset: The number of steps.
        """
        self.Result.update_offset(offset)
        for ind in self._indicators_:
            if hasattr(ind, "update_offset"): ind.update_offset(offset)

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the indicator favors buying.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            The filter state; the base is always False.
        """
        return False

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the indicator favors selling.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            The filter state; the base is always False.
        """
        return False

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the indicator signals a buy on the latest bar.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            The signal; the base is always False.
        """
        return False

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the indicator signals a sell on the latest bar.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            The signal; the base is always False.
        """
        return False

class PriceSignalAPI(TechnicalAPI):
    """An indicator that is read against the close price: above it favors buying, a crossing signals."""

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the close is above the result.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            True when the close is over the result.
        """
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.over(self.Result))

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the close is below the result.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            True when the close is under the result.
        """
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.under(self.Result))

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the close crossed above the result on the latest bar.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            True on an upward crossing.
        """
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.crossover(self.Result))

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the close crossed below the result on the latest bar.

        Args:
            market: The market to read; the one the indicator was initialized with when omitted.

        Returns:
            True on a downward crossing.
        """
        return bool((self._market_ if market is MISSING else market).ClosePoints.Price.crossunder(self.Result))

class NeutralSignalAPI(TechnicalAPI):
    """
    An indicator that never restricts a direction: both filters pass and neither signals.

    Used by indicators that measure something (volatility, momentum) rather than trade.
    """

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """Always allows buying."""
        return True

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """Always allows selling."""
        return True

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """Never signals a buy."""
        return False

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """Never signals a sell."""
        return False

class ConstantAPI(TechnicalAPI):
    """
    An indicator with fixed filter and signal answers and no calculation.

    `_FILTER_` and `_SIGNAL_` are the answers for both directions.
    """

    Type = TechnicalType.Other
    Parameters = (TechnicalAPI.MODE,)
    _FILTER_ = False
    _SIGNAL_ = False

    def __init__(self, name: str, mode: IndicatorMode) -> None:
        """
        Creates the constant indicator.

        Args:
            name: The indicator's name.
            mode: The indicator mode.
        """
        super().__init__(name=name, window=0, mode=mode)

    def init_data(self, market: MarketAPI) -> None:
        """Does nothing: a constant has no data."""
        pass

    def update_data(self, market: MarketAPI) -> None:
        """Does nothing: a constant has no data."""
        pass

    def update_offset(self, offset: int = 1) -> None:
        """Does nothing: a constant has no data."""
        pass

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Returns the constant filter answer.

        Returns:
            `_FILTER_`.
        """
        return self._FILTER_

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Returns the constant filter answer.

        Returns:
            `_FILTER_`.
        """
        return self._FILTER_

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Returns the constant signal answer.

        Returns:
            `_SIGNAL_`.
        """
        return self._SIGNAL_

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Returns the constant signal answer.

        Returns:
            `_SIGNAL_`.
        """
        return self._SIGNAL_

class BaselineAPI(PriceSignalAPI):
    """
    A moving average read against the close price.

    A subclass implements `_batch_(series, window)`; `_TAIL_` is how many windows of history the streaming step recomputes.
    """

    Type = TechnicalType.Baseline
    Parameters = (TechnicalAPI.WINDOW, TechnicalAPI.MODE)
    _TAIL_ = 1

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the average over a whole history.

        Args:
            data: The close prices.

        Returns:
            The average of each bar, null before the window fills.
        """
        if data.is_empty(): return self._pad_()
        return pl.DataFrame({self.Name: self._batch_(data, self.Window)})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the average of the newest bar from the last windows of the history.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row when the history is shorter than the window.
        """
        series = data.tail(self.Window * self._TAIL_)
        if len(series) < self.Window: return self._pad_()
        return self._scalar_(self._batch_(series, self.Window)[-1])