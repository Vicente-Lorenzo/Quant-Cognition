import uuid
from datetime import timedelta
from typing import Union

from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Library.Notification.Channel import ChannelType, EmailAPI, TelegramAPI, ThrottledError
from Library.Notification.Message import Delivery, Severity, RecipientAPI, MessageAPI, DeliveryAPI
from Library.Utility.Datetime import utc_now

class NotificationAPI:

    def __init__(self, *, database: str = "Quant", expiry: float = 86_400.0) -> None:
        self._database_ = database
        self._expiry_ = timedelta(seconds=expiry)
        self._log_ = LoggingAPI(database)

    @staticmethod
    def channel() -> str:
        return "Notification"

    @staticmethod
    def migrate(db: PostgresDatabaseAPI) -> None:
        db.create(schema=MessageAPI.Schema)
        RecipientAPI(db=db, migrate=True)
        MessageAPI(db=db, migrate=True)
        DeliveryAPI(db=db, migrate=True)

    @staticmethod
    def _heading_(message: dict) -> str:
        severity = Severity.parse(message["Severity"])
        return message["Text"] if severity is Severity.Info else f"{severity.name} · {message['Text']}"

    @staticmethod
    def _subject_(message: dict) -> str:
        first = (message["Text"] or "").splitlines()[0] if message["Text"] else ""
        return f"{message['Severity']} · {message['Audience']} · {first[:80]}"

    @staticmethod
    def _targets_(message: dict, recipients: list[dict]) -> list[tuple[dict, ChannelType]]:
        targets, severity = [], Severity.parse(message["Severity"])
        for recipient in recipients:
            if recipient["Audience"] != message["Audience"]: continue
            if recipient.get("Chat"): targets.append((recipient, ChannelType.Telegram))
            threshold = Severity.parse(recipient.get("EmailFrom"))
            if recipient.get("Email") and threshold is not None and severity.value >= threshold.value: targets.append((recipient, ChannelType.Email))
        return targets

    def notify(self, audience: str, severity: Union[str, Severity], text: str, source: Union[str, None] = None) -> Union[str, None]:
        uid = uuid.uuid4().hex
        try:
            with PostgresDatabaseAPI.attach(database=self._database_) as db:
                MessageAPI(UID=uid, Audience=audience, Severity=Severity.parse(severity), Text=text, Source=source, CreatedAt=utc_now(), Status=Delivery.Pending, db=db).save(by="Notification")
                db.notify(channel=self.channel())
        except Exception as error:
            self._log_.warning(lambda error=error: f"Notification Message: Failed · {error}")
            return None
        self._log_.debug(lambda: f"Notification Message: Queued ({audience} · {Severity.parse(severity).name}) · {text}")
        return uid

    def _record_(self, db: PostgresDatabaseAPI, attempts: dict, message: str, recipient: str, channel: ChannelType, error: Union[str, None]) -> None:
        key = (message, recipient, channel.name)
        attempts[key] = attempts.get(key, 0) + 1
        DeliveryAPI(Message=message, Recipient=recipient, Channel=channel, Status=Delivery.Failed if error else Delivery.Sent, Attempts=attempts[key], SentAt=None if error else utc_now(), Error=error, db=db).save(by="Notification")

    def _telegram_(self, db: PostgresDatabaseAPI, telegram: Union[TelegramAPI, None], batches: dict, attempts: dict, sent: set) -> None:
        if telegram is None: return
        for chat, items in batches.items():
            text = "\n\n".join(self._heading_(message) for message, _ in items)
            try:
                telegram.send(chat, text)
                error = None
            except ThrottledError as throttled:
                self._log_.warning(lambda throttled=throttled: f"Notification Telegram: Throttled · {throttled.Wait:.0f}s")
                return
            except RuntimeError as failure: error = str(failure)
            for message, recipient in items:
                self._record_(db, attempts, message["UID"], recipient["UID"], ChannelType.Telegram, error)
                if error is None: sent.add((message["UID"], recipient["UID"], ChannelType.Telegram.name))
            if error: self._log_.warning(lambda error=error, chat=chat: f"Notification Telegram: Failed · {error}")

    def _email_(self, db: PostgresDatabaseAPI, email: Union[EmailAPI, None], letters: list, attempts: dict, sent: set) -> None:
        if email is None: return
        for message, recipient in letters:
            try:
                email.send(recipient["Email"], self._subject_(message), message["Text"])
                error = None
            except RuntimeError as failure: error = str(failure)
            self._record_(db, attempts, message["UID"], recipient["UID"], ChannelType.Email, error)
            if error is None: sent.add((message["UID"], recipient["UID"], ChannelType.Email.name))
            else: self._log_.warning(lambda error=error: f"Notification E-mail: Failed · {error}")

    def deliver(self, *, email: Union[EmailAPI, None], telegram: Union[TelegramAPI, None]) -> tuple[int, int]:
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            pending = '"Status" = :status:'
            messages = db.records(schema=MessageAPI.Schema, table=MessageAPI.Table, condition=pending, order='"CreatedAt" ASC', parameters={"status": Delivery.Pending.name})
            if not messages: return 0, 0
            recipients = db.records(schema=RecipientAPI.Schema, table=RecipientAPI.Table, condition='"Enabled" = TRUE')
            rows = db.records(schema=DeliveryAPI.Schema, table=DeliveryAPI.Table, condition=f'"Message" IN (SELECT "UID" FROM "{MessageAPI.Schema}"."{MessageAPI.Table}" WHERE {pending})', parameters={"status": Delivery.Pending.name})
            attempts = {(row["Message"], row["Recipient"], row["Channel"]): row["Attempts"] or 0 for row in rows}
            sent = {(row["Message"], row["Recipient"], row["Channel"]) for row in rows if row["Status"] == Delivery.Sent.name}
            targets = {message["UID"]: self._targets_(message, recipients) for message in messages}
            batches, letters = {}, []
            for message in messages:
                for recipient, channel in targets[message["UID"]]:
                    if (message["UID"], recipient["UID"], channel.name) in sent: continue
                    if channel is ChannelType.Telegram: batches.setdefault(recipient["Chat"], []).append((message, recipient))
                    else: letters.append((message, recipient))
            self._telegram_(db, telegram, batches, attempts, sent)
            self._email_(db, email, letters, attempts, sent)
            delivered, expired, unaddressed, now = 0, 0, 0, utc_now()
            for message in messages:
                if not targets[message["UID"]]: status, unaddressed = Delivery.Unaddressed, unaddressed + 1
                elif all((message["UID"], recipient["UID"], channel.name) in sent for recipient, channel in targets[message["UID"]]):
                    status, delivered = Delivery.Sent, delivered + 1
                elif now - message["CreatedAt"] > self._expiry_: status, expired = Delivery.Failed, expired + 1
                else: continue
                condition, parameters = db.where(UID=message["UID"])
                db.update(schema=MessageAPI.Schema, table=MessageAPI.Table, data={"Status": status.name, "SentAt": now if status is Delivery.Sent else None}, condition=condition, parameters=parameters)
            if expired: self._log_.warning(lambda: f"Notification Delivery: Expired · {expired} Messages")
            if unaddressed: self._log_.warning(lambda: f"Notification Delivery: Unaddressed · {unaddressed} Messages · No Enabled Recipient For Their Audience")
            return delivered, expired