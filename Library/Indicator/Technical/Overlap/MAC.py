"""The moving average cross: the base of the overlap indicators.

Main class: `MovingAverageCrossAPI`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Union

from Library.Indicator.Indicator import IndicatorMode
from Library.Indicator.Technical.Baseline.MA import MovingAverageAPI, MovingAverageType
from Library.Indicator.Technical.Technical import TechnicalAPI, TechnicalType
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Market.Market import MarketAPI

class MovingAverageCrossAPI(TechnicalAPI):
    """
    A fast and a slow moving average of the close: the fast above the slow is the filter, a crossing the signal.

    `_COMPONENT_` is the average class of the two lines.
    """

    Type = TechnicalType.Overlap
    Parameters = (TechnicalAPI.FAST, TechnicalAPI.SLOW, MovingAverageAPI.MOVING, TechnicalAPI.MODE)
    _COMPONENT_ = MovingAverageAPI

    @classmethod
    def admits(cls, values: dict) -> bool:
        """
        Requires the fast window to be below the slow window.

        Args:
            values: The parameter values by slot name.

        Returns:
            True when the combination is valid.
        """
        return values["fast_window"] < values["slow_window"]

    def __init__(self, name: str, fast_window: int, slow_window: int, type: MovingAverageType, mode: IndicatorMode) -> None:
        """
        Creates the fast and the slow average.

        Args:
            name: The indicator's name.
            fast_window: The fast average's window.
            slow_window: The slow average's window.
            type: The kind of moving average.
            mode: The indicator mode.
        """
        super().__init__(name=name, window=slow_window, mode=mode)
        self.TypeMA: MovingAverageType = type
        self.Fast: TechnicalAPI = self._COMPONENT_(name=f"{name}.Fast", window=fast_window, type=type, mode=IndicatorMode.Off)
        self.Slow: TechnicalAPI = self._COMPONENT_(name=f"{name}.Slow", window=slow_window, type=type, mode=IndicatorMode.Off)
        self._indicators_ = [self.Fast, self.Slow]
        self.Window = self._window_()

    def filter_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the fast average is above the slow one.

        Args:
            market: Unused.

        Returns:
            True when it is.
        """
        return bool(self.Fast.Result.over(self.Slow.Result))

    def filter_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the fast average is below the slow one.

        Args:
            market: Unused.

        Returns:
            True when it is.
        """
        return bool(self.Fast.Result.under(self.Slow.Result))

    def signal_buy(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the fast average crossed above the slow one on the latest bar.

        Args:
            market: Unused.

        Returns:
            True on an upward crossing.
        """
        return bool(self.Fast.Result.crossover(self.Slow.Result))

    def signal_sell(self, market: Union[MarketAPI, Missing] = MISSING) -> bool:
        """
        Tells whether the fast average crossed below the slow one on the latest bar.

        Args:
            market: Unused.

        Returns:
            True on a downward crossing.
        """
        return bool(self.Fast.Result.crossunder(self.Slow.Result))