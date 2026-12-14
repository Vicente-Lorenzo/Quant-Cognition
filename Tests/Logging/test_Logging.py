"""Tests for `LoggingAPI`, the facade: lazy messages, level routing, tags, the locking context, guard() and method rebinding.

The `recorder` fixture is an extra in-memory sink: `written` holds its lines, and `formatted` the parts of each record as
(level, moment, head, tail, message).
"""
import pytest

from Library.Logging import LoggingAPI, VerboseLevel

def test_lambda_is_not_called_when_gated(recorder):
    """A message callable is never called when no sink accepts its level."""
    calls = []
    recorder.set_level(VerboseLevel.Warning)
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    log = LoggingAPI("Lazy")
    # append returns None, so the callable records the call and still yields a message
    log.debug(lambda: calls.append(1) or "never built")
    log.info(lambda: calls.append(1) or "never built")
    log.alert(lambda: calls.append(1) or "never built")
    assert calls == []

def test_lambda_is_called_when_accepted(recorder):
    """A message callable is called when a sink accepts its level."""
    calls = []
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Lazy")
    log.debug(lambda: calls.append(1) or "built")
    assert calls == [1]

def test_lambda_is_called_exactly_once_for_many_sinks(recorder):
    """A message is built once however many sinks write it."""
    calls = []
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Once")
    log.debug(lambda: calls.append(1) or "built")
    assert calls == [1]
    assert len(recorder.matching("built")) == 1

def test_plain_string_content_is_accepted(recorder):
    """A plain string works as a message, without a callable."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Plain")
    log.info("Plain Message: Delivered")
    assert recorder.matching("Plain Message: Delivered")

@pytest.mark.parametrize("method,level", [
    ("debug", VerboseLevel.Debug), ("info", VerboseLevel.Info), ("alert", VerboseLevel.Alert),
    ("warning", VerboseLevel.Warning), ("error", VerboseLevel.Error), ("exception", VerboseLevel.Exception)])
def test_every_level_method_emits_its_level(recorder, method, level):
    """Each level method writes a record at its own level."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Levels")
    getattr(log, method)(lambda: "message")
    mine = [entry for entry in recorder.formatted if entry[4] == "message"]
    assert mine and mine[0][0] is level

def test_gating_is_per_level(recorder):
    """A sink at Warning keeps Warning and more severe records and drops the rest."""
    recorder.set_level(VerboseLevel.Warning)
    log = LoggingAPI("Gate")
    log.debug(lambda: "dropped")
    log.info(lambda: "dropped")
    log.alert(lambda: "dropped")
    log.warning(lambda: "kept")
    log.error(lambda: "kept")
    log.exception(lambda: "kept")
    assert len(recorder.matching("kept")) == 3
    assert recorder.matching("dropped") == []

def test_silent_sink_receives_nothing(recorder):
    """A Silent sink receives no record of any level."""
    recorder.set_level(VerboseLevel.Silent)
    log = LoggingAPI("Silent")
    for method in ("debug", "info", "alert", "warning", "error", "exception"):
        getattr(log, method)(lambda: "message")
    assert recorder.written == []

def test_per_sink_levels_route_independently(recorder, lines):
    """Each sink receives the records its own level accepts, whatever the others accept."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    recorder.set_level(VerboseLevel.Error)
    log = LoggingAPI("Routing")
    log.debug(lambda: "debug only to file")
    log.error(lambda: "error to both")
    assert len(recorder.matching("error to both")) == 1
    assert recorder.matching("debug only to file") == []
    assert len(lines()) == 2

def test_writing_to_a_single_sink_directly(recorder):
    """A record can be written to one sink without going through the facade."""
    recorder.set_level(VerboseLevel.Debug)
    recorder.write(VerboseLevel.Info, "moment", "", "", "direct")
    # The recorder keeps lines without the trailing newline the real sinks add
    assert "moment - Info - direct" in recorder.written

def test_shared_tags_appear_before_level(recorder):
    """Shared tags render before the level, in the order given."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.set_shared_tags("EURUSD", "H1")
    log = LoggingAPI("Tagged")
    log.info(lambda: "message")
    assert recorder.matching(" - EURUSD - H1 - Info - test_Logging - Tagged - message")

def test_shared_tags_are_shared_across_instances(recorder):
    """Shared tags reach every logger, those built before the call included."""
    recorder.set_level(VerboseLevel.Debug)
    first = LoggingAPI("First")
    LoggingAPI.set_shared_tags("SHARED")
    second = LoggingAPI("Second")
    first.info(lambda: "a")
    second.info(lambda: "b")
    tagged = recorder.matching("First") + recorder.matching("Second")
    assert len(tagged) == 2 and all("SHARED" in line for line in tagged)

def test_clear_shared_tags(recorder):
    """`clear_shared_tags` removes the shared tags from later records."""
    recorder.set_level(VerboseLevel.Debug)
    LoggingAPI.set_shared_tags("GONE")
    LoggingAPI.clear_shared_tags()
    log = LoggingAPI("Cleared")
    log.info(lambda: "message")
    assert recorder.matching("Cleared") and recorder.matching("GONE") == []

def test_set_shared_tags_ignores_empty_call(recorder):
    """`set_shared_tags` without arguments keeps the current tags."""
    LoggingAPI.set_shared_tags("KEPT")
    LoggingAPI.set_shared_tags()
    assert LoggingAPI._shared_tags_ == ("KEPT",)

def test_instance_tags_appear_after_level(recorder):
    """The derived owner and the given tags render after the level, in that order."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Engine", "Backtesting")
    log.info(lambda: "message")
    assert recorder.matching(" - Info - test_Logging - Engine - Backtesting - message")

def test_instance_tags_are_independent(recorder):
    """One logger's tags never appear on another logger's records."""
    recorder.set_level(VerboseLevel.Debug)
    first = LoggingAPI("Alpha")
    second = LoggingAPI("Beta")
    first.info(lambda: "a")
    second.info(lambda: "b")
    alpha, beta = recorder.matching("Alpha"), recorder.matching("Beta")
    assert len(alpha) == 1 and "Beta" not in alpha[0]
    assert len(beta) == 1 and "Alpha" not in beta[0]

def test_given_tags_follow_the_derived_owner(recorder):
    """Given tags come after the derived owner."""
    log = LoggingAPI("Explicit", "Purpose")
    assert log.InstanceTags == ("test_Logging", "Explicit", "Purpose")

def test_class_is_derived_when_omitted(recorder):
    """Without tags a logger carries its owner and its subsystem; here the module and package of this test."""
    log = LoggingAPI()
    assert log.InstanceTags == ("test_Logging", "Logging")

def test_identify_can_be_disabled(recorder):
    """`identify=False` without tags leaves the logger untagged."""
    log = LoggingAPI(identify=False)
    assert log.InstanceTags == ()

def test_identify_disabled_still_honors_explicit_tags(recorder):
    """`identify=False` keeps exactly the tags given."""
    log = LoggingAPI("Manual", "Purpose", identify=False)
    assert log.InstanceTags == ("Manual", "Purpose")

def test_given_tags_replace_the_derived_subsystem(recorder):
    """A given tag takes the place of the derived subsystem."""
    assert LoggingAPI().InstanceTags == ("test_Logging", "Logging")
    assert LoggingAPI("Override").InstanceTags == ("test_Logging", "Override")

def test_many_tags_are_kept_in_order(recorder):
    """Any number of tags is kept, in the order given."""
    log = LoggingAPI("C", "S", "Extra", "EU")
    assert log.InstanceTags == ("test_Logging", "C", "S", "Extra", "EU")

def test_set_instance_tags_replaces_tags(recorder):
    """`set_instance_tags` replaces every tag, the derived owner included."""
    log = LoggingAPI("Old")
    log.set_instance_tags("New", "Fresh")
    assert log.InstanceTags == ("New", "Fresh")

def test_empty_tags_are_dropped(recorder):
    """An empty tag is left out."""
    log = LoggingAPI("Only", "", identify=False)
    assert log.InstanceTags == ("Only",)

def test_none_tags_are_dropped(recorder):
    """A None tag is left out."""
    log = LoggingAPI("Only", None)
    assert log.InstanceTags == ("test_Logging", "Only")

def test_facade_set_level_applies_to_both_shared_sinks():
    """`set_level` on a logger sets both the console and the file sink."""
    log = LoggingAPI("Both")
    log.set_level(VerboseLevel.Alert)
    assert LoggingAPI.console.Level is VerboseLevel.Alert
    assert LoggingAPI.file.Level is VerboseLevel.Alert

def test_facade_reset_level(recorder):
    """`reset_level` on a logger returns each sink to its own default."""
    LoggingAPI.console.set_level(VerboseLevel.Warning, default=True)
    LoggingAPI.file.set_level(VerboseLevel.Error, default=True)
    log = LoggingAPI("Reset")
    log.set_level(VerboseLevel.Debug)
    log.reset_level()
    assert LoggingAPI.console.Level is VerboseLevel.Warning
    assert LoggingAPI.file.Level is VerboseLevel.Error

def test_configuration_survives_new_instances(recorder):
    """A level set through one logger holds for loggers built later."""
    LoggingAPI("Setup").set_level(VerboseLevel.Alert)
    assert LoggingAPI("Later").console.Level is VerboseLevel.Alert

def test_with_statement_locks_configuration(recorder):
    """Inside a logging context no other logger can change the sinks' levels."""
    log = LoggingAPI("Master")
    log.set_level(VerboseLevel.Warning)
    with log:
        nested = LoggingAPI("Nested")
        nested.set_level(VerboseLevel.Debug)
        assert LoggingAPI.console.Level is VerboseLevel.Warning
        assert LoggingAPI.file.Level is VerboseLevel.Warning

def test_with_statement_unlocks_on_exit(recorder):
    """Leaving the logging context lets levels change again."""
    log = LoggingAPI("Master")
    with log:
        pass
    log.set_level(VerboseLevel.Debug)
    assert LoggingAPI.console.Level is VerboseLevel.Debug

def test_nested_with_only_outermost_governs(recorder):
    """Leaving an inner context keeps the sinks locked; only leaving the outermost one unlocks them."""
    log = LoggingAPI("Master")
    log.set_level(VerboseLevel.Warning)
    with log:
        with LoggingAPI("Inner"):
            pass
        assert LoggingAPI.console.Locked is True
    assert LoggingAPI.console.Locked is False

def test_with_statement_does_not_suppress_exceptions(recorder):
    """An exception raised inside the context reaches the caller."""
    log = LoggingAPI("Raises")
    with pytest.raises(ValueError):
        with log:
            raise ValueError("must propagate")

def test_with_statement_returns_self(recorder):
    """Entering the context returns the logger itself."""
    log = LoggingAPI("Self")
    with log as entered:
        assert entered is log

def test_guard_logs_and_reraises(recorder):
    """`guard` logs a failure with its traceback and re-raises it."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Guard")
    @log.guard
    def failing():
        """Raises, to exercise the guard's failure path."""
        raise RuntimeError("inner failure")
    with pytest.raises(RuntimeError):
        failing()
    joined = "\n".join(recorder.written)
    assert "Failed @ failing" in joined
    assert "RuntimeError: inner failure" in joined

def test_guard_returns_value_on_success(recorder):
    """`guard` returns what the wrapped function returns."""
    log = LoggingAPI("Guard")
    @log.guard
    def working():
        """Returns a fixed value the test recognizes."""
        return 42
    assert working() == 42

def test_guard_preserves_function_metadata(recorder):
    """A guarded function keeps its own name."""
    log = LoggingAPI("Guard")
    @log.guard
    def named():
        """Does nothing; only its name matters."""
        return None
    assert named.__name__ == "named"

def test_log_method_with_explicit_level(recorder):
    """`log` writes at the level passed to it."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Explicit")
    log.log(VerboseLevel.Warning, lambda: "explicit level")
    mine = [entry for entry in recorder.formatted if entry[4] == "explicit level"]
    assert mine and mine[0][0] is VerboseLevel.Warning

def test_log_method_with_silent_is_dropped(recorder):
    """`log` at Silent writes nothing."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Explicit")
    log.log(VerboseLevel.Silent, lambda: "dropped")
    assert recorder.written == []

def test_critical_maps_to_exception(recorder):
    """`critical`, kept for standard library callers, logs at Exception."""
    recorder.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Critical")
    log.critical(lambda: "critical")
    mine = [entry for entry in recorder.formatted if entry[4] == "critical"]
    assert mine and mine[0][0] is VerboseLevel.Exception

def test_flush_and_close_are_safe_without_open(recorder):
    """Flushing and closing sinks that never opened does not raise."""
    log = LoggingAPI("Lifecycle")
    log.flush()
    log.close()

def test_open_opens_every_sink(recorder):
    """`open` on a logger opens every registered sink."""
    log = LoggingAPI("Lifecycle")
    log.open()
    assert recorder._opened_ is True

def test_raising_a_sink_level_re_enables_a_swapped_method(recorder):
    """A level method bound to the no-op works again once a sink accepts its level."""
    recorder.set_level(VerboseLevel.Warning)
    log = LoggingAPI("Swap")
    assert LoggingAPI.debug is LoggingAPI._dummy_
    log.debug(lambda: "dropped")
    recorder.set_level(VerboseLevel.Debug)
    assert LoggingAPI.debug is LoggingAPI._debug_
    log.debug(lambda: "kept")
    assert recorder.matching("kept") and not recorder.matching("dropped")

def test_every_level_method_follows_the_gate(recorder):
    """At every gate, the methods within it are bound to their real bodies and the others to the no-op."""
    # Ordered by level value, so a method's position is the lowest gate that enables it
    names = ("exception", "error", "warning", "alert", "info", "debug")
    for gate, level in enumerate((VerboseLevel.Silent, VerboseLevel.Exception, VerboseLevel.Error, VerboseLevel.Warning, VerboseLevel.Alert, VerboseLevel.Info, VerboseLevel.Debug)):
        recorder.set_level(level)
        for value, name in enumerate(names, start=1):
            expected = getattr(LoggingAPI, f"_{name}_") if value <= gate else LoggingAPI._dummy_
            assert getattr(LoggingAPI, name) is expected