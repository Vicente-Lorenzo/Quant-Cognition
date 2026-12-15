"""Tests of `DatapointAPI`: on a live Postgres, and on a stub handle for the statement each save chooses."""
from typing import Union
import pytest
from dataclasses import dataclass
from Library.Database.Dataframe import pl
from Library.Database.Database import IdentityKey, PrimaryKey
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Postgres import PostgresDatabaseAPI

@dataclass
class MockDatapoint(DatapointAPI):
    """A stored record with a primary key and two values."""

    Schema = "TestSchema"
    Table = "MockDatapoint"
    TestID: Union[int, None] = None
    Value: Union[str, None] = None
    Other: Union[float, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns."""
        return {
            self.ID.TestID: PrimaryKey(pl.Int64),
            self.ID.Value: pl.String(),
            self.ID.Other: pl.Float64(),
            **super().Structure
        }

    def __post_init__(self, db, migrate, autoload, autooverload, autosave):
        """Passes the construction arguments on unchanged."""
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

@pytest.fixture
def test_db(db):
    """Yields the shared database with an empty test schema, and drops the schema afterwards."""
    from Library.Database.Query import QueryAPI
    db.executeone(QueryAPI(f'CREATE SCHEMA IF NOT EXISTS "{MockDatapoint.Schema}"'))
    db.commit()
    yield db
    db.executeone(QueryAPI(f'DROP TABLE IF EXISTS "{MockDatapoint.Schema}"."{MockDatapoint.Table}" CASCADE'))
    db.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{MockDatapoint.Schema}" CASCADE'))
    db.commit()

def test_datapoint_migration(test_db):
    """Constructing with `migrate=True` creates the table."""
    obj = MockDatapoint(db=test_db, migrate=True)
    assert test_db.exists(schema=MockDatapoint.Schema, table=MockDatapoint.Table)

def test_datapoint_save_and_load(test_db):
    """A saved record loads back by its key, with the name of who saved it."""
    obj = MockDatapoint(TestID=1, Value="Test", Other=3.14, db=test_db, migrate=True)
    obj.save(by="Tester")
    loaded_obj = MockDatapoint(TestID=1, db=test_db)
    loaded_obj.load()
    assert loaded_obj.Value == "Test"
    assert loaded_obj.Other == pytest.approx(3.14)
    assert loaded_obj.UpdatedBy == "Tester"

def test_datapoint_overload(test_db):
    """`overload` replaces a value already set with the stored one."""
    obj = MockDatapoint(TestID=2, Value="Test2", Other=1.0, db=test_db, migrate=True)
    obj.save()
    overload_obj = MockDatapoint(TestID=2, Value="NewValue", db=test_db)
    overload_obj.overload()
    assert overload_obj.Value == "Test2"
    assert overload_obj.Other == 1.0

def test_assigning_a_field_never_writes_to_the_database(test_db):
    """Without autosave an assignment changes the record only, never the row."""
    obj = MockDatapoint(TestID=3, Value="Initial", db=test_db, migrate=True)
    obj.save()
    obj.Value = "Assigned"
    check_obj = MockDatapoint(TestID=3, db=test_db)
    check_obj.load()
    assert check_obj.Value == "Initial"

@dataclass
class QuietDatapoint(MockDatapoint):
    """A subclass on its own table that never asks for autosave."""

    Table = "QuietDatapoint"

def test_autosave_writes_every_public_assignment(test_db):
    """With autosave an assignment updates the row at once, stamped as Autosave."""
    obj = MockDatapoint(TestID=7, Value="First", db=test_db, migrate=True, autosave=True)
    obj.Value = "Second"
    loaded = MockDatapoint(TestID=7, db=test_db, autoload=True)
    assert loaded.Value == "Second" and loaded.UpdatedBy == "Autosave"

def test_autosave_is_armed_only_on_the_class_that_asks(test_db):
    """Arming one class, and so its subclasses, leaves the base and every other record on the plain `__setattr__`."""
    MockDatapoint(TestID=8, db=test_db, migrate=True, autosave=True)
    assert MockDatapoint.__setattr__ is DatapointAPI._autosaving_
    assert QuietDatapoint.__setattr__ is DatapointAPI._autosaving_
    assert IdentityDatapoint.__setattr__ is object.__setattr__ and DatapointAPI.__setattr__ is object.__setattr__

def test_an_armed_class_saves_only_the_instances_that_asked(test_db, monkeypatch):
    """On an armed class only the instances built with autosave write."""
    MockDatapoint(TestID=9, db=test_db, migrate=True, autosave=True)
    writes = []
    # Counts the writes instead of running them
    monkeypatch.setattr(MockDatapoint, "_execute_", lambda self, by: writes.append(self.TestID))
    silent = MockDatapoint(TestID=10, db=test_db)
    silent.Value = "Unsaved"
    armed = MockDatapoint(TestID=11, db=test_db, autosave=True)
    armed.Value = "Saved"
    armed.save(by="Tester")
    assert writes == [11, 11]

def test_loading_an_armed_instance_writes_nothing(test_db, monkeypatch):
    """Filling an autosaving record from its row does not save it back."""
    MockDatapoint(TestID=12, Value="Stored", db=test_db, migrate=True).save(by="Tester")
    writes = []
    # Counts the writes instead of running them
    monkeypatch.setattr(MockDatapoint, "_execute_", lambda self, by: writes.append(self.TestID))
    loaded = MockDatapoint(TestID=12, db=test_db, autoload=True, autosave=True)
    assert loaded.Value == "Stored" and writes == []

@dataclass
class IdentityDatapoint(DatapointAPI):
    """A record whose primary key the database generates."""

    Schema = "TestSchema"
    Table = "IdentityDatapoint"
    Value: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns."""
        return {
            self.ID.UID: IdentityKey(pl.Int64, primary=True),
            self.ID.Value: pl.String(),
            **super().Structure
        }

def test_a_primary_identity_is_read_back_and_saved_once(test_db):
    """The first save reads the generated UID back and the second updates that row instead of adding one."""
    obj = IdentityDatapoint(Value="First", db=test_db, migrate=True)
    obj.save(by="Tester")
    assert isinstance(obj.UID, int)
    obj.Value = "Second"
    obj.save(by="Tester")
    rows = test_db.records(schema=IdentityDatapoint.Schema, table=IdentityDatapoint.Table)
    assert len(rows) == 1 and rows[0]["UID"] == obj.UID and rows[0]["Value"] == "Second"
    other = IdentityDatapoint(Value="Other", db=test_db)
    other.save(by="Tester")
    assert other.UID != obj.UID and IdentityDatapoint(UID=obj.UID, db=test_db, autoload=True).Value == "Second"

class LedgerAPI(PostgresDatabaseAPI):
    """Stands in for a database: keeps rows in memory, records each write and returns frames like the real handle."""

    def __init__(self, legacy: bool = False) -> None:
        """Starts with no rows; `legacy` makes it return Pandas frames, as a legacy handle does."""
        super().__init__(database="Tests", legacy=legacy)
        self.rows, self.calls = {}, []

    def insert(self, *, data, returning=None, **target):
        """Stores the row under the next UID and returns the requested columns of it."""
        self.calls.append(("insert", sorted(data), returning))
        uid = len(self.rows) + 1
        self.rows[uid] = {**data, "UID": uid}
        return self.frame([{column: self.rows[uid][column] for column in returning}])

    def update(self, *, data, condition, parameters, **target):
        """Updates the row the parameters key."""
        self.calls.append(("update", sorted(data), parameters))
        self.rows[parameters["UID"]].update(data)
        return self

    def upsert(self, **arguments):
        """Records the call; a primary identity must never reach it."""
        self.calls.append(("upsert", arguments))
        return self

def test_a_fresh_primary_identity_is_inserted_and_read_back():
    """The first save inserts without the UID and takes the generated one."""
    ledger = LedgerAPI()
    entry = IdentityDatapoint(Value="First", db=ledger)
    entry.save(by="Tester")
    assert entry.UID == 1
    assert ledger.calls == [("insert", ["UpdatedAt", "UpdatedBy", "Value"], ["UID"])]

def test_a_saved_primary_identity_updates_its_own_row():
    """Once the UID is set, a save updates that row instead of adding one."""
    ledger = LedgerAPI()
    entry = IdentityDatapoint(Value="First", db=ledger)
    entry.save(by="Tester")
    entry.Value = "Second"
    entry.save(by="Tester")
    assert len(ledger.rows) == 1 and ledger.rows[1]["Value"] == "Second"
    assert [call[0] for call in ledger.calls] == ["insert", "update"] and ledger.calls[1][2] == {"UID": 1}

def test_a_legacy_handle_reads_the_primary_identity_back():
    """A handle returning Pandas frames hands the generated UID back too, so the second save updates."""
    ledger = LedgerAPI(legacy=True)
    entry = IdentityDatapoint(Value="First", db=ledger)
    entry.save(by="Tester")
    entry.Value = "Second"
    entry.save(by="Tester")
    assert entry.UID == 1 and len(ledger.rows) == 1
    assert [call[0] for call in ledger.calls] == ["insert", "update"]