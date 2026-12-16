"""Resilience tests: logging never raises into the caller, whatever fails underneath.

Covers raising message builders, hostile content, broken sinks (open, write, flush, close), unwritable volumes,
a missing or broken standard error fallback, unbalanced contexts, and unusual messages (very long, multi-line,
None, non-string).
"""
import sys
import threading

import pytest

from Library.Utility.Service import ServiceAPI
from Library.Logging import LoggerAPI, LoggingAPI, VerboseLevel, VolumeAPI

def test_raising_lambda_never_propagates(recorder):
    """A message builder that raises is swallowed by info()."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Raiser")
    def explode():
        """Raises in place of building the message."""
        raise ValueError("message build failed")
    log.info(explode)

def test_raising_lambda_never_propagates_through_failure(recorder):
    """A raising message builder is swallowed by failure(), and later failure() calls still write."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Raiser")
    def explode():
        """Raises in place of building the message."""
        raise ValueError("message build failed")
    log.failure(explode)
    log.failure(lambda: "still working")
    # failure() logs once at Error and once at Exception, hence two matches
    assert len(recorder.matching("still working")) == 2

def test_raising_lambda_does_not_stop_later_records(recorder):
    """A raising message builder leaves the logger working for the next record."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Raiser")
    def explode():
        """Raises in place of building the message."""
        raise ValueError("boom")
    log.info(explode)
    log.info(lambda: "still working")
    assert any("still working" in line for line in recorder.written)

def test_content_with_broken_repr_never_propagates(recorder):
    """A message object whose __str__ raises is swallowed."""
    recorder.set_level(VerboseLevel.Debug)
    class Hostile:
        """A message object that cannot be rendered as text."""

        def __str__(self):
            """Raises instead of returning a string."""
            raise RuntimeError("no string for you")
    log = LoggingAPI("Hostile")
    log.info(lambda: Hostile())

def test_percent_formatting_mismatch_never_propagates(recorder):
    """Percent arguments that do not match the format string are swallowed."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Percent")
    log.info("only %s here", "one", "two")

def test_unwritable_directory_never_propagates(tmp_path):
    """A folder path occupied by a regular file never raises into the caller."""
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI.file.close()
    LoggingAPI.file.set_path(tmp_path / "file.txt")
    # A regular file sits where the log folder should be, so creating the folder fails
    (tmp_path / "file.txt").write_text("not a directory", encoding="utf-8")
    LoggingAPI("Blocked").info(lambda: "should not raise")

def test_sink_that_raises_on_open_never_propagates(recorder):
    """A sink whose open fails is swallowed."""
    def explode():
        """Raises in place of opening the sink."""
        raise OSError("cannot open")
    recorder._open_ = explode
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("Opener").info(lambda: "should not raise")

def test_sink_that_raises_on_write_never_propagates(recorder):
    """A sink whose write fails is swallowed."""
    def explode(line):
        """Raises in place of writing the line."""
        raise OSError("cannot write")
    recorder._write_ = explode
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("Writer").info(lambda: "should not raise")

def test_a_broken_sink_does_not_block_a_healthy_one(recorder, lines):
    """A sink whose write fails still lets the same record reach the file sink."""
    def explode(line):
        """Raises in place of writing the line."""
        raise OSError("cannot write")
    recorder._write_ = explode
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI("Mixed").info(lambda: "reaches the file")
    assert any("reaches the file" in line for line in lines())

def test_sink_that_raises_on_flush_never_propagates(recorder):
    """A sink whose flush fails is swallowed."""
    def explode():
        """Raises in place of flushing the sink."""
        raise OSError("cannot flush")
    recorder.open()
    recorder._flush_ = explode
    recorder.flush()

def test_sink_that_raises_on_close_leaves_it_closed(recorder, diagnostics):
    """A sink whose close fails is still marked closed and reports the failure once."""
    def explode():
        """Raises in place of closing the sink."""
        raise OSError("cannot close")
    recorder.open()
    recorder._close_ = explode
    recorder.close()
    assert recorder._opened_ is False
    assert diagnostics.lines == ["Logging Recorder Close: Failed · OSError · cannot close"]

def test_an_interrupted_close_still_marks_the_sink_closed(recorder):
    """An interrupt raised while closing propagates, and the sink is marked closed all the same."""
    def interrupt():
        """Raises an interrupt in place of closing the sink."""
        raise KeyboardInterrupt
    recorder.open()
    recorder._close_ = interrupt
    with pytest.raises(KeyboardInterrupt):
        recorder.close()
    assert recorder._opened_ is False

class FailingVolumeAPI(VolumeAPI):
    """A volume that can never open its file, as on a read-only filesystem."""

    def start(self, name):
        """
        Refuses to open the file.

        Raises:
            PermissionError: Always.
        """
        raise PermissionError("Read-only file system")

def test_with_on_an_unwritable_volume_never_raises_and_reports_once(recorder, diagnostics):
    """An unwritable volume marks the file sink failed, reports once and leaves the other sinks writing."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_volume(FailingVolumeAPI())
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Blocked")
    with log:
        for index in range(3): log.info(lambda index=index: f"Record {index}")
    assert diagnostics.lines == ["Logging File Open: Failed · PermissionError · Read-only file system"]
    assert LoggingAPI.file.Failed is True
    assert len(recorder.matching("Record ")) == 3

def test_a_guarded_function_runs_when_the_file_cannot_open(recorder, diagnostics):
    """A guarded function still runs and returns, and the context depth unwinds, when the file cannot open."""
    LoggingAPI.file.set_volume(FailingVolumeAPI())
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Guard")
    @log.guard
    def working():
        """Returns a fixed value to prove the guarded call ran."""
        return 42
    assert working() == 42
    assert LoggingAPI._depth_ == 0

def test_reconfiguring_re_enables_a_failed_sink(tmp_path, diagnostics, lines):
    """Setting a new path clears the failed state and the file sink writes again."""
    LoggingAPI.file.set_volume(FailingVolumeAPI())
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Retry")
    log.info(lambda: "Lost")
    assert LoggingAPI.file.Failed is True and LoggingAPI.file.accepts(VerboseLevel.Info) is False
    LoggingAPI.file.set_path(tmp_path)
    assert LoggingAPI.file.Failed is False
    log.info(lambda: "Recovered")
    assert any("Recovered" in line for line in lines())

def test_a_failed_sink_leaves_the_gate_and_rebinds_the_level_methods(diagnostics):
    """A failed file sink lowers the shared gate and rebinds the level methods to the no-op."""
    LoggingAPI.file.set_volume(FailingVolumeAPI())
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI("Gate").debug(lambda: "Opens And Fails")
    assert LoggerAPI.Gate == 0
    assert LoggingAPI.debug is LoggingAPI._dummy_

def test_fallback_survives_a_missing_stderr(monkeypatch, recorder):
    """The standard error fallback for a failing sink tolerates sys.__stderr__ being None."""
    monkeypatch.setattr(sys, "__stderr__", None)
    def explode(line):
        """Raises in place of writing the line."""
        raise OSError("cannot write")
    recorder._write_ = explode
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("NoStderr").info(lambda: "should not raise")

def test_fallback_survives_a_broken_stderr(monkeypatch, recorder):
    """The standard error fallback for a failing sink tolerates a sys.__stderr__ that raises."""
    class Broken:
        """A standard error stream that cannot be written."""

        def write(self, text):
            """Raises instead of writing."""
            raise OSError("stderr gone")
    monkeypatch.setattr(sys, "__stderr__", Broken())
    def explode(line):
        """Raises in place of writing the line."""
        raise OSError("cannot write")
    recorder._write_ = explode
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("BrokenStderr").info(lambda: "should not raise")

def test_guard_still_closes_after_failure(recorder):
    """A guarded function that raises propagates its error and still unwinds the context depth."""
    log = LoggingAPI("Guard")
    @log.guard
    def failing():
        """Raises to exercise the guard's exit path."""
        raise RuntimeError("inner")
    with pytest.raises(RuntimeError):
        failing()
    assert LoggingAPI._depth_ == 0

def test_a_guarded_function_keeps_its_own_exception_when_a_sink_cannot_close(recorder, diagnostics):
    """A sink failing to close never replaces the guarded function's own exception, and the depth unwinds."""
    def explode():
        """Raises in place of closing the sink."""
        raise OSError("cannot close")
    recorder._close_ = explode
    log = LoggingAPI("Guard")
    @log.guard
    def failing():
        """Raises the function's own error."""
        raise KeyError("own failure")
    with pytest.raises(KeyError):
        failing()
    assert LoggingAPI._depth_ == 0
    assert diagnostics.matching("Recorder Close: Failed")

def test_nested_contexts_keep_the_depth_with_a_failed_sink(recorder, diagnostics):
    """A sink that cannot open never unbalances nested contexts, and its failure is reported once."""
    def explode():
        """Raises in place of opening the sink."""
        raise OSError("cannot open")
    recorder._open_ = explode
    log = LoggingAPI("Depth")
    with log:
        with log:
            assert LoggingAPI._depth_ == 2
        assert LoggingAPI._depth_ == 1
    assert LoggingAPI._depth_ == 0
    assert len(diagnostics.matching("Recorder Open: Failed")) == 1

def test_unbalanced_exit_cannot_drive_depth_negative(recorder):
    """Exiting a context that was never entered leaves the depth at zero."""
    log = LoggingAPI("Unbalanced")
    log.__exit__(None, None, None)
    log.__exit__(None, None, None)
    assert LoggingAPI._depth_ == 0

def test_logging_before_any_configuration_never_raises():
    """A record from a fresh logger never raises before its caller configures any sink."""
    LoggingAPI("Fresh").debug(lambda: "no configuration yet")

def test_very_long_message_is_written(tmp_path, lines):
    """A 200 000 character message is written whole when rotation is off."""
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_rotation(size=0)
    payload = "z" * 200000
    LoggingAPI("Long").info(lambda: payload)
    assert any(len(line) > 199999 for line in lines())

def test_message_with_embedded_newlines_is_written(tmp_path, lines):
    """A message with embedded newlines is written as one physical line per message line."""
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI("Multi").info(lambda: "first\nsecond\nthird")
    assert len(lines()) == 3

def test_none_message_never_raises(recorder):
    """A None message is accepted without raising."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("Nil").info(None)

def test_non_string_message_is_rendered(recorder):
    """A non-string message is rendered through str()."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI("Number").info(lambda: 42)
    assert "42" in recorder.written[0]

def test_a_service_collected_while_the_file_is_locked_never_waits_for_it():
    """Collecting a service on one thread ends although another thread holds the file sink's lock, as it does while it starts the upload thread."""
    class IdleServiceAPI(ServiceAPI):
        """A service that never connected."""

        def disconnected(self) -> bool:
            """Returns True."""
            return True

    LoggingAPI.file.set_level(VerboseLevel.Debug)
    service = IdleServiceAPI()
    collector = threading.Thread(target=service.__del__, daemon=True)
    with LoggingAPI.file._lock_:
        collector.start()
        collector.join(5)
        assert not collector.is_alive()