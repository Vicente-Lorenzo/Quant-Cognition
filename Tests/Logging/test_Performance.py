"""Performance budgets for the logging hot path: gated and emitted records, timestamps and suppressed level methods.

Each budget is a mean in nanoseconds over `_RUNS_` calls, loose enough for a loaded machine yet tight enough to catch
a regression such as rendering a message that no sink will write.
"""
import time

from Library.Logging import LoggerAPI, LoggingAPI, MirrorAPI, VerboseLevel

_RUNS_: int = 20000

def _measure_(operation) -> float:
    """
    Measures the mean cost of a call.

    Args:
        operation: The call to time; it runs once untimed first, so first-call setup is left out.

    Returns:
        The mean time per call in nanoseconds.
    """
    operation()
    start = time.perf_counter()
    for _ in range(_RUNS_): operation()
    return (time.perf_counter() - start) / _RUNS_ * 1e9

def test_gated_records_are_cheap(tmp_path):
    """A record that every sink rejects costs under 1.2 microseconds."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    log = LoggingAPI("Bench")
    assert _measure_(lambda: log.debug(lambda: "Phase Warmup: Completed")) < 1200

def test_emitted_records_are_cheap(tmp_path):
    """A record written to the file sink stays under eight microseconds."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    # No rotation, so the timing measures the write and not a file rename
    LoggingAPI.file.set_rotation(size=0)
    log = LoggingAPI("Bench")
    assert _measure_(lambda: log.debug(lambda: "Phase Warmup: Completed")) < 8000

def test_the_mirror_costs_no_more_than_local_per_record(tmp_path, handle):
    """Writing through a mirror costs about what a local file costs: the upload never runs on the caller's thread."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_rotation(size=0)
    log = LoggingAPI("Bench")
    local = min(_measure_(lambda: log.debug(lambda: "Phase Warmup: Completed")) for _ in range(3))
    LoggingAPI.file.set_volume(MirrorAPI(lambda: handle, "Logs", directory=tmp_path / "Mirror", interval=60.0))
    mirror = min(_measure_(lambda: log.debug(lambda: "Phase Warmup: Completed")) for _ in range(3))
    LoggingAPI.file.close()
    assert mirror < local * 1.5 + 500

def test_timestamp_is_cheap():
    """Rendering a timestamp within a cached second stays under two microseconds."""
    moment = time.time()
    assert _measure_(lambda: LoggerAPI.stamp(moment)) < 2000

def test_gated_is_faster_than_emitted(tmp_path):
    """A rejected record is cheaper than the same record written."""
    log = LoggingAPI("Bench")
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI.file.set_rotation(size=0)
    emitted = _measure_(lambda: log.debug(lambda: "Phase Warmup: Completed"))
    LoggingAPI.file.set_level(VerboseLevel.Silent)
    gated = _measure_(lambda: log.debug(lambda: "Phase Warmup: Completed"))
    assert gated < emitted

def test_timestamp_cache_is_reused():
    """Two moments in the same second share the cached second prefix object."""
    from Library.Logging import LoggerAPI
    moment = 1_700_000_000.5
    LoggerAPI.stamp(moment)
    before = LoggerAPI.Prefix
    LoggerAPI.stamp(moment + 0.100)
    assert LoggerAPI.Prefix is before

def test_a_suppressed_level_method_is_a_no_op():
    """A level no sink accepts is bound to the dummy method, so a call costs under 600 ns."""
    LoggingAPI.console.set_level(VerboseLevel.Silent)
    LoggingAPI.file.set_level(VerboseLevel.Warning)
    # The facade rebinds its level methods whenever the gate moves
    assert LoggingAPI.debug is LoggingAPI._dummy_
    assert LoggingAPI.warning is LoggingAPI._warning_
    log = LoggingAPI("Bench")
    message = lambda: "Phase Warmup: Completed"
    assert _measure_(lambda: log.debug(message)) < 600