"""The durable database sink: `StorageAPI`, one row per log written by a background thread through any database handle."""
from __future__ import annotations

import os
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from Library.Utility.Datetime import utc_now
from Library.Utility.Runtime import find_user
from Library.Utility.Typing import MISSING, Missing
from Library.Logging.Level import VerboseLevel
from Library.Logging.Logger import LoggerAPI
from Library.Logging.File import FileAPI

if TYPE_CHECKING:
    from Library.Database.Database import DatabaseAPI
    from Library.Logging.Log import LogAPI

class StorageAPI(LoggerAPI):
    """
    Durable database sink writing one row per log rather than one row per record.

    Unlike the console and file sinks this one talks to a remote service, so a single insert costs
    orders of magnitude more than a local append. Three properties keep that affordable. Records are
    handed to a bounded queue and written by a background thread, so a caller never waits on the
    database. The level defaults to Warning, so routine Debug and Info traffic does not reach it unless
    it is asked for explicitly. Content accumulates in memory and is flushed on a cadence, so a busy log costs a
    periodic update instead of an insert per line.

    The sink is inert until attach() is called and reverts to inert on detach(), which closing the
    sink, terminating logging and leaving the outermost logging context all call, so the row's
    StoppedAt is always stamped. It works on any database handle and never raises: a failed attach
    leaves it inert, and a failed write keeps the content in memory, is reported once, and heals the
    row at the next successful write, which rewrites the whole content.
    """

    _DEFAULT_: VerboseLevel = VerboseLevel.Warning
    _LIMIT_: int = 8 * 1024 * 1024
    _INTERVAL_: float = 2.0
    _CAPACITY_: int = 100000

    Name: str = "Storage"

    def __init__(self, level: VerboseLevel = VerboseLevel.Silent) -> None:
        """
        Args:
            level: The most verbose level accepted; attach() raises a Silent sink to Warning.
        """
        super().__init__(level=level)
        self._db_: "DatabaseAPI | None" = None
        self._record_: "LogAPI | None" = None
        self._queue_: queue.Queue = queue.Queue(maxsize=self._CAPACITY_)
        self._thread_: threading.Thread | None = None
        self._signal_: threading.Event = threading.Event()
        self._guard_: threading.local = threading.local()
        self._lock_: threading.Lock = threading.Lock()
        self._buffer_: list = []
        self._length_: int = 0
        self._records_: int = 0
        self._dropped_: int = 0
        self._truncated_: bool = False
        self._dirty_: bool = False
        self._failing_: bool = False
        self._interval_: float = self._INTERVAL_
        self._limit_: int = self._LIMIT_

    @property
    def Record(self) -> "LogAPI | None":
        """Returns the row this log writes into, or None while detached."""
        return self._record_

    @property
    def Identifier(self) -> str | None:
        """Returns the row's UID, or None while detached."""
        return self._record_.UID if self._record_ is not None else None

    @property
    def Attached(self) -> bool:
        """Returns whether a row is attached."""
        return self._record_ is not None

    @property
    def Records(self) -> int:
        """Returns the records received since the row was attached, truncated ones included."""
        return self._records_

    @property
    def Dropped(self) -> int:
        """Returns the records lost to a full queue."""
        return self._dropped_

    @property
    def Truncated(self) -> bool:
        """Returns whether content was cut at the size limit."""
        return self._truncated_

    @property
    def Failing(self) -> bool:
        """Returns whether the last write of the row failed; the content waits in memory for the next one."""
        return self._failing_

    @property
    def Interval(self) -> float:
        """Returns the flush cadence in seconds."""
        return self._interval_

    @property
    def Limit(self) -> int:
        """Returns the content limit in characters; zero means unlimited."""
        return self._limit_

    def attach(self, db: "DatabaseAPI", source: str | Missing = MISSING, path: str | Path | Missing = MISSING, user: str | Missing = MISSING, record: "type[LogAPI] | Missing" = MISSING, migrate: bool = False) -> "LogAPI | Missing":
        """
        Opens a durable row for this log and starts the background writer; never raises.

        The row is inserted immediately rather than at completion so that anything reading the
        database can resolve the log while the work is still in flight. It lands in the database the
        handle targets, under the record class's own schema and table. A sink still at Silent takes
        its Warning default; any other level was asked for deliberately and is kept.

        Args:
            db: An open database handle owned by the caller, of any dialect.
            source: A label identifying what produced the log; the File sink's origin by default.
            path: Optional filesystem location of the same log, for live tailing.
            user: The account the work runs for; the process user by default.
            record: The row class, with start() and stop(); LogAPI by default, imported only here so importing
                logging never loads the database package.
            migrate: Whether to create the table if it is absent.

        Returns:
            The freshly inserted row, or MISSING when the insert failed, which leaves the sink inert.
        """
        self.detach()
        if self._level_ is VerboseLevel.Silent: self.set_level(self._DEFAULT_, force=True)
        try:
            if not record:
                from Library.Logging.Log import LogAPI
                record = LogAPI
            # The insert logs through the logger like any database call, and must not feed this sink
            self._guard_.busy = True
            try: self._record_ = record.start(db, source=source or FileAPI._origin_(), level=self._level_.name, user=user or find_user() or "Unknown", process=os.getpid(), path=str(path) if path else None, migrate=migrate)
            finally: self._guard_.busy = False
        except Exception as error:
            self._fallback_(error, "Storage Attach")
            return MISSING
        self._db_ = db
        self._buffer_, self._length_, self._records_, self._dropped_, self._truncated_, self._dirty_, self._failing_ = [], 0, 0, 0, False, False, False
        self._signal_ = threading.Event()
        self._thread_ = threading.Thread(target=self._drain_, args=(self._signal_,), name="StorageLogging", daemon=True)
        self._thread_.start()
        self.open()
        return self._record_

    def detach(self, timeout: float = 5.0) -> None:
        """
        Stops the background writer, writes the remaining content with StoppedAt, and releases the row; never raises.

        Both the writer's join and the final write's lock wait at most `timeout`, so a database that
        hangs cannot hold up an exiting process; a lock timeout is reported.

        Args:
            timeout: Seconds to wait for the writer, and again for the final write.
        """
        thread, self._thread_ = self._thread_, None
        if thread is not None:
            self._signal_.set()
            thread.join(timeout=timeout)
        if self._record_ is not None:
            if self._lock_.acquire(timeout=timeout):
                try:
                    self._collect_()
                    self._save_(stopped=utc_now())
                finally: self._lock_.release()
            else: self._notify_(f"Storage Detach: Failed · Timeout · {timeout}s")
        self._db_, self._record_ = None, None
        while not self._queue_.empty():
            try: self._queue_.get_nowait()
            except queue.Empty: break

    def set_level(self, level: str | int | VerboseLevel, default: bool = False, force: bool = False) -> None:
        """
        Sets the accepted level.

        The level defaults to Warning and a more verbose one may be set deliberately; the queue is what
        keeps a remote sink from being handed a Debug firehose.
        """
        super().set_level(VerboseLevel.resolve(level), default=default, force=force)

    def set_interval(self, interval: float) -> None:
        """Sets the flush cadence in seconds."""
        if self._locked_: return
        self._interval_ = max(0.1, interval)

    def set_limit(self, limit: int) -> None:
        """Sets the maximum accumulated content in characters before the log is marked truncated; zero means unlimited."""
        if self._locked_: return
        self._limit_ = max(0, limit)

    def _persist_(self, stopped: datetime | Missing | None = MISSING) -> None:
        """Writes the whole accumulated content and the counters to the row."""
        if self._record_ is None: return
        self._record_.stop("".join(self._buffer_), records=self._records_, dropped=self._dropped_, truncated=self._truncated_, stopped=stopped)

    def _save_(self, stopped: datetime | Missing | None = MISSING) -> bool:
        """
        Writes the row, reporting the first failure of an outage and its recovery once each; never raises.

        Args:
            stopped: The stop stamp for the final write; the row keeps its value when omitted.

        Returns:
            Whether the row was written.
        """
        self._guard_.busy = True
        try: self._persist_(stopped)
        except Exception as error:
            if not self._failing_:
                self._failing_ = True
                self._fallback_(error)
            return False
        finally: self._guard_.busy = False
        self._dirty_ = False
        if self._failing_:
            self._failing_ = False
            self._notify_("Storage Write: Recovered")
        return True

    def _close_(self) -> None:
        """Detaches, so closing the sink always stamps StoppedAt."""
        self.detach()

    def _flush_(self, timeout: float = 5.0) -> None:
        """
        Writes what is queued now, on the caller's thread; StoppedAt stays unset.

        The lock waits at most `timeout`, as in detach(): terminate() and leaving the outermost
        context flush before they close, so a writer stuck on a hung database would otherwise hold
        up an exiting process before detach()'s own bound applies; a lock timeout is reported.

        Args:
            timeout: Seconds to wait for the writer to release the row.
        """
        if self._record_ is None or self._db_ is None: return
        if not self._lock_.acquire(timeout=timeout):
            self._notify_(f"Storage Flush: Failed · Timeout · {timeout}s")
            return
        try:
            self._collect_()
            if self._dirty_: self._save_()
        finally: self._lock_.release()

    def _pace_(self) -> None:
        """Never flushes on the hot path: a record must never make its caller write the database."""
        pass

    def _forked_(self) -> None:
        """Leaves a forked child's sink inert: it drops the parent's handle, row and thread, so it never writes the parent's row."""
        self._db_, self._record_, self._thread_ = None, None, None
        self._queue_ = queue.Queue(maxsize=self._CAPACITY_)
        self._signal_ = threading.Event()
        self._guard_ = threading.local()
        self._lock_ = threading.Lock()
        self._buffer_, self._length_, self._records_, self._dropped_, self._truncated_, self._dirty_, self._failing_ = [], 0, 0, 0, False, False, False

    def _collect_(self) -> bool:
        """
        Moves queued lines into the content, counting every record and marking truncation past the limit.

        Returns:
            Whether anything was collected.
        """
        collected = False
        while True:
            try: line = self._queue_.get_nowait()
            except queue.Empty: break
            collected = True
            self._records_ += 1
            self._dirty_ = True
            if self._length_ >= self._limit_ > 0:
                self._truncated_ = True
                continue
            self._buffer_.append(line)
            self._length_ += len(line)
        return collected

    def _drain_(self, signal: threading.Event) -> None:
        """
        The writer thread: every interval, collects the queue and writes the row when something changed or a write failed.

        The final write belongs to detach(), which stamps StoppedAt.

        Args:
            signal: The event detach() sets to stop this thread; private to it.
        """
        while not signal.is_set():
            signal.wait(self._interval_)
            if signal.is_set(): return
            try:
                with self._lock_:
                    self._collect_()
                    if self._dirty_: self._save_()
            except Exception as error:
                self._fallback_(error)

    def _write_(self, line: str) -> None:
        """Queues one line for the writer; dropped while detached or when produced by the writer itself."""
        if self._record_ is None or getattr(self._guard_, "busy", False): return
        try: self._queue_.put_nowait(line)
        except queue.Full: self._dropped_ += 1