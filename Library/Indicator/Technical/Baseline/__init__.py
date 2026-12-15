"""Baseline indicators (moving averages): re-exports each average and the `MovingAverageAPI` selector."""
from Library.Indicator.Technical.Baseline.MA import MovingAverageAPI, MovingAverageType
from Library.Indicator.Technical.Baseline.SMA import SimpleMovingAverageAPI
from Library.Indicator.Technical.Baseline.EMA import ExponentialMovingAverageAPI
from Library.Indicator.Technical.Baseline.WMA import WeightedMovingAverageAPI
from Library.Indicator.Technical.Baseline.HMA import HullMovingAverageAPI
from Library.Indicator.Technical.Baseline.TRIMA import TriangularMovingAverageAPI
from Library.Indicator.Technical.Baseline.KAMA import KaufmanAdaptiveMovingAverageAPI
from Library.Indicator.Technical.Baseline.DMA import DoubleMovingAverageAPI
from Library.Indicator.Technical.Baseline.TMA import TripleMovingAverageAPI

__all__ = [
    "MovingAverageAPI",
    "MovingAverageType",
    "SimpleMovingAverageAPI",
    "ExponentialMovingAverageAPI",
    "WeightedMovingAverageAPI",
    "HullMovingAverageAPI",
    "TriangularMovingAverageAPI",
    "KaufmanAdaptiveMovingAverageAPI",
    "DoubleMovingAverageAPI",
    "TripleMovingAverageAPI"
]