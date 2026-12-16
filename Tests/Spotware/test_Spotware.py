"""Tests of `SpotwareAPI`: construction, authentication, sending with error and rate-limit handling, enum and value decoding helpers, subscribers and the credential entry points."""
import pytest
from datetime import datetime, timedelta, timezone

import Library.Market
import Library.Book
from Library.Book.Order import OrderStatus, TimeInForce
from Library.Spotware import SpotwareAPI, UniverseAPI, MarketAPI, StreamingAPI, BookAPI
from Library.Spotware.Messages import (
    ProtoMessage,
    ProtoOAAccountAuthRes,
    ProtoOAApplicationAuthRes,
    ProtoOAErrorRes,
    ProtoOAOrder,
    ProtoOAOrderType,
    ProtoOAQuoteType,
    ProtoOATimeInForce,
    ProtoOATrader,
    ProtoOATradeSide
)
from Library.Utility.Typing import MISSING

def test_initialization_defaults():
    """A new API stores its credentials, targets the demo host and port and is not connected."""
    api = SpotwareAPI(client_id="cid", client_secret="csec")
    assert api._client_id_ == "cid"
    assert api._client_secret_ == "csec"
    assert api._access_token_ is None
    assert api._account_id_ is None
    assert api._host_ == "demo.ctraderapi.com"
    assert api._port_ == 5035
    assert api.connected() is False
    assert api.disconnected() is True
def test_initialization_live_environment():
    """The live environment targets the live host."""
    api = SpotwareAPI(client_id="cid", client_secret="csec", environment="live")
    assert api._host_ == "live.ctraderapi.com"
def test_initialization_custom_host():
    """An explicit host and port override the environment."""
    api = SpotwareAPI(client_id="cid", client_secret="csec", host="custom.example.com", port=6000)
    assert api._host_ == "custom.example.com"
    assert api._port_ == 6000
def test_sub_apis_are_bound():
    """The universe, market, streaming and book APIs are created and bound to their parent."""
    api = SpotwareAPI(client_id="cid", client_secret="csec")
    assert isinstance(api.universe, UniverseAPI)
    assert isinstance(api.market, MarketAPI)
    assert isinstance(api.streaming, StreamingAPI)
    assert isinstance(api.book, BookAPI)
    assert api.universe._api_ is api
    assert api.market._api_ is api
    assert api.streaming._api_ is api
    assert api.book._api_ is api
def test_authenticate_sends_application_auth(spotware):
    """Authentication sends the application authorization and then the account authorization with the stored credentials."""
    spotware._responses_.append(ProtoOAApplicationAuthRes())
    spotware._responses_.append(ProtoOAAccountAuthRes())
    spotware._app_authed_ = False
    spotware._account_authed_ = False
    spotware._authenticate_()
    assert spotware._app_authed_ is True
    assert spotware._account_authed_ is True
    assert type(spotware._sent_[0]).__name__ == "ProtoOAApplicationAuthReq"
    assert spotware._sent_[0].clientId == "test_client"
    assert spotware._sent_[0].clientSecret == "test_secret"
    assert type(spotware._sent_[1]).__name__ == "ProtoOAAccountAuthReq"
    assert spotware._sent_[1].ctidTraderAccountId == 123
    assert spotware._sent_[1].accessToken == "test_token"
def test_authenticate_skips_account_without_credentials(spotware):
    """Without an account or a token only the application is authenticated."""
    spotware._access_token_ = None
    spotware._account_id_ = None
    spotware._app_authed_ = False
    spotware._account_authed_ = False
    spotware._responses_.append(ProtoOAApplicationAuthRes())
    spotware._authenticate_()
    assert spotware._app_authed_ is True
    assert spotware._account_authed_ is False
    assert len(spotware._sent_) == 1
def test_send_raises_on_error_payload(monkeypatch):
    """An error response raises a `RuntimeError` with the error code and description."""
    api = SpotwareAPI(client_id="x", client_secret="y")
    api._connection_ = type("Connection", (), {"send": None})()
    error = ProtoOAErrorRes(errorCode="BAD", description="nope")
    wrapped = ProtoMessage(payloadType=error.payloadType, payload=error.SerializeToString())
    monkeypatch.setattr("Library.Spotware.Spotware.blockingCallFromThread", lambda reactor, function, *args, **kwargs: wrapped)
    with pytest.raises(RuntimeError, match="BAD · nope"):
        api._send_(object())
def _throttled_(monkeypatch, answers, code="BLOCKED_PAYLOAD_TYPE", description="You are being rate limited", **fields):
    """Builds an API whose sends return the given answers in turn and records the sleeps.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        answers: The answers to return in order; `None` stands for the throttling error.
        code: The error code of the throttling error.
        description: The description of the throttling error.
        **fields: Further fields of the throttling error.

    Returns:
        The API and the list of sleep durations.
    """
    api = SpotwareAPI(client_id="x", client_secret="y")
    api._connection_ = type("Connection", (), {"send": None})()
    throttle = ProtoOAErrorRes(errorCode=code, description=description, **fields)
    wrapped = ProtoMessage(payloadType=throttle.payloadType, payload=throttle.SerializeToString())
    replies, slept = iter(wrapped if answer is None else answer for answer in answers), []
    monkeypatch.setattr("Library.Spotware.Spotware.blockingCallFromThread", lambda reactor, function, *args, **kwargs: next(replies))
    monkeypatch.setattr("Library.Spotware.Spotware.time.sleep", slept.append)
    return api, slept
def test_send_waits_as_long_as_the_server_asks_and_retries(monkeypatch):
    """A throttled send sleeps for the retry delay the server gives and sends again."""
    authed = ProtoOAApplicationAuthRes()
    api, slept = _throttled_(monkeypatch, [None, None, ProtoMessage(payloadType=authed.payloadType, payload=authed.SerializeToString())], retryAfter=3)
    assert type(api._send_(object())).__name__ == "ProtoOAApplicationAuthRes" and slept == [3, 3]
def test_send_gives_up_after_the_last_back_off(monkeypatch):
    """A send that stays throttled raises after the last back-off."""
    api, slept = _throttled_(monkeypatch, [None] * 5)
    with pytest.raises(RuntimeError, match="BLOCKED_PAYLOAD_TYPE · You are being rate limited"):
        api._send_(object())
    assert slept == [1, 1, 1, 1]
def test_send_raises_at_once_where_waiting_does_not_help(monkeypatch):
    """An error that is not a throttle raises at once without sleeping."""
    api, slept = _throttled_(monkeypatch, [None], code="UNKNOWN_ERROR", description="Something else")
    with pytest.raises(RuntimeError, match="UNKNOWN_ERROR · Something else"):
        api._send_(object())
    assert slept == []
def test_disconnect_does_not_block_without_a_running_reactor():
    """Disconnecting returns and leaves the API disconnected when no reactor is running."""
    api = SpotwareAPI(client_id="x", client_secret="y")
    api._connection_ = object()
    api.disconnect()
    assert api.disconnected() is True
def test_message_stamps_the_account_only_where_the_field_exists(spotware):
    """A built message gets the account ID only when its type has that field."""
    assert spotware._message_("ProtoOATraderReq").ctidTraderAccountId == 123
    assert spotware._message_("ProtoOAApplicationAuthReq", clientId="c", clientSecret="s").clientId == "c"
def test_code_resolves_wire_names_framework_members_and_integers():
    """An enum code resolves from a wire name in any case, a framework member name, a framework enum member or an integer, and an unknown name raises a `ValueError`."""
    assert SpotwareAPI._code_(ProtoOAQuoteType, "BID") == 1
    assert SpotwareAPI._code_(ProtoOAQuoteType, "ask") == 2
    assert SpotwareAPI._code_(ProtoOAQuoteType, 2) == 2
    assert SpotwareAPI._code_(ProtoOAOrderType, "StopLimit") == 6
    assert SpotwareAPI._code_(ProtoOATimeInForce, TimeInForce.GoodTillCancel) == 2
    with pytest.raises(ValueError, match="Not a member"):
        SpotwareAPI._code_(ProtoOAQuoteType, "Mid")
def test_code_refuses_a_bool_instead_of_sending_it_as_a_member():
    """A boolean is refused as an enum code."""
    with pytest.raises(ValueError, match="Not a member"):
        SpotwareAPI._code_(ProtoOATradeSide, True)
    with pytest.raises(ValueError, match="Not a member"):
        SpotwareAPI._code_(ProtoOATradeSide, False)
def test_optional_decodes_only_when_a_decoder_is_supplied():
    """An optional field is returned as is, decoded when a decoder is given, and `None` when absent."""
    trader = ProtoOATrader(moneyDigits=3)
    assert SpotwareAPI._optional_(trader, "moneyDigits") == 3
    assert SpotwareAPI._optional_(trader, "moneyDigits", lambda digits: digits * 2) == 6
    assert SpotwareAPI._optional_(ProtoOATrader(), "moneyDigits", lambda digits: digits * 2) is None
def test_named_strips_the_shared_prefix_and_matches_framework_enums():
    """An enum field name loses the shared prefix, matches the framework enum member and is `None` when unset."""
    order = ProtoOAOrder(orderType=5, orderStatus=5)
    assert SpotwareAPI._named_(order, "orderType") == "MarketRange"
    assert OrderStatus[SpotwareAPI._named_(order, "orderStatus")] is OrderStatus.Cancelled
    assert SpotwareAPI._named_(order, "timeInForce") is None
def test_epoch_is_exact_integer_milliseconds_in_utc():
    """Datetimes convert to exact integer milliseconds in UTC, naive ones taken as UTC, and a zero stamp reads as `None`."""
    assert SpotwareAPI._epoch_(datetime(2020, 1, 1)) == 1577836800000
    assert SpotwareAPI._epoch_(datetime(2020, 1, 1, tzinfo=timezone.utc)) == 1577836800000
    assert SpotwareAPI._epoch_(datetime(2020, 1, 1, 1, tzinfo=timezone(timedelta(hours=1)))) == 1577836800000
    assert SpotwareAPI._epoch_(datetime(2020, 1, 1, 0, 0, 0, 123000)) == 1577836800123
    assert SpotwareAPI._stamp_(1577836800123) == datetime(2020, 1, 1, 0, 0, 0, 123000)
    assert SpotwareAPI._stamp_(0) is None
def test_money_honours_zero_money_digits():
    """The money divisor is ten to the money digits, 100 when the digits are not set, and 1 for zero digits."""
    assert SpotwareAPI._money_(ProtoOATrader(moneyDigits=0)) == 1
    assert SpotwareAPI._money_(ProtoOATrader(moneyDigits=8)) == 10 ** 8
    assert SpotwareAPI._money_(ProtoOATrader()) == 100
def test_subscribe_and_unsubscribe_handlers(spotware):
    """A handler is registered on subscribe and removed on unsubscribe."""
    received = []
    def handler(msg):
        """Collects the received message."""
        received.append(msg)
    spotware._subscribe_(handler)
    assert handler in spotware._subscribers_
    spotware._unsubscribe_(handler)
    assert handler not in spotware._subscribers_
def test_on_message_dispatches_to_all_subscribers(spotware):
    """A received message goes to every subscriber in subscription order."""
    calls = []
    spotware._subscribe_(lambda m: calls.append(("a", m)))
    spotware._subscribe_(lambda m: calls.append(("b", m)))
    spotware._on_message_(spotware._connection_, "dummy")
    assert calls == [("a", "dummy"), ("b", "dummy")]
def test_on_message_swallows_subscriber_exceptions(spotware):
    """A failing subscriber does not stop the delivery to the others."""
    calls = []
    def bad(m):
        """Always raises."""
        raise ValueError("boom")
    def good(m):
        """Collects the received message."""
        calls.append(m)
    spotware._subscribe_(bad)
    spotware._subscribe_(good)
    spotware._on_message_(spotware._connection_, "dummy")
    assert calls == ["dummy"]
def _offline_(monkeypatch):
    """Replaces the connect and disconnect of `SpotwareAPI` with ones that only set or clear a connected stub.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    connection = type("Connection", (), {"Connected": True})()
    monkeypatch.setattr(SpotwareAPI, "_connect_", lambda self, **kwargs: setattr(self, "_connection_", connection))
    monkeypatch.setattr(SpotwareAPI, "_disconnect_", lambda self: setattr(self, "_connection_", None))
def test_of_builds_from_the_uniform_credential_keys():
    """`SpotwareAPI.of` builds the API from the uniform credential keys, with the account as a number and the demo environment by default."""
    from Library.Credential import SecretAPI
    api = SpotwareAPI.of({"Identifier": "cid", "Secret": SecretAPI("cs"), "AccessToken": SecretAPI("at"), "Environment": "live"}, account="42")
    assert (api._client_id_, api._client_secret_, api._access_token_, api._account_id_, api._host_) == ("cid", "cs", "at", 42, "live.ctraderapi.com")
    assert SpotwareAPI.of({"Identifier": "cid", "Secret": "cs"})._host_ == "demo.ctraderapi.com"
def test_test_answers_for_the_application_alone_without_a_token(monkeypatch):
    """Without an access token the connection test only authenticates the application."""
    _offline_(monkeypatch)
    assert SpotwareAPI.test({"Identifier": "cid", "Secret": "cs"}) == "Application authenticated"
def test_test_counts_the_accounts_a_token_reaches(monkeypatch):
    """With an access token the connection test also reports how many accounts the token reaches."""
    _offline_(monkeypatch)
    monkeypatch.setattr(BookAPI, "accounts", lambda self, legacy=None: [1, 2])
    assert SpotwareAPI.test({"Identifier": "cid", "Secret": "cs", "AccessToken": "at"}) == "Application authenticated · Token reaches 2 account(s)"
def test_a_historical_request_waits_longer_than_the_rest(monkeypatch):
    """A historical request uses the historical timeout and any other request uses the default."""
    api = SpotwareAPI(client_id="x", client_secret="y", account_id=1, timeout=7, historical_timeout=90)
    api._ready_.set()
    seen = []
    monkeypatch.setattr(api, "_send_", lambda request, timeout=MISSING: seen.append(timeout))
    api._request_("ProtoOAGetTickDataReq", symbolId=1, type=1, fromTimestamp=0, toTimestamp=1)
    api._request_("ProtoOAVersionReq")
    assert seen == [90, MISSING]
def test_send_waits_for_the_next_minute_once_the_minutes_allowance_is_spent(monkeypatch):
    """A per-minute frequency error waits until the next minute, and any other frequency error raises at once."""
    authed = ProtoOAApplicationAuthRes()
    api, slept = _throttled_(monkeypatch, [None, ProtoMessage(payloadType=authed.payloadType, payload=authed.SerializeToString())], code="REQUEST_FREQUENCY_EXCEEDED", description="Too many tick data requests per minute")
    monkeypatch.setattr("Library.Spotware.Spotware.time.time", lambda: 1_200_017.4)
    assert type(api._send_(object())).__name__ == "ProtoOAApplicationAuthRes" and slept == [44]
    api, slept = _throttled_(monkeypatch, [None], code="REQUEST_FREQUENCY_EXCEEDED", description="Too many requests")
    with pytest.raises(RuntimeError, match="REQUEST_FREQUENCY_EXCEEDED"):
        api._send_(object())
    assert slept == []