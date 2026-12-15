"""Entry point: the notification service, which delivers the queued messages by e-mail and Telegram and pings the external watchdog."""
import sys
import time
import argparse
from pathlib import Path
from typing import Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification import EmailAPI, TelegramAPI, PingAPI, NotificationAPI
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI

class NotificationServiceAPI(DataServiceAPI):
    """Delivers the notification queue and keeps the watchdog beat.

    It wakes on the database's notify channel when the connection allows, and polls every `cycle` seconds otherwise.
    """

    def __init__(self, *, database: str = "Quant", vault: Union[str, Missing] = MISSING, cycle: float = 15.0, beat: float = 60.0, credential: str = "Notification") -> None:
        """
        Args:
            database: The database holding the queue.
            vault: The database holding the vault; the same as `database` when missing.
            cycle: Seconds between two deliveries when nothing wakes the service.
            beat: Seconds between two watchdog pings.
            credential: The name under which the channels' credentials are stored in the vault.
        """
        super().__init__(database=database, vault=vault)
        self._cycle_ = cycle
        self._beat_ = beat
        self._name_ = credential
        self._notification_ = NotificationAPI(database=database)

    def _secret_(self, service: str) -> Union[dict, None]:
        """Resolves a channel's credential from the vault.

        Args:
            service: The vault service, such as `Telegram`.

        Returns:
            The credential values, or None when it cannot be resolved (logged as a warning).
        """
        try: return self._vault_.resolve(service=service, name=self._name_, by=self._vault_.administrator())
        except Exception as error:
            self._log_.warning(lambda error=error, service=service: f"Notification Credential: Failed ({service}) · {error}")
            return None

    def _listen_(self) -> Union[PostgresDatabaseAPI, None]:
        """Opens a connection listening on the notification channel.

        Returns:
            The connection, or None when it cannot be opened (logged; the caller polls instead).
        """
        try:
            listener = PostgresDatabaseAPI(database=self._database_)
            listener.connect()
            listener.listen(channel=NotificationAPI.channel())
            return listener
        except Exception as error:
            self._log_.warning(lambda error=error: f"Notification Listen: Failed · {error} · Polling every {self._cycle_:.0f}s")
            return None

    def _wait_(self, listener: Union[PostgresDatabaseAPI, None]) -> Union[PostgresDatabaseAPI, None]:
        """Waits until a notification arrives or `cycle` seconds pass.

        Args:
            listener: The listening connection, or None when there is none.

        Returns:
            The connection to use next: the same one, or None after a failure or when there was none and a new one could not be opened.
        """
        if listener is None:
            self.stopped(self._cycle_)
            return self._listen_()
        try:
            listener.wait(timeout=self._cycle_)
            return listener
        except Exception:
            try: listener.disconnect()
            except Exception: pass
            return None

    def _channels_(self) -> tuple:
        """Builds the delivery channels whose credentials are stored.

        Returns:
            The e-mail, Telegram and watchdog channels; None for each one without credentials.
        """
        google, telegram, healthchecks = self._secret_("Google"), self._secret_("Telegram"), self._secret_("Healthchecks")
        email = EmailAPI(sender=google["Identifier"], password=google["Secret"]) if google and google.get("Identifier") and google.get("Secret") else None
        bot = TelegramAPI(token=telegram["Secret"]) if telegram and telegram.get("Secret") else None
        ping = PingAPI(url=healthchecks["Secret"]) if healthchecks and healthchecks.get("Secret") else None
        return email, bot, ping

    def work(self) -> None:
        """Delivers the queue and beats the watchdog until stopped, logging the watchdog's reachability transitions."""
        with PostgresDatabaseAPI(database=self._database_) as db: NotificationAPI.migrate(db)
        email, telegram, ping = self._channels_()
        self.ready(f"E-mail {'On' if email else 'Off'} · Telegram {'On' if telegram else 'Off'} · Watchdog {'On' if ping else 'Off'}")
        # The first beat is due at once: `beaten` starts at -inf; `alive` assumes the watchdog reachable so only a change is logged
        beaten, alive, listener = float("-inf"), True, self._listen_()
        while True:
            clock = time.monotonic()
            try:
                delivered, expired = self._notification_.deliver(email=email, telegram=telegram)
                if delivered: self._log_.debug(lambda delivered=delivered: f"Notification Delivery: Sent · {delivered} Messages")
            except Exception as error:
                if self.stopped(): break
                self._log_.warning(lambda error=error: f"Notification Delivery: Failed · {error}")
            if ping is not None and clock - beaten >= self._beat_:
                beaten, beat = clock, ping.ping()
                if beat != alive: self._log_.info(lambda beat=beat: f"Notification Watchdog: {'[Unreachable] → (Ping Answered) → [Reachable]' if beat else '[Reachable] → (Ping Failed) → [Unreachable]'}")
                alive = beat
            if self.stopped(): break
            # Sleeps on the notify channel, so a new message is delivered at once instead of after `cycle` seconds
            listener = self._wait_(listener)
            if self.stopped(): break
        if listener is not None: listener.disconnect()

def main() -> int:
    """Runs the notification service.

    Returns:
        The exit code of the service.
    """
    parser = argparse.ArgumentParser(prog="Notification")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log: return NotificationServiceAPI(database=args.database).serve()

if __name__ == "__main__":
    raise SystemExit(main())