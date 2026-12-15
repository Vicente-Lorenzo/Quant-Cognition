"""Hosting hooks for V1 apps: where an app is served, whether a proxy strips its prefix, and who sent a request.

`HostingAPI` is the neutral default (local, arguments unchanged); `HubAPI` adapts an app to JupyterHub, reading only the
hub's own standard variables. A deployment's own URL rules and end-user lookup subclass these in its wiring package.
"""
import os
from typing import Callable

from Library.Logging import LoggingAPI
from Library.Utility.Typing import MISSING, Missing

class HostingAPI:
    """
    The local hosting: the app is served where its arguments say and no proxy strips its prefix.

    Args:
        stripped: Whether a proxy removes the app prefix before the request reaches the app, so Dash must route at `/`
            while the browser still requests under the prefix.
    """

    def __init__(self, stripped: bool = False) -> None:
        """Keeps the stripping mode; the class docstring describes the argument."""
        self._stripped_: bool = stripped

    @property
    def Stripped(self) -> bool:
        """Whether the proxy strips the app prefix before the request reaches the app."""
        return self._stripped_

    def requester(self) -> str:
        """Names the end user behind the current request; the local hosting knows none and gives `""`."""
        return ""

    def resolve(self, *, log: LoggingAPI, port: int, protocol: str | None, domain: str | None, anchor: str | None) -> tuple[str | None, str | None, str | None]:
        """
        Decides the protocol, domain and anchor the app is served at.

        Args:
            log: The app's logger, so the hosting's lines carry the app's identity.
            port: The port the app listens on.
            protocol: The app's protocol argument.
            domain: The app's domain argument.
            anchor: The app's anchor argument.

        Returns:
            `(protocol, domain, anchor)`, unchanged for the local hosting.
        """
        return protocol, domain, anchor

class HubAPI(HostingAPI):
    """
    The JupyterHub hosting, detected from the hub's own `JUPYTERHUB_SERVICE_PREFIX` and `JUPYTERHUB_SERVICE_NAME`.

    A hub **service** receives the full path, so it anchors at the service prefix and is not stripped; a **single-user
    server** is reached through its `/proxy/<port>/` route, which strips the prefix; anywhere else the app's arguments pass
    through unchanged. In both hub modes the hosting's own protocol and domain win over the app's.

    Args:
        protocol: The protocol the hub is reached with.
        domain: The domain the hub is reached at.
        requester: A callable naming the end user of the current request.
        stripped: Overrides the stripping the detected mode implies.
    """

    def __init__(self, protocol: str | Missing = MISSING, domain: str | Missing = MISSING, requester: Callable[[], str] | Missing = MISSING, stripped: bool | Missing = MISSING) -> None:
        """Keeps the hub settings; the hub mode itself is detected later, in `resolve`. The class docstring lists the arguments."""
        super().__init__(stripped=stripped if stripped is not MISSING else False)
        self._protocol_: str | Missing = protocol
        self._domain_: str | Missing = domain
        self._requester_: Callable[[], str] | Missing = requester
        # An explicit stripping is never overridden by the one the detected hub mode implies
        self._explicit_: bool = stripped is not MISSING

    def requester(self) -> str:
        """
        Names the end user behind the current request through the `requester` callable.

        Returns:
            The user, or `""` when no callable was given, when it returns nothing or when it raises: a lookup failure must
            never fail the request it describes.
        """
        if not self._requester_: return ""
        try: return self._requester_() or ""
        except Exception: return ""

    def resolve(self, *, log: LoggingAPI, port: int, protocol: str | None, domain: str | None, anchor: str | None) -> tuple[str | None, str | None, str | None]:
        """
        Detects the hub mode and decides the protocol, domain and anchor the app is served at.

        Args:
            log: The app's logger; the detected mode is logged at Info.
            port: The port the app listens on, part of a single-user server's proxy route.
            protocol: The app's protocol argument, used outside a hub or when the hosting has none.
            domain: The app's domain argument, used outside a hub or when the hosting has none.
            anchor: The app's anchor argument, used outside a hub.

        Returns:
            `(protocol, domain, anchor)`.
        """
        # The hub's own variables describe a fact of the platform, never a behavior choice
        prefix = os.environ.get("JUPYTERHUB_SERVICE_PREFIX", "")
        service = os.environ.get("JUPYTERHUB_SERVICE_NAME", "")
        if not prefix:
            log.info(lambda: "Init Hosting: Local")
            return protocol, domain, anchor
        protocol = self._protocol_ or protocol
        domain = self._domain_ or domain
        if service:
            log.info(lambda: f"Init Hosting: Hub Service ({prefix})")
            if not self._explicit_: self._stripped_ = False
            return protocol, domain, prefix
        anchor = f"{prefix.rstrip('/')}/proxy/{port}/"
        log.info(lambda: f"Init Hosting: Hub Server ({anchor})")
        if not self._explicit_: self._stripped_ = True
        return protocol, domain, anchor