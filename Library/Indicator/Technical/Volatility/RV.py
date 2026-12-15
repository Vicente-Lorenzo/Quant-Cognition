"""The realized volatility (RV).

Main class: `RealizedVolatilityAPI`.
"""
import math
from typing import Union

from Library.Database.Dataframe import pl
from Library.Indicator.Technical.Technical import NeutralSignalAPI, TechnicalAPI, TechnicalType

class RealizedVolatilityAPI(NeutralSignalAPI):
    """The square root of the exponentially weighted mean of the squared log-returns, per bar."""

    Type = TechnicalType.Volatility
    Parameters = (TechnicalAPI.PERIOD.revised(default=16), TechnicalAPI.MODE)

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the volatility for every bar.

        Args:
            data: The close prices.

        Returns:
            The result frame, null before the window fills.
        """
        if data.is_empty(): return self._pad_()
        log_returns = (data / data.shift(1)).log().fill_null(0.0)
        variance = log_returns.pow(2).ewm_mean(alpha=1.0 / self.Window, adjust=False)
        rv = self._mask_(variance.sqrt(), self.Window)
        return pl.DataFrame({self.Name: rv})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Updates the volatility with the newest log-return, or seeds it from the history while there is none.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row without enough history or a positive price.
        """
        prev_rv = self.Result.last()
        new_close = (data[-1] if len(data) > 0 else None)
        prev_close = (data[-2] if len(data) > 1 else None)
        if new_close is None or prev_close is None or new_close <= 0 or prev_close <= 0: return self._pad_()
        log_return = math.log(new_close / prev_close)
        if prev_rv is None:
            if len(data) < self.Window + 1: return self._pad_()
            log_returns = (data / data.shift(1)).log().fill_null(0.0)
            variance = log_returns.pow(2).ewm_mean(alpha=1.0 / self.Window, adjust=False)
            return self._scalar_(math.sqrt(float(variance[-1])))
        variance = (prev_rv * prev_rv * (self.Window - 1) + log_return * log_return) / self.Window
        return self._scalar_(math.sqrt(variance))