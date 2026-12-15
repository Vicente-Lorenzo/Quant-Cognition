"""The one implementation of ownership and thresholds on owned rows: `AccessLevel` and `AccessAPI`."""
from typing import Union

from Library.Auth.Role import RoleAPI
from Library.Utility.Enumeration import EnumerationAPI

class AccessLevel(EnumerationAPI):
    """What a reader may do with an owned row, in increasing order."""

    Denied = 0
    View = 1
    Run = 2
    Edit = 3

class AccessAPI:
    """
    The ownership and threshold rules of owned rows, shared by every manager of them.

    A row has an owner and two thresholds, a lower and an upper role (such as `RunRole` and `EditRole`), each meaning
    "this role and above"; an empty threshold means the owner only. The owner and an `Administrator` always reach the row.
    """

    @staticmethod
    def roles() -> list[str]:
        """Returns the role names a threshold may take: every role but `Public`."""
        return [name for name in RoleAPI.names() if name != RoleAPI.Public.name]

    @staticmethod
    def label(value) -> str:
        """Returns the display name of a threshold: the role's name, or `Owner` for an empty one."""
        parsed = RoleAPI.parse(value)
        return parsed.name if isinstance(parsed, RoleAPI) else "Owner"

    @classmethod
    def choices(cls) -> list[str]:
        """Returns the threshold choices offered to a user: `Owner` first, then the roles."""
        return [cls.label(None), *cls.roles()]

    @classmethod
    def parse(cls, value) -> Union[RoleAPI, None]:
        """
        Reads a threshold.

        Returns:
            The role, or None for an empty value or `Owner`.

        Raises:
            ValueError: The value names no role.
        """
        if value is None or value == "" or value == cls.label(None): return None
        parsed = RoleAPI.parse(value)
        if not isinstance(parsed, RoleAPI): raise ValueError(f"Access Threshold: Failed · Unknown role {value} · Expected one of {' · '.join(cls.choices())}")
        return parsed

    @classmethod
    def validate(cls, lower, upper, *, names: tuple, setter: Union[RoleAPI, None] = None, previous: tuple = (None, None)) -> tuple:
        """
        Checks a pair of thresholds before they are saved.

        Args:
            lower: The lower threshold (who may use the row).
            upper: The upper threshold (who may edit it).
            names: The two column names, for the messages.
            setter: The role of who sets them; None for a trusted framework caller, which is not capped.
            previous: The stored pair; a value left unchanged is not capped again.

        Returns:
            The parsed pair, each a role or None.

        Raises:
            ValueError: A threshold is `Public`, a changed one is above the setter's role, the upper is set while the
                lower is empty, or the upper is below the lower.
        """
        lower, upper = cls.parse(lower), cls.parse(upper)
        for name, value, kept in zip(names, (lower, upper), previous):
            if value is None: continue
            if value is RoleAPI.Public: raise ValueError(f"Access Threshold: Failed · {name} cannot be Public")
            if setter is not None and value is not RoleAPI.parse(kept) and not setter.grants(value): raise ValueError(f"Access Threshold: Failed · {name} {value.name} is above your own role {setter.name}")
        if lower is None and upper is not None: raise ValueError(f"Access Threshold: Failed · {names[1]} must be {cls.label(None)} when {names[0]} is {cls.label(None)}")
        if lower is not None and upper is not None and upper.value < lower.value: raise ValueError(f"Access Threshold: Failed · {names[1]} {upper.name} is below {names[0]} {lower.name}")
        return lower, upper

    @staticmethod
    def allows(threshold, *, role: RoleAPI, user: Union[str, None], owner: Union[str, None]) -> bool:
        """Tells whether a user reaches a row: an `Administrator` always, the owner always, anyone else by the threshold; an empty or `Public` threshold admits no one else."""
        if role is RoleAPI.Administrator: return True
        if user is not None and user == owner: return True
        parsed = RoleAPI.parse(threshold)
        return isinstance(parsed, RoleAPI) and parsed is not RoleAPI.Public and role.grants(parsed)

    @staticmethod
    def claim(owner: Union[str, None], *, role: RoleAPI, user: Union[str, None]) -> None:
        """
        Checks who may be named owner of a new row: only an `Administrator` names someone else.

        Raises:
            PermissionError: A non-`Administrator` named another user as owner.
        """
        if role is RoleAPI.Administrator or owner is None or owner == user: return
        raise PermissionError(f"Access Owner: Failed · Only an Administrator may assign {owner} as owner · {user or 'Anonymous'} may only own what they create")