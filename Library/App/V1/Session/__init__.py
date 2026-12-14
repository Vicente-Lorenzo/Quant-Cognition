"""Typed payloads of the browser stores: the base `StorageAPI`, then navigation requests, triggers, history and email drafts."""
from Library.App.V1.Session.Storage import StorageAPI
from Library.App.V1.Session.Routing import RoutingAPI
from Library.App.V1.Session.Trigger import TriggerAPI
from Library.App.V1.Session.Location import LocationAPI
from Library.App.V1.Session.Email import EmailAPI

__all__ = [
    "StorageAPI",
    "RoutingAPI",
    "TriggerAPI",
    "LocationAPI",
    "EmailAPI"
]