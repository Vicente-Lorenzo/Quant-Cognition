"""Notifications by e-mail and Telegram: a message is written once for an audience and a sender delivers it to every enabled recipient of that audience."""
from Library.Notification.Channel import ChannelType, ThrottledError, EmailAPI, TelegramAPI, PingAPI
from Library.Notification.Message import Severity, Delivery, RecipientAPI, MessageAPI, DeliveryAPI
from Library.Notification.Notification import NotificationAPI

__all__ = [
    "ChannelType",
    "ThrottledError",
    "EmailAPI",
    "TelegramAPI",
    "PingAPI",
    "Severity",
    "Delivery",
    "RecipientAPI",
    "MessageAPI",
    "DeliveryAPI",
    "NotificationAPI"
]