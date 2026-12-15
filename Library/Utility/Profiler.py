"""Timing and profiling helpers: `Timer`, the `timer` decorator and `profiler`, which saves a `cProfile` snapshot of one call."""
import io
import pstats
import cProfile

from typing import Callable
from functools import wraps
from time import perf_counter
from dataclasses import dataclass, field

from Library.Utility.Datetime import datetime_to_string, seconds_to_string, utc_now

@dataclass(kw_only=True)
class Timer:
    """
    A wall-clock stopwatch over `perf_counter`: `start()`, `stop()`, then read `delta()` or `result()`.

    Both marks are None until set, so `delta()` raises a TypeError before both `start()` and `stop()` ran.
    """

    _start_: float = field(default=None, init=True, repr=False)
    _stop_: float = field(default=None, init=True, repr=False)

    def start(self):
        """Marks the start and returns the timer, so `Timer().start()` builds and starts in one expression."""
        self._start_ = perf_counter()
        return self

    def stop(self):
        """Marks the stop; calling it again moves the mark."""
        self._stop_ = perf_counter()

    def delta(self):
        """Returns the seconds between the start and stop marks."""
        return self._stop_ - self._start_

    def result(self):
        """Returns the elapsed time rendered by `seconds_to_string`, for log lines."""
        return seconds_to_string(self.delta())

def timer(func: Callable):
    """
    Wraps a function so each call logs its duration at Debug.

    Args:
        func: The function to time.

    Returns:
        The wrapper; it returns the function's result and lets its exceptions through untimed.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        """Runs the wrapped function between two timer marks and logs the elapsed time."""
        # Imported per call: Logging imports this package, so a module-level import would be circular
        from Library.Logging import LoggingAPI
        log = LoggingAPI()
        t = Timer()
        t.start()
        result = func(*args, **kwargs)
        t.stop()
        log.debug(lambda: f"Time @ {func.__name__}: {t.result()}")
        return result
    return wrapper

# The snapshot folder under the destination, and the snapshot file extension
PROFILES: str = "Profiles"
PROFILE: str = ".pstats"

def profiler(func: Callable, destination=True):
    """Wraps a function so each call is profiled and its snapshot saved as `Profile-<stamp>.pstats`.

    The snapshot is best effort: a folder that cannot be created or written (a read-only filesystem) logs a warning,
    and the call's result is returned either way, since the profiled work has already run.

    Args:
        func: The function to profile.
        destination: Where the snapshot goes, read by `inspect_destination`: True for the temporary tier's `Profiles`, a path for that folder, False or None for no snapshot.

    Returns:
        The wrapper.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        """Runs the wrapped function under `cProfile`, saves the snapshot and returns the function's result."""
        # Imported per call: Logging imports this package, so a module-level import would be circular; IO and Path serve only the snapshot
        from Library.Logging import LoggingAPI
        from Library.Utility.IO import mkdir
        from Library.Utility.Path import inspect_destination
        log = LoggingAPI()
        # The stamp is taken before the call, so it names when the profiled call started
        timestamp = datetime_to_string(utc_now(), "%Y%m%d-%H%M%S")
        with cProfile.Profile() as pr:
            result = func(*args, **kwargs)
        # A private stream keeps pstats from printing to stdout; only the dump is wanted
        stats = pstats.Stats(pr, stream=io.StringIO())
        folder = inspect_destination(destination, PROFILES)
        # Off (False or None): the call is profiled, but no snapshot is written and nothing is logged
        if folder is None: return result
        snapshot = folder / f"Profile-{timestamp}{PROFILE}"
        try:
            mkdir(folder, safe=False)
            stats.dump_stats(str(snapshot))
            # Warning level, so the snapshot path shows in a default console
            log.warning(lambda: f"Profile @ {func.__name__}: Snapshot {snapshot}")
        except OSError as error:
            log.warning(lambda error=error: f"Profile Snapshot: Failed · {error}")
        return result
    return wrapper