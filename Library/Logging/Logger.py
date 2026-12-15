"""The sink base of the logging package: `LoggerAPI`, the registry every sink joins, and the derived dispatch tables.

`LoggerAPI` owns what every sink shares: its level, enablement and lock, the open/flush/close lifecycle that never raises
into a caller, the cached-second timestamp, the `Gate` and `Targets` tables the facade reads on the hot path, and the
process fork hooks that keep a forked child's sinks consistent.
"""
import os
import sys
from abc import ABC, abstractmethod
from contextlib import contextmanager
from time import gmtime, strftime
from typing import Callable

from Library.Utility.Runtime import is_notebook
from Library.Utility.Typing import MISSING, Missing
from Library.Logging.Level import VerboseLevel

class LoggerAPI(ABC):
    """
    Abstract base class for logging sinks.

    A sink owns a destination, an accepted level and the rendering of a record into a line. Every
    sink registers itself on construction, and the class keeps two derived structures that the
    façade reads on the hot path: Gate is the most verbose level any enabled sink accepts, which
    lets a suppressed record return after a single integer comparison, and Targets maps each level
    to exactly the sinks accepting it, which removes per-sink filtering from the emit loop. Both are
    rebuilt by refresh() whenever a sink's level, enablement or failure changes, and refresh() then
    hands the new Gate to the rebind hook the façade installs, so a level no sink accepts costs a
    call to a no-op rather than a call plus a comparison.

    Subclasses implement _write_ and may override _format_. They must not raise; write() converts
    any failure into a diagnostic on the original standard error so that logging can never take down
    a caller. Opening, flushing and closing never raise either: a sink whose destination cannot be
    opened is reported once and marked Failed, which drops it from dispatch until a reconfiguration
    clears the failure, so a broken destination is neither retried nor reported on every record.
    """

    _MILLISECOND_: tuple = tuple(f"{index:03d}" for index in range(1000))

    Second: int = -1
    Prefix: str = ""
    Terminated: bool = False

    Registry: list = []
    Targets: list = [[] for _ in range(7)]
    Gate: int = 0

    # The façade's level-method rebinder; Logging.py installs it once, since this module must not import the façade
    _rebind_: Callable[[int], None] | None = None

    Name: str = None

    def __init__(self, level: VerboseLevel = VerboseLevel.Silent) -> None:
        """
        Registers the sink and rebuilds the dispatch tables.

        Args:
            level: The most verbose level accepted, which is also the level reset_level() restores.
        """
        self._level_: VerboseLevel = level
        self._default_: VerboseLevel = level
        self._enabled_: bool = True
        self._locked_: bool = False
        self._opened_: bool = False
        self._failed_: bool = False
        self._flushed_: int = -1
        LoggerAPI.Registry.append(self)
        LoggerAPI.refresh()

    @property
    def Level(self) -> VerboseLevel:
        """Returns the most verbose level this sink currently accepts."""
        return self._level_

    @property
    def Default(self) -> VerboseLevel:
        """Returns the level that reset_level() restores."""
        return self._default_

    @property
    def Enabled(self) -> bool:
        """Returns whether the sink participates in dispatch at all."""
        return self._enabled_

    @property
    def Locked(self) -> bool:
        """Returns whether configuration changes are currently refused."""
        return self._locked_

    @property
    def Opened(self) -> bool:
        """Returns whether the underlying destination is open."""
        return self._opened_

    @property
    def Failed(self) -> bool:
        """Returns whether the destination failed to open, which keeps the sink out of dispatch until it is reconfigured."""
        return self._failed_

    def _open_(self) -> None:
        """Opens the destination; the base sink has none."""
        pass

    def _fail_(self, error: Exception) -> None:
        """
        Marks the sink failed after its destination refused to open, reporting it once.

        The failed sink leaves dispatch at once, bypassing the configuration lock, because a sink that
        stays in Targets would retry the open and write a diagnostic on every record.

        Args:
            error: The exception the open raised.
        """
        self._failed_ = True
        self._fallback_(error, f"{self.Name} Open")
        LoggerAPI.refresh()

    def _recover_(self) -> None:
        """Clears a failed open after a reconfiguration, returning the sink to dispatch; the next record retries the open."""
        if not self._failed_: return
        self._failed_ = False
        LoggerAPI.refresh()

    def open(self) -> None:
        """Opens the destination if it is not already open; ignored once logging has terminated or after a failed open, and never raises."""
        if self._opened_ or self._failed_ or LoggerAPI.Terminated: return
        try: self._open_()
        except Exception as error:
            self._fail_(error)
            return
        self._opened_ = True

    def _close_(self) -> None:
        """Closes the destination; the base sink has none."""
        pass

    def close(self) -> None:
        """Closes the destination if it is open, marking it closed and reporting, never raising, when the close itself fails."""
        if not self._opened_: return
        try: self._close_()
        except Exception as error: self._fallback_(error, f"{self.Name} Close")
        finally: self._opened_ = False

    def _flush_(self) -> None:
        """Pushes buffered output to the destination; the base sink buffers nothing."""
        pass

    def _pace_(self) -> None:
        """Flushes on the hot path, recording the second so the next flush waits for a new second or a Warning."""
        self._flushed_ = LoggerAPI.Second
        self._flush_()

    def flush(self) -> None:
        """Pushes any buffered output to the destination, reporting, never raising, a failure."""
        if not self._opened_: return
        try: self._flush_()
        except Exception as error: self._fallback_(error, f"{self.Name} Flush")

    def _suspend_(self) -> None:
        """Quiesces the sink in the parent just before a fork; the base sink holds no lock."""
        pass

    def _resume_(self) -> None:
        """Releases what _suspend_ took, in the parent just after a fork."""
        pass

    def _forked_(self) -> None:
        """Rebuilds the sink's process-private state in a forked child; the base sink has none."""
        pass

    @classmethod
    def _before_fork_(cls) -> None:
        """Runs every sink's _suspend_ before a fork, so the child never inherits a lock held mid-write by another thread."""
        for sink in LoggerAPI.Registry:
            try: sink._suspend_()
            except Exception: pass

    @classmethod
    def _after_fork_parent_(cls) -> None:
        """Runs every sink's _resume_ in the parent after a fork."""
        for sink in LoggerAPI.Registry:
            try: sink._resume_()
            except Exception: pass

    @classmethod
    def _after_fork_child_(cls) -> None:
        """Runs every sink's _forked_ in the child after a fork, which never inherits the parent's threads."""
        for sink in LoggerAPI.Registry:
            try: sink._forked_()
            except Exception: pass

    @staticmethod
    def stamp(now: float) -> str:
        """
        Renders an epoch timestamp as "YYYY-MM-DD HH:MM:SS.mmm".

        The calendar portion is recomputed only when the second changes and the millisecond suffix
        is read from a precomputed table, which makes this several times cheaper than formatting
        through datetime on every record. The value is rounded to the nearest millisecond before
        being split so that a fraction such as .1230 cannot truncate down to .122.

        Args:
            now: Seconds since the epoch, as returned by time.time().

        Returns:
            The formatted timestamp.
        """
        second, millisecond = divmod(int(now * 1000 + 0.5), 1000)
        if second != LoggerAPI.Second:
            LoggerAPI.Second, LoggerAPI.Prefix = second, strftime("%Y-%m-%d %H:%M:%S.", gmtime(second))
        return LoggerAPI.Prefix + LoggerAPI._MILLISECOND_[millisecond]

    @classmethod
    def refresh(cls) -> None:
        """Rebuilds the shared Gate and Targets structures after any sink changes level, enablement or failure, then rebinds the façade's level methods."""
        active = [sink for sink in LoggerAPI.Registry if sink._enabled_ and not sink._failed_]
        LoggerAPI.Gate = max((sink._level_.value for sink in active), default=0)
        LoggerAPI.Targets = [[sink for sink in active if sink._level_.value >= value] for value in range(7)]
        if LoggerAPI._rebind_ is not None: LoggerAPI._rebind_(LoggerAPI.Gate)

    def lock(self) -> None:
        """
        Refuses further configuration changes.

        This is what makes the outermost configuration authoritative: once an entry point has
        configured its sinks and entered its logging context, a nested script calling the same
        setters is silently ignored rather than overriding it.
        """
        self._locked_ = True

    def unlock(self) -> None:
        """Accepts configuration changes again."""
        self._locked_ = False

    def enable(self) -> None:
        """Returns the sink to dispatch; ignored while locked or already enabled."""
        if self._locked_ or self._enabled_: return
        self._enabled_ = True
        LoggerAPI.refresh()

    def disable(self) -> None:
        """Removes the sink from dispatch entirely; ignored while locked or already disabled."""
        if self._locked_ or not self._enabled_: return
        self._enabled_ = False
        LoggerAPI.refresh()

    def accepts(self, level: VerboseLevel) -> bool:
        """
        Reports whether a record at the given level would reach this sink.

        Args:
            level: The level of the hypothetical record.

        Returns:
            True when the sink is enabled, not failed, and accepts that level.
        """
        return self._enabled_ and not self._failed_ and self._level_.value >= level.value

    def set_level(self, level: str | int | VerboseLevel, default: bool = False, force: bool = False) -> None:
        """
        Sets the accepted level, skipping the work when the level is unchanged.

        Args:
            level: A member, a member name, or a standard library severity.
            default: Whether this also becomes the level that reset_level() restores.
            force: Whether to apply the change even while locked.
        """
        level = VerboseLevel.resolve(level)
        if self._locked_ and not force: return
        if default: self._default_ = level
        if self._level_ is level: return
        self._level_ = level
        LoggerAPI.refresh()

    def set_default_level(self, level: str | int | VerboseLevel) -> None:
        """Sets the level that reset_level() restores without changing the current one."""
        if self._locked_: return
        self._default_ = VerboseLevel.resolve(level)

    def reset_level(self) -> None:
        """Restores the default level, bypassing the configuration lock."""
        self.set_level(self._default_, force=True)

    @contextmanager
    def temporary(self, level: str | int | VerboseLevel):
        """
        Applies a level for the duration of a block and then restores the previous one.

        The previous level is restored, not the default, and restoration also happens when the block
        raises. The lock is bypassed on the assumption that a caller writing this explicitly means it.

        Args:
            level: The level to apply inside the block.
        """
        previous = self._level_
        self.set_level(level, force=True)
        try: yield self
        finally: self.set_level(previous, force=True)

    def _format_(self, level: VerboseLevel, moment: str, head: str, tail: str, message: str) -> str:
        """Renders a record into one line: timestamp, shared tags, level, instance tags and message."""
        return f"{moment} - {head}{level.name} - {tail}{message}\n"

    @abstractmethod
    def _write_(self, line: str) -> None:
        """Sends one rendered line to the destination."""
        raise NotImplementedError

    @staticmethod
    def _notebook_() -> bool:
        """
        Tells whether the process runs in a notebook kernel, without importing IPython.

        A process that never imported IPython is not a kernel, and the import alone would cost every
        plain script a large fraction of a second the first time a sink asks.

        Returns:
            True inside a notebook kernel.
        """
        if "IPython" not in sys.modules: return False
        try: return is_notebook()
        except Exception: return False

    @staticmethod
    def _notify_(message: str) -> None:
        """
        Writes one diagnostic line about the logging system itself to the original standard error.

        The sinks cannot carry a report on their own failure, so diagnostics bypass them; a missing or
        broken standard error drops the line rather than raising.

        Args:
            message: The diagnostic, without the leading "Logging" category.
        """
        stream = getattr(sys, "__stderr__", None)
        if stream is None: return
        try: stream.write(f"Logging {message}\n")
        except Exception: pass

    @classmethod
    def _fallback_(cls, error: Exception, label: str | Missing = MISSING) -> None:
        """
        Reports a failure inside the logging system as "Logging <Label>: Failed · <ErrorType> · <message>".

        Args:
            error: The exception caught.
            label: The failed operation; the sink's write by default.
        """
        LoggerAPI._notify_(f"{label or f'{cls.Name} Write'}: Failed · {type(error).__name__} · {error}")

    def write(self, level: VerboseLevel, moment: str, head: str, tail: str, message: str) -> None:
        """
        Renders a record and sends it to the destination, opening it first if needed.

        Any failure anywhere in that chain is swallowed and reported on the original standard error,
        so a broken destination degrades this sink alone and never propagates to the caller.

        Args:
            level: The severity of the record.
            moment: The preformatted timestamp.
            head: The shared tags, already separator terminated, or an empty string.
            tail: The per instance tags, already separator terminated, or an empty string.
            message: The rendered message body.
        """
        try:
            if not self._opened_:
                if LoggerAPI.Terminated: return
                self.open()
                # A failed open has already been reported once and dropped the sink from dispatch
                if not self._opened_: return
            self._write_(self._format_(level, moment, head, tail, message))
            if self._flushed_ != LoggerAPI.Second or level._value_ <= VerboseLevel.Warning._value_: self._pace_()
        except Exception as error:
            self._fallback_(error)

# A forked child (Linux, where multiprocessing forks by default) must never inherit a sink lock held mid-write or the
# parent's background threads' state, so every sink gets a chance to quiesce before and rebuild after a fork
if hasattr(os, "register_at_fork"): os.register_at_fork(before=LoggerAPI._before_fork_, after_in_parent=LoggerAPI._after_fork_parent_, after_in_child=LoggerAPI._after_fork_child_)