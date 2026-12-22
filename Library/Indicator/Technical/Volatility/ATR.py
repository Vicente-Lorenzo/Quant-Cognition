"""The average true range (ATR).

Main class: `AverageTrueRangeAPI`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from Library.Database.Dataframe import np, pl
from Library.Indicator.Technical.Technical import NeutralSignalAPI, TechnicalAPI, TechnicalType

if TYPE_CHECKING:
    from Library.Market.Market import MarketAPI

class AverageTrueRangeAPI(NeutralSignalAPI):
    """The Wilder-smoothed average of the true range of the bars."""

    Type = TechnicalType.Volatility
    Parameters = (TechnicalAPI.PERIOD, TechnicalAPI.MODE)

    def _extract_(self, market: MarketAPI) -> dict[str, pl.Series]:
        """
        Reads the highs, lows and closes from a market.

        Args:
            market: The market.

        Returns:
            The three price series by name.
        """
        return {
            "High": market.HighPoints.Price.tail(),
            "Low": market.LowPoints.Price.tail(),
            "Close": market.ClosePoints.Price.tail()
        }

    def batch(self, data: dict[str, pl.Series]) -> pl.DataFrame:
        """
        Computes the true range and its smoothed average for every bar.

        Args:
            data: The high, low and close series.

        Returns:
            The result frame, null before the window fills.
        """
        highs = data["High"]
        lows = data["Low"]
        closes = data["Close"]
        if highs.is_empty(): return self._pad_()
        prev_closes = closes.shift(1)
        tr1 = highs - lows
        tr2 = (highs - prev_closes).abs()
        tr3 = (lows - prev_closes).abs()
        tr = pl.DataFrame({"tr1": tr1, "tr2": tr2, "tr3": tr3}).max_horizontal()
        atr = self._mask_(tr.ewm_mean(alpha=1.0 / self.Window, adjust=False), self.Window)
        return pl.DataFrame({self.Name: atr})

    def stream(self, data: dict[str, pl.Series]) -> pl.DataFrame:
        """
        Updates the average with the newest bar's true range, or seeds it from the history while there is none.

        Args:
            data: The high, low and close series ending with the new bar.

        Returns:
            The one-row frame, or a padding row while the history is too short.
        """
        prev_atr = self.Result.last()
        highs = data["High"]
        lows = data["Low"]
        closes = data["Close"]
        new_high = (highs[-1] if len(highs) > 0 else None)
        new_low = (lows[-1] if len(lows) > 0 else None)
        prev_close = (closes[-2] if len(closes) > 1 else None)
        if new_high is None or new_low is None or prev_close is None: return self._pad_()
        tr1 = new_high - new_low
        tr2 = abs(new_high - prev_close)
        tr3 = abs(new_low - prev_close)
        tr = max(tr1, tr2, tr3)
        if prev_atr is None:
            if len(highs) < self.Window + 1: return self._pad_()
            prev_closes = closes.shift(1)
            t1 = highs - lows
            t2 = (highs - prev_closes).abs()
            t3 = (lows - prev_closes).abs()
            tr_series = pl.DataFrame({"t1": t1, "t2": t2, "t3": t3}).max_horizontal().drop_nulls()
            if len(tr_series) < self.Window: return self._pad_()
            atr = tr_series.ewm_mean(alpha=1.0 / self.Window, adjust=False)
            return self._scalar_(float(atr[-1]))
        new_atr = (prev_atr * (self.Window - 1) + tr) / self.Window
        return self._scalar_(new_atr)

    def scan(self, data: dict[str, pl.Series], first: int) -> pl.DataFrame:
        """
        Updates the average over every bar as `stream` does.

        Args:
            data: The high, low and close series of the whole run.
            first: The first bar to compute.

        Returns:
            The rows of those bars.
        """
        highs, lows, closes = (data[name].to_numpy() for name in ("High", "Low", "Close"))
        high, low, previous = highs[first:], lows[first:], closes[first - 1:-1]
        ranges = np.maximum(np.maximum(high - low, np.abs(high - previous)), np.abs(low - previous))
        atr, values = self.Result.last(), []
        for true_range in ranges.tolist():
            atr = (atr * (self.Window - 1) + true_range) / self.Window
            values.append(atr)
        return pl.Series(self.Name, values, dtype=pl.Float64).to_frame()