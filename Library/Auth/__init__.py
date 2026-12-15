"""Server-side authentication and role-based access on the `Auth` schema: roles, ownership rules, users, providers and `AuthAPI`, which wires them into a Flask server."""
from Library.Auth.Role import RoleAPI
from Library.Auth.Access import AccessLevel, AccessAPI
from Library.Auth.Team import TeamAPI
from Library.Auth.Office import OfficeAPI
from Library.Auth.User import UserAPI
from Library.Auth.Password import PasswordAPI
from Library.Auth.Identity import IdentityAPI, AnonymousAPI
from Library.Auth.Provider import AuthProviderAPI, LocalAuthProviderAPI, CloudflareAuthProviderAPI, OIDCAuthProviderAPI
from Library.Auth.Auth import AuthAPI

__all__ = [
    "RoleAPI",
    "AccessLevel",
    "AccessAPI",
    "TeamAPI",
    "OfficeAPI",
    "UserAPI",
    "PasswordAPI",
    "IdentityAPI",
    "AnonymousAPI",
    "AuthProviderAPI",
    "LocalAuthProviderAPI",
    "CloudflareAuthProviderAPI",
    "OIDCAuthProviderAPI",
    "AuthAPI"
]