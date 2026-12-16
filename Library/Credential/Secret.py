"""Secret wrapper that masks its value in every textual rendering."""
from typing import Any, Union

class SecretAPI:
    """A secret string whose repr and str show only a mask; the real value is read through Value."""

    MASK: str = "***"

    def __init__(self, value: Union[str, None] = None) -> None:
        """Wrap a secret value."""
        self._value_ = value

    def __repr__(self) -> str:
        """Return the mask, never the value."""
        return self.MASK

    def __str__(self) -> str:
        """Return the mask, never the value."""
        return self.MASK

    def __bool__(self) -> bool:
        """Return whether a non-empty value is held."""
        return bool(self._value_)

    def __eq__(self, other: Any) -> bool:
        """Compare the wrapped value with another SecretAPI or with a plain value."""
        return self._value_ == (other._value_ if isinstance(other, SecretAPI) else other)

    def __hash__(self) -> int:
        """Hash the wrapped value, consistent with equality."""
        return hash(self._value_)

    @property
    def Value(self) -> Union[str, None]:
        """The real secret value."""
        return self._value_

    @classmethod
    def wrap(cls, values: dict) -> dict:
        """Wrap every value of a mapping in a SecretAPI."""
        return {name: cls(value) for name, value in values.items()}

    @classmethod
    def unwrap(cls, values: dict) -> dict:
        """Replace every SecretAPI of a mapping by its real value; other values pass through."""
        return {name: value.Value if isinstance(value, cls) else value for name, value in values.items()}

    @classmethod
    def mask(cls, values: dict) -> dict:
        """Return a mapping with the same names and the mask as every value."""
        return {name: cls.MASK for name in values}