"""Text templates, age-based cleanup and a lock between processes: `FileAPI`, a text template read from a file or given inline, `PruneAPI`, which removes files and folders older than a horizon, and `LockAPI`, an exclusive lock on a file.

`PruneAPI` judges a folder by its newest file, not its own modification time, so a folder whose contents are still in use
is never removed; every failure is absorbed and counted as nothing removed. `LockAPI` is an operating-system lock, so it
is released when its process ends, however it ends.
"""
import os
import time
from typing import Callable, Union
from pathlib import Path
from typing_extensions import Self

from Library.Utility.IO import mkdir, remove
from Library.Utility.Path import PathAPI
from Library.Utility.Typing import MISSING, Missing, format

class FileAPI:
    """A text template, read once at construction and filled on call through `Typing.format`."""

    def __init__(self, data: Union[str, Path, PathAPI], *, encoding: str = "utf-8"):
        """Reads the template text.

        Args:
            data: A `PathAPI` (its file is read), a `Path` (read), or the template text itself.
            encoding: The encoding of a file read.
        """
        if isinstance(data, PathAPI):
            self._data_: str = data.file.read_text(encoding=encoding)
        elif isinstance(data, Path):
            self._data_: str = data.read_text(encoding=encoding)
        else:
            self._data_: str = data

    def __call__(self, *args, **kwargs) -> str:
        """Fills the template's fields; a named field the call omits renders as empty text (see `Typing.format`)."""
        return format(self._data_, *args, **kwargs)

    def __str__(self) -> str:
        """Returns the template text, fields unfilled."""
        return self._data_

    def __repr__(self) -> str:
        """Returns the template text's representation."""
        return repr(self._data_)

class PruneAPI:
    """Age-based removal of files and folders; stateless, every method is static or a class method."""

    # The default retention horizon in days; the default of `horizon` and `prune`
    DAYS: int = 30

    @staticmethod
    def horizon(days: int = DAYS) -> float:
        """Returns the epoch time `days` days ago; anything last modified before it is stale."""
        return time.time() - days * 86400

    @staticmethod
    def newest(folder: Path) -> float:
        """Returns the modification time of the newest file anywhere under a folder, or 0.0 when it holds no file.

        Only files count: a folder's own time does not change when a file inside it is rewritten.

        Raises:
            OSError: An entry cannot be read; `stale` absorbs it.
        """
        stamps = [entry.stat().st_mtime for entry in folder.rglob("*") if entry.is_file()]
        return max(stamps) if stamps else 0.0

    @classmethod
    def stale(cls, path: Path, horizon: float) -> bool:
        """Returns whether a file, or a folder's newest file, is older than the horizon; False when it cannot be read.

        A folder that holds no file is judged by its own time, so one just created and not yet filled is kept.

        Args:
            path: The file or folder.
            horizon: The epoch time from `horizon`.
        """
        try: return ((cls.newest(path) or path.stat().st_mtime) if path.is_dir() else path.stat().st_mtime) < horizon
        except OSError: return False

    @staticmethod
    def weight(path: Path) -> int:
        """Returns the size in bytes of a file, or of every file under a folder; 0 when any entry cannot be read."""
        try:
            if path.is_file(): return path.stat().st_size
            return sum(entry.stat().st_size for entry in path.rglob("*") if entry.is_file())
        except OSError:
            return 0

    @classmethod
    def discard(cls, path: Path) -> int:
        """Removes a file or folder.

        Returns:
            The bytes reclaimed, measured before the removal; 0 when the removal failed (or the entry was empty).
        """
        size = cls.weight(path)
        return size if remove(path) else 0

    @classmethod
    def sweep(cls, candidates, horizon: float, spare: Union[Callable, Missing] = MISSING) -> tuple:
        """Removes every stale candidate that is not spared.

        Args:
            candidates: The files and folders to consider, as paths or strings.
            horizon: The epoch time from `horizon`.
            spare: A predicate on a candidate `Path`; a candidate it accepts is kept.

        Returns:
            `(removed, reclaimed)`: the entries removed and the bytes they held.
        """
        removed, reclaimed = 0, 0
        for candidate in candidates:
            candidate = Path(candidate)
            if not cls.stale(candidate, horizon): continue
            if spare is not MISSING and spare(candidate): continue
            size = cls.discard(candidate)
            # Zero bytes is either a failed removal or an empty entry removed; only the existence check tells them apart
            if not size and candidate.exists(): continue
            removed += 1
            reclaimed += size
        return removed, reclaimed

    @classmethod
    def prune(cls, folders, days: int = DAYS, patterns=("*",), recursive: bool = False, spare: Union[Callable, Missing] = MISSING) -> tuple:
        """Removes the entries of some folders that match a pattern and are older than `days` days.

        Args:
            folders: The folders to search; one that does not exist is skipped.
            days: The horizon in days.
            patterns: Glob patterns matched against the folders' entries.
            recursive: Whether patterns match at any depth (`rglob`) or only directly inside each folder (`glob`).
            spare: A predicate on a candidate `Path`; a candidate it accepts is kept.

        Returns:
            `(removed, reclaimed)`: the entries removed and the bytes they held.
        """
        # A dict keeps the first-seen order and drops an entry matched by more than one pattern
        candidates = {}
        for folder in folders:
            folder = Path(folder)
            if not folder.is_dir(): continue
            for pattern in patterns:
                for candidate in (folder.rglob(pattern) if recursive else folder.glob(pattern)): candidates.setdefault(candidate, None)
        return cls.sweep(candidates, cls.horizon(days), spare)

class LockAPI:
    """An exclusive lock on a file, held by one process of the machine at a time.

    The lock is the operating system's own (`msvcrt` on Windows, `fcntl` elsewhere), taken on a handle this instance
    keeps open, so the system releases it when the holding process ends, even when it is killed. Two instances in one
    process exclude each other too. Usable as a context manager, which waits as long as it takes.
    """

    def __init__(self, path: Union[str, Path]) -> None:
        """
        Args:
            path: The lock file; it and its folder are created when the lock is first taken, and never removed.
        """
        self._path_ = Path(path)
        self._handle_ = None

    def locked(self) -> bool:
        """Returns whether this instance holds the lock."""
        return self._handle_ is not None

    def _take_(self, handle) -> bool:
        """Tries once, without waiting, to lock the first byte of an open lock file.

        Args:
            handle: The lock file, opened for writing.

        Returns:
            Whether the lock was taken; False when another handle holds it.
        """
        # Imported by platform, since each module exists only on its own
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def start(self, *, timeout: Union[float, None] = None, interval: float = 0.5, waiting: Union[Callable, Missing] = MISSING) -> bool:
        """Takes the lock, waiting for its holder to release it.

        Args:
            timeout: The longest wait in seconds; `None` waits as long as it takes.
            interval: Seconds between two attempts while waiting.
            waiting: Called once, without arguments, when the first attempt finds the lock held, so the caller can say it waits.

        Returns:
            Whether the lock is held: True at once when this instance already holds it, False when the time ran out.

        Raises:
            OSError: The lock file cannot be created or opened.
        """
        if self.locked(): return True
        mkdir(self._path_.parent, safe=False)
        # Appending never truncates a file another process holds; the handle stays open for as long as the lock is held
        handle = self._path_.open("a+b")
        deadline = None if timeout is None else time.monotonic() + timeout
        told = False
        while not self._take_(handle):
            if not told and waiting is not MISSING: waiting()
            told = True
            if deadline is not None and time.monotonic() >= deadline:
                handle.close()
                return False
            time.sleep(interval if deadline is None else max(0.0, min(interval, deadline - time.monotonic())))
        # Touched on every take, so age-based cleanup of the folder never sees a lock file in use as stale
        os.utime(self._path_)
        self._handle_ = handle
        return True

    def stop(self) -> None:
        """Releases the lock; nothing when this instance does not hold it."""
        if self._handle_ is None: return
        # Closing the handle releases the lock on every platform; unlocking first frees it before the close returns
        try:
            if os.name == "nt":
                import msvcrt
                self._handle_.seek(0)
                msvcrt.locking(self._handle_.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._handle_.fileno(), fcntl.LOCK_UN)
        except OSError: pass
        finally:
            self._handle_.close()
            self._handle_ = None

    def __enter__(self) -> Self:
        """Takes the lock, waiting as long as it takes; see `start`."""
        self.start()
        return self

    def __exit__(self, *_) -> None:
        """Releases the lock; see `stop`."""
        self.stop()