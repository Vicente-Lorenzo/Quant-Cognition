"""Tests of NotificationAPI: addressing, channels, batching, retries, throttling, expiry and pruning, with fake channels."""
import smtplib
from datetime import timedelta

import pytest
import requests

from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Notification import ChannelType, Delivery, DeliveryAPI, EmailAPI, MessageAPI, NotificationAPI, PingAPI, RecipientAPI, Severity, TelegramAPI, ThrottledError
from Library.Utility.Datetime import utc_now

DATABASE = "Tests"

class FakeTelegramAPI:
    """Stand-in for the Telegram channel that records what it sends, or fails with a given error."""

    def __init__(self, failure: Exception = None) -> None:
        """Create the fake with an optional error to raise on every send."""
        self.Sent = []
        self.Failure = failure

    def send(self, chat: str, text: str) -> None:
        """Record a message for a chat, or raise the configured error."""
        if self.Failure is not None: raise self.Failure
        self.Sent.append((chat, text))

class FakeEmailAPI:
    """Stand-in for the e-mail channel that records what it sends."""

    def __init__(self) -> None:
        """Create the fake with nothing sent."""
        self.Sent = []

    def send(self, address: str, subject: str, text: str) -> None:
        """Record a message for an address."""
        self.Sent.append((address, subject, text))

@pytest.fixture
def notification(server):
    """Recreate the notification schema in the Tests database with three recipients (two enabled and one disabled), yield a NotificationAPI and drop the schema afterwards."""
    with PostgresDatabaseAPI(database=DATABASE) as db:
        db.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{MessageAPI.Schema}" CASCADE'))
        NotificationAPI.migrate(db)
        RecipientAPI(UID="owner", Name="Owner", Audience="Operations", Email="owner@test.com", Chat="111", EmailFrom=Severity.Warning, Enabled=True, db=db).save(by="Test")
        RecipientAPI(UID="group", Name="Group", Audience="Trading", Chat="-222", Enabled=True, db=db).save(by="Test")
        RecipientAPI(UID="former", Name="Former", Audience="Operations", Chat="333", Enabled=False, db=db).save(by="Test")
    yield NotificationAPI(database=DATABASE)
    with PostgresDatabaseAPI(database=DATABASE) as db: db.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{MessageAPI.Schema}" CASCADE'))

def _statuses_() -> dict:
    """Return the delivery status of every message, keyed by its text."""
    with PostgresDatabaseAPI(database=DATABASE) as db: return {row["Text"]: row["Status"] for row in db.records(schema=MessageAPI.Schema, table=MessageAPI.Table)}

def test_an_info_message_reaches_its_audience_on_telegram_only(notification):
    """An info message is sent by Telegram to its audience and not by e-mail."""
    telegram, email = FakeTelegramAPI(), FakeEmailAPI()
    notification.notify("Operations", Severity.Info, "Deployment Started")
    assert notification.deliver(email=email, telegram=telegram) == (1, 0)
    assert telegram.Sent == [("111", "Deployment Started")]
    assert email.Sent == []
    assert _statuses_() == {"Deployment Started": Delivery.Sent.name}

def test_a_warning_also_goes_by_e_mail_to_who_asked_for_it(notification):
    """A warning is sent by Telegram with its severity prefix and also by e-mail to the recipient whose e-mail threshold it reaches."""
    telegram, email = FakeTelegramAPI(), FakeEmailAPI()
    notification.notify("Operations", Severity.Warning, "Deployment Halted\nVolume unexplained")
    notification.deliver(email=email, telegram=telegram)
    assert telegram.Sent == [("111", "Warning · Deployment Halted\nVolume unexplained")]
    assert email.Sent == [("owner@test.com", "Warning · Operations · Deployment Halted", "Deployment Halted\nVolume unexplained")]

def test_a_burst_to_one_chat_goes_as_one_message(notification):
    """Several messages to the same chat are delivered as one Telegram message and all counted as sent."""
    telegram = FakeTelegramAPI()
    for text in ("Opened EURUSD", "Opened GBPUSD", "Closed USDJPY"): notification.notify("Trading", Severity.Info, text)
    assert notification.deliver(email=None, telegram=telegram) == (3, 0)
    assert telegram.Sent == [("-222", "Opened EURUSD\n\nOpened GBPUSD\n\nClosed USDJPY")]

def test_a_message_nobody_takes_is_unaddressed_not_sent(notification):
    """An audience with no enabled recipient leaves the message Unaddressed, so a missing setup shows instead of hiding."""
    telegram = FakeTelegramAPI()
    notification.notify("Research", Severity.Warning, "Nobody Listens")
    notification.notify("Operations", Severity.Info, "Someone Listens")
    assert notification.deliver(email=None, telegram=telegram) == (1, 0)
    assert _statuses_() == {"Nobody Listens": Delivery.Unaddressed.name, "Someone Listens": Delivery.Sent.name}
    assert telegram.Sent == [("111", "Someone Listens")]

def test_a_failed_send_is_retried_and_counted(notification):
    """A failed send leaves the message pending and the next delivery sends it and counts both attempts."""
    notification.notify("Operations", Severity.Info, "Recovered")
    assert notification.deliver(email=None, telegram=FakeTelegramAPI(RuntimeError("Telegram unreachable · ConnectionError"))) == (0, 0)
    assert _statuses_() == {"Recovered": Delivery.Pending.name}
    telegram = FakeTelegramAPI()
    assert notification.deliver(email=None, telegram=telegram) == (1, 0)
    with PostgresDatabaseAPI(database=DATABASE) as db: row = db.first(schema="Notification", table="Delivery")
    assert (row["Channel"], row["Status"], row["Attempts"]) == (ChannelType.Telegram.name, Delivery.Sent.name, 2)

def test_a_throttled_chat_waits_without_counting_an_attempt(notification):
    """A throttled chat leaves the message pending and records no delivery attempt."""
    notification.notify("Operations", Severity.Info, "Started")
    notification.deliver(email=None, telegram=FakeTelegramAPI(ThrottledError(30.0)))
    with PostgresDatabaseAPI(database=DATABASE) as db: assert db.first(schema="Notification", table="Delivery") is None
    assert _statuses_() == {"Started": Delivery.Pending.name}

def test_a_message_waits_for_a_missing_channel_then_expires(notification):
    """A message waits while its channel is missing and fails once it is two days old."""
    notification.notify("Operations", Severity.Info, "Started")
    assert notification.deliver(email=None, telegram=None) == (0, 0)
    assert _statuses_() == {"Started": Delivery.Pending.name}
    with PostgresDatabaseAPI(database=DATABASE) as db: db.update(schema=MessageAPI.Schema, table=MessageAPI.Table, data={"CreatedAt": utc_now() - timedelta(days=2)}, condition='"Text" = :text:', parameters={"text": "Started"})
    assert notification.deliver(email=None, telegram=None) == (0, 1)
    assert _statuses_() == {"Started": Delivery.Failed.name}

def test_a_message_nobody_takes_is_done_at_once(notification):
    """A warning for a recipient with no e-mail address is delivered by Telegram alone and counted as sent."""
    notification.notify("Trading", Severity.Warning, "Daily Report")
    assert notification.deliver(email=FakeEmailAPI(), telegram=FakeTelegramAPI()) == (1, 0)

def test_notify_never_raises_into_the_trading_path():
    """Notifying through an unreachable database returns None instead of raising."""
    assert NotificationAPI(database="NoSuchDatabase").notify("Operations", Severity.Critical, "Halted") is None

def test_telegram_errors_never_carry_the_token(monkeypatch):
    """A Telegram connection error does not expose the bot token."""
    def refused(*args, **kwargs):
        """Raise a connection error whose text contains the token."""
        raise requests.ConnectionError("https://api.telegram.org/bot123:SECRET/sendMessage unreachable")
    monkeypatch.setattr(requests, "post", refused)
    with pytest.raises(RuntimeError) as error: TelegramAPI(token="123:SECRET").send("1", "text")
    assert "SECRET" not in str(error.value)

def test_telegram_reads_its_throttle_and_its_refusals(monkeypatch):
    """Telegram maps a 429 response to a throttle with its wait, a refusal to an error carrying its description, and truncates text beyond its limit with an ellipsis."""
    class Response:
        """Stand-in for an HTTP response with a status and a JSON payload."""
        def __init__(self, status, payload):
            """Store the status and the payload."""
            self.status_code, self._payload_ = status, payload
        def json(self):
            """Return the payload."""
            return self._payload_
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response(429, {"ok": False, "parameters": {"retry_after": 12}}))
    with pytest.raises(ThrottledError) as throttled: TelegramAPI(token="t").send("1", "text")
    assert throttled.value.Wait == 12.0
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response(400, {"ok": False, "description": "chat not found"}))
    with pytest.raises(RuntimeError, match="chat not found"): TelegramAPI(token="t").send("1", "text")
    sent = {}
    monkeypatch.setattr(requests, "post", lambda url, json, timeout: sent.update(json) or Response(200, {"ok": True}))
    TelegramAPI(token="t", limit=10).send("1", "x" * 50)
    assert sent["text"] == "x" * 9 + "…"

def test_e_mail_logs_in_and_sends_one_letter_per_address(monkeypatch):
    """The e-mail channel connects over SSL to the mail server, logs in and sends one message to the address."""
    calls = []
    class Server:
        """Stand-in for the SMTP connection that records the calls made."""
        def __init__(self, host, port, timeout):
            """Record the connection."""
            calls.append(("connect", host, port))
        def __enter__(self):
            """Return the connection itself."""
            return self
        def __exit__(self, *args):
            """Close the connection without suppressing errors."""
            return False
        def login(self, user, password):
            """Record the login."""
            calls.append(("login", user, password))
        def send_message(self, message):
            """Record the message sent."""
            calls.append(("send", message["To"], message["Subject"]))
    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    EmailAPI(sender="bot@test.com", password="app").send("owner@test.com", "Subject", "Body")
    assert calls == [("connect", "smtp.gmail.com", 465), ("login", "bot@test.com", "app"), ("send", "owner@test.com", "Subject")]

def test_a_ping_answers_whether_the_watchdog_was_reached(monkeypatch):
    """A ping returns True when the watchdog answers and False when it is unreachable."""
    monkeypatch.setattr(requests, "get", lambda url, timeout: type("Response", (), {"ok": True})())
    assert PingAPI(url="https://hc-ping.com/x").ping()
    def unreachable(*args, **kwargs):
        """Raise a connection error."""
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", unreachable)
    assert not PingAPI(url="https://hc-ping.com/x").ping()

def test_pruning_deletes_only_old_sent_messages_and_their_deliveries(notification):
    """A sent message older than the horizon goes with its deliveries; a pending, a failed or a recent one stays."""
    old, recent = utc_now() - timedelta(days=100), utc_now() - timedelta(days=10)
    with PostgresDatabaseAPI(database=DATABASE) as db:
        for uid, created, status in (("old-sent", old, Delivery.Sent), ("old-pending", old, Delivery.Pending), ("old-failed", old, Delivery.Failed), ("recent-sent", recent, Delivery.Sent)):
            MessageAPI(UID=uid, Audience="Operations", Severity=Severity.Info, Text=uid, CreatedAt=created, Status=status, db=db).save(by="Test")
        DeliveryAPI(Message="old-sent", Recipient="owner", Channel=ChannelType.Telegram, Status=Delivery.Sent, Attempts=1, SentAt=old, db=db).save(by="Test")
        assert MessageAPI.prune(db, 0) == 0
        assert MessageAPI.prune(db, 90) == 1
        left = {row["UID"] for row in db.records(schema=MessageAPI.Schema, table=MessageAPI.Table)}
        deliveries = db.records(schema=DeliveryAPI.Schema, table=DeliveryAPI.Table)
    assert left == {"old-pending", "old-failed", "recent-sent"} and deliveries == []