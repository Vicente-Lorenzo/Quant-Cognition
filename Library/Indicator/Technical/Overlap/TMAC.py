"""The triple moving average cross.

Main class: `TripleMovingAverageCrossAPI`.
"""
from Library.Indicator.Technical.Baseline.TMA import TripleMovingAverageAPI
from Library.Indicator.Technical.Overlap.MAC import MovingAverageCrossAPI

class TripleMovingAverageCrossAPI(MovingAverageCrossAPI):
    """A cross whose two lines are triple moving averages; the average type is configurable."""

    _COMPONENT_ = TripleMovingAverageAPI