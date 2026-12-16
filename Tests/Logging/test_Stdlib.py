"""Tests for the exchange with the standard library: the facade as a `logging.Logger`, the bridge and the exception hooks.

`LoggingAPI.install` routes third-party records (`BridgeAPI` on the root logger) and uncaught exceptions (interpreter,
thread and notebook cell hooks) into the framework sinks.
"""
import sys
import logging
import threading

import pytest

from Library.Logging import LoggingAPI, BridgeAPI, VerboseLevel

def test_facade_is_a_standard_logger():
    """The facade can be handed to code that expects a `logging.Logger`."""
    assert isinstance(LoggingAPI("Std"), logging.Logger)

def test_facade_exposes_standard_logger_attributes():
    """The facade has the name, handlers and propagate attributes of a standard logger, and never propagates."""
    log = LoggingAPI("Std")
    assert log.name == "test_Stdlib"
    assert log.handlers == []
    assert log.propagate is False

def test_facade_accepts_standard_handlers():
    """Standard handlers can be added to the facade and removed from it."""
    log = LoggingAPI("Std")
    handler = logging.NullHandler()
    log.addHandler(handler)
    assert handler in log.handlers
    log.removeHandler(handler)

def test_standard_percent_formatting(recorder):
    """Percent arguments are applied to a plain string message."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("Percent").info("value %s and %d", "text", 7)
    assert "value text and 7" in recorder.written[0]

def test_level_names_are_registered_with_standard_logging():
    """The standard library renders every framework level under its framework name."""
    for level in VerboseLevel:
        if level is VerboseLevel.Silent: continue
        assert logging.getLevelName(level.Standard) == level.name

def test_bridge_captures_third_party_records(recorder):
    """A third-party record reaches the sinks, prefixed with its logger's name."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False, level=VerboseLevel.Warning)
    logging.getLogger("third.party").warning("external warning")
    assert any("third.party: external warning" in line for line in recorder.written)

def test_bridge_includes_the_traceback(recorder):
    """A third-party record carrying an exception is written with its traceback."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False, level=VerboseLevel.Warning)
    try: raise ValueError("external boom")
    except ValueError: logging.getLogger("third.party").exception("external crash")
    joined = "\n".join(recorder.written)
    assert "ValueError: external boom" in joined
    assert "Traceback" in joined

def test_bridge_maps_standard_levels(recorder):
    """A forwarded record keeps its severity, with CRITICAL mapped to Exception."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False, level=VerboseLevel.Debug)
    third = logging.getLogger("third.party.levels")
    # The logger's own level must let everything through, so only the bridge's level decides
    third.setLevel(logging.DEBUG)
    third.error("an error")
    third.critical("a critical")
    assert recorder.formatted[-2][0] is VerboseLevel.Error
    assert recorder.formatted[-1][0] is VerboseLevel.Exception

def test_bridge_respects_its_level(recorder):
    """A third-party record below the bridge's level is not forwarded."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False, level=VerboseLevel.Error)
    logging.getLogger("third.party.quiet").warning("filtered out")
    assert not any("filtered out" in line for line in recorder.written)

def test_install_is_idempotent(recorder):
    """Installing twice leaves one bridge, so records are not written twice."""
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False)
    bridges = [handler for handler in logging.getLogger().handlers if isinstance(handler, BridgeAPI)]
    assert len(bridges) == 1

def test_install_returns_a_logger():
    """`install` without a logger creates one and returns it."""
    assert isinstance(LoggingAPI.install(hooks=False, stdlib=False), LoggingAPI)

def test_bridge_never_raises_on_a_broken_record(recorder):
    """A record whose arguments do not match its format string never raises."""
    recorder.set_level(VerboseLevel.Debug)
    bridge = BridgeAPI(LoggingAPI("Capture"), VerboseLevel.Debug)
    # Two placeholders and one argument: rendering this record raises
    record = logging.LogRecord("n", logging.ERROR, "f.py", 1, "bad %s %s", ("only-one",), None)
    bridge.emit(record)

def test_standard_disable_silences_third_party(recorder):
    """`logging.disable` still silences third-party records before they reach the bridge."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.install(LoggingAPI("Capture"), hooks=False, level=VerboseLevel.Warning)
    logging.disable(logging.CRITICAL)
    try:
        logging.getLogger("third.party.disabled").error("suppressed")
    finally:
        logging.disable(logging.NOTSET)
    assert not any("suppressed" in line for line in recorder.written)

def test_excepthook_logs_and_delegates(recorder, monkeypatch):
    """An uncaught exception is logged with its name and then passed to the previous hook."""
    recorder.set_level(VerboseLevel.Debug)
    seen = []
    # Replaced before install, so this is the hook the installed one must delegate to
    monkeypatch.setattr("sys.excepthook", lambda kind, value, trace: seen.append(kind))
    LoggingAPI.install(LoggingAPI("Capture"), stdlib=False, hooks=True)
    import sys
    try: raise KeyError("uncaught")
    except KeyError: sys.excepthook(*sys.exc_info())
    joined = "\n".join(recorder.written)
    assert "Runtime Exception: Uncaught" in joined
    assert "KeyError" in joined
    assert seen == [KeyError]

def test_thread_excepthook_logs_and_delegates(recorder, monkeypatch):
    """An exception uncaught in a thread is logged and then passed to the previous hook."""
    recorder.set_level(VerboseLevel.Debug)
    seen = []
    # Replaced before install, so this is the hook the installed one must delegate to
    monkeypatch.setattr(threading, "excepthook", lambda arguments: seen.append(arguments.exc_type))
    LoggingAPI.install(LoggingAPI("Capture"), stdlib=False, hooks=True)
    def failing():
        """Raises, to end the thread with an uncaught exception."""
        raise RuntimeError("thread boom")
    thread = threading.Thread(target=failing)
    thread.start()
    thread.join(timeout=5)
    joined = "\n".join(recorder.written)
    assert "Thread Exception: Uncaught" in joined
    assert "RuntimeError: thread boom" in joined
    assert seen == [RuntimeError]

def test_standard_raise_exceptions_is_disabled():
    """`install` stops standard handlers from printing their own failures."""
    LoggingAPI.install(hooks=False, stdlib=True)
    assert logging.raiseExceptions is False

def test_isolation_restores_the_error_switch_and_the_console_color(tmp_path):
    """The `isolate` fixture puts back `logging.raiseExceptions`, which install() turns off, and the console's color."""
    from Tests.Logging.conftest import isolate
    before = (logging.raiseExceptions, LoggingAPI.console._color_)
    # A nested run of the fixture: its teardown must undo what the body changed
    run = isolate.__wrapped__(tmp_path)
    next(run)
    LoggingAPI.install(hooks=False, stdlib=True)
    LoggingAPI.console.set_color(not before[1])
    next(run, None)
    assert (logging.raiseExceptions, LoggingAPI.console._color_) == before

class ShellAPI:
    """A stand-in for the running IPython shell that keeps the installed cell handler and what it was asked to show."""

    def __init__(self):
        """Starts with no handler installed and no traceback shown."""
        self.custom = None
        self.shown = []

    def set_custom_exc(self, kinds, handler):
        """Keeps the exception types and their handler, as IPython does."""
        self.custom = (kinds, handler)

    def showtraceback(self, info, tb_offset=None):
        """Records the type of the exception IPython would display."""
        self.shown.append(info[0])

def test_a_notebook_cell_error_is_logged_and_still_shown(recorder, monkeypatch):
    """An exception in a notebook cell is logged, and the notebook still shows its traceback."""
    recorder.set_level(VerboseLevel.Debug)
    shell = ShellAPI()
    # The shell is only looked up once IPython is imported, so an empty module stands in when it is not
    monkeypatch.setitem(sys.modules, "IPython", sys.modules.get("IPython") or type(sys)("IPython"))
    monkeypatch.setattr("Library.Logging.Logging.find_ipython", lambda: shell)
    # Set to their own values so monkeypatch puts the real hooks back after install replaces them
    monkeypatch.setattr("sys.excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    LoggingAPI.install(LoggingAPI("Capture"), stdlib=False, hooks=True)
    kinds, handler = shell.custom
    assert kinds == (Exception,)
    try: raise ValueError("cell boom")
    except ValueError as error: handler(shell, type(error), error, error.__traceback__)
    joined = "\n".join(recorder.written)
    assert "Cell Exception: Uncaught · ValueError" in joined and "cell boom" in joined
    assert shell.shown == [ValueError]

def test_no_cell_hook_outside_ipython(monkeypatch):
    """`install` never probes IPython in a process that did not import it."""
    monkeypatch.delitem(sys.modules, "IPython", raising=False)
    monkeypatch.setattr("Library.Logging.Logging.find_ipython", lambda: pytest.fail("Probed IPython"))
    # Set to their own values so monkeypatch puts the real hooks back after install replaces them
    monkeypatch.setattr("sys.excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    LoggingAPI.install(LoggingAPI("Capture"), stdlib=False, hooks=True)