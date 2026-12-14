"""Text templates and age-based cleanup: `FileAPI`, a text template read from a file or given inline, and `PruneAPI`, which removes files and folders older than a horizon.

`PruneAPI` judges a folder by its newest file, not its own modification time, so a folder whose contents are still in use
is never removed; every failure is absorbed and counted as nothing removed.
"""
import time
from typing import Callable, Union
from pathlib import Path

from Library.Utility.IO import remove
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

        A folder that holds no file is always stale, however recent it is.

        Args:
            path: The file or folder.
            horizon: The epoch time from `horizon`.
        """
        try: return (cls.newest(path) if path.is_dir() else path.stat().st_mtime) < horizon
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