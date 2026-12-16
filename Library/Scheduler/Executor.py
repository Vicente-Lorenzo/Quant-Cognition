"""The run executor: `ExecutorAPI` runs one task as a child process, follows it and records the run, its log and its folder."""
import json
import os
import re
import shlex
import shutil
import sys
import time
import uuid
import subprocess
from pathlib import Path
from typing import Union

import psutil

from Library.Utility.Datetime import utc_now
from Library.Logging import LoggingAPI, StorageAPI, VerboseLevel
from Library.Logging.Log import LogAPI
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Path import inspect_persistent, inspect_temporary, traceback_root
from Library.Utility.File import PruneAPI
from Library.Utility.IO import mkdir, read_text, remove
from Library.Utility.Memory import memory_to_string
from Library.Utility.Runtime import release, split_arguments, subordinate, terminate, tether, windowless
from Library.Scheduler.Workflow import Kind
from Library.Scheduler.Task import TaskAPI, TaskType
from Library.Scheduler.Run import RunAPI, RunStatus
from Library.Database import PostgresDatabaseAPI, QueryAPI

class ExecutorAPI:
    """
    Executes one run of a task as a child process and keeps its row current until it ends.

    The child runs from the project root with the root on `PYTHONPATH`; its output goes to the run folder's console
    capture, which is parsed for progress and phases and, at the end, sifted into the stored log. The run's folder is
    named after its identifier, under the temporary root until it is retained.
    """

    @staticmethod
    def _root_() -> str:
        """Returns the project root, where every child runs."""
        return str(traceback_root())

    @classmethod
    def _tier_(cls, persist: bool) -> Path:
        """Returns the runs folder under the persistent root, or under the temporary one."""
        return inspect_persistent(cls.folder()) if persist else inspect_temporary(cls.folder())

    @staticmethod
    def folder() -> str:
        """Returns the name of the runs folder under either root."""
        return "Runs"

    @staticmethod
    def console() -> str:
        """Returns the name of the child's console capture, deleted once sifted into the stored log."""
        return "Console.log"

    @staticmethod
    def record() -> str:
        """Returns the name of the complete log a run writes in its folder."""
        return "Run.log"

    @classmethod
    def settle(cls, uid: str) -> Path:
        """Returns a run's folder: the kept one when it exists, otherwise the temporary one."""
        kept = cls._tier_(True) / str(uid)
        return kept if kept.is_dir() else cls._tier_(False) / str(uid)

    @classmethod
    def relocate(cls, uid: str, persist: bool) -> Union[Path, None]:
        """
        Moves a finished run's folder to the persistent or the temporary root, replacing a stale copy there.

        Returns:
            The folder at its target, or None when the run has no folder.

        Raises:
            OSError: A copy at the target could not be removed.
        """
        source = cls.settle(uid)
        target = cls._tier_(persist) / str(uid)
        if source == target or not source.is_dir(): return target if target.is_dir() else None
        mkdir(target.parent, safe=False)
        if target.exists():
            PruneAPI.discard(target)
            if target.exists(): raise OSError(f"Run folder not replaceable · {target}")
        shutil.move(str(source), str(target))
        return target

    def __init__(self, *, database: str, poll: float = 0.2, heartbeat: float = 15.0, pulse: float = 2.0) -> None:
        """
        Args:
            database: The database holding the Scheduler schema.
            poll: Seconds between two looks at the child.
            heartbeat: Seconds between two heartbeats when nothing else changes.
            pulse: The shortest gap in seconds between two writes of moving progress.
        """
        self._database_ = database
        self._poll_ = poll
        self._heartbeat_ = heartbeat
        self._pulse_ = pulse
        self._log_ = LoggingAPI(database)

    @staticmethod
    def _verbosity_(arguments: Union[str, None]) -> str:
        """Returns the storage level a run asked for with `--storage <level>`, or the storage sink's default."""
        tokens = split_arguments(arguments)
        for index, token in enumerate(tokens[:-1]):
            if token == "--storage" and tokens[index + 1] in VerboseLevel.__members__: return tokens[index + 1]
        return StorageAPI._DEFAULT_.name

    @staticmethod
    def _sift_(content: str, level: VerboseLevel) -> tuple[str, list]:
        """
        Keeps the log lines up to a level, and every line the logger did not write.

        Args:
            content: The console capture.
            level: The storage level.

        Returns:
            The kept text, logger lines first, and the lines that bypassed the logger (a native crash, an early
            argparse error), which no level filters.
        """
        accepted, escaped = [], []
        for line in content.splitlines():
            if ProgressAPI.SENTINEL in line: continue
            if not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[.,]\d+ - ", line):
                if line.strip(): escaped.append(line)
                continue
            marker = next((member for member in VerboseLevel if f" - {member.name} - " in line), None)
            if marker is None or marker.value <= level.value: accepted.append(line)
        return "\n".join(accepted + escaped), escaped

    def _open_log_(self, run: RunAPI, task: TaskAPI, path: str) -> Union[str, None]:
        """Starts the run's stored log record; returns its identifier, or None when it could not be written."""
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                return LogAPI.start(db, source=task.Name, level=self._verbosity_(run.Arguments), user=run.Auditor, process=run.PID, path=path, by="Scheduler").UID
        except Exception as error:
            self._log_.debug(lambda error=error: f"Run Log Start: Failed · {error}")
            return None

    def _rescue_(self, folder: Path, escaped: list) -> None:
        """Appends the lines that bypassed the logger to the run's complete log, so it stays the source of truth."""
        if not escaped: return
        try:
            with open(folder / self.record(), "a", encoding="utf-8", newline="\n") as sink:
                sink.write(f"\n--- Escaped Output: {len(escaped)} Lines · Bypassed The Logger ---\n")
                sink.write("\n".join(escaped) + "\n")
            self._log_.warning(lambda: f"Run Output: Escaped · {len(escaped)} Lines · Appended To Run.log")
        except Exception as error:
            self._log_.debug(lambda error=error: f"Run Output Rescue: Failed · {error}")

    def _close_log_(self, run: RunAPI, path: str) -> None:
        """Sifts the console capture into the stored log record, rescues the escaped lines and deletes the capture."""
        source = Path(path)
        content, escaped = self._sift_(read_text(source, errors="replace"), VerboseLevel[self._verbosity_(run.Arguments)])
        self._rescue_(source.parent, escaped)
        remove(source)
        if run.LID is None: return
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                record = LogAPI(UID=run.LID, db=db, autoload=True)
                record.stop(content[:StorageAPI._LIMIT_], records=content.count("\n"), dropped=record.Dropped, truncated=len(content) > StorageAPI._LIMIT_, by="Scheduler", stopped=utc_now())
        except Exception as error:
            self._log_.debug(lambda error=error: f"Run Log Stop: Failed · {error}")

    @staticmethod
    def _scoped_(arguments: str, folder: str, owner: Union[str, None] = None) -> str:
        """
        Adds the run folder and the task owner to a run that takes arguments; a run without arguments gets nothing.

        Args:
            arguments: The run's arguments.
            folder: The run folder, passed as `--run` unless one is already given.
            owner: The task's owner, passed as `--user`, so the run acts as the owner and not as who started it.

        Returns:
            The arguments to run with.
        """
        if not arguments: return arguments
        tokens = shlex.split(arguments, posix=False)
        if "--run" not in tokens: tokens += ["--run", f'"{folder}"']
        if owner: tokens += ["--user", f'"{owner}"']
        return " ".join(tokens)

    @staticmethod
    def _command_(kind: TaskType, path: str, arguments: str = None) -> list[str]:
        """Returns the command that runs a task's path: `cmd /c` for a batch file, `bash` for a shell script, this interpreter for Python."""
        extra = split_arguments(arguments)
        if kind is TaskType.Batch: return ["cmd", "/c", path, *extra]
        if kind is TaskType.Shell: return ["bash", path, *extra]
        return [sys.executable, path, *extra]

    @staticmethod
    def _environment_() -> dict:
        """Returns this process's environment with the project root first on `PYTHONPATH` and UTF-8 standard streams."""
        environment = dict(os.environ)
        previous = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = ExecutorAPI._root_() + (os.pathsep + previous if previous else "")
        environment["PYTHONIOENCODING"] = "utf-8"
        return environment

    @staticmethod
    def spawn(tid: str, *, database: str, cycle: Union[str, None] = None, retry: int = 0, manual: bool = False, arguments: Union[str, None] = None, auditor: Union[str, None] = None) -> subprocess.Popen:
        """
        Starts a runner process for one run, without a window, and returns at once.

        Args:
            tid: The task.
            database: The database holding the Scheduler schema.
            cycle: The cycle the run belongs to.
            retry: The attempt.
            manual: Whether a person started it.
            arguments: Arguments replacing the task's own.
            auditor: The user who started it.

        Returns:
            The runner process.
        """
        command = [sys.executable, "-m", "Library.Scheduler.Runner", tid, "--database", database]
        if arguments: command += ["--arguments", arguments]
        if auditor: command += ["--auditor", auditor]
        if cycle is not None: command += ["--cycle", cycle]
        if retry: command += ["--retry", str(retry)]
        if manual: command += ["--manual"]
        return subprocess.Popen(command, cwd=ExecutorAPI._root_(), env=ExecutorAPI._environment_(), **windowless())

    @staticmethod
    def _swept_(kind: str, code: Union[int, None]) -> bool:
        """Tells whether a service ended because Windows was closing the session: its exit code is then DBG_TERMINATE_PROCESS, and nothing failed."""
        return kind == Kind.Service.name and code == 0x40010004

    @staticmethod
    def _sample_(monitor: psutil.Process, peak: int) -> int:
        """Returns the larger of the peak and the current resident memory of the child and all its descendants."""
        try:
            total = monitor.memory_info().rss
            for child in monitor.children(recursive=True):
                try: total += child.memory_info().rss
                except psutil.Error: pass
            return max(peak, total)
        except psutil.Error:
            return peak

    def _admit_(self, run: RunAPI) -> bool:
        """
        Writes a cycle run's first row unless a live run of the same task, cycle and attempt already holds it.

        A manual workflow run and the daemon can both start a ready task in the gap before either runner has written its
        row; an advisory lock on the key makes the check and the insert one step, so the second runner sees the first.
        Services are left out: their supervision already keeps one live run each.

        Returns:
            Whether this runner holds the run; when not, it must exit without starting anything.
        """
        if run.CID is None or run.Kind == Kind.Service.name:
            self._persist_(run)
            return True
        key = f"Run Admit {run.CID} {run.TID} {run.Retry}"
        with PostgresDatabaseAPI(database=self._database_) as db:
            db.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key=key)
            try:
                condition = '"CID" = :cid: AND "TID" = :tid: AND "Retry" = :retry: AND "Status" NOT IN (:success:, :failure:, :halted:)'
                if db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition=condition, parameters={"cid": run.CID, "tid": run.TID, "retry": run.Retry, "success": RunStatus.Success.name, "failure": RunStatus.Failure.name, "halted": RunStatus.Halted.name}) is not None: return False
                run._db_ = db
                run.save(by="Scheduler")
                run._db_ = None
                return True
            finally: db.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key=key)

    def _persist_(self, run: RunAPI) -> None:
        """Saves the run row on a connection of its own."""
        with PostgresDatabaseAPI(database=self._database_) as db:
            run._db_ = db
            run.save(by="Scheduler")
        run._db_ = None

    def _closed_(self, run: RunAPI) -> bool:
        """Tells whether someone else already closed the run; False when the database cannot say."""
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                row = db.first(schema=run.Schema, table=run.Table, columns=["StoppedAt"], condition='"UID" = :uid:', parameters={"uid": run.UID})
            return row is not None and row["StoppedAt"] is not None
        except Exception as error:
            self._log_.warning(lambda error=error: f"Run Closure: Unknown ({run.UID}) · {error}")
            return False

    def _claim_(self, run: RunAPI) -> bool:
        """
        Records the runner's process and log record on the run, only while it is still open.

        Returns:
            False when the run was closed before the child started, so the runner must stand down; True also when the
            write failed, since a missed write is no reason to stop.
        """
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                sql = f'UPDATE {db._target_(run.Schema, run.Table)} SET "PID" = :pid:, "LID" = :lid: WHERE "UID" = :uid: AND "StoppedAt" IS NULL RETURNING "UID"'
                return db.executeone(QueryAPI(sql), pid=run.PID, lid=run.LID, uid=run.UID).fetchall(legacy=False).height > 0
        except Exception as error:
            self._log_.warning(lambda error=error: f"Run Claim: Missed ({run.UID}) · {error}")
            return True

    def _beat_(self, run: RunAPI) -> bool:
        """
        Writes the heartbeat, status and progress, only while the run is still open.

        Returns:
            False when the run was closed elsewhere (reaped, cancelled, halted), so the runner must stand down; True also
            when the write failed, which is logged and retried at the next beat.
        """
        run.Heartbeat = utc_now()
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                sql = f'UPDATE {db._target_(run.Schema, run.Table)} SET "Status" = :status:, "Heartbeat" = :heartbeat:, "Progress" = :progress:, "Stage" = :stage:, "Remaining" = :remaining: WHERE "UID" = :uid: AND "StoppedAt" IS NULL RETURNING "UID"'
                return db.executeone(QueryAPI(sql), status=run.Status, heartbeat=run.Heartbeat, progress=run.Progress, stage=run.Stage, remaining=run.Remaining, uid=run.UID).fetchall(legacy=False).height > 0
        except Exception as error:
            self._log_.warning(lambda error=error: f"Run Heartbeat: Missed ({run.UID}) · {error}")
            return True

    @staticmethod
    def _advance_(status: str, phase: Union[str, None]) -> str:
        """Returns the status after a reported phase: a phase replaces a phase status, never with `Initializing`; anything else is ignored."""
        if status not in RunAPI.Phases or phase not in RunAPI.Phases or phase == RunStatus.Initializing.name: return status
        return phase

    def _follow_(self, path: str, offset: int, run: RunAPI) -> int:
        """
        Reads the complete lines the child wrote since the offset and applies its progress and phase reports to the run.

        Returns:
            The offset after the last complete line read; the old one when nothing new could be read.
        """
        # A partial last line is left for the next call, so a report is never parsed half-written
        try:
            source = Path(path)
            if not source.exists(): return offset
            size = source.stat().st_size
            if size <= offset: return offset
            with open(source, "rb") as handle:
                handle.seek(offset)
                chunk = handle.read(size - offset)
            tail = chunk.rfind(b"\n")
            if tail < 0: return offset
            for line in chunk[:tail].decode("utf-8", errors="replace").splitlines():
                marker = line.find(ProgressAPI.SENTINEL)
                if marker < 0: continue
                record = json.loads(line[marker + len(ProgressAPI.SENTINEL):])
                if "phase" in record:
                    run.Status = self._advance_(run.Status, record["phase"])
                    continue
                run.Progress, run.Stage, run.Remaining = record.get("fraction"), record.get("stage"), record.get("remaining")
            return offset + tail + 1
        except Exception:
            return offset

    def run(self, task: TaskAPI, *, cycle: Union[str, None] = None, retry: int = 0, manual: bool = False, arguments: Union[str, None] = None, auditor: Union[str, None] = None) -> Union[RunAPI, None]:
        """
        Executes one run of a task to its end and records it.

        The child is tethered to this process, so it dies with the runner however the runner dies. The runner stands down
        (stops its child and leaves the row as the closer wrote it) when the run is closed elsewhere, and never overwrites
        a closing written by someone else.

        Args:
            task: The task.
            cycle: The cycle the run belongs to.
            retry: The attempt.
            manual: Whether a person started it.
            arguments: Arguments replacing the task's own.
            auditor: The user who started it.

        Returns:
            The run as it ended, or None when a live run of the same task, cycle and attempt already held it.
        """
        artifact = TaskType.parse(task.Type)
        label = artifact.name if isinstance(artifact, TaskType) else str(task.Type)
        kind = Kind.Service.name if Kind.parse(task.Kind) is Kind.Service else Kind.Manual.name if manual else Kind.Scheduled.name
        arguments = arguments if arguments is not None else task.Arguments
        run = RunAPI(UID=uuid.uuid4().hex, CID=cycle, TID=task.UID, Kind=kind, Status=RunStatus.Waiting.name, Retry=retry, Arguments=arguments, Auditor=auditor, Heartbeat=utc_now())
        if not self._admit_(run):
            self._log_.info(lambda: f"Run Launch: Skipped ({task.Name}) · Already Running In Its Cycle")
            return None
        started, clock = utc_now(), time.monotonic()
        run.Status, run.StartedAt, run.Heartbeat = RunStatus.Initializing.name, started, started
        self._persist_(run)
        self._log_.info(lambda: f"Run Launch: Started ({task.Name}) · {label} · {task.Path}")
        folder = self._tier_(False) / run.UID
        mkdir(folder, safe=False)
        log = str(folder / self.console())
        run.LID = self._open_log_(run, task, log)
        peak, beat, stood = 0, clock, False
        with open(log, "wb") as sink:
            process = subprocess.Popen(self._command_(artifact, task.Path, self._scoped_(arguments, str(folder), task.Owner)), cwd=self._root_(), env=self._environment_(), stdout=sink, stderr=subprocess.STDOUT, **windowless())
            job = tether(process)
            try:
                run.PID = os.getpid()
                try: monitor = psutil.Process(process.pid)
                except psutil.Error: monitor = None
                # Nobody waits for a scheduled run
                if kind == Kind.Scheduled.name and monitor is not None: subordinate(monitor.pid)
                stood = not self._claim_(run)
                if stood: self._log_.warning(lambda task=task: f"Run Launch: Stood Down ({task.Name}) · Closed before it started")
                cursor, pulse, seen, phase = 0, clock, None, run.Status
                while not stood and process.poll() is None:
                    if monitor is not None: peak = self._sample_(monitor, peak)
                    now = time.monotonic()
                    cursor = self._follow_(log, cursor, run)
                    moved = run.Progress != seen
                    if now - beat >= self._heartbeat_ or run.Status != phase or (moved and now - pulse >= self._pulse_):
                        if run.Status != phase: self._log_.info(lambda task=task, phase=phase, status=run.Status: f"Run Phase: [{phase}] → (Reported) → [{status}] ({task.Name})")
                        if not self._beat_(run):
                            self._log_.warning(lambda task=task: f"Run Heartbeat: Stood Down ({task.Name}) · Closed by the Scheduler")
                            stood = True
                            break
                        beat, pulse, seen, phase = now, now, run.Progress, run.Status
                    time.sleep(self._poll_)
                if monitor is not None: peak = self._sample_(monitor, peak)
            finally:
                if process.poll() is None: terminate(process.pid)
                release(job)
        exit_code = process.returncode
        stopped, duration = utc_now(), time.monotonic() - clock
        status = RunAPI.outcome(failure=exit_code != 0 and not self._swept_(kind, exit_code), approval=task.RequiresApproval, review=task.RequiresReview, retriable=Kind.parse(task.Kind) is not Kind.Service and retry < (task.MaxRetry or 0))
        run.Status, run.StoppedAt, run.Duration, run.Memory, run.ExitCode, run.Log = status, stopped, duration, peak, exit_code, log
        self._close_log_(run, log)
        if stood: return run
        if self._closed_(run):
            self._log_.info(lambda: f"Run Finish: Closed Elsewhere ({task.Name}) · Exit {exit_code}")
            return run
        self._persist_(run)
        self._log_.info(lambda: f"Run Finish: {RunStatus.parse(run.Status).name} ({task.Name}) · {run.Duration:.2f}s · {memory_to_string(peak)} · Exit {exit_code}")
        return run