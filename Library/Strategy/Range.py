"""A numeric range with a step (`low..high:step`), used to sweep a parameter.

Main class: `RangeAPI`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Union

@dataclass(frozen=True)
class RangeAPI:
    """
    An inclusive numeric range with a step, parsed from text such as `5..20:5`.

    `PATTERN` recognizes the text form and `_DEPTH_` is the number of refinement rounds of `ladder`.
    """

    PATTERN = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:\.\.|-)\s*(-?\d+(?:\.\d+)?)\s*(?::\s*(\d+(?:\.\d+)?)\s*)?$")
    _DEPTH_ = 3

    Low: Union[int, float]
    High: Union[int, float]
    Step: Union[int, float] = 1

    @staticmethod
    def _number_(value: Decimal) -> Union[int, float]:
        """
        Converts a decimal to an integer when it has no fractional part, else to a float.

        Args:
            value: The decimal to convert.

        Returns:
            The converted number.
        """
        return int(value) if value == value.to_integral_value() else float(value)

    @classmethod
    def sequence(cls, low, high, step) -> list:
        """
        Lists the values from low to high inclusive.

        Decimal arithmetic keeps steps such as 0.1 free of float drift; the values are integers when the bounds and the step are whole.

        Args:
            low: The first value.
            high: The last value allowed.
            step: The stride; its absolute value is used and 0 counts as 1.

        Returns:
            The values, or the first value alone when low exceeds high.
        """
        first, last = Decimal(str(low)), Decimal(str(high))
        stride = abs(Decimal(str(step or 1)))
        whole = all(part == part.to_integral_value() for part in (first, last, stride))
        values, cursor = [], first
        while cursor <= last:
            values.append(cls._number_(cursor) if whole else float(cursor))
            cursor += stride
        return values or [cls._number_(first) if whole else float(first)]

    @classmethod
    def window(cls, center, low, high, step, floor=None, ceiling=None) -> list:
        """
        Lists the values around a center, clipped to optional limits.

        Args:
            center: The value the window is centered on.
            low: The offset of the first value from the center.
            high: The offset of the last value from the center.
            step: The stride.
            floor: The smallest value kept; no lower limit when None.
            ceiling: The largest value kept; no upper limit when None.

        Returns:
            The values of the window within the limits.
        """
        anchor = Decimal(str(center))
        values = cls.sequence(anchor + Decimal(str(low)), anchor + Decimal(str(high)), step)
        if floor is not None: values = [value for value in values if value >= floor]
        if ceiling is not None: values = [value for value in values if value <= ceiling]
        return values

    @classmethod
    def parse(cls, value) -> Union[RangeAPI, None]:
        """
        Reads a range from text.

        Args:
            value: A `RangeAPI` (returned as is) or text such as `1..10`, `1-10` or `1..10:2`.

        Returns:
            The range, or None when the value is not a range.

        Raises:
            ValueError: The text is a range whose high is below its low.
        """
        if isinstance(value, RangeAPI): return value
        if not isinstance(value, str): return None
        found = cls.PATTERN.match(value)
        if found is None: return None
        low, high, step = (Decimal(part) if part is not None else None for part in found.groups())
        if high < low: raise ValueError(f"Range {value!r}: Failed · High below Low")
        return cls(Low=cls._number_(low), High=cls._number_(high), Step=cls._number_(step) if step else 1)

    def ladder(self) -> tuple:
        """
        Plans successive refinement rounds around a best value.

        Returns:
            The `(low, high, step)` of each round: the range itself, then offsets of plus or minus twice the stride with the stride halved
            each round, stopping at `_DEPTH_` rounds or once a whole stride reaches 1.
        """
        stride = Decimal(str(self.Step))
        whole = stride == stride.to_integral_value()
        rounds = [(self.Low, self.High, self.Step)]
        while len(rounds) < self._DEPTH_:
            if whole and stride <= 1: break
            stride = max(Decimal(1), stride // 2) if whole else stride / 2
            rounds.append((self._number_(-2 * stride), self._number_(2 * stride), self._number_(stride)))
        return tuple(rounds)