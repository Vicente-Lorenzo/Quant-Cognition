"""Log file destinations for the File sink: `VolumeAPI`, the local file, and `MirrorAPI`, the local file plus an uploaded copy.

The File sink keeps naming, level, size budget and retention, and hands every byte to its volume. `VolumeAPI` writes a
local file and is the default; a custom destination subclasses it and overrides what it changes. `MirrorAPI` writes the
same local file and uploads a copy from a background thread through any filesystem-like handle (an object store, a
share), so a log outlives a disposable host; nothing store-specific is imported, the handle comes from a callable.
"""
from __future__ import annotations

import os
import re
import threading
from collections import deque
from pathlib import Path
from time import gmtime, strftime, time
from typing import Any, Callable, TextIO

from Library.Utility.File import PruneAPI
from Library.Utility.Path import inspect_temporary
from Library.Utility.Runtime import find_host
from Library.Utility.Typing import MISSING, Missing
from Library.Logging.Logger import LoggerAPI

class VolumeAPI:
    """
    The local log file: opened in append mode, rotated and pruned in its folder.

    With no folder given the file goes to the temporary tier, fast local storage on every platform.
    A given folder that cannot be written (a read-only filesystem) redirects the file to the
    temporary tier once, reported on standard error, rather than losing the log. Files are UTF-8
    with Unix newlines, so the output is byte identical on every platform. upload() and forked()
    do nothing here: the local file is the whole destination, and a forked child keeps appending
    through the inherited handle.
    """

    # The temporary-tier folder; a documented subclass seam
    Folder: str = "Logs"

    def __init__(self, directory: Path | str | Missing = MISSING) -> None:
        """
        Args:
            directory: The folder to write into; the temporary tier when omitted, None or empty.
        """
        self._given_: Path | Missing = Path(directory) if directory else MISSING
        self._redirected_: bool = False
        self._name_: str = ""
        self._path_: Path | Missing = MISSING
        self._handle_: TextIO | None = None

    @property
    def Directory(self) -> Path:
        """Returns the given folder, or the temporary tier when none was given or the given one was redirected."""
        return self._given_ if self._given_ and not self._redirected_ else self.folder()

    @property
    def Path(self) -> Path | Missing:
        """Returns the file currently open, or the last one opened; MISSING before any start."""
        return self._path_

    @property
    def Temporary(self) -> bool:
        """Returns whether the file lives in the temporary tier: no folder given, or the given one redirected."""
        return not self._given_ or self._redirected_

    @property
    def Redirected(self) -> bool:
        """Returns whether the given folder could not be written and the file moved to the temporary tier."""
        return self._redirected_

    @property
    def Location(self) -> str:
        """Returns where the log lives: the local file, or the folder before any start."""
        return str(self._path_) if self._path_ else str(self.Directory)

    @property
    def Shared(self) -> bool:
        """Returns whether a copy leaves the host; a local volume keeps it on the host."""
        return False

    @classmethod
    def folder(cls) -> Path:
        """Returns the temporary-tier folder every volume falls back to."""
        return inspect_temporary(cls.Folder)

    def _start_(self, directory: Path) -> int:
        """
        Opens the named file in a folder, creating the folder first.

        Args:
            directory: The folder.

        Returns:
            The size already present, which counts toward the rotation budget.
        """
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / self._name_
        self._handle_ = path.open("a", encoding="utf-8", newline="\n")
        self._path_ = path
        try: return path.stat().st_size
        except OSError: return 0

    def start(self, name: str) -> int:
        """
        Opens `<Directory>/<name>` for appending, redirecting once to the temporary tier when the folder cannot be written.

        Args:
            name: The file name, extension included.

        Returns:
            The size already present.

        Raises:
            OSError: Neither the folder nor the temporary tier can be written; the File sink reports it and fails cleanly.
        """
        self._name_ = name
        directory = self.Directory
        try: return self._start_(directory)
        except OSError as error:
            fallback = self.folder()
            if directory == fallback: raise
            size = self._start_(fallback)
            self._redirected_ = True
            LoggerAPI._notify_(f"File Open: Redirected · {type(error).__name__} · {fallback}")
            return size

    def stop(self) -> None:
        """Flushes and closes the file; the handle is dropped even when the flush fails."""
        handle, self._handle_ = self._handle_, None
        if handle is None: return
        try: handle.flush()
        finally: handle.close()

    def write(self, text: str) -> None:
        """Appends text to the open file; ignored when no file is open."""
        handle = self._handle_
        if handle is not None: handle.write(text)

    def flush(self) -> None:
        """Pushes buffered text to the local file."""
        if self._handle_ is not None: self._handle_.flush()

    def upload(self) -> None:
        """Requests a copy off the host; a local volume has none to make."""
        pass

    def forked(self) -> None:
        """Adapts to a forked child; the inherited append handle keeps working, so a local volume does nothing."""
        pass

    def rotate(self, count: int) -> None:
        """
        Seals the file and reopens it empty: `<name>` becomes `<name>.1`, older backups shift up to `<name>.<count>`.

        A backup that cannot be moved is skipped rather than raised, so rotation never loses the live file.

        Args:
            count: Backups kept; zero truncates instead of rotating.
        """
        base = self._path_
        self._handle_.close()
        if count:
            for index in range(count - 1, 0, -1):
                source, target = Path(f"{base}.{index}"), Path(f"{base}.{index + 1}")
                if not source.exists(): continue
                try: os.replace(source, target)
                except OSError: continue
            try: os.replace(base, Path(f"{base}.1"))
            except OSError: pass
        else:
            try: base.unlink()
            except OSError: pass
        self._handle_ = base.open("a", encoding="utf-8", newline="\n")

    def prune(self, days: int) -> None:
        """
        Removes this volume's log files older than the horizon from the file's folder, sparing the open file.

        Only names carrying the file's extension are candidates, so foreign files in a shared folder stay.
        A failure is reported and never raised.

        Args:
            days: The horizon in days; zero disables pruning.
        """
        if not days or not self._path_: return
        current = self._path_
        name = Path(self._name_)
        pattern = f"*{name.suffix}*" if name.suffix else f"{name.stem}*"
        try: PruneAPI.prune((current.parent,), days, patterns=(pattern,), spare=lambda candidate: candidate == current)
        except Exception as error: LoggerAPI._fallback_(error, "File Prune")

class MirrorAPI(VolumeAPI):
    """
    The local log file plus a copy uploaded through any filesystem-like handle.

    `connect` is a zero-argument callable returning a handle with `exists(path)`, `makedirs(path)`,
    `open(path, mode)` (a binary context manager for "wb"), `listdir(path)` and `remove(path)`; an
    already open handle is passed as `connect=lambda: handle`. The upload thread calls it lazily at
    its first cycle and caches the handle; any failure drops it, so the next cycle reconnects.

    Local first: writes go to the local file exactly as `VolumeAPI` writes them, the local file stays
    the source of truth, and no call waits on the store. A daemon thread named LoggingUpload wakes
    every `interval` seconds, or at once on upload(), rotation, prune and stop, and replaces the object
    with the bytes this run appended, since object stores cannot append. Keys are
    `<prefix>/<stem>.<host>.<pid>.<YYYYMMDDTHHMMSS>.<n><suffix>` with the UTC start stamp and an index
    bumped at every start, rotation and fork: container process ids repeat across hosts, so host,
    pid and stamp together keep every key distinct. An outage is reported once and its recovery
    once; at most `pending` sealed files wait during one, older ones are dropped and counted.
    """

    def __init__(self, connect: Callable[[], Any], prefix: str, directory: Path | str | Missing = MISSING, interval: float = 60.0, timeout: float = 10.0, pending: int = 2) -> None:
        """
        Args:
            connect: A zero-argument callable returning the filesystem-like handle.
            prefix: The folder of the objects in the store; surrounding slashes are stripped.
            directory: The local folder, as for `VolumeAPI`.
            interval: Seconds between upload cycles, at least 0.01.
            timeout: Seconds stop() waits for the final upload, at least 0.
            pending: Sealed files held during an outage, at least 1.
        """
        super().__init__(directory)
        self._connector_: Callable[[], Any] = connect
        self._prefix_: str = prefix.strip("/")
        self._interval_: float = max(0.01, interval)
        self._timeout_: float = max(0.0, timeout)
        self._host_: str = find_host()
        self._pid_: int = os.getpid()
        self._stamp_: str = self._moment_(time())
        self._index_: int = 0
        self._origin_: int = 0
        self._sent_: tuple | Missing = MISSING
        self._sealed_: deque = deque(maxlen=max(1, pending))
        self._store_: Any = None
        self._prepared_: bool = False
        self._horizon_: int = 0
        self._failing_: bool = False
        self._uploads_: int = 0
        self._dropped_: int = 0
        self._link_: threading.Lock = threading.Lock()
        self._guard_: threading.Lock = threading.Lock()
        self._wake_: threading.Event = threading.Event()
        self._halt_: threading.Event | None = None
        self._thread_: threading.Thread | None = None

    @property
    def Connected(self) -> bool:
        """Returns whether a handle is cached; it stays cached after stop()."""
        return self._store_ is not None

    @property
    def Prefix(self) -> str:
        """Returns the folder of the objects in the store."""
        return self._prefix_

    @property
    def Interval(self) -> float:
        """Returns the seconds between upload cycles."""
        return self._interval_

    @property
    def Timeout(self) -> float:
        """Returns the seconds stop() waits for the final upload."""
        return self._timeout_

    @property
    def Key(self) -> str:
        """Returns the object key the current file uploads to."""
        name = Path(self._name_)
        return "/".join(part for part in (self._prefix_, f"{name.stem}.{self._host_}.{self._pid_}.{self._stamp_}.{self._index_}{name.suffix}") if part)

    @property
    def Location(self) -> str:
        """Returns where the log lives: the current key, or the prefix before any start."""
        return self.Key if self._path_ else self._prefix_

    @property
    def Shared(self) -> bool:
        """Returns whether a copy leaves the host; a mirror uploads one."""
        return True

    @property
    def Uploads(self) -> int:
        """Returns how many objects were written to the store."""
        return self._uploads_

    @property
    def Dropped(self) -> int:
        """Returns how many sealed files were dropped unsent during an outage."""
        return self._dropped_

    @property
    def Failing(self) -> bool:
        """Returns whether the last upload cycle failed."""
        return self._failing_

    @staticmethod
    def _moment_(seconds: float) -> str:
        """Renders an epoch time as the UTC key stamp `YYYYMMDDTHHMMSS`, whose text order is its time order."""
        return strftime("%Y%m%dT%H%M%S", gmtime(seconds))

    @staticmethod
    def _read_(path: Path, origin: int, sent: int = -1) -> bytes:
        """
        Returns the bytes of a local file from an offset to its end, without opening it when that part is empty or unchanged.

        Args:
            path: The local file.
            origin: The offset this run's part starts at.
            sent: The size of that part at the last send, or -1 when none was sent.

        Returns:
            The part, or empty bytes when it is empty or still `sent` bytes long.

        Raises:
            FileNotFoundError: The file is gone, as during a rotation.
        """
        size = path.stat().st_size - origin
        if size <= 0 or size == sent: return b""
        with path.open("rb") as handle:
            handle.seek(origin)
            return handle.read()

    def _delivered_(self) -> int:
        """Returns the size last sent under the current key, or -1 when nothing was sent under it; called under the guard."""
        return self._sent_[1] if self._sent_ and self._sent_[0] == self.Key else -1

    def _connect_(self) -> Any:
        """Returns the cached handle, calling `connect` under a lock when none is cached."""
        with self._link_:
            if self._store_ is None: self._store_ = self._connector_()
            return self._store_

    def _disconnect_(self) -> None:
        """Drops the handle after a failure, so the next cycle reconnects and prepares the prefix again."""
        self._store_ = None
        self._prepared_ = False

    def _prepare_(self, store: Any) -> None:
        """Creates the prefix in the store once per handle."""
        if self._prepared_ or not self._prefix_: return
        if not store.exists(self._prefix_): store.makedirs(self._prefix_)
        self._prepared_ = True

    def _send_(self, store: Any, key: str, data: bytes) -> None:
        """Replaces one object with the given bytes."""
        with store.open(key, "wb") as handle: handle.write(data)
        self._uploads_ += 1

    def _current_(self, store: Any) -> None:
        """Sends this run's part of the current file, unless nothing changed since the last send."""
        # Read under the guard, so a rotation cannot rename the file or move the key between the read and the send
        with self._guard_:
            if not self._path_: return
            key = self.Key
            try: data = self._read_(self._path_, self._origin_, self._delivered_())
            except FileNotFoundError: return
        if not data: return
        self._send_(store, key, data)
        self._sent_ = (key, len(data))

    def _purge_(self, store: Any, days: int) -> None:
        """
        Removes the objects under the prefix whose start stamp is older than the horizon, whatever their program name.

        Only names carrying this volume's extension and a stamp are candidates, so foreign objects stay.

        Args:
            store: The handle.
            days: The horizon in days.
        """
        suffix = Path(self._name_).suffix
        pattern = re.compile(rf"\.(\d{{8}}T\d{{6}})\.\d+{re.escape(suffix)}$")
        horizon = self._moment_(time() - days * 86400)
        for entry in store.listdir(self._prefix_):
            # Handles list either bare names or detail dictionaries carrying the full name
            name = (entry.get("name", "") if isinstance(entry, dict) else str(entry)).rstrip("/").rsplit("/", 1)[-1]
            match = pattern.search(name)
            if match and match.group(1) < horizon: store.remove("/".join(part for part in (self._prefix_, name) if part))

    def _cycle_(self) -> bool:
        """
        Runs one upload cycle: connect, prepare the prefix, send the sealed files in order, send the current file, purge.

        Returns:
            Whether the cycle succeeded; a failure drops the handle and is reported once per outage.
        """
        try:
            store = self._connect_()
            self._prepare_(store)
            while self._sealed_:
                entry = self._sealed_[0]
                # A sealed part the current-file upload already sent whole is not sent again
                if self._sent_ != (entry[0], len(entry[1])): self._send_(store, *entry)
                # The entry is popped only if a rotation did not drop it from a full queue meanwhile
                with self._guard_:
                    if self._sealed_ and self._sealed_[0] is entry: self._sealed_.popleft()
            self._current_(store)
            days, self._horizon_ = self._horizon_, 0
            if days: self._purge_(store, days)
        except Exception as error:
            self._disconnect_()
            if not self._failing_:
                self._failing_ = True
                LoggerAPI._fallback_(error, "File Upload")
            return False
        if self._failing_:
            self._failing_ = False
            LoggerAPI._notify_("File Upload: Recovered")
        return True

    def _run_(self, halt: threading.Event) -> None:
        """
        The upload thread: waits for the interval or a wake-up, runs a cycle, and backs off after a failure.

        The delay doubles after each failed cycle, up to max(interval, 60) seconds. The cycle after
        the halt is set is the last.

        Args:
            halt: The event stop() sets for the final cycle; private to this thread.
        """
        delay = self._interval_
        while True:
            self._wake_.wait(delay)
            self._wake_.clear()
            final = halt.is_set()
            delay = self._interval_ if self._cycle_() else min(delay * 2, max(self._interval_, 60.0))
            if final: return

    def _launch_(self) -> None:
        """Starts the upload thread unless one is running; a forked child starts its own here."""
        if self._thread_ is not None and self._thread_.is_alive(): return
        self._halt_ = threading.Event()
        self._thread_ = threading.Thread(target=self._run_, args=(self._halt_,), name="LoggingUpload", daemon=True)
        self._thread_.start()

    def start(self, name: str) -> int:
        """
        Opens the local file, starts a new key and the upload thread.

        Only bytes appended from here on are uploaded, so a previous run's lines in a reused local
        file never reach this run's object.

        Args:
            name: The file name, extension included.

        Returns:
            The size already present.
        """
        size = super().start(name)
        with self._guard_:
            self._stamp_ = self._moment_(time())
            self._index_ += 1
            self._origin_ = size
            self._sent_ = MISSING
        self._launch_()
        return size

    def stop(self) -> None:
        """
        Closes the local file and waits, at most `timeout` seconds, for a final upload.

        A store that does not answer in time is reported, never raised; the handle stays cached.
        """
        super().stop()
        if not self._path_: return
        self._launch_()
        thread, halt = self._thread_, self._halt_
        halt.set()
        self._wake_.set()
        thread.join(self._timeout_)
        self._thread_, self._halt_ = None, None
        if thread.is_alive(): LoggerAPI._notify_(f"File Upload: Failed · Timeout · {self._timeout_}s")

    def flush(self) -> None:
        """Pushes buffered text to the local file, restarting the upload thread where a fork left none."""
        super().flush()
        if self._handle_ is not None and self._thread_ is None: self._launch_()

    def upload(self) -> None:
        """Wakes the upload thread for a cycle now, starting it if needed."""
        if not self._path_: return
        self._launch_()
        self._wake_.set()

    def rotate(self, count: int) -> None:
        """
        Queues the sealed file's part under its key, rotates locally, starts the next key and wakes the upload thread to send it.

        A part the current-file upload already sent whole is not queued again.

        Args:
            count: Backups kept locally; zero truncates instead of rotating.
        """
        with self._guard_:
            self._handle_.flush()
            data = self._read_(self._path_, self._origin_, self._delivered_())
            if data:
                # A full queue drops its oldest entry on append: count it, the store never sees that file
                if len(self._sealed_) == self._sealed_.maxlen: self._dropped_ += 1
                self._sealed_.append((self.Key, data))
            super().rotate(count)
            self._index_ += 1
            self._origin_ = 0
            self._sent_ = MISSING
        self._wake_.set()

    def prune(self, days: int) -> None:
        """
        Prunes the local folder now, and wakes the upload thread to remove the objects older than the horizon.

        Args:
            days: The horizon in days; zero disables pruning.
        """
        super().prune(days)
        if not days: return
        self._horizon_ = days
        self._wake_.set()

    def forked(self) -> None:
        """
        Gives a forked child its own upload state.

        The child gets new locks and events (the parent's may have been held at the fork), no thread
        (the next flush, upload or stop starts one), no handle, its own pid, stamp and key, an empty sealed
        queue and zeroed counters, and an origin at the current end of the shared local file, so its
        object holds only what the child appends.
        """
        self._link_ = threading.Lock()
        self._guard_ = threading.Lock()
        self._wake_ = threading.Event()
        self._halt_, self._thread_ = None, None
        self._store_, self._prepared_ = None, False
        self._pid_ = os.getpid()
        self._stamp_ = self._moment_(time())
        self._index_ += 1
        self._sealed_ = deque(maxlen=self._sealed_.maxlen)
        self._uploads_, self._dropped_, self._failing_, self._horizon_ = 0, 0, False, 0
        self._sent_ = MISSING
        try: self._origin_ = self._path_.stat().st_size if self._path_ else 0
        except OSError: self._origin_ = 0