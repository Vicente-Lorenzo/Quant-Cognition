"""The constant indicator that always signals and never filters."""
from Library.Indicator.Technical.Technical import ConstantAPI

class TrueFalseAPI(ConstantAPI):
    """A constant indicator that answers False to the filters and True to the signals."""

    _FILTER_ = False
    _SIGNAL_ = True