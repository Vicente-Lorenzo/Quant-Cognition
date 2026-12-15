"""The delivery channels of a notification: `EmailAPI` (SMTP over SSL), `TelegramAPI` (the Bot API) and `PingAPI` (a watchdog URL).

Every channel raises a `RuntimeError` whose text names the failure but never the credential, so the error can be logged
and stored as it is; a Telegram rate limit raises `ThrottledError` with the wait it asks for.
"""
import smtplib
from email.message import EmailMessage

import requests

from Library.Utility.Enumeration import EnumerationAPI

class ChannelType(EnumerationAPI):
    """The channel a delivery went through."""

    Email = 0
    Telegram = 1

class ThrottledError(RuntimeError):
    """The channel refused for now and asked to wait; nothing was sent and the attempt does not count."""

    def __init__(self, wait: float) -> None:
        """
        Args:
            wait: The seconds the channel asked to wait, kept as `Wait`.
        """
        super().__init__(f"Throttled for {wait:.0f}s")
        self.Wait = wait

class EmailAPI:
    """Sends plain-text e-mail through an SMTP server over SSL, logging in as the sender."""

    def __init__(self, *, sender: str, password: str, host: str = "smtp.gmail.com", port: int = 465, timeout: float = 30.0) -> None:
        """
        Args:
            sender: The sending address, also the login.
            password: The login password (an app password for a provider that requires one).
            host: The SMTP server.
            port: The SMTP over SSL port.
            timeout: Seconds to wait for the server.
        """
        self._sender_ = sender
        self._password_ = password
        self._host_ = host
        self._port_ = port
        self._timeout_ = timeout

    def send(self, address: str, subject: str, text: str) -> None:
        """
        Sends one letter, opening and closing its own connection.

        Raises:
            RuntimeError: The server was unreachable or refused; the text names only the error type.
        """
        message = EmailMessage()
        message["From"] = self._sender_
        message["To"] = address
        message["Subject"] = subject
        message.set_content(text)
        try:
            with smtplib.SMTP_SSL(self._host_, self._port_, timeout=self._timeout_) as server:
                server.login(self._sender_, self._password_)
                server.send_message(message)
        # `from None` drops the original error, whose text may carry the login
        except (smtplib.SMTPException, OSError) as error: raise RuntimeError(f"E-mail refused · {type(error).__name__}") from None

class TelegramAPI:
    """Sends text messages to Telegram chats through a bot."""

    def __init__(self, *, token: str, timeout: float = 15.0, limit: int = 4096) -> None:
        """
        Args:
            token: The bot token.
            timeout: Seconds to wait for the Bot API.
            limit: The longest message the API accepts; a longer text is cut and ends with an ellipsis.
        """
        self._token_ = token
        self._timeout_ = timeout
        self._limit_ = limit

    def send(self, chat: str, text: str) -> None:
        """
        Sends one message to one chat.

        Args:
            chat: The chat id; a group's starts with `-`.
            text: The message, cut to the limit.

        Raises:
            ThrottledError: The API answered 429; carries the wait it asked for (30 s when it named none).
            RuntimeError: The API was unreachable or refused; the text never carries the token.
        """
        body = text if len(text) <= self._limit_ else text[:self._limit_ - 1] + "…"
        # The token is part of the URL, so the original error, which quotes the URL, is dropped with `from None`
        try: response = requests.post(f"https://api.telegram.org/bot{self._token_}/sendMessage", json={"chat_id": chat, "text": body, "disable_web_page_preview": True}, timeout=self._timeout_)
        except requests.RequestException as error: raise RuntimeError(f"Telegram unreachable · {type(error).__name__}") from None
        try: payload = response.json()
        except ValueError: payload = {}
        if response.status_code == 429: raise ThrottledError(float(payload.get("parameters", {}).get("retry_after", 30)))
        if not payload.get("ok"): raise RuntimeError(f"Telegram refused · {response.status_code} · {payload.get('description', 'No description')}")

class PingAPI:
    """Tells an outside watchdog that the sender is alive by fetching its URL."""

    def __init__(self, *, url: str, timeout: float = 10.0) -> None:
        """
        Args:
            url: The watchdog's ping URL.
            timeout: Seconds to wait for it.
        """
        self._url_ = url
        self._timeout_ = timeout

    def ping(self) -> bool:
        """Returns whether the watchdog answered with a success status; never raises."""
        try: return requests.get(self._url_, timeout=self._timeout_).ok
        except requests.RequestException: return False