"""OAuth tokens of the Open API: the consent link, the code exchange and the refresh.

`TokenAPI` is stateless; every grant returns the tokens and the moment the access token expires.
"""
import requests

from typing import Union
from urllib.parse import urlencode
from datetime import datetime, timedelta

from Library.Utility.Datetime import utc_now

class TokenAPI:
    """The token requests of the Open API application flow."""

    @staticmethod
    def plain(value) -> Union[str, None]:
        """Reads a setting as plain text.

        Args:
            value: A string, a secret wrapper with a `Value`, or `None`.

        Returns:
            The text, or `None`.
        """
        value = getattr(value, "Value", value)
        return None if value is None else str(value)

    @staticmethod
    def _get_(parameters: dict, timeout: float) -> Union[str, requests.Response]:
        """Calls the token endpoint.

        Args:
            parameters: The query parameters.
            timeout: The seconds to wait.

        Returns:
            The response, or the name of the request error when the call failed.
        """
        try: return requests.get("https://openapi.ctrader.com/apps/token", params=parameters, timeout=timeout)
        except requests.RequestException as error: return type(error).__name__

    @classmethod
    def _grant_(cls, parameters: dict, timeout: float) -> tuple[dict, datetime]:
        """Asks the token endpoint for a grant and reads the tokens.

        Args:
            parameters: The grant's query parameters.
            timeout: The seconds to wait.

        Returns:
            The tokens (`AccessToken`, and `RefreshToken` when sent) and the moment the access token expires.

        Raises:
            RuntimeError: If the call fails, the server answers an error or no access token comes back.
        """
        response = cls._get_(parameters, timeout)
        if isinstance(response, str): raise RuntimeError(f"Spotware Token: Failed · {response}")
        try: payload = response.json()
        except ValueError: payload = {}
        if response.status_code != 200 or payload.get("errorCode") or not payload.get("accessToken"):
            raise RuntimeError(f"Spotware Token: Failed · {payload.get('errorCode') or f'HTTP {response.status_code}'} · {payload.get('description') or 'No token returned'}")
        tokens = {"AccessToken": payload["accessToken"]}
        if payload.get("refreshToken"): tokens["RefreshToken"] = payload["refreshToken"]
        return tokens, utc_now() + timedelta(seconds=int(payload.get("expiresIn") or 0))

    @classmethod
    def consent(cls, client_id, redirect_uri: str, scope: str = "trading") -> str:
        """Builds the link where the user grants the application access.

        Args:
            client_id: The application's identifier.
            redirect_uri: Where the server sends the code.
            scope: The access requested.

        Returns:
            The link.
        """
        return f"https://openapi.ctrader.com/apps/auth?{urlencode({'client_id': cls.plain(client_id), 'redirect_uri': redirect_uri, 'scope': scope})}"

    @classmethod
    def exchange(cls, code: str, *, client_id, client_secret, redirect_uri: str, timeout: float = 30.0) -> tuple[dict, datetime]:
        """Exchanges the authorization code for tokens.

        Args:
            code: The code the redirect carried.
            client_id: The application's identifier.
            client_secret: The application's secret.
            redirect_uri: The redirect used for the consent.
            timeout: The seconds to wait.

        Returns:
            The tokens and the moment the access token expires.

        Raises:
            RuntimeError: If the exchange fails.
        """
        return cls._grant_({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "client_id": cls.plain(client_id), "client_secret": cls.plain(client_secret)}, timeout)

    @classmethod
    def refresh(cls, values: dict, timeout: float = 30.0) -> tuple[dict, datetime]:
        """Renews the access token from the refresh token.

        Args:
            values: The settings with `RefreshToken`, `Identifier` and `Secret`.
            timeout: The seconds to wait.

        Returns:
            The tokens and the moment the access token expires.

        Raises:
            RuntimeError: If the refresh fails.
        """
        return cls._grant_({"grant_type": "refresh_token", "refresh_token": cls.plain(values["RefreshToken"]), "client_id": cls.plain(values["Identifier"]), "client_secret": cls.plain(values["Secret"])}, timeout)