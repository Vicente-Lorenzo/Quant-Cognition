"""The double moving average cross.

Main class: `DoubleMovingAverageCrossAPI`.
"""
from Library.Indicator.Technical.Baseline.DMA import DoubleMovingAverageAPI
from Library.Indicator.Technical.Overlap.MAC import MovingAverageCrossAPI

class DoubleMovingAverageCrossAPI(MovingAverageCrossAPI):
    """A cross whose two lines are double moving averages; the average type is configurable."""

    _COMPONENT_ = DoubleMovingAverageAPI