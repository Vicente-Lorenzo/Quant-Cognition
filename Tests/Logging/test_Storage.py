import sys
import time
import subprocess
import threading
from pathlib import Path
from datetime import timedelta

import pytest

from Library.Utility.Datetime import utc_now
from Library.Utility.Typing import MISSING
from Library.Logging import LoggingAPI, StorageAPI, VerboseLevel

class FakeRecordAPI:

    def __init__(self):
        self.UID = "fake"
        self.Content = ""
        self.Records = 0
        self.Dropped = 0
        self.Truncated = False
        self.StoppedAt = None
        self.saves = 0

    def save(self, *args, **kwargs):
        self.saves += 1

    def stop(self, content, *, records, dropped, truncated, by="Autosave", stopped=MISSING):
        self.Content, self.Records, self.Dropped, self.Truncated = content, records, dropped, truncated
        if stopped: self.StoppedAt = stopped
        self.save(by=by)

@pytest.fixture
def storage():
    sink = StorageAPI()
    from Library.Logging import LoggerAPI
    LoggerAPI.refresh()
    yield sink
    sink.detach()
    from Library.Logging import LoggerAPI as registry
    if sink in registry.Registry: registry.Registry.remove(sink)
    registry.refresh()

def _attach_(sink, interval=0.05):
    sink._record_ = FakeRecordAPI()
    sink._db_ = object()
    sink.set_interval(interval)
    sink._signal_ = threading.Event()
    sink._thread_ = threading.Thread(target=sink._drain_, args=(sink._signal_,), daemon=True)
    sink._thread_.start()
    return sink._record_

def test_warning_is_the_default_not_a_ceiling(storage):
    assert StorageAPI._DEFAULT_ is VerboseLevel.Warning

def test_a_deliberate_level_is_honored_in_both_directions(storage):
    storage.set_level(VerboseLevel.Debug)
    assert storage.Level is VerboseLevel.Debug
    storage.set_level(VerboseLevel.Info)
    assert storage.Level is VerboseLevel.Info
    storage.set_level(VerboseLevel.Error)
    assert storage.Level is VerboseLevel.Error
    storage.set_level(VerboseLevel.Exception)
    assert storage.Level is VerboseLevel.Exception

def test_the_default_level_keeps_routine_traffic_out(storage):
    storage.set_level(StorageAPI._DEFAULT_)
    record = _attach_(storage)
    log = LoggingAPI("Defaulted")
    log.debug(lambda: "debug")
    log.info(lambda: "info")
    log.warning(lambda: "warning")
    time.sleep(0.3)
    assert "warning" in record.Content
    assert "debug" not in record.Content
    assert "info" not in record.Content

def test_a_verbose_level_may_be_asked_for(storage):
    storage.set_level(VerboseLevel.Debug)
    record = _attach_(storage)
    log = LoggingAPI("Verbose")
    log.debug(lambda: "debug")
    log.info(lambda: "info")
    time.sleep(0.3)
    assert "debug" in record.Content
    assert "info" in record.Content

def test_inert_until_attached(storage):
    storage.set_level(VerboseLevel.Warning)
    assert storage.Attached is False
    LoggingAPI("Detached").error(lambda: "goes nowhere")
    assert storage.Records == 0

def test_records_are_accumulated_and_flushed(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage)
    log = LoggingAPI("Accumulate")
    for index in range(10): log.error(lambda: f"Record {index}")
    time.sleep(0.3)
    assert storage.Records == 10
    assert record.Content.count("\n") == 10
    assert record.StoppedAt is None

def test_flush_is_batched_not_per_record(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage, interval=0.2)
    log = LoggingAPI("Batched")
    for index in range(50): log.error(lambda: f"Record {index}")
    time.sleep(0.5)
    assert storage.Records == 50
    assert record.saves < 50

def test_writes_do_not_block_the_caller(storage):
    storage.set_level(VerboseLevel.Warning)
    _attach_(storage, interval=5.0)
    log = LoggingAPI("NonBlocking")
    start = time.perf_counter()
    for index in range(1000): log.error(lambda: f"Record {index}")
    assert time.perf_counter() - start < 1.0

def test_queue_overflow_is_counted_not_raised(storage):
    storage.set_level(VerboseLevel.Warning)
    storage._record_ = FakeRecordAPI()
    storage._queue_.maxsize = 5
    log = LoggingAPI("Overflow")
    for index in range(50): log.error(lambda: f"Record {index}")
    assert storage.Dropped > 0

def test_content_limit_marks_truncated(storage):
    storage.set_level(VerboseLevel.Warning)
    storage.set_limit(200)
    record = _attach_(storage)
    log = LoggingAPI("Truncate")
    for index in range(50): log.error(lambda: f"Record {index} {'x' * 40}")
    time.sleep(0.3)
    assert storage.Truncated is True
    assert len(record.Content) < 2000

def test_records_counted_even_when_truncated(storage):
    storage.set_level(VerboseLevel.Warning)
    storage.set_limit(100)
    _attach_(storage)
    log = LoggingAPI("Truncate")
    for index in range(20): log.error(lambda: f"Record {index} {'x' * 40}")
    time.sleep(0.3)
    assert storage.Records == 20

def test_reentrancy_guard_drops_records_from_the_writer(storage):
    storage.set_level(VerboseLevel.Warning)
    storage._record_ = FakeRecordAPI()
    storage._guard_.busy = True
    try:
        LoggingAPI("Reentrant").error(lambda: "from the writer thread")
        assert storage._queue_.qsize() == 0
    finally:
        storage._guard_.busy = False

def test_detach_performs_a_final_flush(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage, interval=10.0)
    LoggingAPI("Final").error(lambda: "last record")
    storage.detach()
    assert "last record" in record.Content
    assert record.StoppedAt is not None

def test_detach_is_idempotent(storage):
    storage.set_level(VerboseLevel.Warning)
    _attach_(storage)
    storage.detach()
    storage.detach()
    assert storage.Attached is False

def test_detach_clears_the_queue(storage):
    storage.set_level(VerboseLevel.Warning)
    storage._record_ = FakeRecordAPI()
    LoggingAPI("Leftover").error(lambda: "queued")
    storage.detach()
    assert storage._queue_.empty()

def test_failing_save_never_propagates(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage)
    def explode(*args, **kwargs): raise RuntimeError("database gone")
    record.save = explode
    LoggingAPI("Broken").error(lambda: "should not raise")
    time.sleep(0.3)

def test_failing_save_does_not_kill_the_writer(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage)
    def explode(*args, **kwargs): raise RuntimeError("database gone")
    record.save = explode
    LoggingAPI("Broken").error(lambda: "first")
    time.sleep(0.2)
    assert storage._thread_.is_alive()

def test_properties_mirror_attributes(storage):
    assert storage.Attached is (storage._record_ is not None)
    assert storage.Records == storage._records_
    assert storage.Dropped == storage._dropped_
    assert storage.Truncated is storage._truncated_
    assert storage.Interval == storage._interval_
    assert storage.Limit == storage._limit_

def test_interval_and_limit_setters(storage):
    storage.set_interval(1.5)
    storage.set_limit(4096)
    assert storage.Interval == 1.5
    assert storage.Limit == 4096

def test_interval_has_a_floor(storage):
    storage.set_interval(0.0)
    assert storage.Interval >= 0.1

def test_lock_blocks_the_setters(storage):
    storage.set_interval(1.0)
    storage.lock()
    storage.set_interval(9.0)
    storage.set_limit(1)
    assert storage.Interval == 1.0
    storage.unlock()

def test_identifier_tracks_the_record(storage):
    assert storage.Identifier is None
    record = _attach_(storage)
    assert storage.Identifier == record.UID

def test_format_matches_the_file_sink(storage):
    line = storage._format_(VerboseLevel.Error, "2026-07-30 12:00:00.000", "EURUSD - ", "Engine - ", "message")
    assert line == "2026-07-30 12:00:00.000 - EURUSD - Error - Engine - message\n"

def test_a_record_never_makes_the_caller_write_the_database(storage, monkeypatch):
    record = _attach_(storage, interval=60.0)
    storage.set_level(VerboseLevel.Debug)
    flushed = []
    monkeypatch.setattr(type(storage), "_flush_", lambda self: flushed.append(threading.current_thread()))
    storage.write(VerboseLevel.Warning, "2026-01-01 00:00:00.000", "", "", "Warning Record")
    storage.write(VerboseLevel.Info, "2026-01-01 00:00:01.000", "", "", "Info Record")
    assert flushed == [] and record.saves == 0

class FakeLogAPI:
    """A row class writing to another schema and table; records its start arguments and can fail at start."""

    Schema = "Operations"
    Table = "Journal"
    started = []
    failing = False

    @classmethod
    def start(cls, db, **kwargs):
        if cls.failing: raise ConnectionError("Database unreachable")
        cls.started.append(kwargs)
        return FakeRecordAPI()

@pytest.fixture
def fake():
    FakeLogAPI.started, FakeLogAPI.failing = [], False
    yield FakeLogAPI
    FakeLogAPI.started, FakeLogAPI.failing = [], False

class OutageRecordAPI(FakeRecordAPI):
    """A row whose save can be switched down."""

    down = False

    def save(self, *args, **kwargs):
        if self.down: raise ConnectionError("Database unreachable")
        super().save(*args, **kwargs)

class RowsAPI:
    """A database handle recording every upsert."""

    def __init__(self):
        self.upserts = []

    def upsert(self, **kwargs):
        self.upserts.append(kwargs)

class PrunedAPI:
    """A database handle recording clone, compare, remove and commit."""

    def __init__(self):
        self.calls = []
        self.rowcount = 3

    def clone(self, **kwargs):
        self.calls.append(("clone", kwargs))
        return self

    def compare(self, column, operator, value):
        self.calls.append(("compare", column, operator, value))
        return "condition", {"parameter": value}

    def remove(self, **kwargs):
        self.calls.append(("remove", kwargs))

    def commit(self):
        self.calls.append(("commit",))

def test_a_failed_attach_returns_missing_and_never_raises(storage, fake, diagnostics):
    fake.failing = True
    assert storage.attach(object(), record=fake) is MISSING
    assert diagnostics.lines == ["Logging Storage Attach: Failed · ConnectionError · Database unreachable"]
    assert storage.Attached is False and storage._thread_ is None

def test_attach_without_the_database_package_never_raises(storage, monkeypatch, diagnostics):
    monkeypatch.setitem(sys.modules, "Library.Logging.Log", None)
    assert storage.attach(object()) is MISSING
    assert len(diagnostics.matching("Storage Attach: Failed · ModuleNotFoundError")) == 1

def test_attach_writes_to_the_record_class_given(storage, fake):
    record = storage.attach(object(), source="Job", record=fake)
    assert isinstance(record, FakeRecordAPI) and storage.Record is record
    assert fake.started[0]["source"] == "Job"

def test_attach_defaults_the_user_and_the_source(storage, fake, monkeypatch):
    monkeypatch.setattr("Library.Logging.Storage.find_user", lambda: None)
    monkeypatch.setattr(sys, "argv", ["Nightly.py"])
    storage.attach(object(), record=fake)
    assert fake.started[0]["user"] == "Unknown" and fake.started[0]["source"] == "Nightly"
    storage.attach(object(), user="Analyst", record=fake)
    assert fake.started[1]["user"] == "Analyst"

def test_attach_applies_the_warning_default_to_a_silent_sink(storage, fake):
    storage.set_level(VerboseLevel.Silent)
    storage.attach(object(), record=fake)
    assert storage.Level is VerboseLevel.Warning and fake.started[0]["level"] == "Warning"

def test_attach_keeps_a_deliberate_level(storage, fake):
    storage.set_level(VerboseLevel.Info)
    storage.attach(object(), record=fake)
    assert storage.Level is VerboseLevel.Info

def test_an_outage_is_reported_once_and_heals_on_recovery(storage, diagnostics, eventually):
    storage.set_level(VerboseLevel.Warning)
    _attach_(storage)
    record = storage._record_ = OutageRecordAPI()
    record.down = True
    log = LoggingAPI("Outage")
    for index in range(3):
        log.error(lambda index=index: f"Record {index}")
        time.sleep(0.12)
    assert storage.Failing is True
    assert len(diagnostics.matching("Storage Write: Failed")) == 1
    record.down = False
    assert eventually(lambda: not storage.Failing)
    assert all(f"Record {index}" in record.Content for index in range(3))
    assert record.saves == 1
    assert len(diagnostics.matching("Storage Write: Recovered")) == 1

def test_close_detaches_and_stamps_the_stop(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage, interval=10.0)
    storage.open()
    LoggingAPI("Close").error(lambda: "Last Record")
    storage.close()
    assert storage.Attached is False
    assert record.StoppedAt is not None and "Last Record" in record.Content

def test_leaving_the_outermost_context_stamps_the_stop(storage):
    storage.set_level(VerboseLevel.Warning)
    log = LoggingAPI("Context")
    with log:
        record = _attach_(storage, interval=10.0)
        log.error(lambda: "Inside")
    assert record.StoppedAt is not None and "Inside" in record.Content

def test_flush_writes_what_is_queued(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage, interval=10.0)
    storage.open()
    LoggingAPI("Flush").error(lambda: "Queued")
    storage.flush()
    assert "Queued" in record.Content
    assert record.StoppedAt is None

def test_the_limit_counts_characters(storage):
    storage.set_level(VerboseLevel.Warning)
    storage.set_limit(10)
    storage._record_ = FakeRecordAPI()
    for _ in range(11): storage._write_("·")
    storage._collect_()
    assert storage._length_ == 10 and storage.Truncated is True and storage.Records == 11

def test_a_forked_child_never_writes_the_parent_row(storage):
    storage.set_level(VerboseLevel.Warning)
    record = _attach_(storage, interval=10.0)
    LoggingAPI("Parent").error(lambda: "Parent Record")
    storage._forked_()
    LoggingAPI("Child").error(lambda: "Child Record")
    storage.flush()
    storage.detach()
    assert storage.Attached is False and storage._queue_.empty()
    assert "Child Record" not in record.Content and record.saves == 0

def test_importing_logging_never_loads_the_database_package():
    code = "import sys; import Library.Logging; print(any(name.startswith('Library.Database') for name in sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=str(Path(__file__).resolve().parents[2]))
    assert result.stdout.strip() == "False", result.stderr

def test_the_log_row_binds_no_database():
    from Library.Logging.Log import LogAPI
    assert not hasattr(LogAPI, "Database")
    assert (LogAPI.Schema, LogAPI.Table) == ("Logging", "Log")

def test_log_content_is_unbounded_text():
    from Library.Database import Text
    from Library.Logging.Log import LogAPI
    assert LogAPI(db=None).Structure["Content"] is Text

@pytest.mark.parametrize("dialect,text", [("Postgres", "TEXT"), ("Microsoft", "NVARCHAR(MAX)"), ("Oracle", "CLOB")])
def test_log_ddl_is_rendered_per_dialect_without_a_server(dialect, text):
    import importlib
    from Library.Logging.Log import LogAPI
    driver = getattr(importlib.import_module(f"Library.Database.{dialect}"), f"{dialect}DatabaseAPI")
    handle = driver(database="Tests")
    statement = LogAPI.ddl(handle)
    assert statement.startswith("CREATE TABLE") and text in statement
    assert not handle.connected()

def test_log_ddl_targets_sql_server_without_a_connection():
    from Library.Database.Microsoft import MicrosoftDatabaseAPI
    from Library.Logging.Log import LogAPI
    statement = LogAPI.ddl(MicrosoftDatabaseAPI(database="Tests"))
    for fragment in ("CREATE TABLE [Logging].[Log] (", "[UID] NVARCHAR(450)", "[Content] NVARCHAR(MAX)", "DATETIME2", "BIT", "BIGINT"):
        assert fragment in statement

def test_rows_land_in_the_logging_schema_of_the_database_the_handle_targets(storage, monkeypatch):
    from Library.Logging.Log import LogAPI
    handle = RowsAPI()
    monkeypatch.setattr(LogAPI, "save", lambda self, by="Autosave": handle.upsert(schema=self.Schema, table=self.Table, row=dict(User=self.User, StoppedAt=self.StoppedAt)))
    storage.set_level(VerboseLevel.Warning)
    storage.attach(handle, user="Analyst")
    LoggingAPI("Rows").error(lambda: "Stored")
    storage.detach()
    assert all((upsert["schema"], upsert["table"]) == ("Logging", "Log") and "database" not in upsert for upsert in handle.upserts)
    assert handle.upserts[0]["row"]["User"] == "Analyst"
    assert handle.upserts[-1]["row"]["StoppedAt"] is not None

def test_prune_goes_through_the_public_comparison():
    from Library.Logging.Log import LogAPI
    handle = PrunedAPI()
    assert LogAPI.prune(handle, 30) == 3
    _, column, operator, value = handle.calls[1]
    assert (column, operator) == ("StoppedAt", "<") and value.tzinfo is None
    assert abs((utc_now() - timedelta(days=30) - value).total_seconds()) < 60
    assert [call[0] for call in handle.calls] == ["clone", "compare", "remove", "commit"]