"""The users Flask-Login handles: `IdentityAPI`, a signed-in user, and `AnonymousAPI`, a visitor."""
from typing import Union
from typing_extensions import Self

from flask_login import AnonymousUserMixin

from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI

class IdentityAPI:
    """A signed-in user as Flask-Login sees it: the account's fields plus the properties and methods Flask-Login reads."""

    def __init__(self, *,
                 username: str,
                 email: Union[str, None] = None,
                 name: Union[str, None] = None,
                 role: Union[str, int, RoleAPI] = RoleAPI.Viewer,
                 provider: Union[str, None] = None,
                 active: bool = True) -> None:
        """
        Args:
            username: The username, also the session identifier.
            email: The e-mail address.
            name: The display name.
            role: The role; a value that names no role becomes `Viewer`.
            provider: The provider that signed the user in.
            active: Whether the account may sign in.
        """
        self.Username = username
        self.Email = email
        self.Name = name
        self.Role = RoleAPI.coerce(role, RoleAPI.Viewer)
        self.Provider = provider
        self._active_ = active

    @property
    def is_authenticated(self) -> bool:
        """Always True: an identity exists only for a signed-in user."""
        return True

    @property
    def is_active(self) -> bool:
        """Whether the account may sign in."""
        return self._active_

    @property
    def is_anonymous(self) -> bool:
        """Always False."""
        return False

    def get_id(self) -> str:
        """Returns the username, which Flask-Login stores in the session."""
        return self.Username

    def grants(self, required: Union[str, int, RoleAPI]) -> bool:
        """Tells whether the user's role reaches the required one."""
        return self.Role.grants(required)

    @classmethod
    def of(cls, user: UserAPI) -> Self:
        """Builds the identity of a stored user."""
        return cls(username=user.UID, email=user.Email, name=user.Name, role=user.authority(), provider=user.Provider, active=bool(user.Active))

class AnonymousAPI(AnonymousUserMixin):
    """The visitor who has not signed in: no username and the `Public` role."""

    Username: Union[str, None] = None
    Email: Union[str, None] = None
    Name: Union[str, None] = None
    Role: RoleAPI = RoleAPI.Public

    def grants(self, required: Union[str, int, RoleAPI]) -> bool:
        """Tells whether `Public` reaches the required role, which holds only for `Public` itself."""
        return RoleAPI.Public.grants(required)