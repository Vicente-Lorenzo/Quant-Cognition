"""Forgiving enumerations: `EnumerationAPI`, an `Enum` base that lists its names and resolves loosely spelled values.

A member resolves from its exact name, its value, its name ignoring case and punctuation, or a name at least 90% similar.
"""
from __future__ import annotations

from enum import Enum
from typing import Union, Any
from difflib import SequenceMatcher

from Library.Utility.Typing import normalize

class EnumerationAPI(Enum):
    """An `Enum` base whose lookup by value also accepts a loosely spelled member name.

    `Cls("long_only")` finds `LongOnly`: a string that matches no value is compared with the member names
    after normalization (alphanumerics only, lowercase), then by similarity.
    """

    @classmethod
    def names(cls) -> list[str]:
        """Returns the member names in definition order, for CLI and form choice lists."""
        return [member.name for member in cls]

    @classmethod
    def parse(cls, value: Any) -> Any:
        """Reads a value as a member when it names or holds one, passing anything else through.

        Args:
            value: A member, a member's exact name, a member's value or anything else.

        Returns:
            The member; `None` for `None`; the value unchanged when no member matches, so a caller can report it.
        """
        if value is None: return None
        if isinstance(value, cls): return value
        # A string is an exact name first, then an exact value, never a loose spelling; anything else is looked up by value
        if isinstance(value, str):
            if value in cls.__members__: return cls.__members__[value]
            return next((member for member in cls if member.value == value), value)
        try: return cls(value)
        except ValueError: return value

    @classmethod
    def _missing_(cls, value: object) -> Union[EnumerationAPI, None]:
        """Resolves a string no value matched: by normalized name, then by the most similar name at a ratio of 0.9 or more.

        Args:
            value: The value the lookup failed on.

        Returns:
            The member, or `None` so `Enum` raises its `ValueError`.
        """
        if not isinstance(value, str):
            return None
        normalized_value = normalize(value)
        for member in cls:
            if normalize(member.name) == normalized_value:
                return member
        # The 0.9 floor accepts a typo but never a different word; the first member wins a tie
        best_match = None
        highest_ratio = 0.0
        for member in cls:
            normalized_name = normalize(member.name)
            ratio = SequenceMatcher(None, normalized_name, normalized_value).ratio()
            if ratio >= 0.9 and ratio > highest_ratio:
                highest_ratio = ratio
                best_match = member
        return best_match