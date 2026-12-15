"""
Machine.Health: checks that the machine can keep trading, and tells `Operations` what is not right.

`HealthAPI` checks the free disk space and memory, that the database answers, that every enabled service runs, and
that the newest database backup is less than a day and a half old, on the disks of the framework's data and the
database's. Problems go out as one notification; the task
itself fails only when a check cannot run.
"""
import sys
import time
import shutil
from pathlib import Path
from datetime import timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import psutil

from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI, Severity
from Library.Scheduler.Run import RunAPI
from Library.Scheduler.Task import Kind, TaskAPI
from Library.Utility.Memory import memory_to_string
from Library.Utility.Path import inspect_root
from Library.Utility.Typing import MISSING, Missing
from Script.Database.Backup import BackupAPI
from Script.Task import attempt

class HealthAPI:
    """The nightly health check of this machine and its services."""

    def __init__(self, *, database: str = "Quant", backups: Path | Missing = MISSING, disk: float = 0.10, memory: float = 0.10, age: float = 36.0) -> None:
        """
        Prepares the check.

        Args:
            database: The database to reach and whose services and notifications are checked.
            backups: The backup folder; by default the one `BackupAPI` writes to.
            disk: The smallest free share of a disk before it is reported.
            memory: The smallest available share of memory before it is reported.
            age: The age in hours past which the newest backup is reported.
        """
        self._database_ = database
        self._backups_ = backups
        self._disk_, self._memory_, self._age_ = disk, memory, timedelta(hours=age)

    def disks(self, folders: list[Path]) -> list[str]:
        """Reports each disk holding one of the folders whose free share is too low, once per disk."""
        problems = []
        for drive in dict.fromkeys(Path(folder.anchor or "/") for folder in folders):
            usage = shutil.disk_usage(drive)
            if usage.free < self._disk_ * usage.total: problems.append(f"Disk {drive} · {memory_to_string(usage.free)} Free of {memory_to_string(usage.total)}")
        return problems

    def ram(self) -> list[str]:
        """Reports memory when its available share is too low."""
        memory = psutil.virtual_memory()
        return [f"Memory · {memory_to_string(memory.available)} Available of {memory_to_string(memory.total)}"] if memory.available < self._memory_ * memory.total else []

    def services(self, db: PostgresDatabaseAPI) -> list[str]:
        """Reports every enabled service whose latest run is not running."""
        tasks = db.records(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"Kind" = :kind: AND "Enabled"', parameters={"kind": Kind.Service.name})
        problems = []
        for task in tasks:
            latest = db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', parameters={"tid": task["UID"]})
            status = latest["Status"] if latest else "Never Run"
            if status not in RunAPI.Busy: problems.append(f"Service {task['Name']} · {status}")
        return problems

    def backup(self) -> list[str]:
        """Reports a missing or stale backup; nothing when no backup folder is set up on this machine."""
        try: folder = self._backups_ if self._backups_ is not MISSING else BackupAPI(database=self._database_)._folder_
        except RuntimeError: return []
        copies = sorted(folder.glob(f"{self._database_} *.backup")) if folder.is_dir() else []
        if not copies: return [f"Backup · None in {folder}"]
        age = timedelta(seconds=time.time() - copies[-1].stat().st_mtime)
        return [f"Backup · Newest {copies[-1].name} is {age.total_seconds() / 3600:.0f}h Old"] if age > self._age_ else []

    def check(self) -> list[str]:
        """Runs every check and returns the problems found, the unreachable database included."""
        folders, problems = [inspect_root()], self.ram()
        try:
            with PostgresDatabaseAPI(database=self._database_) as db:
                problems += self.services(db)
                folders.append(Path(db.executeone(QueryAPI("SHOW data_directory")).fetchone(legacy=False).item()))
        except Exception as error: problems.append(f"Database · Unreachable · {error}")
        return self.disks(folders) + problems + self.backup()

    def run(self) -> str:
        """Checks, notifies `Operations` of any problem, and returns the task's outcome."""
        problems = self.check()
        if problems: NotificationAPI(database=self._database_).notify("Operations", Severity.Warning, "Health Check: Problems · " + " · ".join(problems), source="Machine.Health")
        return f"{len(problems)} Problems" + (" · " + " · ".join(problems) if problems else "")

def main(database: str = "Quant") -> int:
    """Runs the check and returns the task's exit code."""
    with LoggingAPI() as log: return attempt(log, "Health", lambda: HealthAPI(database=database).run(), operation="Check")

if __name__ == "__main__":
    raise SystemExit(main())