"""Tests for `Script.Setup.Scheduler.migrate_runs`: moving legacy run log files into log records."""
from datetime import datetime

from Library.Database.Dataframe import pl
from Library.Logging.Log import LogAPI
from Script.Setup.Scheduler import migrate_runs

class _RecordAPI_:
    """A log record double that remembers how it was stopped."""

    UID = 7

    def __init__(self) -> None:
        """Starts without a stop."""
        self.stopped = None

    def stop(self, content, **kwargs) -> None:
        """Remembers the content and the arguments of the stop.

        Args:
            content: The log text.
            **kwargs: The stop arguments.
        """
        self.stopped = (content, kwargs)

class _DatabaseAPI_:
    """A database double that returns the given runs and counts the updates and commits."""

    def __init__(self, rows: list) -> None:
        """
        Args:
            rows: The pending runs.
        """
        self.rows, self.updates, self.commits = rows, [], 0

    def select(self, **kwargs):
        """Returns the pending runs as a frame."""
        return pl.DataFrame(self.rows)

    def update(self, **kwargs) -> None:
        """Records the update."""
        self.updates.append(kwargs)

    def commit(self) -> None:
        """Counts the commit."""
        self.commits += 1

def test_migrate_runs_moves_a_legacy_log_file_into_a_log_record(tmp_path, monkeypatch):
    """A run's log file becomes a log record with its content and line count, the run points at it and the change is committed."""
    source = tmp_path / "Run.log"
    source.write_text("first\nsecond\n", encoding="utf-8")
    record, started = _RecordAPI_(), datetime(2026, 9, 1, 8, 0)
    monkeypatch.setattr(LogAPI, "start", classmethod(lambda cls, db, **kwargs: record))
    db = _DatabaseAPI_([{"UID": "run", "TID": "task", "Log": str(source), "StartedAt": started, "StoppedAt": started, "Status": "Success"}])
    assert migrate_runs(db) == 1
    assert record.stopped[0] == "first\nsecond\n" and record.stopped[1]["records"] == 2
    assert db.updates[0]["data"] == {"LID": 7} and db.commits == 1

def test_migrate_runs_skips_when_nothing_is_pending():
    """Without pending runs nothing is migrated."""
    assert migrate_runs(_DatabaseAPI_([])) == 0