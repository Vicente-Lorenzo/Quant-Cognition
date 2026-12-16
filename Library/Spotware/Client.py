"""The wire client of the Open API: a TLS connection with paced send lanes, heartbeats and request-response matching.

`ProtocolAPI` frames the messages, answers heartbeats and spaces the sends; `ClientAPI` keeps the connection alive,
matches each reply to its request by message id and reports connections, disconnections and messages to its owner.
"""
import time
import certifi

from pathlib import Path
from collections import deque
from functools import lru_cache
from typing import Callable, Union
from twisted.internet import defer, reactor, ssl, task
from twisted.internet.protocol import ClientFactory
from twisted.protocols.basic import Int32StringReceiver
from twisted.application.internet import ClientService
from twisted.internet.endpoints import SSL4ClientEndpoint

from Library.Spotware import Messages
from Library.Spotware.Messages import HEARTBEAT_EVENT, PROTO_OA_CASH_FLOW_HISTORY_LIST_REQ, PROTO_OA_DEAL_LIST_REQ, PROTO_OA_GET_TICKDATA_REQ, PROTO_OA_GET_TRENDBARS_REQ, PROTO_OA_ORDER_LIST_REQ, ProtoHeartbeatEvent, ProtoMessage
from Library.Utility.IO import read_text
from Library.Utility.Math import EPSILON
from Library.Utility.Typing import MISSING, Missing

class ProtocolAPI(Int32StringReceiver):
    """One connection: length-prefixed protobuf frames, each send spaced by its lane's rate.

    There are two lanes (historical requests and everything else), each with a queue and the send times of the last second.
    """

    MAX_LENGTH = 15_000_000

    def connectionMade(self) -> None:
        """Starts the heartbeat check and reports the connection to the client."""
        self._lanes_ = {True: (deque(), deque()), False: (deque(), deque())}
        self._drain_call_, self._sent_ = None, time.monotonic()
        self._pulse_ = task.LoopingCall(self._beat_)
        self._pulse_.start(1, now=False)
        self.factory.client._connected_(self)

    def connectionLost(self, reason) -> None:
        """Stops the drain and the heartbeat check and reports the loss to the client.

        Args:
            reason: Why the connection ended.
        """
        if self._drain_call_ is not None and self._drain_call_.active(): self._drain_call_.cancel()
        if self._pulse_.running: self._pulse_.stop()
        self._drain_call_ = None
        self.factory.client._disconnected_(reason)

    def _write_(self, data: bytes) -> None:
        """Sends a frame and records when.

        Args:
            data: The serialized message.
        """
        self.sendString(data)
        self._sent_ = time.monotonic()

    def _beat_(self) -> None:
        """Sends a heartbeat when nothing was sent for 20 seconds."""
        if time.monotonic() - self._sent_ > 20: self.heartbeat()

    def _drain_(self) -> None:
        """Sends the queued messages that each lane's rate allows and schedules itself for the next one.

        A send is allowed when fewer than `rate` went out in the last second and the last one is at least `1/rate` ago;
        the server counts spacing, not the total per second.
        """
        if self._drain_call_ is not None and self._drain_call_.active(): self._drain_call_.cancel()
        self._drain_call_, now, wait = None, time.monotonic(), None
        for historical, (queue, window) in self._lanes_.items():
            rate = self.factory.client.rate(historical)
            while window and now - window[0] >= 1: window.popleft()
            while queue and len(window) < rate and (not window or now - window[-1] >= 1 / rate - EPSILON):
                canceled, data = queue.popleft()
                if canceled is not None and canceled(): continue
                self._write_(data)
                window.append(now)
            if queue:
                ready = max(window[-1] + 1 / rate, window[0] + 1 if len(window) >= rate else 0)
                wait = ready - now if wait is None else min(wait, ready - now)
        if wait is not None: self._drain_call_ = reactor.callLater(max(wait, 0.001), self._drain_)

    def heartbeat(self) -> None:
        """Sends a heartbeat event."""
        self._write_(ProtoMessage(payload=ProtoHeartbeatEvent().SerializeToString(), payloadType=HEARTBEAT_EVENT).SerializeToString())

    def send(self, message, key: Union[str, None] = None, canceled: Union[Callable, None] = None) -> None:
        """Queues a message on its lane and drains.

        Args:
            message: The request.
            key: The message id its reply carries.
            canceled: Called before the send; when it returns true the message is dropped.
        """
        data = ProtoMessage(payload=message.SerializeToString(), clientMsgId=key, payloadType=message.payloadType).SerializeToString()
        self._lanes_[ClientAPI.historical(message.payloadType)][0].append((canceled, data))
        self._drain_()

    def stringReceived(self, data: bytes) -> None:
        """Reads a frame, answers a heartbeat with one and passes the message to the client.

        Args:
            data: The serialized message.
        """
        message = ProtoMessage.FromString(data)
        if message.payloadType == HEARTBEAT_EVENT: self.heartbeat()
        self.factory.client._received_(message)

class ClientAPI(ClientService):
    """A reconnecting connection to the Open API with request-response matching.

    Requests are sent through `send`, which returns a deferred fired by the reply with the same message id.
    A silent server for longer than `silence` seconds drops the connection and the service reconnects.
    """

    def __init__(self, host: str, port: int, *,
                 connected: Union[Callable, Missing] = MISSING,
                 disconnected: Union[Callable, Missing] = MISSING,
                 received: Union[Callable, Missing] = MISSING,
                 rate: int = 45,
                 historical: int = 4,
                 silence: float = 75.0) -> None:
        """Builds the client; the service starts with `startService`.

        Args:
            host: The server's host name.
            port: The server's port.
            connected: Called with the client when a connection is made.
            disconnected: Called with the client and the reason when it is lost.
            received: Called with the client and every message received.
            rate: The sends a second of the general lane.
            historical: The sends a second of the historical lane.
            silence: The seconds without anything from the server after which the connection is dropped.
        """
        factory = ClientFactory.forProtocol(ProtocolAPI)
        factory.client = self
        super().__init__(SSL4ClientEndpoint(reactor, host, port, self.options(host)), factory)
        self._on_connected_, self._on_disconnected_, self._on_received_ = connected, disconnected, received
        self._rate_, self._historical_, self._silence_ = rate, historical, silence
        self._protocol_, self._watch_, self._heard_ = None, None, time.monotonic()
        self._pending_: dict = {}
        self.Connected: bool = False

    def _connected_(self, protocol) -> None:
        """Records the connection, starts the silence check and reports it.

        Args:
            protocol: The new connection.
        """
        self._protocol_, self._heard_, self.Connected = protocol, time.monotonic(), True
        self._watch_ = task.LoopingCall(self._check_)
        self._watch_.start(self._silence_ / 5, now=False)
        if self._on_connected_ is not MISSING: self._on_connected_(self)

    def _disconnected_(self, reason) -> None:
        """Forgets the connection, reports the loss and fails the requests still in flight.

        Args:
            reason: Why the connection ended.
        """
        pending = list(self._pending_.values())
        if self._watch_ is not None and self._watch_.running: self._watch_.stop()
        self._protocol_, self._watch_, self.Connected = None, None, False
        self._pending_.clear()
        if self._on_disconnected_ is not MISSING: self._on_disconnected_(self, reason)
        for deferred in pending:
            if not deferred.called: deferred.errback(ConnectionError("Request Operation: Failed · Connection lost in flight"))

    def _received_(self, message) -> None:
        """Records that the server spoke, reports the message and fires the request it answers.

        Args:
            message: The message received.
        """
        self._heard_ = time.monotonic()
        if self._on_received_ is not MISSING: self._on_received_(self, message)
        deferred = self._pending_.pop(message.clientMsgId, None)
        if deferred is not None: deferred.callback(message)

    def heard(self) -> float:
        """Returns the seconds since the server last sent anything, heartbeats included."""
        return time.monotonic() - self._heard_

    def _check_(self) -> None:
        """Drops the connection when the server has been silent too long."""
        if self.heard() > self._silence_: self.drop()

    def _forget_(self, failure, key: str):
        """Removes a failed request from the pending ones.

        Args:
            failure: The failure, passed on.
            key: The request's message id.

        Returns:
            The failure.
        """
        self._pending_.pop(key, None)
        return failure

    def _cancel_(self, deferred) -> None:
        """Removes a cancelled request from the pending ones.

        Args:
            deferred: The request's deferred.
        """
        self._pending_.pop(str(id(deferred)), None)

    @staticmethod
    @lru_cache(maxsize=1)
    def _trust_():
        """Gives the TLS trust root: the certifi certificate bundle, loaded once."""
        blocks = read_text(Path(certifi.where()), encoding="ascii", safe=False).split("-----END CERTIFICATE-----")
        return ssl.trustRootFromCertificates([ssl.Certificate.loadPEM(block + "-----END CERTIFICATE-----") for block in blocks if "-----BEGIN CERTIFICATE-----" in block])

    @staticmethod
    @lru_cache(maxsize=1)
    def _kinds_() -> tuple[dict, dict]:
        """Maps the message classes that carry a payload type.

        Returns:
            The classes by name and by payload type number.
        """
        kinds = [kind for name, kind in vars(Messages).items() if name.startswith("Proto") and isinstance(kind, type) and "payloadType" in kind.DESCRIPTOR.fields_by_name]
        return {kind.__name__: kind for kind in kinds}, {kind().payloadType: kind for kind in kinds}

    @classmethod
    def message(cls, name: str, **fields):
        """Builds a message by class name.

        Args:
            name: The message class, such as `ProtoOANewOrderReq`.
            **fields: The message's fields.

        Returns:
            The message.
        """
        return cls._kinds_()[0][name](**fields)

    @classmethod
    def payload(cls, message):
        """Decodes the payload of a wrapper message into its own class.

        Args:
            message: The `ProtoMessage` received.

        Returns:
            The payload message.
        """
        return cls._kinds_()[1][message.payloadType].FromString(message.payload)

    @staticmethod
    def historical(payload: int) -> bool:
        """Tells whether a payload type travels the historical lane: trendbars, ticks, deals, orders and cash flow listings.

        Args:
            payload: The payload type number.
        """
        return payload in (PROTO_OA_GET_TRENDBARS_REQ, PROTO_OA_GET_TICKDATA_REQ, PROTO_OA_DEAL_LIST_REQ, PROTO_OA_ORDER_LIST_REQ, PROTO_OA_CASH_FLOW_HISTORY_LIST_REQ)

    @classmethod
    def options(cls, host: str):
        """Gives the TLS options for a host, verified against the trust root.

        Args:
            host: The server's host name.
        """
        return ssl.optionsForClientTLS(host, trustRoot=cls._trust_())

    def rate(self, historical: bool) -> int:
        """Gives the sends a second of a lane.

        Args:
            historical: Whether the historical lane.
        """
        return self._historical_ if historical else self._rate_

    def startService(self) -> None:
        """Starts the service unless it is running."""
        if not self.running: super().startService()

    def drop(self) -> None:
        """Aborts the connection; the service then reconnects."""
        if self._protocol_ is not None and self._protocol_.transport is not None: self._protocol_.transport.abortConnection()

    def send(self, message, timeout: float = 5):
        """Sends a request and waits for its reply.

        Args:
            message: The request.
            timeout: The seconds to wait for the reply.

        Returns:
            A deferred that fires with the reply message; it fails with a timeout, with `ConnectionError` if the connection is lost in flight, or with the connection failure.
        """
        deferred = defer.Deferred(self._cancel_)
        key = str(id(deferred))
        self._pending_[key] = deferred
        deferred.addErrback(self._forget_, key)
        deferred.addTimeout(timeout, reactor)
        self.whenConnected(failAfterFailures=1).addCallbacks(lambda protocol: protocol.send(message, key, lambda: key not in self._pending_), lambda failure: None if deferred.called else deferred.errback(failure))
        return deferred