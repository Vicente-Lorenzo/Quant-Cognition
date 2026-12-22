"""The rate of change (ROC).

Main class: `RateOfChangeAPI`.
"""
import math
from typing import Union

from Library.Database.Dataframe import pl
from Library.Indicator.Technical.Technical import NeutralSignalAPI, TechnicalAPI, TechnicalType

class RateOfChangeAPI(NeutralSignalAPI):
    """The log-return of the close over the window."""

    Type = TechnicalType.Momentum
    Parameters = (TechnicalAPI.PERIOD.revised(default=12), TechnicalAPI.MODE)

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the log-return over the window for every bar.

        Args:
            data: The close prices.

        Returns:
            The result frame.
        """
        if data.is_empty(): return self._pad_()
        roc = (data / data.shift(self.Window)).log()
        return pl.DataFrame({self.Name: roc})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the log-return of the newest close against the close one window earlier.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row without enough history or a positive price.
        """
        new_close = (data[-1] if len(data) > 0 else None)
        old_close = (data[-(self.Window + 1)] if len(data) > self.Window else None)
        if new_close is None or old_close is None or new_close <= 0 or old_close <= 0: return self._pad_()
        return self._scalar_(math.log(new_close / old_close))

    def scan(self, data: Union[pl.Series, pl.DataFrame], first: int) -> pl.DataFrame:
        """
        Computes the log-return of every bar as `stream` does.

        Args:
            data: The close prices of the whole run.
            first: The first bar to compute.

        Returns:
            The rows of those bars.
        """
        prices = data[first - self.Window:].to_list()
        return pl.Series(self.Name, [math.log(new / old) for old, new in zip(prices, prices[self.Window:])], dtype=pl.Float64).to_frame()