"""Date and time helpers: formatting, parsing, epoch conversion, UTC and local time, and weekday arithmetic.

The framework stores naive UTC everywhere: `utc_now` is the single source of "now", and an epoch is always
read as UTC, a `zone` argument only deciding whether the result is naive UTC (None) or aware in that zone.
`datetime_to_epoch`/`epoch_to_datetime` are pure arithmetic against the naive `EPOCH`; `utc_to_local`,
`local_to_utc` and `local_now` follow the OS or zoneinfo DST rules. `Weekday` names the days for the
`*_shift_datetime` helpers; `STAMP` formats folder names and `INSTANT` a displayed or typed instant.
"""
from functools import lru_cache
from typing import Final, Union
from zoneinfo import ZoneInfo, available_timezones
from datetime import datetime, date, time, timedelta, timezone, tzinfo

from Library.Utility.Typing import MISSING, Missing
from Library.Utility.Enumeration import EnumerationAPI

# The naive Unix epoch; pure arithmetic against it is timezone-neutral
EPOCH: Final[datetime] = datetime(1970, 1, 1)
MILLISECOND: Final[timedelta] = timedelta(milliseconds=1)
MICROSECOND: Final[timedelta] = timedelta(microseconds=1)
# Folder-safe stamp: no colons, which Windows forbids in file names
STAMP: Final[str] = "%Y-%m-%d %H-%M-%S"
INSTANT: Final[str] = "%Y-%m-%d %H:%M:%S"

class Weekday(EnumerationAPI):
    """The days of the week, valued as `datetime.weekday()` numbers them (Monday is 0)."""

    Monday = 0
    Tuesday = 1
    Wednesday = 2
    Thursday = 3
    Friday = 4
    Saturday = 5
    Sunday = 6

def datetime_to_string(dt: Union[datetime, date, time], fmt: str) -> str:
    """Returns a date, time or datetime formatted with a `strftime` pattern."""
    return dt.strftime(fmt)

def instant_to_string(value: Union[datetime, None]) -> str:
    """Returns a datetime formatted as `INSTANT`, or an empty string for None."""
    return value.strftime(INSTANT) if value is not None else ""

def string_to_datetime(date_str: str, fmt_str: str) -> datetime:
    """
    Parses text with a `strptime` pattern.

    Raises:
        ValueError: The text does not match the pattern.
    """
    return datetime.strptime(date_str, fmt_str)

def datetime_to_timestamp(dt: Union[datetime, date, time], milliseconds: bool = False, zone: Union[tzinfo, None] = None) -> float:
    """
    Returns the Unix timestamp of a datetime; a naive value is read in `zone`, UTC when none is given.

    Args:
        dt: The moment; an aware value keeps its own offset.
        milliseconds: Whether to return milliseconds instead of seconds.
        zone: The zone a naive value is read in; None means UTC.

    Returns:
        Seconds, or milliseconds, since the Unix epoch.
    """
    # A naive value is never read as OS local time, so the result is the same on every host
    if isinstance(dt, datetime) and dt.tzinfo is None: dt = dt.replace(tzinfo=zone or timezone.utc)
    ts = dt.timestamp()
    return ts * 1000 if milliseconds else ts

def datetime_to_epoch(dt: datetime, epoch: datetime = EPOCH, unit: timedelta = MILLISECOND) -> int:
    """Returns the whole number of units from an epoch to a datetime, by pure arithmetic (floor division)."""
    return (dt - epoch) // unit

def epoch_to_datetime(value: int, epoch: datetime = EPOCH, unit: timedelta = MILLISECOND) -> datetime:
    """Returns the datetime a number of units after an epoch; the inverse of `datetime_to_epoch`."""
    return epoch + value * unit

def timestamp_to_datetime(ts: float, milliseconds: bool = False, zone: Union[tzinfo, None] = None) -> datetime:
    """
    Returns the datetime of a Unix timestamp, always read as UTC.

    Args:
        ts: Seconds, or milliseconds, since the Unix epoch.
        milliseconds: Whether `ts` is in milliseconds.
        zone: None for naive UTC; a zone for an aware datetime in it.
    """
    stamp = datetime.fromtimestamp(ts / 1000 if milliseconds else ts, tz=timezone.utc)
    return stamp.replace(tzinfo=None) if zone is None else stamp.astimezone(zone)

def datetime_to_iso(dt: datetime) -> str:
    """Returns a datetime as ISO 8601 text."""
    return dt.isoformat()

def iso_to_datetime(iso_str: str) -> datetime:
    """
    Parses ISO 8601 text.

    Raises:
        ValueError: The text is not ISO 8601.
    """
    return datetime.fromisoformat(iso_str)

def parse_datetime(value: Union[str, date, datetime], end_of_day: bool = False) -> datetime:
    """
    Parses a date or datetime given as text, date or datetime.

    Text tries the date-only formats `YYYY-MM-DD`, `DD-MM-YYYY`, `YYYY/MM/DD`, `DD/MM/YYYY`, then ISO 8601.

    Args:
        value: The value; a datetime is returned unchanged.
        end_of_day: Whether a date-only value moves to 23:59:59.999999; a value carrying a time keeps it.

    Returns:
        The datetime.

    Raises:
        ValueError: The text matches none of the formats.
    """
    if isinstance(value, datetime): return value
    if isinstance(value, date): base, timed = datetime(value.year, value.month, value.day), False
    else:
        base, timed = None, False
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%Y"):
            try: base = datetime.strptime(value, fmt); break
            except ValueError: continue
        # Only the ISO fallback can carry a time, which end_of_day must then respect
        if base is None: base, timed = datetime.fromisoformat(value), True
    return base.replace(hour=23, minute=59, second=59, microsecond=999999) if end_of_day and not timed else base

def seconds_to_string(seconds: float) -> str:
    """
    Returns a duration as words, largest unit first, zero units omitted (`1 days 2 hours 5 seconds`).

    A month counts 30 days and a year 12 months; zero seconds gives an empty string.
    """
    seconds, milliseconds = divmod(seconds, 1)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    months, days = divmod(days, 30)
    years, months = divmod(months, 12)
    result = []
    if years:
        result.append(f"{round(years)} years")
    if months:
        result.append(f"{round(months)} months")
    if days:
        result.append(f"{round(days)} days")
    if hours:
        result.append(f"{round(hours)} hours")
    if minutes:
        result.append(f"{round(minutes)} minutes")
    if seconds:
        result.append(f"{round(seconds)} seconds")
    if milliseconds:
        result.append(f"{round(milliseconds * 1000)} milliseconds")
    return " ".join(result)

def seconds_to_clock(seconds: Union[int, float, None]) -> str:
    """Returns a duration as a clock, `H:MM:SS` from one hour and `MM:SS` below; `--:--` for None or a negative value."""
    if seconds is None or seconds < 0: return "--:--"
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"

def utc_now(zone: Union[tzinfo, None] = None) -> datetime:
    """Returns now: naive UTC by default, or aware in the given zone; the framework's single source of "now"."""
    stamp = datetime.now(tz=timezone.utc)
    return stamp.replace(tzinfo=None) if zone is None else stamp.astimezone(zone)

@lru_cache(maxsize=1)
def zones() -> tuple[str, ...]:
    """Returns the sorted IANA zone names whose every part is capitalized, which drops legacy aliases and `Factory`; computed once."""
    return tuple(sorted(name for name in available_timezones() if name != "Factory" and all(part[:1].isupper() for part in name.split("/"))))

def _zone_(zone: Union[str, tzinfo, None, Missing]) -> Union[tzinfo, None]:
    """Returns a zone given by name or object; None when none is given, which means the OS local zone."""
    if not zone: return None
    return ZoneInfo(zone) if isinstance(zone, str) else zone

def local_now(zone: Union[str, tzinfo, None, Missing] = MISSING) -> datetime:
    """Returns now as naive wall-clock time, in the OS local zone or the given one."""
    return datetime.now() if not zone else datetime.now(_zone_(zone)).replace(tzinfo=None)

def local_to_utc(dt: datetime, zone: Union[str, tzinfo, None, Missing] = MISSING) -> datetime:
    """
    Returns a wall-clock time as naive UTC.

    Args:
        dt: The moment; a naive value is read in `zone`, or in the OS local zone when none is given.
        zone: The zone, by name or object.
    """
    if dt.tzinfo is None and zone: dt = dt.replace(tzinfo=_zone_(zone))
    return dt.astimezone(timezone.utc).replace(tzinfo=None)

def utc_to_local(dt: datetime, zone: Union[str, tzinfo, None, Missing] = MISSING) -> datetime:
    """
    Returns a UTC moment as naive wall-clock time, in the OS local zone or the given one.

    The result carries `fold=1` when it is the second occurrence of a repeated wall-clock hour (the end of
    daylight saving time), so converting it back with `local_to_utc` returns the original moment.

    Args:
        dt: The moment; a naive value is read as UTC.
        zone: The zone, by name or object.
    """
    moment = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    stamp = moment.astimezone(_zone_(zone)).replace(tzinfo=None)
    # The round trip tells which of the two occurrences of an ambiguous hour this moment is
    return stamp if local_to_utc(stamp, zone) == local_to_utc(moment) else stamp.replace(fold=1)

def weekday_shift_datetime(wd: Weekday, shift: int, today: Union[datetime, None] = None) -> datetime:
    """
    Returns the given weekday of the week a number of weeks away, keeping the time of day.

    Args:
        wd: The weekday.
        shift: Weeks from the reference week; 0 is its own week, negative goes back.
        today: The reference moment; `utc_now()` when None.
    """
    today = today if today is not None else utc_now()
    return today + timedelta(days=wd.value - today.weekday() + 7 * shift)

def monday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Monday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Monday, shift=shift, today=today)

def tuesday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Tuesday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Tuesday, shift=shift, today=today)

def wednesday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Wednesday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Wednesday, shift=shift, today=today)

def thursday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Thursday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Thursday, shift=shift, today=today)

def friday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Friday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Friday, shift=shift, today=today)

def saturday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Saturday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Saturday, shift=shift, today=today)

def sunday_shift_datetime(shift: int, today: Union[datetime, None] = None) -> datetime:
    """Returns the Sunday of the week `shift` weeks away from `today`, keeping its time of day."""
    return weekday_shift_datetime(wd=Weekday.Sunday, shift=shift, today=today)

def week_start(moment: datetime) -> datetime:
    """Returns midnight of the Monday that starts the week of a moment; the framework's definition of a week."""
    return monday_shift_datetime(0, moment).replace(hour=0, minute=0, second=0, microsecond=0)