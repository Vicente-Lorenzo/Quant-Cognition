"""The logging façade: `LoggingAPI`, the logger every module instantiates, and `BridgeAPI`, which routes standard library records into its sinks.

`LoggingAPI` is a `logging.Logger` whose level methods bypass the standard record machinery; the console, file and storage
sinks are shared class attributes, so configuring them through any instance configures the whole process.
"""
import sys
import atexit
import logging
import threading
import traceback
from time import time
from typing import Callable
from functools import wraps

from Library.Logging.Level import VerboseLevel
from Library.Logging.Logger import LoggerAPI
from Library.Logging.Console import ConsoleAPI
from Library.Logging.File import FileAPI
from Library.Logging.Storage import StorageAPI
from Library.Utility.Runtime import find_caller_frame, find_frame_class, find_frame_module, find_frame_package, find_ipython
from Library.Utility.Typing import MISSING

# Foreign standard library handlers render the framework level names (Alert, Exception) instead of "Level 25"
VerboseLevel.register()

class LoggingAPI(logging.Logger):
    """
    The logger every module instantiates and the single place logging is configured.

    Usage is the same everywhere. Construct one, configure the sinks through it, and enter it for
    the lifetime of the work::

        log = LoggingAPI("Engine")
        log.console.set_level(VerboseLevel.Info)
        log.file.set_level(VerboseLevel.Debug)
        with log:
            log.info(lambda: "Phase Warmup: Completed · 1.20s · 205 Ticks")

    Messages are normally passed as a callable so that a record which no sink accepts costs nothing
    beyond the closure; an expensive rendering such as a dataframe is never built unless it will
    actually be written. Plain strings are accepted too, with standard library percent arguments.

    Sinks are shared class attributes, so configuring them through any instance configures them for
    the whole process and a module constructing its own logger inherits that configuration without
    coordination. Entering the context locks that configuration, which is what makes the outermost
    entry point authoritative when a master script invokes other scripts that configure logging too.

    Tags are rendered around the level: shared tags identify the run and come first, per instance
    tags identify the caller and follow. The caller identity is resolved from the calling frame, so
    nothing needs passing -- the owning object supplies the leading tag and, when no tags are given,
    the subsystem supplies the trailing one. Any tags you do pass replace that subsystem default, and
    identify=False drops the automatic identity entirely.

    The class derives from the standard library Logger, so an instance satisfies isinstance checks
    and can be handed to any third party expecting one, while the level methods below bypass the
    standard record machinery entirely for speed. LoggingAPI.install() completes the interoperation
    in the other direction by routing third party records and uncaught exceptions into these sinks.
    """

    _SEPARATOR_: str = " - "
    _PACKAGE_: str = __name__.rsplit(".", 1)[0]

    console: ConsoleAPI = ConsoleAPI()
    file: FileAPI = FileAPI()
    storage: StorageAPI = StorageAPI()

    _shared_tags_: tuple = ()
    _shared_head_: str = ""
    _depth_: int = 0

    def __init__(self, *tags, identify: bool = True) -> None:
        """
        Resolves the caller's identity from the calling frame and sets the instance tags.

        Args:
            tags: Tags rendered after the level; given tags replace the derived subsystem, never the owner.
            identify: Whether to derive the owner and subsystem tags from the calling frame.
        """
        # Frames inside this package are skipped, so the identity is the module that built the logger
        frame = find_caller_frame(skip=self._PACKAGE_)
        values = self._tags_(tags)
        owner = find_frame_class(frame) if identify else None
        if identify and not values:
            subsystem = self._subsystem_(frame)
            if subsystem: values = [subsystem]
        if owner: values.insert(0, owner)
        super().__init__(name=owner or find_frame_module(frame) or "Python", level=logging.NOTSET)
        # Records go to the shared sinks only, never up to standard library handlers
        self.propagate = False
        self._instance_tags_: tuple = ()
        self._instance_tail_: str = ""
        self.set_instance_tags(*values)

    @property
    def SharedTags(self) -> tuple:
        """Returns the tags shared by every logger in the process."""
        return LoggingAPI._shared_tags_

    @property
    def InstanceTags(self) -> tuple:
        """Returns the tags identifying this particular logger."""
        return self._instance_tags_

    @property
    def Depth(self) -> int:
        """Returns how many nested logging contexts are currently open."""
        return LoggingAPI._depth_

    @staticmethod
    def _subsystem_(frame) -> str | None:
        """
        Names the subsystem of the calling frame: the package right under the frame's own top-level package.

        Resolving against the frame's own top package, never a fixed root, gives every package tree the
        same rendering whatever its name: `<root>.Database.X` and `<scripts>.Setup.X` both name their second
        component. A `__main__` frame falls back to its file's folder.

        Args:
            frame: The calling frame, or None.

        Returns:
            The subsystem, or None when nothing names one.
        """
        if frame is None: return None
        top = frame.f_globals.get("__name__", "").split(".", 1)[0]
        return find_frame_package(frame, package=top or MISSING)

    @staticmethod
    def _tags_(values) -> list:
        """Returns the given tags without None, MISSING and empty values, in order."""
        return [value for value in values if value is not None and value is not MISSING and str(value) != ""]

    @staticmethod
    def _trace_(kind, value, trace) -> str:
        """Returns the formatted traceback of an exception, without its final newline."""
        return "".join(traceback.format_exception(kind, value, trace))[:-1]

    @classmethod
    def _join_(cls, values) -> str:
        """Returns the tags rendered once, each followed by the separator; empty when there are none."""
        rendered = [str(value) for value in cls._tags_(values)]
        return cls._SEPARATOR_.join(rendered) + cls._SEPARATOR_ if rendered else ""

    @classmethod
    def set_shared_tags(cls, *tags) -> None:
        """
        Sets the tags shared by every logger in the process, typically the run identity.

        An empty call is ignored so a caller cannot clear them by accident; use clear_shared_tags.

        Args:
            tags: The tags rendered before the level, in order.
        """
        values = tuple(cls._tags_(tags))
        if not values: return
        LoggingAPI._shared_tags_ = values
        LoggingAPI._shared_head_ = cls._join_(values)

    @classmethod
    def clear_shared_tags(cls) -> None:
        """Removes the shared tags."""
        LoggingAPI._shared_tags_ = ()
        LoggingAPI._shared_head_ = ""

    def set_instance_tags(self, *tags) -> None:
        """
        Replaces the tags identifying this particular logger with exactly the ones given.

        Nothing is derived here; the automatic identity is resolved once at construction.

        Args:
            tags: The tags rendered after the level, in order.
        """
        values = self._tags_(tags)
        self._instance_tags_ = tuple(values)
        self._instance_tail_ = self._join_(values)

    def set_level(self, level: str | int | VerboseLevel) -> None:
        """Sets the accepted level on every sink at once."""
        for sink in LoggerAPI.Registry: sink.set_level(level)

    def reset_level(self) -> None:
        """Restores the default level on every sink at once."""
        for sink in LoggerAPI.Registry: sink.reset_level()

    def open(self) -> None:
        """Opens every sink."""
        for sink in LoggerAPI.Registry: sink.open()

    def flush(self) -> None:
        """Flushes every sink."""
        for sink in LoggerAPI.Registry: sink.flush()

    def close(self) -> None:
        """Closes every sink."""
        for sink in LoggerAPI.Registry: sink.close()

    @classmethod
    def terminate(cls) -> None:
        """
        Flushes and closes every sink; registered to run once at interpreter exit.

        Sinks stay closed afterwards, so a stray record emitted while the interpreter tears itself
        down is dropped rather than reopening a file whose imports are no longer available.
        """
        for sink in LoggerAPI.Registry:
            sink.flush()
            sink.close()
        LoggerAPI.Terminated = True

    def _emit_(self, level: VerboseLevel, value: int, content, args: tuple = ()) -> None:
        """
        Renders one record once and writes it to every sink accepting its level; never raises.

        Args:
            level: The record's level.
            value: The level's integer value, the index into the dispatch table.
            content: A callable returning the message, or the message itself.
            args: Optional standard library percent formatting arguments.
        """
        # A failing message callable or sink is reported on the fallback channel, never raised into the caller
        try:
            message = content() if callable(content) else content
            if args: message = str(message) % args
            moment, head, tail = LoggerAPI.stamp(time()), LoggingAPI._shared_head_, self._instance_tail_
            for sink in LoggerAPI.Targets[value]: sink.write(level, moment, head, tail, message)
        except Exception as error:
            LoggerAPI._fallback_(error, "Emit")

    def _dummy_(self, content, *args) -> None:
        """Drops a record no enabled sink accepts; _rebind_ binds it in place of every level method beyond the Gate."""
        pass

    def _debug_(self, content, *args) -> None:
        """Logs at Debug: everything that is not trading or execution."""
        self._emit_(VerboseLevel.Debug, 6, content, args)

    def _info_(self, content, *args) -> None:
        """Logs at Info: trading, execution, and periodic trader useful information."""
        self._emit_(VerboseLevel.Info, 5, content, args)

    def _alert_(self, content, *args) -> None:
        """Logs at Alert: conditions warranting attention but not yet a warning."""
        self._emit_(VerboseLevel.Alert, 4, content, args)

    def _warning_(self, content, *args) -> None:
        """Logs at Warning: recoverable conditions that changed behavior."""
        self._emit_(VerboseLevel.Warning, 3, content, args)

    def _error_(self, content, *args) -> None:
        """Logs at Error: an operation failed."""
        self._emit_(VerboseLevel.Error, 2, content, args)

    def _exception_(self, content, *args) -> None:
        """Logs at Exception: the most severe level, conventionally carrying a traceback."""
        self._emit_(VerboseLevel.Exception, 1, content, args)

    # The six level methods are class attributes that _rebind_ swaps between the emitting body and _dummy_, so a
    # suppressed record costs one call to a no-op instead of a call plus a Gate comparison
    debug = _debug_
    info = _info_
    alert = _alert_
    warning = _warning_
    error = _error_
    exception = _exception_

    @classmethod
    def _rebind_(cls, gate: int) -> None:
        """
        Binds each level method to its emitting body when some enabled sink accepts that level, and to _dummy_ otherwise.

        Installed once as the LoggerAPI rebind hook, so every refresh of the dispatch tables keeps the methods in step
        with the Gate. The methods are set on LoggingAPI itself, which every logger instance shares.

        Args:
            gate: The most verbose level value any enabled sink accepts.
        """
        LoggingAPI.debug = LoggingAPI._debug_ if gate >= 6 else LoggingAPI._dummy_
        LoggingAPI.info = LoggingAPI._info_ if gate >= 5 else LoggingAPI._dummy_
        LoggingAPI.alert = LoggingAPI._alert_ if gate >= 4 else LoggingAPI._dummy_
        LoggingAPI.warning = LoggingAPI._warning_ if gate >= 3 else LoggingAPI._dummy_
        LoggingAPI.error = LoggingAPI._error_ if gate >= 2 else LoggingAPI._dummy_
        LoggingAPI.exception = LoggingAPI._exception_ if gate >= 1 else LoggingAPI._dummy_

    def failure(self, content, *args) -> None:
        """Logs a failed operation once at Error and once at Exception, building the message a single time."""
        if LoggerAPI.Gate < 1: return
        try: message = content() if callable(content) else content
        except Exception as error:
            LoggerAPI._fallback_(error, "Emit")
            return
        if LoggerAPI.Gate >= 2: self._emit_(VerboseLevel.Error, 2, message, args)
        self._emit_(VerboseLevel.Exception, 1, message, args)

    def critical(self, content, *args) -> None:
        """Logs at Exception; provided so standard library callers behave sensibly."""
        self.exception(content, *args)

    def log(self, level, content, *args) -> None:
        """
        Logs at a level chosen at runtime.

        Args:
            level: A member, a member name, or a standard library severity; Silent is dropped.
            content: A callable returning the message, or the message itself.
            args: Optional standard library percent formatting arguments.

        Raises:
            KeyError: The level is a name that is not a member.
            TypeError: The level is neither a member, a name, nor an integer.
        """
        level = VerboseLevel.resolve(level)
        if LoggerAPI.Gate < level.value or level is VerboseLevel.Silent: return
        self._emit_(level, level.value, content, args)

    @classmethod
    def install(cls, logger: "LoggingAPI" = None, stdlib: bool = True, hooks: bool = True, level: VerboseLevel = VerboseLevel.Warning) -> "LoggingAPI":
        """
        Captures records and crashes that would otherwise never reach these sinks.

        Third party libraries log through the standard library, and uncaught exceptions go straight
        to standard error, so neither appears in the framework's own output by default. This routes
        both in. Existing hooks are chained rather than replaced, so tracebacks still print normally.

        Args:
            logger: The logger receiving captured output; one is created when omitted.
            stdlib: Whether to attach the bridge to the standard library root logger.
            hooks: Whether to install the interpreter, thread and notebook cell exception hooks.
            level: The minimum severity captured from the standard library.

        Returns:
            The logger receiving captured output.
        """
        logger = logger if logger is not None else cls("Runtime", "Capture", identify=False)
        # A failing standard library handler must not print its own traceback to standard error
        logging.raiseExceptions = False
        if stdlib:
            root = logging.getLogger()
            # Removing earlier bridges makes a repeated install idempotent instead of doubling every record
            for handler in [handler for handler in root.handlers if isinstance(handler, BridgeAPI)]: root.removeHandler(handler)
            root.addHandler(BridgeAPI(logger, level))
            # Lower the root level only when it would filter out records the bridge asked for
            if root.level == logging.NOTSET or root.level > level.Standard: root.setLevel(level.Standard)
        if hooks:
            origin, beginning = sys.excepthook, threading.excepthook
            def _excepthook_(kind, value, trace) -> None:
                """Logs an uncaught exception with its traceback, flushes, then delegates to the previous hook."""
                logger.exception(lambda: f"Runtime Exception: Uncaught · {kind.__name__}\n{cls._trace_(kind, value, trace)}")
                logger.flush()
                origin(kind, value, trace)
            def _threadhook_(arguments) -> None:
                """Logs an exception uncaught in a thread with its traceback, flushes, then delegates to the previous hook."""
                logger.exception(lambda: f"Thread Exception: Uncaught · {arguments.thread.name if arguments.thread else 'Unknown'} · {arguments.exc_type.__name__}\n{cls._trace_(arguments.exc_type, arguments.exc_value, arguments.exc_traceback)}")
                logger.flush()
                beginning(arguments)
            sys.excepthook, threading.excepthook = _excepthook_, _threadhook_
            # IPython runs cells under its own handler and never reaches sys.excepthook, so a notebook needs its own hook
            shell = cls._shell_()
            if shell is not None:
                def _cellhook_(owner, kind, value, trace, tb_offset=None):
                    """Logs an exception raised in a notebook cell, flushes, then lets the shell show its traceback as usual."""
                    logger.exception(lambda: f"Cell Exception: Uncaught · {kind.__name__}\n{cls._trace_(kind, value, trace)}")
                    logger.flush()
                    owner.showtraceback((kind, value, trace), tb_offset=tb_offset)
                shell.set_custom_exc((Exception,), _cellhook_)
        return logger

    @staticmethod
    def _shell_():
        """
        Returns the running IPython shell, or None outside IPython.

        A process that never imported IPython is not running inside it, so the probe never imports IPython itself:
        that import alone costs a plain script a large fraction of a second.

        Returns:
            The shell, or None when IPython is absent, not running, or the probe fails.
        """
        if "IPython" not in sys.modules: return None
        try: return find_ipython()
        except Exception: return None

    def __enter__(self):
        """Opens and locks every sink on the outermost entry; never raises, since a sink that cannot open is reported and isolated."""
        LoggingAPI._depth_ += 1
        if LoggingAPI._depth_ == 1:
            for sink in LoggerAPI.Registry:
                sink.open()
                sink.lock()
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback) -> bool:
        """Unlocks, flushes and closes every sink on the outermost exit; never raises and never suppresses the block's exception."""
        LoggingAPI._depth_ = max(0, LoggingAPI._depth_ - 1)
        if LoggingAPI._depth_ == 0:
            for sink in LoggerAPI.Registry:
                sink.unlock()
                sink.flush()
                sink.close()
        return False

    def guard(self, func: Callable):
        """
        Wraps a function so its lifetime is logged and its failures are recorded before propagating.

        The wrapped call runs inside this logger's context, so sinks are opened and configuration is
        locked for its duration. Exceptions are logged with their traceback and then re-raised; the
        decorator observes, it does not swallow. Entering and leaving the context never raise, since a
        sink that cannot open or close is reported and isolated, so the function always runs and its
        own result or exception is never replaced by a logging failure.

        Args:
            func: The function to wrap.

        Returns:
            The wrapped function.
        """
        @wraps(func)
        def wrapper(*args, **kwargs):
            """Runs the wrapped function inside the logging context, logging its start, failure and end."""
            # Entered before the try, so the finally always balances exactly one enter
            self.__enter__()
            try:
                self.debug(lambda: f"Initiated @ {func.__name__}")
                return func(*args, **kwargs)
            except Exception as error:
                self.exception(lambda: f"Failed @ {func.__name__}")
                self.exception(lambda error=error: self._trace_(type(error), error, error.__traceback__))
                raise
            finally:
                self.debug(lambda: f"Terminated @ {func.__name__}")
                self.__exit__(None, None, None)
        return wrapper

class BridgeAPI(logging.Handler):
    """
    Standard library handler forwarding third party records into the framework sinks.

    Installed on the root logger by LoggingAPI.install(), this is what makes libraries that log
    through the standard library visible in the framework's own output, tracebacks included. It is
    deliberately one directional: records travel from the standard library into these sinks, never
    the other way, so there is no possibility of a loop.
    """

    def __init__(self, logger: LoggingAPI, level: VerboseLevel = VerboseLevel.Warning) -> None:
        """
        Args:
            logger: The framework logger receiving the forwarded records.
            level: The minimum severity forwarded, applied as the handler's standard library level.
        """
        super().__init__(level=level.Standard)
        self._logger_: LoggingAPI = logger

    @property
    def Logger(self) -> LoggingAPI:
        """Returns the framework logger receiving the forwarded records."""
        return self._logger_

    def emit(self, record: logging.LogRecord) -> None:
        """
        Forwards one standard library record into the framework sinks, prefixed with its logger name; never raises.

        Args:
            record: The standard library record, its traceback appended when it carries one.
        """
        try:
            level = VerboseLevel.standard(record.levelno)
            message = record.getMessage()
            if record.exc_info: message = f"{message}\n{LoggingAPI._trace_(*record.exc_info)}"
            self._logger_._emit_(level, level.value, f"{record.name}: {message}")
        except Exception as error:
            LoggerAPI._fallback_(error, "Emit")

    def handleError(self, record: logging.LogRecord) -> None:
        """Ignores handler errors: emit() already reports its own failures on the fallback channel."""
        pass

# Logger.py cannot import the façade, so the façade installs its rebinder once and applies the current Gate
LoggerAPI._rebind_ = LoggingAPI._rebind_
LoggerAPI.refresh()
atexit.register(LoggingAPI.terminate)