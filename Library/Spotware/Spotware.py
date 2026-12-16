"""`SpotwareAPI`: a session of the cTrader Open API on a shared Twisted reactor, with its request, retry, restore and stream machinery.

The session authenticates the application and the account, restores both and every live subscription after a lost connection,
retries requests the server throttles and exposes the sub-APIs `universe`, `market`, `streaming`, `book` and `execution`.
Prices travel as integers in 1/100 000 and money in cents (or by the account's money digits).
"""
import os
import time
import threading

from functools import lru_cache
from typing import Callable, Union
from typing_extensions import Self
from twisted.internet import reactor
from datetime import datetime, timezone
from twisted.internet.threads import blockingCallFromThread

from Library.Database.Dataframe import DataframeAPI, pl
from Library.Spotware.Client import ClientAPI
from Library.Spotware.Execution import ExecutionAPI
from Library.Spotware.Market import MarketAPI
from Library.Spotware.Messages import ERROR_RES, PROTO_OA_ACCOUNT_DISCONNECT_EVENT, PROTO_OA_ACCOUNTS_TOKEN_INVALIDATED_EVENT, PROTO_OA_CLIENT_DISCONNECT_EVENT, PROTO_OA_ERROR_RES
from Library.Spotware.Book import BookAPI
from Library.Spotware.Streaming import StreamingAPI
from Library.Spotware.Token import TokenAPI
from Library.Spotware.Universe import UniverseAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing, normalize

class SpotwareAPI(ServiceAPI, DataframeAPI):
    """A session of the Open API for one application and, with an access token and an account, for one trading account.

    Attributes:
        universe: The symbols and their details.
        market: The historical bars and ticks.
        streaming: The live streams.
        book: The account, its positions, orders and history.
        execution: The orders to place, change and close.
    """

    _STARTING_ = threading.Lock()

    def __init__(self, *,
                 client_id: str,
                 client_secret: str,
                 access_token: Union[str, None] = None,
                 account_id: Union[int, None] = None,
                 environment: str = "demo",
                 host: Union[str, None] = None,
                 port: int = 5035,
                 timeout: int = 10,
                 historical_timeout: int = 60,
                 renew: Union[Callable[[Union[str, None]], str], Missing] = MISSING,
                 legacy: bool = False) -> None:
        """Builds the session without connecting; the first call that needs it connects.

        Args:
            client_id: The application's identifier.
            client_secret: The application's secret.
            access_token: The account's access token, or `None` for application-level calls.
            account_id: The trading account's ctid, or `None`.
            environment: `live`, `demo` or a host name.
            host: The server's host, taken from `environment` when `None`.
            port: The server's port.
            timeout: The seconds a request waits for its reply.
            historical_timeout: The seconds a historical request waits.
            renew: Called with the current access token to obtain a new one when the server rejects it.
            legacy: Whether frames come as pandas instead of Polars.
        """
        super().__init__(legacy=legacy)

        self._client_id_: str = client_id
        self._client_secret_: str = client_secret
        self._access_token_: Union[str, None] = access_token
        self._account_id_: Union[int, None] = account_id
        self._host_: str = host or {"live": "live.ctraderapi.com", "demo": "demo.ctraderapi.com"}.get(str(environment).lower(), environment)
        self._port_: int = port
        self._timeout_: int = timeout
        self._historical_timeout_: int = historical_timeout
        self._renew_: Union[Callable[[Union[str, None]], str], Missing] = renew

        self._connection_ = None
        self._connected_event_: Union[threading.Event, None] = None
        self._ready_: threading.Event = threading.Event()
        self._restoring_: threading.Lock = threading.Lock()
        self._established_: bool = False
        self._stopping_: bool = False
        self._app_authed_: bool = False
        self._account_authed_: bool = False
        self._generation_: int = 0
        self._restorations_: int = 0
        self._failures_: int = 0
        self._subscribers_: list = []
        self._subscriptions_: dict = {}
        self._listeners_: set = set()

        self.universe = UniverseAPI(self)
        self.market = MarketAPI(self)
        self.streaming = StreamingAPI(self)
        self.book = BookAPI(self)
        self.execution = ExecutionAPI(self)

    @classmethod
    def of(cls, values: dict, *, account: Union[int, Missing] = MISSING, **kwargs) -> Self:
        """Builds a session from a settings dict.

        Args:
            values: The settings: `Identifier`, `Secret`, `AccessToken` and `Environment`.
            account: The account's ctid, or `MISSING` for none.
            **kwargs: Further constructor arguments.

        Returns:
            The session.
        """
        plain = lambda name: TokenAPI.plain(values.get(name))
        return cls(client_id=plain("Identifier"), client_secret=plain("Secret"), access_token=plain("AccessToken"), account_id=None if account is MISSING else int(account), environment=plain("Environment") or "demo", **kwargs)

    @classmethod
    def test(cls, values: dict) -> str:
        """Checks a set of credentials by connecting.

        Args:
            values: The settings, as for `of`.

        Returns:
            A one-line result: that the application authenticated and, with an access token, how many accounts it reaches.
        """
        with cls.of(values) as api:
            if not api._access_token_: return "Application authenticated"
            reached = api.book.accounts()
        return f"Application authenticated · Token reaches {len(reached)} account(s)"

    @classmethod
    def _reactor_(cls) -> None:
        """Starts the Twisted reactor in a daemon thread unless it runs, and waits until it does."""
        with cls._STARTING_:
            if reactor.running: return
            started = threading.Event()
            reactor.callWhenRunning(started.set)
            threading.Thread(target=reactor.run, kwargs={"installSignalHandlers": False}, daemon=True).start()
            started.wait(timeout=10)

    def _connect_(self, **kwargs) -> None:
        """Connects to the server and authenticates, marking the session ready.

        Raises:
            ConnectionError: If the server is not reached in time.
        """
        self._reactor_()
        self._connected_event_, self._stopping_ = threading.Event(), False
        self._connection_ = ClientAPI(self._host_, self._port_, connected=self._on_connected_, disconnected=self._on_disconnected_, received=self._on_message_)
        blockingCallFromThread(reactor, self._connection_.startService)
        if not self._connected_event_.wait(timeout=self._timeout_):
            self._disconnect_()
            raise ConnectionError(f"Server Unreachable ({self._host_}:{self._port_})")
        try: self._authenticate_()
        except Exception:
            self._disconnect_()
            raise
        self._established_ = True
        self._ready_.set()

    def _renew_token_(self) -> None:
        """Replaces the access token with a renewed one."""
        self._access_token_ = self._renew_(self._access_token_)
        self._log_.info("Token Operation: Renewed")

    def _authenticate_(self) -> None:
        """Authenticates the application and then the account, each only if it is not already, renewing a rejected token once.

        Raises:
            RuntimeError: If the server refuses and no renewal exists, or the renewed token is refused.
        """
        if not self._app_authed_:
            self._send_(self._message_("ProtoOAApplicationAuthReq", clientId=self._client_id_, clientSecret=self._client_secret_))
            self._app_authed_ = True
        if self._account_id_ and self._access_token_ and not self._account_authed_:
            try: self._send_(self._message_("ProtoOAAccountAuthReq", accessToken=self._access_token_))
            except RuntimeError:
                if self._renew_ is MISSING: raise
                self._renew_token_()
                self._send_(self._message_("ProtoOAAccountAuthReq", accessToken=self._access_token_))
            self._account_authed_ = True

    def _resubscribe_(self, message) -> None:
        """Sends a subscription again, accepting that the server still holds it.

        Args:
            message: The subscribe request.

        Raises:
            RuntimeError: If the server refuses for any reason except `ALREADY_SUBSCRIBED`.
        """
        try: self._send_(message)
        except RuntimeError as error:
            if not str(error).startswith("ALREADY_SUBSCRIBED"): raise

    def _restore_(self, renew: bool = False, generation: Union[int, Missing] = MISSING) -> None:
        """Authenticates again and resubscribes every stream after a lost connection or session.

        Only one restore runs at a time. A failure waits with exponential backoff (up to 300 seconds) and drops the connection so that it reconnects.

        Args:
            renew: Whether to renew the access token first.
            generation: The connection the restore is for; a restore for an older connection does nothing.
        """
        with self._restoring_:
            if self._stopping_ or not self.connected() or generation is not MISSING and generation != self._generation_: return
            if generation is not MISSING: self._app_authed_ = self._account_authed_ = False
            current = self._generation_
            try:
                if renew and self._renew_ is not MISSING: self._renew_token_()
                self._authenticate_()
                for messages in list(self._subscriptions_.values()):
                    for message in messages: self._resubscribe_(message)
                self._failures_ = 0
                # Counted before requests flow again, so a reader that sees the session ready also sees it was broken
                self._restorations_ += 1
                self._ready_.set()
                self._log_.info(lambda: f"Connection Operation: Restored ({len(self._subscriptions_)} Subscriptions)")
            except Exception as error:
                if self._stopping_: return
                self._failures_ += 1
                self._log_.failure(lambda error=error: f"Connection Operation: Failed · {error}")
                time.sleep(min(self._timeout_ * 2 ** (self._failures_ - 1), 300))
                if not self._stopping_ and current == self._generation_ and self._connection_ is not None: blockingCallFromThread(reactor, self._connection_.drop)

    def _on_connected_(self, client) -> None:
        """Counts the new connection and, if the session was established before, restores it in a thread.

        Args:
            client: The client.
        """
        self._generation_ += 1
        self._connected_event_.set()
        if self._established_ and not self._stopping_: threading.Thread(target=self._restore_, kwargs={"generation": self._generation_}, daemon=True).start()

    def connected(self) -> bool:
        """Tells whether the connection is up."""
        return self._connection_ is not None and bool(getattr(self._connection_, "Connected", False))

    def heard(self) -> float:
        """Returns the seconds since the server last sent anything, heartbeats included."""
        return self._connection_.heard()

    def session(self) -> Union[int, None]:
        """Returns how many times the session was restored, or None while it is broken: an equal answer later means nothing was missed between."""
        return self._restorations_ if self._ready_.is_set() else None

    def _on_disconnected_(self, client, reason) -> None:
        """Marks the session not ready and logs the loss unless the session is being closed.

        Args:
            client: The client.
            reason: Why the connection ended.
        """
        self._ready_.clear()
        self._app_authed_ = self._account_authed_ = False
        if not self._stopping_: self._log_.warning(lambda reason=reason: f"Connection Operation: Lost · {reason.getErrorMessage()}")

    def _disconnect_(self) -> None:
        """Closes the session: logs the account out, stops the connection, wakes the streams and forgets the subscriptions."""
        if self._connection_ is None: return
        self._stopping_ = True
        self._ready_.clear()
        if reactor.running:
            if self._account_authed_ and self.connected():
                try: self._send_(self._message_("ProtoOAAccountLogoutReq"), timeout=3)
                except Exception as error: self._log_.debug(lambda error=error: f"Logout Operation: Failed · {error}")
            try: blockingCallFromThread(reactor, self._connection_.stopService)
            except Exception as error: self._log_.debug(lambda error=error: f"Disconnect Operation: Failed · {error}")
        self._connection_ = None
        self._app_authed_ = self._account_authed_ = self._established_ = False
        for done in list(self._listeners_): done.set()
        self._subscribers_.clear()
        self._subscriptions_.clear()

    def disconnected(self) -> bool:
        """Tells whether the session has no connection object."""
        return self._connection_ is None

    @staticmethod
    @lru_cache(maxsize=None)
    def _prefix_(descriptor) -> str:
        """Finds the prefix that the names of an enumeration share, up to its last underscore.

        Args:
            descriptor: The enumeration's descriptor.
        """
        common = os.path.commonprefix([value.name for value in descriptor.values])
        return common[:common.rfind("_") + 1]

    @staticmethod
    def _optional_(message, field: str, decode: Union[Callable, Missing] = MISSING):
        """Reads a field that may be unset.

        Args:
            message: The message.
            field: The field's name.
            decode: Applied to the value when set.

        Returns:
            The value, decoded when asked, or `None` when unset.
        """
        if not message.HasField(field): return None
        value = getattr(message, field)
        return value if decode is MISSING else decode(value)

    @staticmethod
    def _epoch_(value: datetime) -> int:
        """Converts a datetime to epoch milliseconds, taking an aware one to UTC.

        Args:
            value: The datetime; a naive one is taken as UTC.
        """
        return datetime_to_epoch(value if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None))

    @staticmethod
    def _stamp_(milliseconds: Union[int, None]) -> Union[datetime, None]:
        """Converts epoch milliseconds to a datetime.

        Args:
            milliseconds: The stamp.

        Returns:
            The datetime, `None` for zero or `None`.
        """
        return epoch_to_datetime(milliseconds) if milliseconds else None

    @staticmethod
    def _price_(relative):
        """Converts a relative price (1/100 000) to a price.

        Args:
            relative: The integer price.
        """
        return relative / 100000

    @staticmethod
    def _prices_(relative: pl.Expr) -> pl.Expr:
        """Converts a column of relative prices to prices rounded to five decimals.

        Args:
            relative: The expression of integer prices.
        """
        return (relative / 100000).round(5)

    @staticmethod
    def _relative_(price: float) -> int:
        """Converts a price to a relative price (1/100 000).

        Args:
            price: The price.
        """
        return round(price * 100000)

    @staticmethod
    def _units_(cents: int) -> float:
        """Converts cents to units.

        Args:
            cents: The amount in cents.
        """
        return cents / 100

    @staticmethod
    def _cents_(units: float) -> int:
        """Converts units to cents.

        Args:
            units: The amount.
        """
        return round(units * 100)

    @staticmethod
    def _digits_(message) -> int:
        """Gives the money digits of a message, 2 when unset.

        Args:
            message: The message.
        """
        return message.moneyDigits if message.HasField("moneyDigits") else 2

    @classmethod
    def _money_(cls, message) -> int:
        """Gives the divisor of the money amounts of a message.

        Args:
            message: The message.

        Returns:
            10 to the power of its money digits.
        """
        return 10 ** cls._digits_(message)

    @classmethod
    @lru_cache(maxsize=None)
    def _label_(cls, descriptor, number: int) -> Union[str, int]:
        """Names an enumeration value.

        Args:
            descriptor: The enumeration's descriptor.
            number: The value.

        Returns:
            The name without the shared prefix, as capitalized words (`BUY_STOP` becomes `BuyStop`); the number itself when unknown.
        """
        value = descriptor.values_by_number.get(number)
        if value is None: return number
        return "".join(part.capitalize() for part in value.name[len(cls._prefix_(descriptor)):].split("_"))

    @classmethod
    def _named_(cls, message, field: str) -> Union[str, int, None]:
        """Names the enumeration value of a field.

        Args:
            message: The message.
            field: The enumeration field.

        Returns:
            The name, the number when unknown, or `None` when unset.
        """
        if not message.HasField(field): return None
        return cls._label_(message.DESCRIPTOR.fields_by_name[field].enum_type, getattr(message, field))

    @classmethod
    def _code_(cls, enumeration, value) -> int:
        """Converts a name, a member or a number to an enumeration value.

        Args:
            enumeration: The enumeration type.
            value: A number (returned as is), or a name or member matched ignoring case and separators, with or without the shared prefix.

        Raises:
            ValueError: If no member matches.
        """
        if isinstance(value, int) and not isinstance(value, bool): return value
        descriptor = enumeration.DESCRIPTOR
        prefix, key = cls._prefix_(descriptor), normalize(getattr(value, "name", str(value)))
        for member in descriptor.values:
            if key in (normalize(member.name), normalize(member.name[len(prefix):])): return member.number
        raise ValueError(f"{descriptor.name} {value}: Failed · Not a member")

    def _message_(self, name: str, **fields):
        """Builds a request, adding the session's account when the message has one.

        Args:
            name: The message class.
            **fields: The message's fields.
        """
        message = ClientAPI.message(name, **fields)
        if self._account_id_ is not None and "ctidTraderAccountId" in message.DESCRIPTOR.fields_by_name: message.ctidTraderAccountId = self._account_id_
        return message

    @staticmethod
    def _wait_(payload) -> Union[int, None]:
        """
        Reads from a refusal when the server will take the request again.

        Args:
            payload: The error message.

        Returns:
            The seconds to wait: what the server names when a connection sends too fast, or the rest of the clock minute
            when the account's tick allowance is used up. None when waiting does not help.
        """
        if payload.errorCode == "BLOCKED_PAYLOAD_TYPE": return max(int(getattr(payload, "retryAfter", 0)), 1)
        # One second past the minute, so a server clock slightly behind this one has turned it too
        if payload.errorCode == "REQUEST_FREQUENCY_EXCEEDED" and "per minute" in payload.description: return 61 - int(time.time() % 60)
        return None

    def _send_(self, request, timeout: Union[int, Missing] = MISSING):
        """Sends a request and waits for its reply, retrying a throttled one up to four times.

        Args:
            request: The request.
            timeout: The seconds to wait, or `MISSING` for the session's.

        Returns:
            The reply's payload.

        Raises:
            RuntimeError: If the server answers an error that waiting does not cure, or the retries are used up.
        """
        for left in (4, 3, 2, 1, 0):
            response = blockingCallFromThread(reactor, self._connection_.send, request, timeout=self._timeout_ if timeout is MISSING else timeout)
            if not hasattr(response, "payloadType"): return response
            payload = ClientAPI.payload(response)
            if response.payloadType not in (PROTO_OA_ERROR_RES, ERROR_RES): return payload
            description, delay = getattr(payload, "description", ""), self._wait_(payload)
            if not left or delay is None: raise RuntimeError(f"{payload.errorCode} · {description}" if description else payload.errorCode)
            self._log_.warning(lambda delay=delay, code=payload.errorCode: f"Request Operation: Throttled ({type(request).__name__}) · {code} · Retrying in {delay}s")
            time.sleep(delay)

    def _await_(self) -> None:
        """Waits until the session is ready.

        Raises:
            ConnectionError: If it is not restored within three timeouts.
        """
        if not self._ready_.wait(timeout=self._timeout_ * 3): raise ConnectionError(f"Session Operation: Failed · Not restored within {self._timeout_ * 3}s")

    def _request_(self, name: str, **fields):
        """Sends a request once the session is ready.

        Args:
            name: The request class.
            **fields: The request's fields.

        Returns:
            The reply's payload; historical requests wait the longer timeout.
        """
        message = self._message_(name, **fields)
        self._await_()
        return self._send_(message, timeout=self._historical_timeout_ if ClientAPI.historical(message.payloadType) else MISSING)

    def _react_(self, payload) -> None:
        """Reacts to the server ending the connection, the account or its token.

        An account disconnect or an invalidated token for this session's account starts a restore (renewing the token for the second).

        Args:
            payload: The event.
        """
        name = type(payload).__name__
        if name == "ProtoOAClientDisconnectEvent":
            self._log_.warning(lambda: f"Connection Operation: Closed (Server) · {payload.reason}")
            return
        invalidated = name == "ProtoOAAccountsTokenInvalidatedEvent"
        accounts = list(payload.ctidTraderAccountIds) if invalidated else [payload.ctidTraderAccountId]
        if self._stopping_ or self._account_id_ not in accounts: return
        self._ready_.clear()
        self._account_authed_ = False
        self._log_.warning(lambda: f"Account Operation: {'Token Invalidated' if invalidated else 'Disconnected'} (Server)")
        threading.Thread(target=self._restore_, kwargs={"renew": invalidated}, daemon=True).start()

    def _on_message_(self, client, message) -> None:
        """Handles a message from the server: session events first, then every subscriber.

        Args:
            client: The client.
            message: The message.
        """
        if getattr(message, "payloadType", None) in (PROTO_OA_CLIENT_DISCONNECT_EVENT, PROTO_OA_ACCOUNT_DISCONNECT_EVENT, PROTO_OA_ACCOUNTS_TOKEN_INVALIDATED_EVENT): self._react_(ClientAPI.payload(message))
        for callback in list(self._subscribers_):
            try: callback(message)
            except Exception as error: self._log_.exception(lambda error=error: f"Message Operation: Failed · {error}")

    def _subscribe_(self, callback: Callable) -> None:
        """Adds a message callback.

        Args:
            callback: Called with each message.
        """
        self._subscribers_.append(callback)

    def _unsubscribe_(self, callback: Callable) -> None:
        """Removes a message callback, if present.

        Args:
            callback: The callback.
        """
        try: self._subscribers_.remove(callback)
        except ValueError: pass

    def _listen_(self,
                 subscribe: list,
                 unsubscribe: list,
                 event: int,
                 decode: Callable,
                 callback: Callable,
                 limit: Union[int, Missing] = MISSING,
                 timeout: Union[float, None] = None,
                 opened: Union[Callable, Missing] = MISSING) -> int:
        """Runs a stream: subscribes, delivers decoded events to a callback and unsubscribes.

        It blocks until the limit, the timeout, a failure of the callback or the end of the session.
        The subscription is remembered so that a restored session sends it again.

        Args:
            subscribe: The subscribe requests.
            unsubscribe: The requests that end the stream.
            event: The payload type of the events.
            decode: Turns an event's payload into the items to deliver.
            callback: Receives each item, on the connection's own thread.
            limit: The number of items after which to stop.
            timeout: The seconds after which to stop.
            opened: Called once the server has taken the subscriptions.

        Returns:
            The number of items delivered.

        Raises:
            ConnectionError: If the session was closed before the limit.
        """
        done, lock, count, failure = threading.Event(), threading.Lock(), 0, None
        def _handler_(message) -> None:
            """Decodes an event of the stream and delivers its items, ending the stream at the limit or on a failure.

            Args:
                message: The message from the server.
            """
            nonlocal count, failure
            if getattr(message, "payloadType", None) != event: return
            with lock:
                if done.is_set(): return
                try:
                    for item in decode(ClientAPI.payload(message)):
                        callback(item)
                        count += 1
                        if limit is not MISSING and count >= limit:
                            done.set()
                            return
                except Exception as error:
                    failure = error
                    done.set()
        self.connect()
        self._subscribe_(_handler_)
        self._listeners_.add(done)
        try:
            self._await_()
            self._subscriptions_[id(subscribe)] = subscribe
            for message in subscribe: self._resubscribe_(message)
            if opened is not MISSING: opened()
            done.wait(timeout=timeout)
            if failure is not None: raise failure
            if self._stopping_ and not (limit is not MISSING and count >= limit): raise ConnectionError("Session Stopped")
        except KeyboardInterrupt:
            self._log_.info(lambda: f"Stream Operation: Interrupted by User ({count} Updates)")
        except Exception as error:
            # Closing the session under a stream is how its owner ends it, not a failure
            if self._stopping_: self._log_.debug(lambda error=error: f"Stream Operation: Ended · {error}")
            else: self._log_.failure(lambda error=error: f"Stream Operation: Failed · {error}")
            raise
        finally:
            with lock: done.set()
            self._listeners_.discard(done)
            self._unsubscribe_(_handler_)
            self._subscriptions_.pop(id(subscribe), None)
            for message in unsubscribe if self._ready_.is_set() else ():
                try: self._send_(message)
                except Exception as error: self._log_.debug(lambda error=error: f"Unsubscribe Operation: Failed · {error}")
        return count