"""The moving average selector: one indicator that wraps the average of a chosen type.

Main classes: `MovingAverageType` and `MovingAverageAPI`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Indicator.Indicator import IndicatorMode
from Library.Indicator.Technical.Baseline.EMA import ExponentialMovingAverageAPI
from Library.Indicator.Technical.Baseline.HMA import HullMovingAverageAPI
from Library.Indicator.Technical.Baseline.KAMA import KaufmanAdaptiveMovingAverageAPI
from Library.Indicator.Technical.Baseline.SMA import SimpleMovingAverageAPI
from Library.Indicator.Technical.Baseline.TRIMA import TriangularMovingAverageAPI
from Library.Indicator.Technical.Baseline.WMA import WeightedMovingAverageAPI
from Library.Indicator.Technical.Technical import PriceSignalAPI, SlotAPI, TechnicalAPI, TechnicalType
from Library.Utility.Enumeration import EnumerationAPI

if TYPE_CHECKING:
    from Library.Market.Market import MarketAPI

class MovingAverageType(EnumerationAPI):
    """The kinds of moving average `MovingAverageAPI` can wrap."""

    Simple = 0
    Exponential = 1
    Weighted = 2
    Hull = 3
    Triangular = 4
    Kaufman = 5

class MovingAverageAPI(PriceSignalAPI):
    """
    A moving average of a configurable type, delegating to the matching average class.

    `_AVERAGES_` maps each type to its class.
    """

    Type = TechnicalType.Baseline
    MOVING = SlotAPI(name="type", default=MovingAverageType.Exponential, parser=MovingAverageType.parse)
    Parameters = (TechnicalAPI.WINDOW, MOVING, TechnicalAPI.MODE)
    _AVERAGES_ = {
        MovingAverageType.Simple: SimpleMovingAverageAPI,
        MovingAverageType.Exponential: ExponentialMovingAverageAPI,
        MovingAverageType.Weighted: WeightedMovingAverageAPI,
        MovingAverageType.Hull: HullMovingAverageAPI,
        MovingAverageType.Triangular: TriangularMovingAverageAPI,
        MovingAverageType.Kaufman: KaufmanAdaptiveMovingAverageAPI
    }

    def __init__(self, name: str, window: int, type: MovingAverageType, mode: IndicatorMode) -> None:
        """
        Creates the wrapped average and shares its result.

        Args:
            name: The indicator's name.
            window: The averaging window.
            type: The kind of average.
            mode: The indicator mode.
        """
        super().__init__(name=name, window=window, mode=mode)
        self.TypeMA: MovingAverageType = type
        self.MA: TechnicalAPI = self._resolve_(type)(name=name, window=window, mode=IndicatorMode.Off)
        self.Result = self.MA.Result

    @staticmethod
    def _resolve_(type: MovingAverageType) -> type:
        """
        Returns the average class of a type.

        Args:
            type: The kind of average.

        Returns:
            The class.
        """
        return MovingAverageAPI._AVERAGES_[type]

    @staticmethod
    def _batch_(series: pl.Series, window: int, type: MovingAverageType) -> pl.Series:
        """
        Computes the average of a type over a series.

        Args:
            series: The values.
            window: The averaging window.
            type: The kind of average.

        Returns:
            The average of each value.
        """
        return MovingAverageAPI._resolve_(type)._batch_(series, window)

    @staticmethod
    def _nest_(valid: pl.Series, window: int, type: MovingAverageType, length: int) -> pl.Series:
        """
        Computes an average of an average that was computed on the valid values only, realigned to the full length.

        Args:
            valid: The valid values of the first average.
            window: The averaging window.
            type: The kind of average.
            length: The length of the original series.

        Returns:
            The nested average, padded with leading nulls to the length.
        """
        nested = MovingAverageAPI._batch_(valid, window, type)
        return pl.Series([None] * (length - len(nested)) + nested.to_list())

    def init_data(self, market: MarketAPI) -> None:
        """
        Initializes the wrapped average from the market's history.

        Args:
            market: The market.
        """
        self._market_ = market
        self.MA.init_data(market)

    def update_data(self, market: MarketAPI) -> None:
        """
        Updates the wrapped average with the latest bar.

        Args:
            market: The market.
        """
        self.MA.update_data(market)

    def update_offset(self, offset: int = 1) -> None:
        """
        Shifts the wrapped average back in time.

        Args:
            offset: The number of steps.
        """
        self.MA.update_offset(offset)