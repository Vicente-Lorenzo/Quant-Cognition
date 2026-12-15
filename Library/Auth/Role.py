"""The user roles: `RoleAPI`, from `Public` to `Administrator`, each granting what the roles below it grant."""
from __future__ import annotations

from Library.Utility.Enumeration import EnumerationAPI

class RoleAPI(EnumerationAPI):
    """The user roles, ordered: each role holds every right of the roles below it."""

    Public = 0
    Viewer = 1
    Editor = 2
    Moderator = 3
    Administrator = 4

    @classmethod
    def coerce(cls, value: str | int | RoleAPI | None, default: RoleAPI | None = None) -> RoleAPI:
        """
        Reads a role from a name, a number or a member.

        Args:
            value: The role, or None.
            default: Returned when the value names no role; omitted, `Public`.

        Returns:
            The role, the default or `Public`, never None.
        """
        parsed = cls.parse(value)
        if isinstance(parsed, cls): return parsed
        return default if isinstance(default, cls) else cls.Public

    def grants(self, required: str | int | RoleAPI) -> bool:
        """Tells whether this role reaches the required one; a value that names no role is never granted."""
        required = RoleAPI.parse(required)
        return isinstance(required, RoleAPI) and self.value >= required.value