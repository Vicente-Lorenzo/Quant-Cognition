"""Tests of `TokenAPI`: the consent address, the authorization-code exchange and the token refresh, including the handling of secrets in errors."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest

from Library.Credential import SecretAPI
from Library.Spotware.Token import TokenAPI
from Library.Utility.Datetime import utc_now

class _Response_:
    """A stand-in for an HTTP response with a status code and an optional JSON payload."""

    def __init__(self, status: int, payload) -> None:
        """Stores the status code and the payload."""
        self.status_code, self._payload_ = status, payload

    def json(self):
        """Returns the payload, or raises `ValueError` when the response has none."""
        if self._payload_ is None: raise ValueError("Not JSON")
        return self._payload_

def _answer_(monkeypatch, status: int, payload) -> list:
    """Replaces the HTTP GET of the token module with one that returns a fixed response and records its calls.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        status: The status code to answer with.
        payload: The JSON payload to answer with, or `None` for a body that is not JSON.

    Returns:
        The list that receives the URL and parameters of each call.
    """
    calls = []
    def get(url, params=None, timeout=None):
        """Records the call and returns the fixed response."""
        calls.append((url, dict(params)))
        return _Response_(status, payload)
    monkeypatch.setattr("Library.Spotware.Token.requests.get", get)
    return calls

def test_the_consent_address_carries_the_application_and_the_redirect():
    """The consent address carries the client ID, the redirect address and the trading scope."""
    query = parse_qs(urlparse(TokenAPI.consent("app-id", "http://127.0.0.1:8765/callback")).query)
    assert query == {"client_id": ["app-id"], "redirect_uri": ["http://127.0.0.1:8765/callback"], "scope": ["trading"]}

def test_an_exchange_returns_both_tokens_and_their_expiry(monkeypatch):
    """An exchange returns the access and refresh tokens and the expiry time, sending the authorization-code grant."""
    calls = _answer_(monkeypatch, 200, {"accessToken": "at", "refreshToken": "rt", "expiresIn": 2628000, "tokenType": "bearer"})
    tokens, expires = TokenAPI.exchange("code", client_id=SecretAPI("id"), client_secret=SecretAPI("secret"), redirect_uri="http://127.0.0.1/cb")
    assert tokens["AccessToken"] == "at" and tokens["RefreshToken"] == "rt"
    assert abs((expires - utc_now()) - timedelta(seconds=2628000)) < timedelta(seconds=5) and "ExpiresAt" not in tokens
    assert calls[0][1] == {"grant_type": "authorization_code", "code": "code", "redirect_uri": "http://127.0.0.1/cb", "client_id": "id", "client_secret": "secret"}

def test_a_refused_grant_names_the_error_and_never_the_secret(monkeypatch):
    """A refused grant raises an error that names the error code and contains no secret."""
    _answer_(monkeypatch, 200, {"errorCode": "ACCESS_DENIED", "description": "Invalid refresh token"})
    with pytest.raises(RuntimeError) as failure:
        TokenAPI.refresh({"RefreshToken": SecretAPI("rt-secret"), "Identifier": "id", "Secret": SecretAPI("cs-secret")})
    assert "ACCESS_DENIED" in str(failure.value) and "secret" not in str(failure.value).lower()

def test_a_non_json_answer_reports_its_status(monkeypatch):
    """An answer that is not JSON raises an error stating the HTTP status."""
    _answer_(monkeypatch, 502, None)
    with pytest.raises(RuntimeError, match="HTTP 502"):
        TokenAPI.exchange("code", client_id="id", client_secret="secret", redirect_uri="http://127.0.0.1/cb")

def test_a_refresh_keeps_the_old_refresh_token_when_none_comes_back(monkeypatch):
    """A refresh answer without a refresh token returns only the new access token and sends the refresh grant."""
    calls = _answer_(monkeypatch, 200, {"accessToken": "new", "expiresIn": 60})
    secrets, expires = TokenAPI.refresh({"RefreshToken": SecretAPI("rt"), "Identifier": "id", "Secret": SecretAPI("cs")})
    assert secrets == {"AccessToken": "new"} and expires > utc_now()
    assert calls[0][1]["grant_type"] == "refresh_token" and calls[0][1]["refresh_token"] == "rt"

def test_a_transport_failure_never_carries_the_query_that_holds_the_secret(monkeypatch):
    """A transport failure raises an error that names only the exception type and chains no cause, so the query secrets never leak."""
    import requests
    def get(url, params=None, timeout=None):
        """Raises a connection error whose message contains the secret query."""
        raise requests.ConnectionError(f"Max retries exceeded with url: /apps/token?refresh_token={params['refresh_token']}&client_secret={params['client_secret']}")
    monkeypatch.setattr("Library.Spotware.Token.requests.get", get)
    with pytest.raises(RuntimeError) as failure:
        TokenAPI.refresh({"RefreshToken": SecretAPI("rt-secret"), "Identifier": "id", "Secret": SecretAPI("cs-secret")})
    assert str(failure.value) == "Spotware Token: Failed · ConnectionError" and failure.value.__context__ is None and failure.value.__cause__ is None