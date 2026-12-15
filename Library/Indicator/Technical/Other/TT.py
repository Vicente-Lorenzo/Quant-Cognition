"""The constant indicator that is always on: a filter and a signal."""
from Library.Indicator.Technical.Technical import ConstantAPI

class TrueTrueAPI(ConstantAPI):
    """A constant indicator that answers True to every filter and signal."""

    _FILTER_ = True
    _SIGNAL_ = True