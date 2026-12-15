"""The double moving average (DMA), also known as DEMA.

Main class: `DoubleMovingAverageAPI`.
"""
from typing import Union

from Library.Database.Dataframe import pl
from Library.Indicator.Indicator import IndicatorMode
from Library.Indicator.Technical.Baseline.MA import MovingAverageAPI, MovingAverageType
from Library.Indicator.Technical.Technical import PriceSignalAPI, TechnicalAPI, TechnicalType

class DoubleMovingAverageAPI(PriceSignalAPI):
    """Twice a moving average less the moving average of that average, which cuts the lag of the average."""

    Type = TechnicalType.Baseline
    Parameters = (TechnicalAPI.WINDOW, MovingAverageAPI.MOVING, TechnicalAPI.MODE)

    def __init__(self, name: str, window: int, type: MovingAverageType, mode: IndicatorMode) -> None:
        """
        Creates the indicator.

        Args:
            name: The indicator's name.
            window: The window of each average.
            type: The kind of moving average.
            mode: The indicator mode.
        """
        super().__init__(name=name, window=window, mode=mode)
        self.TypeMA: MovingAverageType = type

    def _compose_(self, series: pl.Series, guard: bool) -> Union[pl.Series, None]:
        """
        Composes the double average from the nested averages.

        Args:
            series: The close prices.
            guard: True to give up when the first average has no valid value, as the batch does.

        Returns:
            The series, or None when guarded and there is nothing valid.
        """
        ma1 = MovingAverageAPI._batch_(series, self.Window, self.TypeMA)
        valid = ma1.fill_nan(None).drop_nulls()
        if guard and valid.is_empty(): return None
        return 2 * ma1 - MovingAverageAPI._nest_(valid, self.Window, self.TypeMA, len(series))

    def batch(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the double average over a whole history.

        Args:
            data: The close prices.

        Returns:
            The result frame, or a padding row when there is nothing valid.
        """
        if data.is_empty(): return self._pad_()
        dma = self._compose_(data, True)
        return self._pad_() if dma is None else pl.DataFrame({self.Name: dma})

    def stream(self, data: Union[pl.Series, pl.DataFrame]) -> pl.DataFrame:
        """
        Computes the newest value from the last five windows of history.

        Args:
            data: The close prices ending with the new value.

        Returns:
            The one-row frame, or a padding row while the history is shorter than two windows.
        """
        series = data.tail(self.Window * 5)
        if len(series) < self.Window * 2: return self._pad_()
        return self._scalar_(self._compose_(series, False)[-1])