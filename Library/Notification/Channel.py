import smtplib
from email.message import EmailMessage

import requests

from Library.Utility.Enumeration import EnumerationAPI

class ChannelType(EnumerationAPI):

    Email = 0
    Telegram = 1

class ThrottledError(RuntimeError):

    def __init__(self, wait: float) -> None:
        super().__init__(f"Throttled for {wait:.0f}s")
        self.Wait = wait

class EmailAPI:

    def __init__(self, *, sender: str, password: str, host: str = "smtp.gmail.com", port: int = 465, timeout: float = 30.0) -> None:
        self._sender_ = sender
        self._password_ = password
        self._host_ = host
        self._port_ = port
        self._timeout_ = timeout

    def send(self, address: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"] = self._sender_
        message["To"] = address
        message["Subject"] = subject
        message.set_content(text)
        try:
            with smtplib.SMTP_SSL(self._host_, self._port_, timeout=self._timeout_) as server:
                server.login(self._sender_, self._password_)
                server.send_message(message)
        except (smtplib.SMTPException, OSError) as error: raise RuntimeError(f"E-mail refused · {type(error).__name__}") from None

class TelegramAPI:

    def __init__(self, *, token: str, timeout: float = 15.0, limit: int = 4096) -> None:
        self._token_ = token
        self._timeout_ = timeout
        self._limit_ = limit

    def send(self, chat: str, text: str) -> None:
        body = text if len(text) <= self._limit_ else text[:self._limit_ - 1] + "…"
        try: response = requests.post(f"https://api.telegram.org/bot{self._token_}/sendMessage", json={"chat_id": chat, "text": body, "disable_web_page_preview": True}, timeout=self._timeout_)
        except requests.RequestException as error: raise RuntimeError(f"Telegram unreachable · {type(error).__name__}") from None
        try: payload = response.json()
        except ValueError: payload = {}
        if response.status_code == 429: raise ThrottledError(float(payload.get("parameters", {}).get("retry_after", 30)))
        if not payload.get("ok"): raise RuntimeError(f"Telegram refused · {response.status_code} · {payload.get('description', 'No description')}")

class PingAPI:

    def __init__(self, *, url: str, timeout: float = 10.0) -> None:
        self._url_ = url
        self._timeout_ = timeout

    def ping(self) -> bool:
        try: return requests.get(self._url_, timeout=self._timeout_).ok
        except requests.RequestException: return False