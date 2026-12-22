"""The timeframes: the enumeration of the supported bar sizes and the record that parses, normalizes and orders them."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey
from Library.Universe.Universe import UniverseAPI
from Library.Utility.Enumeration import EnumerationAPI

if TYPE_CHECKING: from Library.Database import DatabaseAPI

class Timeframe(str, EnumerationAPI):
    """The supported bar sizes: ticks (`T`), minutes (`M`), hours (`H`), days (`D`), weeks (`W`) and months (`MN`), each with its count."""

    __str__ = str.__str__
    __format__ = str.__format__

    T1 = "T1"
    T2 = "T2"
    T3 = "T3"
    T4 = "T4"
    T5 = "T5"
    T6 = "T6"
    T7 = "T7"
    T8 = "T8"
    T9 = "T9"
    T10 = "T10"
    T15 = "T15"
    T20 = "T20"
    T25 = "T25"
    T30 = "T30"
    T40 = "T40"
    T50 = "T50"
    T60 = "T60"
    T80 = "T80"
    T90 = "T90"
    T100 = "T100"
    T150 = "T150"
    T200 = "T200"
    T250 = "T250"
    T300 = "T300"
    T500 = "T500"
    T750 = "T750"
    T1000 = "T1000"
    M1 = "M1"
    M2 = "M2"
    M3 = "M3"
    M4 = "M4"
    M5 = "M5"
    M6 = "M6"
    M7 = "M7"
    M8 = "M8"
    M9 = "M9"
    M10 = "M10"
    M15 = "M15"
    M20 = "M20"
    M30 = "M30"
    M45 = "M45"
    H1 = "H1"
    H2 = "H2"
    H3 = "H3"
    H4 = "H4"
    H6 = "H6"
    H8 = "H8"
    H12 = "H12"
    D1 = "D1"
    D2 = "D2"
    D3 = "D3"
    W1 = "W1"
    MN1 = "MN1"

@dataclass
class TimeframeAPI(UniverseAPI):
    """A timeframe row: a unit and a count, such as `H4`, comparable by length; for Renko (`R10`) the count is the box in pips.

    Args:
        UID: The code; spelled in its canonical form.
        Name: The name, such as `Hour4`; inferred from the code.
        Unit: The unit code; inferred from the code.
        Value: The count; inferred from the code.
    """

    _UNIT_MAP_ = {"T": "Tick", "R": "Renko", "S": "Second", "M": "Minute", "H": "Hour", "D": "Day", "W": "Week", "MN": "Month", "Y": "Year"}
    _MINUTES_MAP_ = {"S": 1 / 60, "M": 1, "H": 60, "D": 1440, "W": 10080, "MN": 43200, "Y": 525600}
    _NAME_TO_UNIT_ = {v: k for k, v in _UNIT_MAP_.items()}
    _WORDS_ = {
        "T": "T", "TICK": "T", "TICKS": "T",
        "R": "R", "RENKO": "R",
        "S": "S", "SEC": "S", "SECS": "S", "SECOND": "S", "SECONDS": "S", "SECONDLY": "S",
        "M": "M", "MIN": "M", "MINS": "M", "MINUTE": "M", "MINUTES": "M", "MINUTELY": "M",
        "H": "H", "HR": "H", "HRS": "H", "HOUR": "H", "HOURS": "H", "HOURLY": "H",
        "D": "D", "DAY": "D", "DAYS": "D", "DAILY": "D",
        "W": "W", "WEEK": "W", "WEEKS": "W", "WEEKLY": "W",
        "MN": "MN", "MONTH": "MN", "MONTHS": "MN", "MONTHLY": "MN",
        "Y": "Y", "YEAR": "Y", "YEARS": "Y", "YEARLY": "Y"
    }
    _UID_PATTERN_ = re.compile(r"^(T|R|S|MN|M|H|D|W|Y)([1-9]\d*)$")
    _ALIAS_UID_PATTERN_ = re.compile(r"^(\d*)\s*([A-Z]+)\s*(\d*)$")

    Table: ClassVar[str] = "Timeframe"

    UID: Union[str, None] = None
    Name: Union[str, None] = None
    Unit: Union[str, None] = None
    Value: Union[int, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Name: pl.String(),
            self.ID.Unit: pl.String(),
            self.ID.Value: pl.Int32(),
            **super().Structure
        }

    @staticmethod
    def _spell_(uid: Union[str, None]) -> str:
        """Spells a timeframe in its canonical `<unit><count>` form.

        Accepts the unit as a letter or a word (`H`, `Hour`, `Daily`), one count before or after it (`4H`, `H4`) and `60` or `60M` for an hour.

        Returns:
            The canonical code, or the text upper-cased when it is not recognized; empty for nothing.
        """
        if not uid: return ""
        uid = str(uid).strip().upper()
        if uid in ("60", "60M"): return "H1"
        match = TimeframeAPI._ALIAS_UID_PATTERN_.match(uid)
        if not match: return uid
        prefix, word, suffix = match.groups()
        unit, count = TimeframeAPI._WORDS_.get(word), int(prefix or suffix or 1)
        # A word is matched whole, so a name of another kind (`Range10`, `MH1`) is never read as the unit it begins with
        return uid if unit is None or not count or (prefix and suffix) else f"{unit}{count}"

    @classmethod
    def normalize(cls, uid: Union[str, None]) -> str:
        """Normalizes a timeframe code.

        Returns:
            The `Timeframe` member when the canonical code is one, otherwise the canonical text.
        """
        spelled = cls._spell_(uid)
        return Timeframe.__members__.get(spelled, spelled)

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """Normalizes the UID, binds the database, then infers the unit, count and name when no unit is known."""
        if self.UID: self.UID = str(self.normalize(self.UID))
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)
        if not self.Unit: self._infer_()

    def _infer_(self) -> None:
        """Fills the unit, the count and the name from the UID.

        Raises:
            ValueError: If the UID is not a `<unit><count>` code.
        """
        if not self.UID: return
        match = TimeframeAPI._UID_PATTERN_.match(self.UID)
        if not match: raise ValueError(f"Timeframe {self.UID}: Refused · Unknown Timeframe")
        self.Unit, self.Value = match.group(1), int(match.group(2))
        name = TimeframeAPI._UNIT_MAP_[self.Unit]
        self.Name = name if self.Value == 1 else f"{name}{self.Value}"

    def _pull_(self, overload: bool) -> Union[dict, None]:
        """Fills the record from the row its UID selects, or, with no UID, from the row with its name.

        Args:
            overload: If True, stored values replace the record's; otherwise they only fill empty ones.

        Returns:
            The stored row.

        Raises:
            ValueError: When nothing is stored and the UID is not a valid code.
        """
        condition, parameters = None, None
        if not self.UID and self.Name:
            condition, parameters = '"Name" = :value:', {"value": self.Name}
        row = super()._pull_(overload=overload) if condition is None else self._fetch_(condition=condition, parameters=parameters, overload=overload)
        if not row and not condition:
            if self.Unit is None and not TimeframeAPI._UID_PATTERN_.match(self.UID): raise ValueError(f"Timeframe '{self.UID}' not found in database and lacks correct format for creation.")
        return row

    @property
    def Hours(self) -> Union[float, None]:
        """The length in hours, None for ticks and Renko."""
        minutes = self.Minutes
        return minutes / 60 if minutes is not None else None

    @property
    def Minutes(self) -> Union[float, None]:
        """The length in minutes, None for ticks, Renko or an unknown unit."""
        if self.Value is None or self.Unit is None or self.Unit in ("T", "R"): return None
        return self.Value * TimeframeAPI._MINUTES_MAP_.get(self.Unit, 1)

    @property
    def Seconds(self) -> Union[float, None]:
        """The length in seconds, None for ticks and Renko."""
        minutes = self.Minutes
        return minutes * 60 if minutes is not None else None

    @property
    def IsTick(self) -> bool:
        """True when the unit is the tick."""
        return self.Unit == "T"

    @property
    def IsRenko(self) -> bool:
        """True when a bar is a Renko brick, whose count is its box in pips."""
        return self.Unit == "R"

    def _rank_(self) -> tuple[int, float]:
        """Returns the sort key: ticks first by count, then Renko by box, then the other units by length in seconds."""
        if self.IsTick: return 0, float(self.Value or 1)
        if self.IsRenko: return 1, float(self.Value or 1)
        return 2, float(self.Seconds or 0.0)

    def __eq__(self, other: object) -> bool:
        """Compares by length; ticks, then Renko, come before every timed frame."""
        if not isinstance(other, TimeframeAPI): return NotImplemented
        return self._rank_() == other._rank_()

    def __lt__(self, other: object) -> bool:
        """Compares by length; ticks, then Renko, come before every timed frame."""
        if not isinstance(other, TimeframeAPI): return NotImplemented
        return self._rank_() < other._rank_()

    def __le__(self, other: object) -> bool:
        """Compares by length; ticks, then Renko, come before every timed frame."""
        if not isinstance(other, TimeframeAPI): return NotImplemented
        return self._rank_() <= other._rank_()

    def __gt__(self, other: object) -> bool:
        """Compares by length; ticks, then Renko, come before every timed frame."""
        if not isinstance(other, TimeframeAPI): return NotImplemented
        return self._rank_() > other._rank_()

    def __ge__(self, other: object) -> bool:
        """Compares by length; ticks, then Renko, come before every timed frame."""
        if not isinstance(other, TimeframeAPI): return NotImplemented
        return self._rank_() >= other._rank_()