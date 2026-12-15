"""The sign-in providers: the `AuthProviderAPI` seam and its local password, Cloudflare Access and OpenID Connect implementations."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Union, TYPE_CHECKING

from Library.Auth.Password import PasswordAPI
from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from flask import Request
    from Library.Auth.Auth import AuthAPI

class AuthProviderAPI(ABC):
    """The provider seam: a way to sign a user in, by credentials (`authenticate`) or from the request itself (`identify`)."""

    # The provider's name, stored on the users it creates; a subclass seam
    Name: str = "Provider"

    def __init__(self, auth: AuthAPI) -> None:
        """
        Args:
            auth: The authentication service whose users the provider finds and provisions.
        """
        self._auth_ = auth

    @abstractmethod
    def authenticate(self, **credentials) -> Union[UserAPI, None]:
        """Returns the user the credentials sign in, or None when they sign in no one or are not this provider's kind."""
        ...

    def identify(self, request: Request) -> Union[UserAPI, None]:
        """Returns the user a request proves by itself (a single sign-on header), or None; none by default."""
        return None

    @staticmethod
    def _claims_(token: str, jwks: str, audience: Union[str, None], issuer: Union[str, None] = MISSING) -> Union[dict, None]:
        """
        Verifies an RS256 token against the signing keys published at a URL.

        Args:
            token: The token.
            jwks: The URL of the key set.
            audience: The audience the token must name.
            issuer: The issuer the token must name; omitted, the issuer is not checked.

        Returns:
            The verified claims, or None when the token fails or PyJWT is not installed.
        """
        # PyJWT is optional: without it no token verifies, and only the local provider signs anyone in
        try:
            import jwt
            from jwt import PyJWKClient
        except ImportError:
            return None
        try:
            key = PyJWKClient(jwks).get_signing_key_from_jwt(token).key
            return jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=None if issuer is MISSING else issuer)
        except Exception:
            return None

class LocalAuthProviderAPI(AuthProviderAPI):
    """Signs a user in by username and password against the stored hash, rehashing a stale hash on the way."""

    Name: str = "Local"

    def authenticate(self, *, username: Union[str, None] = None, password: Union[str, None] = None, **_) -> Union[UserAPI, None]:
        """Returns the active user whose password matches, or None; a user without a stored password never signs in here."""
        if not username or not password: return None
        user = self._auth_.find(username)
        if user is None or not user.Active or not user.Password: return None
        if not PasswordAPI.verify(user.Password, password): return None
        if PasswordAPI.stale(user.Password): self._auth_.password(user.UID, password)
        return user

class CloudflareAuthProviderAPI(AuthProviderAPI):
    """Signs in the user a Cloudflare Access gateway authenticated, from the headers it adds; new users are provisioned as `Viewer`."""

    Name: str = "Cloudflare"

    # The headers Cloudflare Access sets on every request it lets through
    _EMAIL_: str = "Cf-Access-Authenticated-User-Email"
    _TOKEN_: str = "Cf-Access-Jwt-Assertion"

    def __init__(self, auth: AuthAPI, *, team: Union[str, None] = None, audience: Union[str, None] = None, trust: bool = False) -> None:
        """
        Args:
            auth: The authentication service.
            team: The Cloudflare Access team name, which locates its signing keys.
            audience: The application's audience tag the token must carry.
            trust: If True, takes the e-mail header without verifying the token; only safe when nothing but the gateway
                can reach the server.
        """
        super().__init__(auth)
        self._team_ = team
        self._audience_ = audience
        self._trust_ = trust

    def authenticate(self, **_) -> Union[UserAPI, None]:
        """Signs no one in by credentials: this provider identifies requests only."""
        return None

    def identify(self, request: Request) -> Union[UserAPI, None]:
        """Returns the user named by the gateway's e-mail header, provisioned when new, or None when the header is missing or its token does not verify."""
        email = request.headers.get(self._EMAIL_)
        token = request.headers.get(self._TOKEN_)
        if not email: return None
        if not self._trust_ and not self._verify_(token, email): return None
        return self._auth_.provision(email=email, provider=self.Name, role=RoleAPI.Viewer)

    def _verify_(self, token: Union[str, None], email: str) -> bool:
        """Tells whether the gateway's token verifies against the team's keys and the audience and names the same e-mail; False when anything is missing."""
        if not token or not self._team_ or not self._audience_: return False
        claims = self._claims_(token, f"https://{self._team_}.cloudflareaccess.com/cdn-cgi/access/certs", self._audience_)
        return claims is not None and str(claims.get("email", "")).lower() == email.lower()

class OIDCAuthProviderAPI(AuthProviderAPI):
    """Signs in the holder of an OpenID Connect token from a configured issuer; new users are provisioned as `Viewer`."""

    Name: str = "OIDC"

    def __init__(self, auth: AuthAPI, *, issuer: Union[str, None] = None, audience: Union[str, None] = None) -> None:
        """
        Args:
            auth: The authentication service.
            issuer: The issuer's base URL; its key set is read from `/.well-known/jwks.json`. None disables the provider.
            audience: The audience the token must name.
        """
        super().__init__(auth)
        self._issuer_ = issuer
        self._audience_ = audience

    def authenticate(self, *, token: Union[str, None] = None, **_) -> Union[UserAPI, None]:
        """Returns the user named by the e-mail claim of a verified token, provisioned when new, or None."""
        if not token or not self._issuer_: return None
        claims = self._claims_(token, f"{self._issuer_.rstrip('/')}/.well-known/jwks.json", self._audience_, self._issuer_)
        if claims is None: return None
        email = claims.get("email")
        if not email: return None
        return self._auth_.provision(email=email, provider=self.Name, name=claims.get("name"), role=RoleAPI.Viewer)