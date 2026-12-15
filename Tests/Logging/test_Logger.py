"""Tests for `LoggerAPI`, the sink base: levels, defaults, locking, routing targets, lifecycle, failure isolation and timestamps."""
import pytest

from Library.Logging import LoggerAPI, LoggingAPI, VerboseLevel

def test_registry_contains_the_shared_sinks():
    """The console and file sinks register themselves on creation."""
    assert LoggingAPI.console in LoggerAPI.Registry
    assert LoggingAPI.file in LoggerAPI.Registry

def test_set_level_changes_level(recorder):
    """`set_level` changes the sink's level."""
    recorder.set_level(VerboseLevel.Warning)
    assert recorder.Level is VerboseLevel.Warning

def test_set_level_accepts_name_and_integer(recorder):
    """`set_level` accepts a name and a stdlib integer as well as a member."""
    recorder.set_level("Error")
    assert recorder.Level is VerboseLevel.Error
    recorder.set_level(20)
    assert recorder.Level is VerboseLevel.Info

def test_set_level_is_skipped_when_already_set(recorder):
    """Setting the current level again leaves the routing targets untouched."""
    recorder.set_level(VerboseLevel.Info)
    before = list(LoggerAPI.Targets[VerboseLevel.Info.value])
    recorder.set_level(VerboseLevel.Info)
    assert LoggerAPI.Targets[VerboseLevel.Info.value] == before

def test_default_level_is_recorded_and_reset(recorder):
    """`default=True` records the level that `reset_level` returns to."""
    recorder.set_level(VerboseLevel.Warning, default=True)
    recorder.set_level(VerboseLevel.Debug)
    assert recorder.Level is VerboseLevel.Debug
    recorder.reset_level()
    assert recorder.Level is VerboseLevel.Warning

def test_set_default_level_alone_does_not_change_current(recorder):
    """`set_default_level` records the default without changing the current level."""
    recorder.set_level(VerboseLevel.Debug)
    recorder.set_default_level(VerboseLevel.Error)
    assert recorder.Level is VerboseLevel.Debug
    assert recorder.Default is VerboseLevel.Error

def test_temporary_restores_previous_level(recorder):
    """`temporary` applies a level inside the block and restores the previous one after it."""
    recorder.set_level(VerboseLevel.Warning)
    with recorder.temporary(VerboseLevel.Debug):
        assert recorder.Level is VerboseLevel.Debug
    assert recorder.Level is VerboseLevel.Warning

def test_temporary_restores_on_exception(recorder):
    """`temporary` restores the previous level when the block raises."""
    recorder.set_level(VerboseLevel.Warning)
    with pytest.raises(RuntimeError):
        with recorder.temporary(VerboseLevel.Debug):
            raise RuntimeError("boom")
    assert recorder.Level is VerboseLevel.Warning

def test_temporary_restores_previous_not_default(recorder):
    """`temporary` restores the level in force before it, not the default."""
    recorder.set_level(VerboseLevel.Error, default=True)
    recorder.set_level(VerboseLevel.Info)
    with recorder.temporary(VerboseLevel.Debug):
        pass
    assert recorder.Level is VerboseLevel.Info

def test_lock_blocks_level_changes(recorder):
    """A locked sink ignores `set_level`."""
    recorder.set_level(VerboseLevel.Info)
    recorder.lock()
    recorder.set_level(VerboseLevel.Debug)
    assert recorder.Level is VerboseLevel.Info

def test_unlock_restores_level_changes(recorder):
    """`unlock` lets `set_level` work again."""
    recorder.set_level(VerboseLevel.Info)
    recorder.lock()
    recorder.unlock()
    recorder.set_level(VerboseLevel.Debug)
    assert recorder.Level is VerboseLevel.Debug

def test_temporary_bypasses_the_lock(recorder):
    """`temporary` applies its level even on a locked sink, then restores it."""
    recorder.set_level(VerboseLevel.Info)
    recorder.lock()
    with recorder.temporary(VerboseLevel.Debug):
        assert recorder.Level is VerboseLevel.Debug
    assert recorder.Level is VerboseLevel.Info

def test_lock_blocks_enable_and_disable(recorder):
    """A locked sink ignores `disable`."""
    recorder.lock()
    recorder.disable()
    assert recorder.Enabled is True

def test_disable_removes_sink_from_targets(recorder):
    """`disable` removes the sink from the routing targets."""
    recorder.set_level(VerboseLevel.Debug)
    assert recorder in LoggerAPI.Targets[VerboseLevel.Debug.value]
    recorder.disable()
    assert recorder not in LoggerAPI.Targets[VerboseLevel.Debug.value]

def test_enable_restores_sink_to_targets(recorder):
    """`enable` puts a disabled sink back into the routing targets."""
    recorder.set_level(VerboseLevel.Debug)
    recorder.disable()
    recorder.enable()
    assert recorder in LoggerAPI.Targets[VerboseLevel.Debug.value]

def test_gate_is_the_most_verbose_enabled_sink(recorder):
    """The gate is the most verbose level of any enabled sink."""
    # Silence the shared sinks so only the recorder sets the gate at first
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    recorder.set_level(VerboseLevel.Warning)
    assert LoggerAPI.Gate == VerboseLevel.Warning.value
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    assert LoggerAPI.Gate == VerboseLevel.Debug.value

def test_gate_ignores_disabled_sinks(recorder):
    """A disabled sink does not hold the gate open."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    recorder.set_level(VerboseLevel.Debug)
    recorder.disable()
    assert LoggerAPI.Gate == VerboseLevel.Silent.value

def test_targets_are_monotonic(recorder):
    """Each level's targets are a subset of the targets of every less verbose level."""
    recorder.set_level(VerboseLevel.Info)
    for value in range(1, 7):
        assert set(LoggerAPI.Targets[value]).issubset(set(LoggerAPI.Targets[value - 1]))

def test_accepts_matches_targets(recorder):
    """`accepts` is true for the sink's level and every less verbose one only."""
    recorder.set_level(VerboseLevel.Warning)
    assert recorder.accepts(VerboseLevel.Exception) is True
    assert recorder.accepts(VerboseLevel.Warning) is True
    assert recorder.accepts(VerboseLevel.Alert) is False
    assert recorder.accepts(VerboseLevel.Debug) is False

def test_silent_sink_accepts_nothing(recorder):
    """A `Silent` sink accepts no real level."""
    recorder.set_level(VerboseLevel.Silent)
    for level in VerboseLevel:
        if level is VerboseLevel.Silent: continue
        assert recorder.accepts(level) is False

def test_open_is_idempotent(recorder):
    """Opening twice leaves the sink opened."""
    recorder.open()
    recorder.open()
    assert recorder._opened_ is True

def test_close_is_idempotent(recorder):
    """Closing twice leaves the sink closed."""
    recorder.open()
    recorder.close()
    recorder.close()
    assert recorder._opened_ is False

def test_flush_on_closed_sink_is_safe(recorder):
    """Flushing a sink that was never opened does not raise."""
    recorder.flush()

def test_write_opens_lazily(recorder):
    """The first write opens the sink and lands."""
    assert recorder._opened_ is False
    recorder.write(VerboseLevel.Info, "moment", "", "", "message")
    assert recorder._opened_ is True
    assert recorder.written

def test_write_failure_never_propagates(recorder, capsys):
    """A failing `_write_` never raises into the caller."""
    def explode(line):
        """Fails like a full disk."""
        raise OSError("disk on fire")
    recorder._write_ = explode
    recorder.write(VerboseLevel.Info, "moment", "", "", "message")

def test_format_failure_never_propagates(recorder):
    """A failing `_format_` never raises into the caller."""
    def explode(*args):
        """Fails like a broken format."""
        raise ValueError("bad format")
    recorder._format_ = explode
    recorder.write(VerboseLevel.Info, "moment", "", "", "message")

def test_stamp_is_utc():
    """`stamp` renders UTC whatever the local time zone."""
    assert LoggerAPI.stamp(0.0) == "1970-01-01 00:00:00.000"
    assert LoggerAPI.stamp(1_700_000_000.0) == "2023-11-14 22:13:20.000"

def test_stamp_is_millisecond_precise():
    """`stamp` renders exactly the milliseconds of the moment."""
    assert LoggerAPI.stamp(1_700_000_000.0).endswith(".000")
    assert LoggerAPI.stamp(1_700_000_000.123).endswith(".123")
    assert LoggerAPI.stamp(1_700_000_000.999).endswith(".999")

def test_stamp_never_overflows_milliseconds():
    """A fraction close to one second still renders three digits, never `1000`."""
    for fraction in (0.0, 0.4999, 0.9999, 0.99999999):
        assert len(LoggerAPI.stamp(1_700_000_000 + fraction).split(".")[-1]) == 3

def test_stamp_advances_across_seconds():
    """The cached second prefix is refreshed when the second changes."""
    first = LoggerAPI.stamp(1_700_000_000.5)
    second = LoggerAPI.stamp(1_700_000_001.5)
    assert first != second
    assert first.split(".")[0] != second.split(".")[0]

def test_fork_hooks_reach_every_sink(recorder):
    """The three fork hooks run the matching hook of every registered sink, in order."""
    seen = []
    recorder._suspend_ = lambda: seen.append("suspend")
    recorder._resume_ = lambda: seen.append("resume")
    recorder._forked_ = lambda: seen.append("forked")
    LoggerAPI._before_fork_()
    LoggerAPI._after_fork_parent_()
    LoggerAPI._after_fork_child_()
    assert seen == ["suspend", "resume", "forked"]

def test_fork_hooks_never_raise(recorder):
    """A sink hook that raises never escapes a fork hook, which runs inside os.fork."""
    def explode():
        """Raises in place of a sink hook."""
        raise RuntimeError("hook failure")
    recorder._suspend_ = recorder._resume_ = recorder._forked_ = explode
    LoggerAPI._before_fork_()
    LoggerAPI._after_fork_parent_()
    LoggerAPI._after_fork_child_()