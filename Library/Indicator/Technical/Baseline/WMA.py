"""The weighted moving average (WMA).

Main class: `WeightedMovingAverageAPI`.
"""
from Library.Database.Dataframe import np, pl
from Library.Indicator.Technical.Technical import BaselineAPI

class WeightedMovingAverageAPI(BaselineAPI):
    """A moving average whose weights fall linearly from the newest close to the oldest."""

    @staticmethod
    def _weighted_(values: np.ndarray, window: int) -> np.ndarray:
        """
        Computes the linearly weighted average of every full window.

        Args:
            values: The values.
            window: The averaging window.

        Returns:
            The average of each value, NaN before the window fills.
        """
        weights = np.arange(1, window + 1, dtype=float)
        wma = np.full_like(values, fill_value=np.nan, dtype=float)
        wma[window - 1:] = np.convolve(values, weights[::-1], "valid") / weights.sum()
        return wma

    @staticmethod
    def _batch_(series: pl.Series, window: int) -> pl.Series:
        """
        Computes the weighted average.
        Args:
            series: The close prices.
            window: The averaging window.

        Returns:
            The average of each bar, null before the window fills.
        """
        if len(series) < window: return WeightedMovingAverageAPI._nulls_(len(series))
        return pl.Series(WeightedMovingAverageAPI._weighted_(series.to_numpy(), window))