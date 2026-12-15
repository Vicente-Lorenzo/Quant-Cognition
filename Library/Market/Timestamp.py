"""Timestamps: `TimestampAPI`, a moment with its calendar components, and `CycleAPI`, a position within a repeating period.

Each component of a timestamp is a `CycleAPI` that also gives the normalized, radian, sine and cosine forms a model can read.
"""
from __future__ import annotations

import math
from typing import Union
from datetime import datetime
from calendar import monthrange, isleap
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI
from Library.Utility.Datetime import datetime_to_timestamp
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class CycleAPI(DataclassAPI):
    """A value inside a period (an hour of 24, a weekday of 7) with its cyclic encodings.

    Attributes:
        Value: The position within the period.
        Period: The period's length; `None` (a year) has no cyclic encoding.
    """

    Value: float = field(init=True, repr=True)
    Period: Union[int, None] = field(default=None, init=True, repr=True)

    @property
    def UID(self) -> float:
        """The value, which identifies this cycle as a datapoint."""
        return self.Value
    @UID.setter
    def UID(self, val) -> None:
        """Sets the value.

        Args:
            val: The value; `MISSING` leaves it unchanged.
        """
        if val is not MISSING: self.Value = val

    @property
    def Normalized(self) -> Union[float, None]:
        """The value as a fraction of the period, `None` without a period."""
        if not self.Period: return None
        return self.Value / self.Period

    @property
    def Radian(self) -> Union[float, None]:
        """The value as an angle in radians over the period, `None` without a period."""
        if not self.Period: return None
        return 2 * math.pi * self.Value / self.Period

    @property
    def Sin(self) -> Union[float, None]:
        """The sine of the angle, `None` without a period."""
        radian = self.Radian
        return math.sin(radian) if radian is not None else None

    @property
    def Cos(self) -> Union[float, None]:
        """The cosine of the angle, `None` without a period."""
        radian = self.Radian
        return math.cos(radian) if radian is not None else None

@dataclass(kw_only=True)
class TimestampAPI(DataclassAPI):
    """A `datetime` with its calendar components as cycles."""

    DateTime: datetime = field(init=True, repr=True)

    @property
    def UID(self) -> datetime:
        """The moment, which identifies this timestamp as a datapoint."""
        return self.DateTime
    @UID.setter
    def UID(self, val) -> None:
        """Sets the moment.

        Args:
            val: The `datetime`; `MISSING` leaves it unchanged.
        """
        if val is not MISSING: self.DateTime = val

    @classmethod
    def assign(cls, backing: Union[TimestampAPI, None], value: Union[datetime, TimestampAPI, None]) -> Union[TimestampAPI, None]:
        """Stores a value into a backing timestamp, creating one when there is none.

        Args:
            backing: The timestamp object to update, or `None`.
            value: A `datetime`, a `TimestampAPI`, `None` or `MISSING`.

        Returns:
            A given `TimestampAPI` as is; `backing` for `None` and `MISSING`; `backing` updated in place when it exists; otherwise a new one.
        """
        if isinstance(value, cls): return value
        if value is MISSING or value is None: return backing
        if backing:
            backing.DateTime = value
            return backing
        return cls(DateTime=value)

    @property
    def Epoch(self) -> float:
        """The moment as a Unix timestamp in seconds."""
        return datetime_to_timestamp(self.DateTime)

    @property
    def Year(self) -> CycleAPI:
        """The year; it has no period."""
        return CycleAPI(Value=self.DateTime.year)

    @property
    def Yearday(self) -> CycleAPI:
        """The day of the year in a period of 365 days, 366 in a leap year."""
        return CycleAPI(Value=self.DateTime.timetuple().tm_yday, Period=366 if isleap(self.DateTime.year) else 365)

    @property
    def Month(self) -> CycleAPI:
        """The month of the year in a period of 12."""
        return CycleAPI(Value=self.DateTime.month, Period=12)

    @property
    def Week(self) -> CycleAPI:
        """The ISO week number in a period of 52."""
        return CycleAPI(Value=self.DateTime.isocalendar()[1], Period=52)

    @property
    def Weekday(self) -> CycleAPI:
        """The weekday (Monday 0) in a period of 7."""
        return CycleAPI(Value=self.DateTime.weekday(), Period=7)

    @property
    def Day(self) -> CycleAPI:
        """The day of the month in a period of the month's length."""
        return CycleAPI(Value=self.DateTime.day, Period=monthrange(self.DateTime.year, self.DateTime.month)[1])

    @property
    def Hour(self) -> CycleAPI:
        """The hour in a period of 24."""
        return CycleAPI(Value=self.DateTime.hour, Period=24)

    @property
    def Minute(self) -> CycleAPI:
        """The minute in a period of 60."""
        return CycleAPI(Value=self.DateTime.minute, Period=60)

    @property
    def Second(self) -> CycleAPI:
        """The second in a period of 60."""
        return CycleAPI(Value=self.DateTime.second, Period=60)

    @property
    def Millisecond(self) -> CycleAPI:
        """The millisecond in a period of 1000."""
        return CycleAPI(Value=self.DateTime.microsecond // 1000, Period=1000)