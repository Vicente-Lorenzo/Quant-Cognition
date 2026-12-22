"""The exponential moving average (EMA).

Main class: `ExponentialMovingAverageAPI`.
"""
from typing import Union

from Library.Database.Dataframe import pl
from Library.Indicator.Technical.Technical import BaselineAPI

class ExponentialMovingAverageAPI(BaselineAPI):
    """An exponentially weighted average with the span set to the window."""

    @staticmethod
    def _batch_(series: pl.Series, window: int) -> pl.Series:
        """
        Computes the EWMA, blanking the first window less one bars.
        Args:
            series: The close prices.
            window: The averaging window.

        Returns:
            The average of each bar, null before the window fills.
        """
        if series.is_empty(): return ExponentialMovingAverageAPI._nulls_(len(series))
        ema = series.ewm_mean(span=window, adjust=False)
        return ExponentialMovingAverageAPI._mask_(ema, window - 1)

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Updates the average from the previous value, or seeds it from the history while there is none.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row while the history is too short.
        """
        prev_ema = self.Result.last()
        alpha = 2 / (self.Window + 1)
        if prev_ema is None:
            if len(data) < self.Window: return self._pad_()
            ema = data.ewm_mean(span=self.Window, adjust=False)
            return self._scalar_(float(ema[-1]))
        new_price = (data[-1] if len(data) > 0 else None)
        if new_price is None: return self._pad_()
        new_ema = prev_ema + alpha * (new_price - prev_ema)
        return self._scalar_(new_ema)

    def scan(self, data: Union[pl.Series, pl.DataFrame], first: int) -> pl.DataFrame:
        """
        Updates the average over every bar as `stream` does.

        Args:
            data: The close prices of the whole run.
            first: The first bar to compute.

        Returns:
            The rows of those bars.
        """
        ema, alpha, values = self.Result.last(), 2 / (self.Window + 1), []
        for price in data[first:].to_list():
            ema = ema + alpha * (price - ema)
            values.append(ema)
        return pl.Series(self.Name, values, dtype=pl.Float64).to_frame()