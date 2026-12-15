"""Entry point: deletes the stale Python caches, test caches and build folders of the repository."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Utility.File import PruneAPI
from Library.Utility.Memory import memory_to_string
from Library.Utility.Path import traceback_root
from Script.Task import attempt

ROOT = traceback_root()
# Caches and build outputs of the tools, safe to delete wherever they sit
FOLDERS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ipynb_checkpoints", ".hypothesis", ".tox", ".nox", "htmlcov"}
# Compiler output, searched only under `Sources`
BUILDS = {"bin", "obj"}
# Compiled and profiler files that may sit outside the cache folders
PATTERNS = ("*.pyc", "*.pyo", "*.pstat")
DAYS = PruneAPI.DAYS

def collect(root=ROOT):
    """Finds the cache candidates under a root.

    Args:
        root: The repository root.

    Returns:
        The cache and build folders, then the compiled and profile files.
    """
    folders = [path for path in root.rglob("*") if path.is_dir() and path.name in FOLDERS]
    folders += [path for path in (root / "Sources").rglob("*") if path.is_dir() and path.name in BUILDS]
    files = [path for pattern in PATTERNS for path in root.rglob(pattern)]
    return folders, files

def clean(root=ROOT, days=DAYS):
    """Deletes the candidates older than the horizon.

    Args:
        root: The repository root.
        days: The horizon in days.

    Returns:
        The number of entries removed and the bytes they held.
    """
    folders, files = collect(root)
    return PruneAPI.sweep(folders + files, PruneAPI.horizon(days))

def main(days=DAYS):
    """Cleans the caches.

    Args:
        days: The horizon in days.

    Returns:
        The exit code, 0 on success.
    """
    def work():
        """Cleans and reports.

        Returns:
            The entries removed, the bytes reclaimed and the horizon.
        """
        cleaned, reclaimed = clean(days=days)
        return f"{cleaned} Entries · {memory_to_string(reclaimed)} · {days} Days"
    with LoggingAPI() as log:
        return attempt(log, "Cache", work, operation="Clean")

if __name__ == "__main__":
    raise SystemExit(main())