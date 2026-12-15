"""Formulas returning the current local date and time, whole or by part."""
from Library.Formulas import formula
from Library.Utility import datetime_to_string, local_now

def _now_(fmt: str) -> str:
    """
    Formats the current local time.

    Args:
        fmt: The `strftime` format.

    Returns:
        The formatted time.
    """
    return datetime_to_string(local_now(), fmt)

@formula
def datetime_now():
    """
    Returns the current local date and time as text.

    Returns:
        The time formatted as `%Y-%m-%d %H:%M:%S`.
    """
    return _now_("%Y-%m-%d %H:%M:%S")

@formula
def datetime_ms_now():
    """
    Returns the current local date and time with milliseconds as text.

    Returns:
        The time formatted as `%Y-%m-%d %H:%M:%S.mmm`.
    """
    return _now_("%Y-%m-%d %H:%M:%S.%f")[:-3]

@formula
def date_now():
    """
    Returns the current local date as text.

    Returns:
        The time formatted as `%Y-%m-%d`.
    """
    return _now_("%Y-%m-%d")

@formula
def time_now():
    """
    Returns the current local time as text.

    Returns:
        The time formatted as `%H:%M:%S`.
    """
    return _now_("%H:%M:%S")

@formula
def year_now():
    """
    Returns the current local year as text.

    Returns:
        The time formatted as `%Y`.
    """
    return _now_("%Y")

@formula
def month_now():
    """
    Returns the current local month as text.

    Returns:
        The time formatted as `%m`.
    """
    return _now_("%m")

@formula
def day_now():
    """
    Returns the current local day as text.

    Returns:
        The time formatted as `%d`.
    """
    return _now_("%d")

@formula
def hour_now():
    """
    Returns the current local hour as text.

    Returns:
        The time formatted as `%H`.
    """
    return _now_("%H")

@formula
def minute_now():
    """
    Returns the current local minute as text.

    Returns:
        The time formatted as `%M`.
    """
    return _now_("%M")

@formula
def second_now():
    """
    Returns the current local second as text.

    Returns:
        The time formatted as `%S`.
    """
    return _now_("%S")

@formula
def millisecond_now():
    """
    Returns the millisecond of the current local second.

    Returns:
        The milliseconds as an integer.
    """
    return int(_now_("%f")) // 1000