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

    Schema: str = "Auth"
    Table: str = "User"

    def __init__(self, *,
                 database: str,
                 providers: Union[list[AuthProviderAPI], None] = None,
                 secret: Union[str, None] = None,
                 secure: bool = True) -> None:
        self._database_ = database
        self._secret_ = secret or secrets.token_hex(32)
        self._secure_ = secure
        self._providers_ = providers if providers is not None else [LocalAuthProviderAPI(self)]
        self._manager_ = None

    @staticmethod
    def migrate(db: PostgresDatabaseAPI) -> None:
        db.create(schema=UserAPI.Schema)
        TeamAPI(db=db, migrate=True)
        OfficeAPI(db=db, migrate=True)
        UserAPI(db=db, migrate=True)

    def install(self, server: Flask, *, login: str = "/login") -> LoginManager:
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
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(**columns)
            row = db.first(schema=self.Schema, table=self.Table, condition=condition, parameters=parameters)
        return None if row is None else UserAPI.parse(row)

    def _update_(self, username: str, **values) -> None:
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=username)
            db.update(schema=self.Schema, table=self.Table, data=values, condition=condition, parameters=parameters)

    def _first_(self, probe: Callable) -> Union[IdentityAPI, None]:
        for provider in self._providers_:
            user = probe(provider)
            if user is not None:
                self.touch(user.UID)
                return IdentityAPI.of(user)
        return None

    def find(self, username: str) -> Union[UserAPI, None]:
        return self._select_(UID=username) if username else None

    def locate(self, email: str) -> Union[UserAPI, None]:
        return self._select_(Email=email) if email else None

    def identity(self, username: str) -> Union[IdentityAPI, None]:
        user = self.find(username)
        if user is None or not user.Active: return None
        return IdentityAPI.of(user)

    def touch(self, username: str) -> None:
        self._update_(username, LastLogin=utc_now())

    def password(self, username: str, password: str) -> None:
        self._update_(username, Password=PasswordAPI.hash(password))

    def authenticate(self, **credentials) -> Union[IdentityAPI, None]:
        return self._first_(lambda provider: provider.authenticate(**credentials))

    def _sso_(self, request: Request) -> Union[IdentityAPI, None]:
        return self._first_(lambda provider: provider.identify(request))

    def login(self, **credentials) -> Union[IdentityAPI, None]:
        from flask_login import login_user
        identity = self.authenticate(**credentials)
        if identity is not None: login_user(identity)
        return identity

    def logout(self) -> None:
        from flask_login import logout_user
        logout_user()

    def provision(self, *, email: str, provider: str, name: Union[str, None] = None, role: Union[str, int, RoleAPI] = RoleAPI.Viewer) -> Union[UserAPI, None]:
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