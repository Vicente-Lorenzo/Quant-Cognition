"""The stored side of notifications, in the `Notification` schema: `RecipientAPI`, `MessageAPI` and `DeliveryAPI`, with `Severity` and `Delivery`.

A message is written once for an audience; a recipient belongs to an audience by name; a delivery records each attempt
to reach one recipient through one channel, so a message is sent once per recipient and channel, however often the
sender retries.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import ClassVar, Union

from Library.Database.Dataframe import pl
from Library.Database.Database import DatabaseAPI, PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Notification.Channel import ChannelType
from Library.Utility.Datetime import utc_now
from Library.Utility.Enumeration import EnumerationAPI

class Severity(EnumerationAPI):
    """How urgent a message is, in increasing order; a recipient takes e-mail from a chosen severity up."""

    Info = 0
    Warning = 1
    Critical = 2

class Delivery(EnumerationAPI):
    """The state of a message, or of one delivery of it."""

    Pending = 0
    Sent = 1
    Failed = 2
    # No enabled recipient takes the message's audience: nothing was sent, and the status says so instead of Sent
    Unaddressed = 3

@dataclass
class RecipientAPI(DatapointAPI):
    """
    Someone messages reach: by Telegram when a chat is set, by e-mail when an address and a lowest severity are set.

    Args:
        UID: The identifier.
        Name: The recipient's name.
        Audience: The audience the recipient belongs to; any name the senders share.
        Email: The e-mail address.
        Chat: The Telegram chat id.
        EmailFrom: The lowest severity sent by e-mail; none sends no e-mail.
        Enabled: Whether the recipient takes messages.
    """

    Schema: ClassVar[str] = "Notification"
    Table: ClassVar[str] = "Recipient"
    Enums: ClassVar[dict] = {"EmailFrom": Severity}

    # The columns that may stay empty; declarative only, no code reads it for this record
    Nullable: ClassVar[tuple] = ("Email", "Chat", "EmailFrom")

    UID: Union[str, None] = None
    Name: Union[str, None] = None
    Audience: Union[str, None] = None
    Email: Union[str, None] = None
    Chat: Union[str, None] = None
    EmailFrom: Union[str, Severity, None] = None
    Enabled: Union[bool, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Name: pl.String(),
            self.ID.Audience: pl.String(),
            self.ID.Email: pl.String(),
            self.ID.Chat: pl.String(),
            self.ID.EmailFrom: pl.String(),
            self.ID.Enabled: pl.Boolean(),
            **super().Structure
        }

@dataclass
class MessageAPI(DatapointAPI):
    """
    One message for an audience, pending until every channel that takes it has sent it.

    Args:
        UID: The identifier.
        Audience: The audience it is for.
        Severity: How urgent it is.
        Text: The message; its first line is the e-mail subject.
        Source: What wrote it, such as a run's identifier.
        CreatedAt: When it was written, in UTC.
        Status: `Pending`, then `Sent`, `Failed` (expired unsent) or `Unaddressed` (no enabled recipient takes it).
        SentAt: When its last delivery succeeded, in UTC.
    """

    Schema: ClassVar[str] = "Notification"
    Table: ClassVar[str] = "Message"
    Enums: ClassVar[dict] = {"Severity": Severity, "Status": Delivery}

    # The columns that may stay empty; declarative only, no code reads it for this record
    Nullable: ClassVar[tuple] = ("Source", "SentAt")

    UID: Union[str, None] = None
    Audience: Union[str, None] = None
    Severity: Union[str, Severity, None] = None
    Text: Union[str, None] = None
    Source: Union[str, None] = None
    CreatedAt: Union[datetime, None] = None
    Status: Union[str, Delivery, None] = None
    SentAt: Union[datetime, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Audience: pl.String(),
            self.ID.Severity: pl.String(),
            self.ID.Text: pl.String(),
            self.ID.Source: pl.String(),
            self.ID.CreatedAt: pl.Datetime(),
            self.ID.Status: pl.String(),
            self.ID.SentAt: pl.Datetime(),
            **super().Structure
        }

    @classmethod
    def prune(cls, db: DatabaseAPI, days: int) -> int:
        """
        Deletes the sent and unaddressed messages created before the horizon, their deliveries with them (`ON DELETE CASCADE`).

        A pending or failed message stays, so nothing unsent disappears unseen.

        Args:
            db: An open database handle.
            days: The horizon in days; zero or less deletes nothing.

        Returns:
            The number of messages deleted.
        """
        if days <= 0: return 0
        target = db.clone(schema=cls.Schema, table=cls.Table)
        # Stamps are naive UTC, so the horizon is too
        target.remove(condition='"CreatedAt" < :horizon: AND "Status" IN (:sent:, :unaddressed:)', parameters={"horizon": utc_now() - timedelta(days=days), "sent": Delivery.Sent.name, "unaddressed": Delivery.Unaddressed.name})
        target.commit()
        return target.rowcount

@dataclass
class DeliveryAPI(DatapointAPI):
    """
    The attempts to bring one message to one recipient through one channel; the three together are its key.

    Args:
        Message: The message's identifier.
        Recipient: The recipient's identifier.
        Channel: The channel.
        Status: `Sent` or `Failed`, after the latest attempt.
        Attempts: How many attempts were made.
        SentAt: When it was sent, in UTC.
        Error: The latest failure, without credentials.
    """

    Schema: ClassVar[str] = "Notification"
    Table: ClassVar[str] = "Delivery"
    Enums: ClassVar[dict] = {"Channel": ChannelType, "Status": Delivery}

    # The columns that may stay empty; declarative only, no code reads it for this record
    Nullable: ClassVar[tuple] = ("SentAt", "Error")

    Message: Union[str, None] = None
    Recipient: Union[str, None] = None
    Channel: Union[str, ChannelType, None] = None
    Status: Union[str, Delivery, None] = None
    Attempts: Union[int, None] = None
    SentAt: Union[datetime, None] = None
    Error: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.Message: ForeignKey(pl.String, reference=MessageAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Recipient: ForeignKey(pl.String, reference=RecipientAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Channel: PrimaryKey(pl.String),
            self.ID.Status: pl.String(),
            self.ID.Attempts: pl.Int64(),
            self.ID.SentAt: pl.Datetime(),
            self.ID.Error: pl.String(),
            **super().Structure
        }