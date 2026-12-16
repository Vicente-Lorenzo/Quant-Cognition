"""`RemoteAPI`: a service that runs locally or forwards every call to a `serve()` peer over ZeroMQ.

The client sends a JSON envelope per call over REQ/REP and reads streams over PUB/SUB; the server side filters
peers by address and checks a shared token. The token travels in clear (no CURVE), so a server binds to loopback
unless told otherwise.
"""
import hmac
import json
import threading
from typing import Callable

from Library.Utility.Service import ServiceAPI
from Library.Utility.Profiler import Timer
from Library.Utility.Typing import MISSING, Missing

class RemoteAPI(ServiceAPI):
    """
    A service reachable in process or through a ZeroMQ server; subclasses implement `_dispatch_` and `_publish_`.

    Given a `host`, the instance is a client: `connect()` opens a REQ socket and pings the server, and every call
    becomes an envelope `{"call", "args", "kwargs", "token"}` answered by a JSON header frame plus a payload frame.
    Without a host it is local and `serve()` exposes it. A stream request carries a `stream` key; the server
    answers with the port of a fresh XPUB socket that a background thread feeds from `_publish_`.
    """

    # Seconds the client waits for the connection ping and the server waits for a stream's first subscriber
    _PING_: int = 5

    def __init__(self,
                 api: ServiceAPI | Missing = MISSING, *,
                 host: str | Missing = MISSING,
                 port: int | Missing = MISSING,
                 token: str | Missing = MISSING,
                 timeout: int | Missing = MISSING,
                 **kwargs) -> None:
        """
        Args:
            api: The instance owning the connection, as for `ServiceAPI`.
            host: The server host; given, every call goes to the server, omitted, the instance runs locally.
            port: The server's request port.
            token: The shared secret sent with every envelope; omitted, none is sent.
            timeout: Seconds a call waits for a reply or a stream update; omitted, it waits forever.
            **kwargs: Forwarded to `ServiceAPI`.
        """
        super().__init__(api, **kwargs)
        self._host_: str | Missing = host
        self._port_: int | Missing = port
        self._token_: str | Missing = token
        self._timeout_: int | Missing = timeout
        self._socket_ = None
        self._connected_: bool = False

    def remote(self) -> bool:
        """Returns whether calls are forwarded to a server, that is whether a host was given."""
        return self._host_ is not MISSING

    def connected(self) -> bool:
        """Returns whether `connect()` succeeded and no disconnection followed."""
        return self._connected_

    def _connect_(self, **kwargs) -> None:
        """
        Opens the REQ socket and pings the server when remote; a local instance only marks itself connected.

        The ping waits `_PING_` seconds, so an absent server fails fast; the call timeout applies afterwards.

        Args:
            **kwargs: Accepted for the `ServiceAPI` contract; unused.

        Raises:
            ConnectionError: The server did not answer the ping in time.
            RuntimeError: The server answered the ping with an error (a refused peer or token).
        """
        if self.remote():
            # Imported lazily, so a local instance never needs ZeroMQ installed
            import zmq
            self._socket_ = zmq.Context.instance().socket(zmq.REQ)
            # No linger: closing never blocks on unsent messages to a dead server
            self._socket_.setsockopt(zmq.LINGER, 0)
            self._socket_.setsockopt(zmq.RCVTIMEO, self._PING_ * 1000)
            self._socket_.connect(f"tcp://{self._host_}:{self._port_}")
            try:
                self._socket_.send(json.dumps(self._envelope_("ping", (), {})).encode())
                header = json.loads(self._socket_.recv_multipart()[0])
                if header["status"] != "ok": raise RuntimeError(header["error"])
            except zmq.Again:
                self._disconnect_()
                raise ConnectionError(f"Server Unreachable (tcp://{self._host_}:{self._port_})") from None
            except Exception:
                self._disconnect_()
                raise
            # -1 is ZeroMQ's "wait forever" when no call timeout was given
            self._socket_.setsockopt(zmq.RCVTIMEO, self._timeout_ * 1000 if self._timeout_ is not MISSING else -1)
            self._log_.info(lambda: f"Remote Operation: Targeting (tcp://{self._host_}:{self._port_})")
        self._connected_ = True

    def disconnected(self) -> bool:
        """Returns whether the instance is not connected."""
        return not self._connected_

    def _disconnect_(self) -> None:
        """Closes the REQ socket, if any, and marks the instance disconnected."""
        if self._socket_ is not None:
            self._socket_.close()
            self._socket_ = None
        self._connected_ = False

    @staticmethod
    def _address_() -> str:
        """Returns this host's primary IPv4 address, for the listening log line; `0.0.0.0` when it cannot be resolved."""
        import socket
        try: return socket.gethostbyname(socket.gethostname())
        except OSError: return "0.0.0.0"

    @staticmethod
    def _peer_(request) -> str | None:
        """
        Returns the sender's address of a received ZeroMQ frame.

        Args:
            request: The frame received with `copy=False`.

        Returns:
            The `Peer-Address` metadata, or None when the transport does not provide it.
        """
        try: return request.get("Peer-Address")
        except Exception: return None

    @staticmethod
    def _filter_(peer: str | None, whitelist: list[str] | Missing, blacklist: list[str] | Missing) -> None:
        """Refuses a peer outside the whitelist or on the blacklist; an unknown peer (`None`) is never whitelisted.

        Raises:
            PermissionError: The peer is refused.
        """
        if whitelist is not MISSING and peer not in whitelist: raise PermissionError("Address Not Whitelisted")
        if blacklist is not MISSING and peer in blacklist: raise PermissionError("Address Blacklisted")

    @staticmethod
    def _authorize_(envelope: dict, token: str | Missing) -> None:
        """Checks the envelope's token against the server's in constant time; a `MISSING` server token checks nothing.

        Comparing bytes keeps `compare_digest` usable for a non-ASCII token.

        Raises:
            PermissionError: The token is wrong or missing.
        """
        if token is not MISSING and not hmac.compare_digest(str(envelope.get("token") or "").encode(), str(token).encode()): raise PermissionError("Invalid Token")

    @staticmethod
    def _reply_(socket, header: dict, payload: bytes = b"") -> None:
        """Sends the two-frame reply every request gets: the JSON header, then the payload (empty for errors and pings)."""
        socket.send_multipart([json.dumps(header).encode(), payload])

    @staticmethod
    def _unsubscribed_(publisher) -> bool:
        """
        Drains the pending subscription messages of an XPUB socket without blocking.

        Returns:
            Whether any of them was an unsubscribe (a message whose first byte is 0).
        """
        unsubscribed = False
        while publisher.poll(0):
            if publisher.recv()[:1] == b"\x00": unsubscribed = True
        return unsubscribed

    def _envelope_(self, name: str, args: tuple, kwargs: dict) -> dict:
        """Builds the request envelope for one call, carrying the token or None when no token was given."""
        return {"call": name, "args": args, "kwargs": kwargs, "token": None if self._token_ is MISSING else self._token_}

    def _dispatch_(self, name: str, args: list, kwargs: dict) -> bytes:
        """
        Runs one named call on the server side; the subclass seam for request/reply calls.

        Args:
            name: The call name from the envelope.
            args: The positional arguments, as decoded from JSON.
            kwargs: The keyword arguments, as decoded from JSON.

        Returns:
            The reply payload.

        Raises:
            NotImplementedError: The subclass does not implement it.
        """
        raise NotImplementedError(f"{self.__class__.__name__}._dispatch_() is not implemented")

    def _publish_(self, name: str, args: list, kwargs: dict):
        """
        Starts one named stream on the server side; the subclass seam for streamed calls.

        Args:
            name: The call name from the envelope.
            args: The positional arguments, as decoded from JSON.
            kwargs: The keyword arguments, as decoded from JSON.

        Returns:
            A generator of byte payloads; it is closed when the stream ends.

        Raises:
            NotImplementedError: The subclass does not implement it.
        """
        raise NotImplementedError(f"{self.__class__.__name__}._publish_() is not implemented")

    def _exchange_(self, envelope: dict) -> tuple[dict, list]:
        """
        Sends one envelope and reads its reply.

        Any transport failure disconnects, since a REQ socket that missed its reply cannot send again.

        Args:
            envelope: The request; values JSON cannot encode are sent as their `str`.

        Returns:
            The decoded header and all reply frames.

        Raises:
            TimeoutError: No reply arrived within the call timeout.
            RuntimeError: The server answered with an error.
        """
        import zmq
        request = json.dumps(envelope, default=str).encode()
        try:
            self._socket_.send(request)
            frames = self._socket_.recv_multipart()
        except zmq.Again:
            self.disconnect()
            raise TimeoutError(f"No reply within {self._timeout_} seconds (tcp://{self._host_}:{self._port_})") from None
        except Exception:
            self.disconnect()
            raise
        header = json.loads(frames[0])
        if header["status"] != "ok": raise RuntimeError(header["error"])
        return header, frames

    def _request_(self, name: str, *args, **kwargs) -> bytes:
        """Forwards one call to the server and returns its payload frame."""
        _, frames = self._exchange_(self._envelope_(name, args, kwargs))
        return frames[1]

    def _listen_(self, name: str, *args, callback: Callable, limit: int | Missing = MISSING, **kwargs) -> None:
        """
        Requests a stream from the server and hands every update to a callback until the limit is reached.

        Args:
            name: The call name.
            *args: The call's positional arguments.
            callback: Called with each update's bytes.
            limit: Updates to receive; omitted, the stream runs until the server ends it or a timeout.
            **kwargs: The call's keyword arguments.

        Raises:
            TimeoutError: No update arrived within the call timeout.
        """
        import zmq
        envelope = self._envelope_(name, args, kwargs)
        # The `stream` key marks a streamed call; None means unlimited on the server side
        envelope["stream"] = None if limit is MISSING else limit
        header, _ = self._exchange_(envelope)
        subscriber = zmq.Context.instance().socket(zmq.SUB)
        subscriber.setsockopt(zmq.LINGER, 0)
        if self._timeout_ is not MISSING: subscriber.setsockopt(zmq.RCVTIMEO, self._timeout_ * 1000)
        subscriber.connect(f"tcp://{self._host_}:{header['port']}")
        # Subscribing to everything also sends the subscription the server's XPUB waits for before it publishes
        subscriber.setsockopt(zmq.SUBSCRIBE, b"")
        try:
            count = 0
            while limit is MISSING or count < limit:
                callback(subscriber.recv())
                count += 1
        except zmq.Again:
            raise TimeoutError(f"No update within {self._timeout_} seconds (tcp://{self._host_}:{header['port']})") from None
        finally:
            subscriber.close()

    def _broadcast_(self, publisher, envelope: dict) -> None:
        """
        Feeds one stream to its subscriber; runs on a daemon thread per stream and owns both the source and the socket.

        The first update is sent only after the subscriber's subscription arrives, so no update is lost to ZeroMQ's
        slow-joiner drop; a subscriber that leaves stops the stream early. Failures are logged, never raised.

        Args:
            publisher: The XPUB socket bound for this stream.
            envelope: The request, whose `stream` value is the update limit (None for unlimited).
        """
        source = None
        limit = envelope["stream"]
        # The source is built inside the guard, so a stream that fails to start is logged and its socket still closed
        try:
            source = self._publish_(envelope["call"], envelope["args"], envelope["kwargs"])
            if publisher.poll(self._PING_ * 1000) == 0:
                self._log_.warning(lambda: "Stream Operation: Aborted · No Subscriber Arrived")
                return
            # Consume the subscription message itself, so the loop below only sees later (un)subscriptions
            publisher.recv()
            count = 0
            for payload in source:
                if self._unsubscribed_(publisher):
                    self._log_.debug(lambda: f"Stream Operation: Unsubscribed ({count} Updates)")
                    return
                publisher.send(payload)
                count += 1
                if limit is not None and count >= limit: break
            self._log_.debug(lambda: f"Stream Operation: Completed ({count} Updates)")
        except Exception as e:
            self._log_.failure(lambda e=e: f"Stream Operation: Failed · {e}")
        finally:
            if source is not None: source.close()
            publisher.close()

    def serve(self,
              port: int,
              token: str | Missing = MISSING,
              whitelist: list[str] | Missing = MISSING,
              blacklist: list[str] | Missing = MISSING,
              bind: str = "127.0.0.1") -> None:
        """Serves calls from remote clients until interrupted.

        Every request gets exactly one reply, errors included, since a REP socket cannot receive again before it
        answers. A ping answers at once, a stream request answers with the port of its XPUB socket and a plain call
        answers with `_dispatch_`'s payload.

        Args:
            port: The request port.
            token: The shared secret every envelope must carry; `MISSING` accepts any.
            whitelist: The only peer addresses served; `MISSING` serves any.
            blacklist: Peer addresses refused.
            bind: The interface the request and stream sockets bind; loopback unless widened (`0.0.0.0` or `*` for all).

        Raises:
            RuntimeError: The interface is itself remote.
        """
        if self.remote(): raise RuntimeError("Serving requires a local interface")
        import zmq
        self.connect()
        socket = zmq.Context.instance().socket(zmq.REP)
        socket.bind(f"tcp://{bind}:{port}")
        self._log_.info(lambda: f"Serve Operation: Listening (tcp://{self._address_() if bind in ('*', '0.0.0.0') else bind}:{port})")
        try:
            while True:
                # Received without copying, so the frame keeps its metadata and the peer address can be read
                request = socket.recv(copy=False)
                peer = self._peer_(request)
                timer = Timer().start()
                try:
                    # The peer is filtered before the envelope is even decoded
                    self._filter_(peer, whitelist, blacklist)
                    envelope = json.loads(bytes(request.buffer))
                    self._authorize_(envelope, token)
                    if envelope["call"] == "ping":
                        timer.stop()
                        self._reply_(socket, {"status": "ok"})
                        self._log_.debug(lambda: f"Serve Operation: Answered ping ({timer.result()} · {peer})")
                    elif "stream" in envelope:
                        # One XPUB socket on a random port per stream, so streams never mix and the request loop stays free
                        publisher = zmq.Context.instance().socket(zmq.XPUB)
                        stream = publisher.bind_to_random_port(f"tcp://{bind}")
                        threading.Thread(target=self._broadcast_, args=(publisher, envelope), daemon=True).start()
                        timer.stop()
                        self._reply_(socket, {"status": "ok", "port": stream})
                        self._log_.debug(lambda: f"Serve Operation: Streaming {envelope['call']} (Port {stream} · {envelope['stream']} Updates · {peer})")
                    else:
                        payload = self._dispatch_(envelope["call"], envelope["args"], envelope["kwargs"])
                        timer.stop()
                        self._reply_(socket, {"status": "ok"}, payload)
                        self._log_.debug(lambda: f"Serve Operation: Answered {envelope['call']} ({len(payload)} Bytes · {timer.result()} · {peer})")
                except PermissionError as e:
                    timer.stop()
                    self._reply_(socket, {"status": "error", "error": f"{e}"})
                    self._log_.warning(lambda e=e: f"Serve Operation: Rejected · {e} ({peer})")
                except Exception as e:
                    timer.stop()
                    self._reply_(socket, {"status": "error", "error": f"{e}"})
                    self._log_.error(lambda e=e: f"Serve Operation: Failed · {e}")
        except KeyboardInterrupt:
            self._log_.info(lambda: "Serve Operation: Interrupted by User")
        finally:
            socket.close()