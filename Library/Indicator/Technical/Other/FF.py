"""The constant indicator that is always off: no filter and no signal."""
from Library.Indicator.Technical.Technical import ConstantAPI

class FalseFalseAPI(ConstantAPI):
    """A constant indicator that answers False to every filter and signal."""

    _FILTER_ = False
    _SIGNAL_ = False