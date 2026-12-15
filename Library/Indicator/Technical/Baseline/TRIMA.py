"""The triangular moving average (TRIMA).

Main class: `TriangularMovingAverageAPI`.
"""
import math

from Library.Database.Dataframe import pl
from Library.Indicator.Technical.Technical import BaselineAPI

class TriangularMovingAverageAPI(BaselineAPI):
    """
    A moving average of a moving average, which weights the middle of the window most.

    `_TAIL_` makes the streaming step recompute from three windows of history.
    """

    _TAIL_ = 3

    @staticmethod
    def _batch_(series: pl.Series, window: int) -> pl.Series:
        """
        Computes the triangular average as a rolling mean of a rolling mean.
        Args:
            series: The close prices.
            window: The averaging window.

        Returns:
            The average of each bar, null before the window fills.
        """
        if series.is_empty(): return TriangularMovingAverageAPI._nulls_(len(series))
        w1 = math.ceil(window / 2.0)
        w2 = math.ceil((window + 1) / 2.0)
        sma1 = TriangularMovingAverageAPI._mask_(series.rolling_mean(window_size=w1), w1 - 1)
        trima = sma1.rolling_mean(window_size=w2)
        return TriangularMovingAverageAPI._mask_(trima, w1 - 1 + w2 - 1)