"""Machine.Log: deletes the expired log, run, export and cache files of the framework's temporary and cache folders."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Logging.Volume import VolumeAPI
from Library.Scheduler.Executor import ExecutorAPI
from Library.System.System import SystemAPI
from Library.Utility.File import PruneAPI
from Library.Utility.Memory import memory_to_string
from Library.Utility.Path import inspect_cached, inspect_temporary
from Library.Utility.Profiler import PROFILES
from Script.Task import attempt

def temporaries() -> tuple:
    """Returns the folders of the temporary tier: the ones the framework declares, then any other found there."""
    root = inspect_temporary()
    declared = tuple(inspect_temporary(name) for name in (VolumeAPI.Folder, ExecutorAPI.folder(), SystemAPI.Exports, SystemAPI.Plots, PROFILES))
    if not root.is_dir(): return declared
    return tuple(dict.fromkeys((*declared, *(entry for entry in root.iterdir() if entry.is_dir()))))

def caches() -> tuple:
    """Returns the folders of the cache tier."""
    root = inspect_cached()
    return tuple(entry for entry in root.iterdir() if entry.is_dir()) if root.is_dir() else ()

def prune_files(folders=None, days: int = PruneAPI.DAYS) -> tuple[int, int]:
    """
    Deletes the files and folders whose newest content is older than the horizon.

    Args:
        folders: The folders to sweep; None sweeps the temporary and cache tiers, which a retained run never lives in.
        days: The horizon in days.

    Returns:
        The number of entries removed and the bytes they held.
    """
    return PruneAPI.prune(folders if folders is not None else (*temporaries(), *caches()), days=days)

def main(days: int = PruneAPI.DAYS) -> int:
    """Runs the cleanup and returns the task's exit code."""
    def work():
        """Deletes the expired files.

        Returns:
            The count removed, the bytes reclaimed and the horizon.
        """
        removed, reclaimed = prune_files(days=days)
        return f"{removed} Files · {memory_to_string(reclaimed)} · {days} Days"
    with LoggingAPI() as log: return attempt(log, "Log", work, operation="Cleanup")

if __name__ == "__main__":
    raise SystemExit(main())