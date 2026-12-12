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

    _start_: float = field(default=None, init=True, repr=False)
    _stop_: float = field(default=None, init=True, repr=False)

    def start(self):
        self._start_ = perf_counter()
        return self

    def stop(self):
        self._stop_ = perf_counter()

    def delta(self):
        return self._stop_ - self._start_

    def result(self):
        return seconds_to_string(self.delta())

def timer(func: Callable):
    @wraps(func)
    def wrapper(*args, **kwargs):
        from Library.Logging import LoggingAPI
        log = LoggingAPI()
        t = Timer()
        t.start()
        result = func(*args, **kwargs)
        t.stop()
        log.debug(lambda: f"Time @ {func.__name__}: {t.result()}")
        return result
    return wrapper

PROFILES: str = "Profiles"
PROFILE: str = ".pstats"

def profiler(func: Callable, destination=True):
    """Wraps a function so each call is profiled and its snapshot saved as `Profile-<stamp>.pstats`.

    The snapshot is best effort: a folder that cannot be created or written (a read-only filesystem) logs a warning,
    and the call's result is returned either way, since the profiled work has already run.

    Args:
        func: The function to profile.
        destination: Where the snapshot goes, read by `inspect_destination`: True for the temporary tier's `Profiles`, a path for that folder.

    Returns:
        The wrapper.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        from Library.Logging import LoggingAPI
        from Library.Utility.IO import mkdir
        from Library.Utility.Path import inspect_destination
        log = LoggingAPI()
        timestamp = datetime_to_string(utc_now(), "%Y%m%d-%H%M%S")
        with cProfile.Profile() as pr:
            result = func(*args, **kwargs)
        stats = pstats.Stats(pr, stream=io.StringIO())
        folder = inspect_destination(destination, PROFILES)
        snapshot = folder / f"Profile-{timestamp}{PROFILE}"
        try:
            mkdir(folder, safe=False)
            stats.dump_stats(str(snapshot))
            log.warning(lambda: f"Profile @ {func.__name__}: Snapshot {snapshot}")
        except OSError as error:
            log.warning(lambda error=error: f"Profile Snapshot: Failed · {error}")
        return result
    return wrapper