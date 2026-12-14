"""The file sink: `FileAPI`, a rotating log file written through a pluggable volume.

The sink owns naming, level, size budget, retention and size accounting; the volume (`Library.Logging.Volume`) owns where
the bytes go: the local file by default, or the local file plus an uploaded copy.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from threading import RLock

from Library.Utility.File import PruneAPI
from Library.Utility.Runtime import find_notebook
from Library.Utility.Typing import MISSING, Missing
from Library.Logging.Level import VerboseLevel
from Library.Logging.Logger import LoggerAPI
from Library.Logging.Volume import VolumeAPI

class FileAPI(LoggerAPI):
    """
    Rotating file sink, temporary by default and persistent on request.

    The sink writes through a volume, a local file in the temporary tier unless told otherwise:
    set_path moves it to a durable folder, and set_volume installs any volume, such as one that
    also uploads a copy off the host. The filename follows the conventional program.log form with
    rotated backups as program.log.1 and so on; host, user and origin belong inside the lines as
    tags rather than in the name. Every byte reaches the volume under the sink's lock.

    Neither temporary nor persistent storage is self managing, so the sink bounds itself: it rotates
    once a file exceeds its size budget and prunes files older than its retention horizon each time
    it opens. Files are opened in append mode with explicit UTF-8 encoding and Unix newlines so the
    output is byte identical on Windows and Linux.
    """

    _EXTENSION_: str = "log"
    _FALLBACK_: str = "Python"
    _INVALID_: str = '<>:"/\\|?* '
    _SIZE_: int = 32 * 1024 * 1024
    _COUNT_: int = 5
    _DAYS_: int = PruneAPI.DAYS

    Name: str = "File"

    def __init__(self, level: VerboseLevel = VerboseLevel.Debug, volume: VolumeAPI | Missing = MISSING) -> None:
        """
        Args:
            level: The most verbose level accepted.
            volume: Where the bytes go; a local volume in the temporary tier when omitted.
        """
        super().__init__(level=level)
        self._lock_: RLock = RLock()
        self._volume_: VolumeAPI = volume or VolumeAPI()
        self._name_: str | None = None
        self._extension_: str = self._EXTENSION_
        self._distinct_: bool = False
        self._size_: int = self._SIZE_
        self._count_: int = self._COUNT_
        self._days_: int = self._DAYS_
        self._written_: int = 0

    @property
    def Volume(self) -> VolumeAPI:
        """Returns the volume the bytes go through."""
        return self._volume_

    @property
    def Directory(self) -> Path:
        """Returns the local folder in use, temporary unless a path was set or the given one was redirected."""
        return self._volume_.Directory

    @property
    def Extension(self) -> str:
        """Returns the file extension without its leading dot."""
        return self._extension_

    @property
    def Distinct(self) -> bool:
        """Returns whether the process identifier is part of the filename."""
        return self._distinct_

    @property
    def Rotation(self) -> tuple:
        """Returns the rotation budget as a size and backup count pair."""
        return self._size_, self._count_

    @property
    def Retention(self) -> int:
        """Returns the retention horizon in days."""
        return self._days_

    @property
    def Filename(self) -> str:
        """Returns the filename in use, derived from the entry point unless a name was set."""
        name = self._name_ if self._name_ else self._origin_()
        return f"{name}.{os.getpid()}.{self._extension_}" if self._distinct_ else f"{name}.{self._extension_}"

    @property
    def Path(self) -> Path:
        """Returns the full path of the file currently open, or the one that would be opened."""
        path = self._volume_.Path
        return path if path else self.Directory / self.Filename

    @property
    def Location(self) -> str:
        """Returns where the log lives as the volume names it: the local file, or the object key of an uploaded copy."""
        return self._volume_.Location

    @property
    def Temporary(self) -> bool:
        """Returns whether the sink is writing to the temporary folder rather than a durable one."""
        return self._volume_.Temporary

    @property
    def Size(self) -> int:
        """Returns the size counted toward rotation: what the file held when opened, plus the characters written since."""
        return self._written_

    @staticmethod
    def _sanitize_(name: str) -> str:
        """Replaces the characters no filesystem accepts with dashes, trimming dashes at the ends."""
        return "".join("-" if character in FileAPI._INVALID_ else character for character in name).strip("-")

    @staticmethod
    def _origin_() -> str:
        """
        Names the log after what is running: the notebook's file in a kernel, otherwise the entry point's stem.

        In a kernel every notebook runs as the same launcher, so naming after argv would give every notebook one log
        file and one storage source; an unnamed notebook still falls back to argv, the launcher.

        Returns:
            The sanitized name, or "Python" when nothing usable names it.
        """
        if LoggerAPI._notebook_():
            try: notebook = find_notebook()
            except Exception: notebook = None
            if notebook: return FileAPI._sanitize_(Path(notebook).stem) or FileAPI._FALLBACK_
        argument = sys.argv[0] if sys.argv else ""
        if not argument or argument.startswith("-"): return FileAPI._FALLBACK_
        return FileAPI._sanitize_(Path(argument).stem) or FileAPI._FALLBACK_

    @classmethod
    def folder(cls) -> Path:
        """Returns the default temporary folder every sink writes into unless a path is set."""
        return VolumeAPI.folder()

    def _open_(self) -> None:
        """Starts the volume on the filename, seeding the size budget with what the file already holds, then prunes."""
        with self._lock_:
            self._written_ = self._volume_.start(self.Filename)
            self._volume_.prune(self._days_)

    def _close_(self) -> None:
        """Stops the volume: the local file is flushed and closed, and a volume with an uploaded copy sends its last part."""
        with self._lock_: self._volume_.stop()

    def _flush_(self) -> None:
        """Pushes buffered text to the local file only; the paced hot-path flush never requests an upload."""
        with self._lock_: self._volume_.flush()

    def flush(self) -> None:
        """Pushes buffered text to the local file and requests an upload from a volume that makes one; never raises."""
        super().flush()
        if not self._opened_: return
        try:
            with self._lock_: self._volume_.upload()
        except Exception as error: self._fallback_(error, "File Upload")

    def _suspend_(self) -> None:
        """Takes the sink lock and flushes before a fork, so the child inherits neither a held lock nor a half-written buffer."""
        self._lock_.acquire()
        try: self._volume_.flush()
        except Exception: pass

    def _resume_(self) -> None:
        """Releases the lock _suspend_ took, in the parent after the fork."""
        self._lock_.release()

    def _forked_(self) -> None:
        """Gives the child a fresh lock and lets the volume adapt to the new process."""
        self._lock_ = RLock()
        self._volume_.forked()

    def _reopen_(self) -> None:
        """Closes the sink after a reconfiguration, clears a failed open, and reopens if it was open."""
        with self._lock_:
            opened = self._opened_
            self.close()
            self._recover_()
            if opened: self.open()

    def set_volume(self, volume: VolumeAPI) -> None:
        """
        Installs the volume the bytes go through, ignored while locked.

        The sink closes on the old volume and reopens on the new one if it was open; a failed open is
        cleared, so installing a volume is also how a failed sink is retried.

        Args:
            volume: The new volume.
        """
        if self._locked_: return
        with self._lock_:
            opened = self._opened_
            self.close()
            self._volume_ = volume
            self._recover_()
            if opened: self.open()

    def set_path(self, directory: Path | str | None) -> None:
        """
        Installs a local volume on a folder; shorthand for set_volume(VolumeAPI(directory)).

        Args:
            directory: A folder to persist into, or None to return to the temporary folder.
        """
        if self._locked_: return
        self.set_volume(VolumeAPI(directory or MISSING))

    def set_name(self, name: str | None) -> None:
        """
        Sets the base filename, sanitized of characters no filesystem accepts.

        Args:
            name: The base name, or None to derive it from the entry point.
        """
        if self._locked_: return
        self._name_ = self._sanitize_(name) if name else None
        self._reopen_()

    def set_extension(self, extension: str) -> None:
        """Sets the file extension, with or without a leading dot."""
        if self._locked_: return
        self._extension_ = extension.lstrip(".")
        self._reopen_()

    def set_distinct(self, distinct: bool) -> None:
        """
        Adds the process identifier to the filename.

        Enable this where several processes run the same entry point concurrently and should not
        share one file.
        """
        if self._locked_: return
        self._distinct_ = distinct
        self._reopen_()

    def set_rotation(self, size: int = None, count: int = None) -> None:
        """
        Sets the rotation budget.

        Args:
            size: Maximum characters before rotating; zero disables rotation entirely.
            count: Number of backups to retain; zero truncates instead of rotating.
        """
        if self._locked_: return
        if size is not None: self._size_ = max(0, size)
        if count is not None: self._count_ = max(0, count)

    def set_retention(self, days: int) -> None:
        """
        Sets how long log files survive in the destination folder.

        Args:
            days: Age in days beyond which files are removed on open; zero disables pruning.
        """
        if self._locked_: return
        self._days_ = max(0, days)

    def _write_(self, line: str) -> None:
        """Appends one line, rotating first once the size budget is spent."""
        with self._lock_:
            if self._size_ and self._written_ >= self._size_:
                self._volume_.rotate(self._count_)
                self._written_ = 0
            self._volume_.write(line)
            self._written_ += len(line)