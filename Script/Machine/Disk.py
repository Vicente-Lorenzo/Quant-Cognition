"""
Machine.Disk: empties the package managers' download caches and deletes the browser profiles left in the temporary folder.

The caches only speed up the next install: conda keeps every package it ever downloaded (39 GB on 2026-12-15), pip and
npm their wheels and tarballs. Headless browsers started by tools and tests leave a full Chromium profile in the
temporary folder (`tmp*` with a `Local State` file, 0.19 GB each); one untouched for a day belongs to no running browser.
"""
import os
import sys
import time
import shutil
import tempfile
import subprocess
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Utility.Memory import memory_to_string
from Library.Utility.Runtime import windowless
from Library.Utility.Typing import MISSING, Missing
from Script.Python.Upgrade import manage
from Script.Task import attempt

class DiskAPI:
    """The nightly cleanup of this machine's caches and stale browser profiles."""

    def __init__(self, *, temporary: Path | Missing = MISSING, days: float = 1.0) -> None:
        """
        Prepares the cleanup.

        Args:
            temporary: The folder holding the browser profiles; by default the system's temporary folder.
            days: How long a profile stays untouched before it counts as stale.
        """
        self._temporary_ = temporary if temporary is not MISSING else Path(tempfile.gettempdir())
        self._days_ = days

    @staticmethod
    def _size_(folder: Path) -> int:
        """Returns the bytes the files under a folder hold, skipping any that vanish or refuse to be read."""
        total = 0
        for root, _, files in os.walk(folder, onerror=lambda error: None):
            for name in files:
                try: total += os.lstat(os.path.join(root, name)).st_size
                except OSError: pass
        return total

    @staticmethod
    def _touched_(folder: Path) -> float:
        """Returns the latest modification time of a folder and its direct entries, the time its browser last wrote."""
        stamps = [folder.stat().st_mtime]
        for entry in folder.iterdir():
            try: stamps.append(entry.stat().st_mtime)
            except OSError: pass
        return max(stamps)

    @staticmethod
    def _held_(profile: Path) -> bool:
        """
        Tells whether a running browser still holds a profile, however old its files look.

        Chromium keeps `lockfile` open while it runs on Windows, so removing it fails (and succeeds harmlessly when no
        one holds it); on Linux and macOS it keeps `SingletonLock`, a link naming `<host>-<pid>`.
        """
        lock = profile / "lockfile"
        if lock.exists():
            try: lock.unlink()
            except OSError: return True
        link = profile / "SingletonLock"
        if not link.is_symlink(): return False
        try: return psutil.pid_exists(int(os.readlink(link).rsplit("-", 1)[1]))
        except (OSError, ValueError, IndexError): return False

    def profiles(self) -> list[Path]:
        """Lists the stale browser profiles: top-level folders of the temporary folder holding `Local State`, untouched past the horizon and held by no running browser."""
        horizon = time.time() - self._days_ * 86_400
        found = []
        for entry in self._temporary_.iterdir():
            try:
                if entry.is_dir() and (entry / "Local State").is_file() and self._touched_(entry) < horizon and not self._held_(entry): found.append(entry)
            except OSError: continue
        return sorted(found)

    def browsers(self) -> tuple[int, int]:
        """
        Deletes the stale profiles; one still held by a browser refuses and stays for the next night.

        Returns:
            The number of profiles deleted and the bytes they held.
        """
        removed, reclaimed = 0, 0
        for profile in self.profiles():
            size = self._size_(profile)
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists(): removed, reclaimed = removed + 1, reclaimed + size
        return removed, reclaimed

    @staticmethod
    def packages() -> list[str]:
        """
        Empties the conda, pip and npm caches, each only where its tool is installed.

        Returns:
            The caches emptied.

        Raises:
            RuntimeError: A tool that is installed failed.
        """
        done = []
        manage(["clean", "--all", "--yes"])
        done.append("Conda")
        subprocess.run([sys.executable, "-m", "pip", "cache", "purge"], check=True, capture_output=True, **windowless())
        done.append("Pip")
        npm = shutil.which("npm")
        if npm:
            subprocess.run([npm, "cache", "clean", "--force"], check=True, capture_output=True, **windowless())
            done.append("Npm")
        return done

    def run(self) -> str:
        """Cleans everything and returns the task's outcome: what was emptied and the disk space gained."""
        before = shutil.disk_usage(self._temporary_.anchor or "/").free
        removed, reclaimed = self.browsers()
        caches = self.packages()
        gained = shutil.disk_usage(self._temporary_.anchor or "/").free - before
        return f"{' · '.join(caches)} Caches · {removed} Browser Profiles ({memory_to_string(reclaimed)}) · {memory_to_string(max(gained, 0))} Freed"

def main(days: float = 1.0) -> int:
    """Runs the cleanup and returns the task's exit code."""
    with LoggingAPI() as log: return attempt(log, "Disk", lambda: DiskAPI(days=days).run(), operation="Cleanup")

if __name__ == "__main__":
    raise SystemExit(main())