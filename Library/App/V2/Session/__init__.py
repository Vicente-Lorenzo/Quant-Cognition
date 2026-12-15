"""Typed payloads of the V2 app's browser stores: `StateAPI` and its `RoutingAPI`, `TriggerAPI`, `LocationAPI` and `EmailAPI`."""
from Library.App.V2.Session.State import StateAPI
from Library.App.V2.Session.Routing import RoutingAPI
from Library.App.V2.Session.Trigger import TriggerAPI
from Library.App.V2.Session.Location import LocationAPI
from Library.App.V2.Session.Email import EmailAPI

__all__ = [
    "StateAPI",
    "RoutingAPI",
    "TriggerAPI",
    "LocationAPI",
    "EmailAPI"
]