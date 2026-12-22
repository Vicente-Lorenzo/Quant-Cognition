"""The Kaufman efficiency ratio (ER).

Main class: `EfficiencyRatioAPI`.
"""
from typing import Union

from Library.Database.Dataframe import np, pl
from Library.Indicator.Technical.Technical import NeutralSignalAPI, TechnicalAPI, TechnicalType

class EfficiencyRatioAPI(NeutralSignalAPI):
    """The net move of the close over the window divided by the sum of its absolute bar moves: 1 for a straight trend, near 0 for a range."""

    Type = TechnicalType.Other
    Parameters = (TechnicalAPI.PERIOD.revised(default=24), TechnicalAPI.MODE)

    def _ratio_(self, data: Union[pl.Series, pl.DataFrame]) -> Union[float, None]:
        """
        Computes the ratio of the last window.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The ratio (0.0 when the price did not move), or None without enough history.
        """
        window = data.tail(self.Window + 1).to_numpy()
        if window.size < self.Window + 1: return None
        direction = abs(float(window[-1]) - float(window[0]))
        volatility = float(np.add.accumulate(np.abs(np.diff(window)))[-1])
        return direction / volatility if volatility > 0.0 else 0.0

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the ratio for every bar.

        Args:
            data: The close prices.

        Returns:
            The result frame, null before the window fills.
        """
        if data.is_empty(): return self._pad_()
        moves = data.diff().abs()
        direction = (data - data.shift(self.Window)).abs()
        volatility = moves.rolling_sum(window_size=self.Window)
        ratio = pl.Series([
            None if d is None or v is None else (d / v if v > 0.0 else 0.0)
            for d, v in zip(direction.to_list(), volatility.to_list())
        ], dtype=pl.Float64)
        return pl.DataFrame({self.Name: ratio})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the ratio of the newest bar.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row while the history is too short.
        """
        ratio = self._ratio_(data)
        if ratio is None: return self._pad_()
        return self._scalar_(ratio)

    def scan(self, data: Union[pl.Series, pl.DataFrame], first: int) -> pl.DataFrame:
        """
        Computes the ratio of every bar, adding up each window's moves from the oldest to the newest as `stream` does, so the sums round alike.

        Args:
            data: The close prices of the whole run.
            first: The first bar to compute.

        Returns:
            The rows of those bars.
        """
        prices = data.to_numpy()[first - self.Window:]
        moves, count = np.abs(np.diff(prices)), prices.size - self.Window
        volatility = moves[:count].copy()
        for step in range(1, self.Window): volatility += moves[step:step + count]
        direction = np.abs(prices[self.Window:] - prices[:count])
        return pl.Series(self.Name, np.divide(direction, volatility, out=np.zeros(count), where=volatility > 0.0)).to_frame()