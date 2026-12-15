"""The constant indicator that always filters and never signals."""
from Library.Indicator.Technical.Technical import ConstantAPI

class FalseTrueAPI(ConstantAPI):
    """A constant indicator that answers True to the filters and False to the signals."""

    _FILTER_ = True
    _SIGNAL_ = False