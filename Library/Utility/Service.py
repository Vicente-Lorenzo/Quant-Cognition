"""The connection lifecycle shared by every service client: `ServiceAPI`.

A subclass implements four hooks (`_connect_`, `_disconnect_`, `connected`, `disconnected`); the base adds idempotent
`connect`/`disconnect` with timing and logging, an `atexit` guard that disconnects at interpreter exit, context-manager
support, and `_fetch_`/`_execute_`, which connect on demand and time one read or write.
"""
from __future__ import annotations

import atexit
import traceback
from abc import ABC
from typing import Callable

from Library.Utility.Profiler import Timer
from Library.Utility.Typing import MISSING, Missing

class ServiceAPI(ABC):
    """The base of a service client: connect once, disconnect on exit, and run reads and writes on a live connection.

    An instance built with another instance as `api` is a child: every lifecycle call delegates to that parent, so
    several objects share one connection. An instance built without one is its own parent and must implement the hooks.
    """

    def __init__(self,
                 api: ServiceAPI | Missing = MISSING,
                 **kwargs) -> None:
        """
        Args:
            api: The instance owning the connection; this instance itself when omitted.
            **kwargs: Forwarded to the next class in the MRO, so the class composes with cooperative mixins.
        """
        super().__init__(**kwargs)

        self._api_ = api or self
        # The bound `disconnect` registered with atexit while connected; None when no guard is registered
        self._guard_ = None

        # Imported here because Logging depends on this package
        from Library.Logging import LoggingAPI
        self._log_: LoggingAPI = LoggingAPI()

    @property
    def _parent_(self) -> bool:
        """Returns whether this instance owns the connection rather than delegating to another."""
        return self._api_ is self

    def _connect_(self, **kwargs) -> None:
        """Opens the connection; the hook a parent implements.

        Raises:
            NotImplementedError: A parent that does not implement it.
        """
        if not self._parent_: return self._api_._connect_(**kwargs)
        raise NotImplementedError(f"{self.__class__.__name__}._connect_() is not implemented")

    def connected(self) -> bool:
        """Returns whether the connection is live; the hook a parent implements.

        Raises:
            NotImplementedError: A parent that does not implement it.
        """
        if not self._parent_: return self._api_.connected()
        raise NotImplementedError(f"{self.__class__.__name__}.connected() is not implemented")

    def connect(self, **kwargs):
        """Connects unless already connected, and guards the connection with an atexit disconnect.

        A connection that is neither connected nor disconnected (half open) is torn down before reconnecting.

        Args:
            **kwargs: Forwarded to `_connect_`.

        Returns:
            This instance, or the parent's result for a child.

        Raises:
            Exception: Whatever `_connect_` raises, logged as a failure first.
        """
        if not self._parent_: return self._api_.connect(**kwargs)
        try:
            if self.connected():
                self._log_.debug(lambda: "Connect Operation: Skipped (Already Connected)")
                return self
            if not self.disconnected():
                self._log_.warning(lambda: "Connect Operation: Disconnecting (Bad Connection)")
                self.disconnect()
            timer = Timer().start()
            self._connect_(**kwargs)
            # Registered once per connection, so an interpreter exit still closes it; atexit may refuse during shutdown
            if not self.guarded():
                self._guard_ = self.disconnect
                try: atexit.register(self._guard_)
                except Exception: pass
            timer.stop()
            self._log_.debug(lambda: f"Connect Operation: Connected ({timer.result()})")
            return self
        except Exception as e:
            self._log_.failure(lambda e=e: f"Connect Operation: Failed · {e}")
            raise

    def __enter__(self):
        """Connects; see `connect`."""
        return self.connect()

    def guarded(self) -> bool:
        """Returns whether an atexit disconnect is registered."""
        return self._guard_ is not None

    def disconnected(self) -> bool:
        """Returns whether the connection is fully closed; the hook a parent implements.

        Raises:
            NotImplementedError: A parent that does not implement it.
        """
        if not self._parent_: return self._api_.disconnected()
        raise NotImplementedError(f"{self.__class__.__name__}.disconnected() is not implemented")

    def _disconnect_(self) -> None:
        """Closes the connection; the hook a parent implements.

        Raises:
            NotImplementedError: A parent that does not implement it.
        """
        if not self._parent_: return self._api_._disconnect_()
        raise NotImplementedError(f"{self.__class__.__name__}._disconnect_() is not implemented")

    def disconnect(self):
        """Disconnects unless already disconnected, and removes the atexit guard.

        Returns:
            This instance, or the parent's result for a child.

        Raises:
            Exception: Whatever `_disconnect_` raises, logged as a failure first.
        """
        if not self._parent_: return self._api_.disconnect()
        try:
            if self.disconnected():
                self._log_.debug(lambda: "Disconnect Operation: Skipped (Already Disconnected)")
                return self
            timer = Timer().start()
            self._disconnect_()
            timer.stop()
            if self.guarded():
                try: atexit.unregister(self._guard_)
                except Exception: pass
                self._guard_ = None
            self._log_.debug(lambda: f"Disconnect Operation: Disconnected ({timer.result()})")
            return self
        except Exception as e:
            self._log_.failure(lambda e=e: f"Disconnect Operation: Failed · {e}")
            raise

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Logs an exception raised inside the block, then disconnects.

        Returns:
            True when the block raised nothing; False otherwise, so the exception propagates.
        """
        if exc_type or exc_val or exc_tb:
            self._log_.exception(lambda: f"Exception type: {exc_type}")
            self._log_.exception(lambda: f"Exception value: {exc_val}")
            tb_str = "".join(traceback.format_tb(exc_tb)) if exc_tb else ""
            self._log_.exception(lambda: f"Traceback:\n{tb_str}")
        self.disconnect()
        return not exc_type

    def __del__(self):
        """Closes a parent's connection on collection if it is still open; a child leaves the shared one to its parent.

        It neither raises nor logs: the collector runs it on any thread at any moment, so a log line here could wait for a
        sink's lock while the thread holding that lock waits for this one.
        """
        try:
            if self._parent_ and not self.disconnected(): self._disconnect_()
        except Exception: pass

    def _attempt_(self, operation: str, callback: Callable, abort: Callable | Missing = MISSING) -> tuple:
        """Connects if needed and runs one timed operation.

        Args:
            operation: The label logged on failure (`Fetch`, `Execute`).
            callback: The operation, called without arguments.
            abort: Called on failure before the error is re-raised (a rollback, for one).

        Returns:
            `(timer, result)`: the stopped timer and the callback's result.

        Raises:
            Exception: Whatever connecting or the callback raises, logged as a failure first.
        """
        timer = Timer().start()
        try:
            self.connect()
            return timer, callback()
        except Exception as e:
            if abort is not MISSING: abort()
            self._log_.failure(lambda e=e: f"{operation} Operation: Failed · {e}")
            raise
        # The timer stops on every path, so a returned timer already holds the elapsed time
        finally: timer.stop()

    def _fetch_(self, callback: Callable, abort: Callable | Missing = MISSING):
        """Runs a read; see `_attempt_`.

        Returns:
            `(timer, result)`.
        """
        return self._attempt_("Fetch", callback, abort)

    def _execute_(self, callback: Callable, abort: Callable | Missing = MISSING):
        """Runs a write; see `_attempt_`.

        Returns:
            The stopped timer; a write's result is discarded.
        """
        return self._attempt_("Execute", callback, abort)[0]