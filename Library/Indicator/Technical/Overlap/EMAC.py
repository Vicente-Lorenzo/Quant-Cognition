"""The Exponential moving average cross indicator.

Main class: `ExponentialMovingAverageCrossAPI`.
"""
from Library.Indicator.Indicator import IndicatorMode
from Library.Indicator.Technical.Overlap.MAC import MovingAverageCrossAPI
from Library.Indicator.Technical.Technical import TechnicalAPI
from Library.Indicator.Technical.Baseline.MA import MovingAverageType

class ExponentialMovingAverageCrossAPI(MovingAverageCrossAPI):
    """A cross of a fast and a slow exponential moving average of the close."""

    Parameters = (TechnicalAPI.FAST, TechnicalAPI.SLOW, TechnicalAPI.MODE)

    def __init__(self, name: str, fast_window: int, slow_window: int, mode: IndicatorMode) -> None:
        """
        Creates the cross.

        Args:
            name: The indicator's name.
            fast_window: The fast average's window.
            slow_window: The slow average's window.
            mode: The indicator mode.
        """
        super().__init__(name=name, fast_window=fast_window, slow_window=slow_window, type=MovingAverageType.Exponential, mode=mode)