"""The authentication service: `AuthAPI` finds, creates and signs in the users of the `Auth` schema and wires Flask-Login into a server."""
from __future__ import annotations

import secrets
from typing import Callable, Union, TYPE_CHECKING

from Library.Utility.Datetime import utc_now
from Library.Auth.Identity import IdentityAPI, AnonymousAPI
from Library.Auth.Password import PasswordAPI
from Library.Auth.Provider import AuthProviderAPI, LocalAuthProviderAPI
from Library.Auth.Role import RoleAPI
from Library.Auth.Team import TeamAPI
from Library.Auth.Office import OfficeAPI
from Library.Auth.User import UserAPI
from Library.Database import PostgresDatabaseAPI

if TYPE_CHECKING:
    from flask import Flask, Request
    from flask_login import LoginManager

class AuthAPI:
    """
    The authentication service of one database: finds, creates and signs in users, and installs Flask-Login on a server.

    Providers are asked in order; the first that signs a user in wins, and the user's last sign-in is stamped.
    """

    # The users table every lookup reads
    Schema: str = "Auth"
    Table: str = "User"

    def __init__(self, *,
                 database: str,
                 providers: Union[list[AuthProviderAPI], None] = None,
                 secret: Union[str, None] = None,
                 secure: bool = True) -> None:
        """
        Args:
            database: The database holding the `Auth` schema.
            providers: The sign-in providers, in order; None gives the local password provider alone.
            secret: The session signing key; None draws a fresh random key, so sessions end with the process.
            secure: Whether the session cookie is sent over HTTPS only.
        """
        self._database_ = database
        self._secret_ = secret or secrets.token_hex(32)
        self._secure_ = secure
        self._providers_ = providers if providers is not None else [LocalAuthProviderAPI(self)]
        self._manager_ = None

    @staticmethod
    def migrate(db: PostgresDatabaseAPI) -> None:
        """Creates the `Auth` schema and migrates its team, office and user tables, in foreign-key order; safe to repeat."""
        db.create(schema=UserAPI.Schema)
        TeamAPI(db=db, migrate=True)
        OfficeAPI(db=db, migrate=True)
        UserAPI(db=db, migrate=True)

    def install(self, server: Flask, *, login: str = "/login") -> LoginManager:
        """
        Installs sessions and sign-in on a Flask server: the signing key, hardened cookies, `ProxyFix` and Flask-Login.

        `ProxyFix` trusts one proxy hop, so behind a reverse proxy the request carries the client's scheme, host and
        address; a request without a session is still offered to the providers' `identify` (single sign-on).

        Args:
            server: The Flask server.
            login: The page an anonymous visitor is sent to.

        Returns:
            The installed login manager.
        """
        from flask_login import LoginManager
        from werkzeug.middleware.proxy_fix import ProxyFix
        server.secret_key = self._secret_
        server.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=self._secure_)
        server.wsgi_app = ProxyFix(server.wsgi_app, x_for=1, x_proto=1, x_host=1)
        manager = LoginManager()
        manager.init_app(server)
        manager.login_view = login
        manager.anonymous_user = AnonymousAPI
        manager.user_loader(self.identity)
        manager.request_loader(self._sso_)
        self._manager_ = manager
        return manager

    def _select_(self, **columns) -> Union[UserAPI, None]:
        """Returns the first user matching the column values, or None."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(**columns)
            row = db.first(schema=self.Schema, table=self.Table, condition=condition, parameters=parameters)
        return None if row is None else UserAPI.parse(row)

    def _update_(self, username: str, **values) -> None:
        """Writes column values on one user."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=username)
            db.update(schema=self.Schema, table=self.Table, data=values, condition=condition, parameters=parameters)

    def _first_(self, probe: Callable) -> Union[IdentityAPI, None]:
        """
        Asks each provider in order and stamps the sign-in of the first user one returns.

        Args:
            probe: Called with a provider; returns a user or None.

        Returns:
            That user's identity, or None when no provider returned one.
        """
        for provider in self._providers_:
            user = probe(provider)
            if user is not None:
                self.touch(user.UID)
                return IdentityAPI.of(user)
        return None

    def find(self, username: str) -> Union[UserAPI, None]:
        """Returns the user of that username, or None (also for an empty username)."""
        return self._select_(UID=username) if username else None

    def locate(self, email: str) -> Union[UserAPI, None]:
        """Returns the user of that e-mail address, or None (also for an empty address)."""
        return self._select_(Email=email) if email else None

    def identity(self, username: str) -> Union[IdentityAPI, None]:
        """Returns the identity of an active user, or None; Flask-Login's user loader."""
        user = self.find(username)
        if user is None or not user.Active: return None
        return IdentityAPI.of(user)

    def touch(self, username: str) -> None:
        """Stamps the user's last sign-in with the current UTC time."""
        self._update_(username, LastLogin=utc_now())

    def password(self, username: str, password: str) -> None:
        """Replaces the user's password with the hash of a new one."""
        self._update_(username, Password=PasswordAPI.hash(password))

    def authenticate(self, **credentials) -> Union[IdentityAPI, None]:
        """Returns the identity the credentials sign in through the first provider that accepts them, or None; opens no session."""
        return self._first_(lambda provider: provider.authenticate(**credentials))

    def _sso_(self, request: Request) -> Union[IdentityAPI, None]:
        """Returns the identity a request proves to a provider by itself, or None; Flask-Login's request loader."""
        return self._first_(lambda provider: provider.identify(request))

    def login(self, **credentials) -> Union[IdentityAPI, None]:
        """Authenticates and, on success, opens the session; returns the identity, or None."""
        from flask_login import login_user
        identity = self.authenticate(**credentials)
        if identity is not None: login_user(identity)
        return identity

    def logout(self) -> None:
        """Ends the current session."""
        from flask_login import logout_user
        logout_user()

    def provision(self, *, email: str, provider: str, name: Union[str, None] = None, role: Union[str, int, RoleAPI] = RoleAPI.Viewer) -> Union[UserAPI, None]:
        """
        Returns the user of a single sign-on e-mail, creating it on first sight with the e-mail as username.

        Args:
            email: The address the provider vouched for.
            provider: The provider's name, stored on a new user.
            name: The display name of a new user.
            role: The role of a new user; an existing user keeps theirs.

        Returns:
            The existing or new user.
        """
        user = self.locate(email) or self.find(email)
        if user is not None: return user
        return self.create(username=email, email=email, name=name, role=role, provider=provider)

    def create(self, *,
               username: str,
               email: Union[str, None] = None,
               name: Union[str, None] = None,
               password: Union[str, None] = None,
               role: Union[str, int, RoleAPI] = RoleAPI.Viewer,
               provider: str = "Local",
               active: bool = True) -> UserAPI:
        """
        Saves a user, hashing the password; an existing username is overwritten.

        Args:
            username: The username.
            email: The e-mail address.
            name: The display name.
            password: The password in clear; none leaves the user without one, as for single sign-on.
            role: The role; a value that names no role becomes `Viewer`.
            provider: The provider's name, also stamped as who saved the row.
            active: Whether the user may sign in.

        Returns:
            The saved user.
        """
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            user = UserAPI(
                db=db,
                UID=username,
                Email=email,
                Name=name,
                Password=PasswordAPI.hash(password) if password else None,
                Role=RoleAPI.coerce(role, RoleAPI.Viewer),
                Provider=provider,
                Active=active
            )
            user.save(by=provider)
        return user