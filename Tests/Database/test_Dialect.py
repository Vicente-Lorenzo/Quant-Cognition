import pytest
import oracledb
import pymssql
from datetime import date
from types import SimpleNamespace

from Library.Database.Dataframe import pl
from Library.Database import QueryAPI, IdentityKey, PrimaryKey, Text
from Library.Database.Oracle import OracleDatabaseAPI
from Library.Database.Postgres import PostgresDatabaseAPI
from Library.Database.Microsoft import MicrosoftDatabaseAPI
_DRIVERS_ = (PostgresDatabaseAPI, MicrosoftDatabaseAPI, OracleDatabaseAPI)
_STRUCTURE_ = {"UID": IdentityKey(pl.Int64), "Name": PrimaryKey(pl.String), "Content": Text, "Value": pl.Float64}

class _Recorder_:

    def __init__(self, rowid: str = "AAAR") -> None:
        self.statements, self.bindings = [], []
        self._cursor_ = SimpleNamespace(lastrowid=rowid)

    def __call__(self, query, **kwargs):
        self.statements.append(str(query))
        self.bindings.append({key: value for key, value in kwargs.items() if key not in ("database", "schema", "table", "admin")})
        return self

    def commit(self):
        return self

    def fetchall(self, legacy=False):
        return pl.DataFrame({"UID": [len(self.statements)]})

def recorded(driver, **kwargs):
    instance = driver(database="Tests", schema="Probe", table="Probe")
    recorder = _Recorder_(**kwargs)
    instance.executeone = recorder
    return instance, recorder

def test_microsoft_reads_every_binary_described_type_as_its_value():
    db = MicrosoftDatabaseAPI()
    db._cursor_ = SimpleNamespace(description=[("Day", pymssql.BINARY, None, None, None, None, None), ("Blob", pymssql.BINARY, None, None, None, None, None)])
    frame = db._frame_([(date(2026, 1, 2), b"x")], legacy=False)
    assert frame["Day"].to_list() == [date(2026, 1, 2)] and frame["Blob"].to_list() == [b"x"]

@pytest.mark.parametrize("driver, declared, checked", ((PostgresDatabaseAPI, "TEXT", "text"), (MicrosoftDatabaseAPI, "NVARCHAR(MAX)", "nvarchar"), (OracleDatabaseAPI, "CLOB", "CLOB")))
def test_text_declares_each_dialects_unbounded_type(driver, declared, checked):
    assert driver._mapped_(driver._CREATE_DATATYPE_MAPPING_, Text) == declared
    assert driver._mapped_(driver._CHECK_DATATYPE_MAPPING_, Text) == checked
    assert driver._mapped_(driver._CREATE_DATATYPE_MAPPING_, pl.String) != "CLOB"
    assert driver._normalize_(Text) is pl.String

def test_oracle_fetches_a_character_lob_as_a_string():
    cursor = SimpleNamespace(arraysize=100, var=lambda kind, arraysize: (kind, arraysize))
    for kind in (oracledb.DB_TYPE_CLOB, oracledb.DB_TYPE_NCLOB):
        assert OracleDatabaseAPI._text_(cursor, SimpleNamespace(type_code=kind)) == (oracledb.DB_TYPE_LONG, 100)
        assert OracleDatabaseAPI._bytes_(cursor, SimpleNamespace(type_code=kind)) == (oracledb.DB_TYPE_LONG, 100)
    assert OracleDatabaseAPI._text_(cursor, SimpleNamespace(type_code=oracledb.DB_TYPE_VARCHAR)) is None

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_ddl_builds_a_table_without_a_connection(driver):
    instance = driver(database="Tests", schema="Probe", table="Probe")
    statement = instance.ddl(structure=_STRUCTURE_)
    assert statement.startswith("CREATE TABLE") and instance._target_("Probe", "Probe") in statement
    assert statement.index(instance._quoted_("UID")) < statement.index(instance._quoted_("Content")) < statement.index(instance._quoted_("Value"))
    assert f"PRIMARY KEY ({instance._quoted_('Name')})" in statement
    assert instance.ddl(schema="Other", table="Other", structure=_STRUCTURE_) == instance.ddl(structure=_STRUCTURE_).replace(instance._target_("Probe", "Probe"), instance._target_("Other", "Other"))
    assert not instance.connected()

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_ddl_needs_a_table_and_a_structure(driver):
    with pytest.raises(ValueError): driver(database="Tests", schema="Probe").ddl(structure=_STRUCTURE_)
    with pytest.raises(ValueError): driver(database="Tests", schema="Probe", table="Probe").ddl()

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_runs_the_statement_ddl_builds(driver):
    instance, recorder = recorded(driver)
    instance._provision_ = lambda *args: None
    instance.exists = lambda **kwargs: False
    instance.create(structure=_STRUCTURE_)
    assert recorder.statements == [instance.ddl(structure=_STRUCTURE_)]

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_rebuilds_an_empty_mismatched_table(driver):
    instance, recorder = recorded(driver)
    instance._provision_ = lambda *args: None
    instance.exists = lambda **kwargs: True
    instance.diff = lambda **kwargs: True
    instance.first = lambda **kwargs: None
    instance.create(structure=_STRUCTURE_)
    assert recorder.statements[-1] == instance.ddl(structure=_STRUCTURE_) and len(recorder.statements) == 2

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_refuses_to_drop_a_mismatched_table_holding_rows(driver):
    instance, recorder = recorded(driver)
    instance._provision_ = lambda *args: None
    instance.exists = lambda **kwargs: True
    instance.diff = lambda **kwargs: True
    instance.first = lambda **kwargs: {"1": 1}
    with pytest.raises(RuntimeError, match="migrate"): instance.create(structure=_STRUCTURE_)
    assert recorder.statements == []

@pytest.mark.parametrize("driver", _DRIVERS_)
@pytest.mark.parametrize("operator", ("=", "<>", "<", "<=", ">", ">=", "LIKE"))
def test_compare_quotes_the_column_and_binds_the_value(driver, operator):
    instance = driver(database="Tests")
    condition, parameters = instance.compare("StoppedAt", operator, 5)
    (name, value), = parameters.items()
    assert condition == f"{instance._quoted_('StoppedAt')} {operator} {QueryAPI.named(name)}" and value == 5
    assert QueryAPI(condition)(driver._PARAMETER_TOKEN_, **parameters)[2] == (5,)

def test_compare_never_collides_with_where():
    db = PostgresDatabaseAPI(database="Tests")
    condition, parameters = db.compare("StoppedAt", "<", 5)
    equal, bound = db.where(StoppedAt=3)
    assert not set(parameters) & set(bound)
    assert QueryAPI(f"{condition} AND {equal}")(PostgresDatabaseAPI._PARAMETER_TOKEN_, **parameters, **bound)[2] == (5, 3)

@pytest.mark.parametrize("operator", ("!=", "IN", "; DROP", "like", ""))
def test_compare_rejects_any_other_operator(operator):
    with pytest.raises(ValueError): PostgresDatabaseAPI(database="Tests").compare("StoppedAt", operator, 5)

def test_compare_rejects_null():
    with pytest.raises(ValueError, match="where"): PostgresDatabaseAPI(database="Tests").compare("StoppedAt", "=", None)

def test_postgres_insert_returns_through_returning():
    db = PostgresDatabaseAPI(database="Tests")
    statement = db._returning_('"Probe"."Probe"', ["Name"], ["UID"], rows=2)
    assert statement == 'INSERT INTO "Probe"."Probe" ("Name") VALUES (:Name_0:), (:Name_1:) RETURNING "UID"'

def test_microsoft_insert_returns_through_output_before_values():
    db = MicrosoftDatabaseAPI(database="Tests")
    statement = db._returning_("[Probe].[Probe]", ["Name"], ["UID"])
    assert statement == "INSERT INTO [Probe].[Probe] ([Name]) OUTPUT inserted.[UID] VALUES (:Name:);"

@pytest.mark.parametrize("driver", (PostgresDatabaseAPI, MicrosoftDatabaseAPI))
def test_insert_returning_reads_back_every_chunk(driver):
    instance, recorder = recorded(driver)
    instance._PARAMETER_LIMIT_ = 1
    frame = instance.insert(data=[{"Name": "A"}, {"Name": "B"}, {"Name": "C"}], returning="UID")
    assert len(recorder.statements) == 3 and frame["UID"].to_list() == [1, 2, 3]
    assert recorder.bindings[0] == {"Name": "A"}

def test_insert_returning_needs_named_columns():
    instance, _ = recorded(PostgresDatabaseAPI)
    with pytest.raises(ValueError): instance.insert(data=[("A",)], returning="UID")

def test_oracle_insert_reads_each_row_back_by_rowid():
    instance, recorder = recorded(OracleDatabaseAPI, rowid="AAAR1")
    frame = instance.insert(data=[{"Name": "A"}, {"Name": "B"}], returning=["UID"])
    assert [statement.split()[0] for statement in recorder.statements] == ["INSERT", "SELECT", "INSERT", "SELECT"]
    assert recorder.statements[1] == 'SELECT "UID" FROM "Probe"."Probe" WHERE ROWID = :returning_rowid:'
    assert recorder.bindings[1] == {"returning_rowid": "AAAR1"} and recorder.bindings[2] == {"Name": "B"}
    assert len(frame) == 2

def test_oracle_upsert_selects_the_returning_columns_by_the_natural_key():
    instance, recorder = recorded(OracleDatabaseAPI)
    frame = instance.upsert(data=[{"Name": "A", "Region": "X", "Value": 1.0}, {"Name": "B", "Region": "Y", "Value": 2.0}], key=["Name", "Region"], returning="UID")
    assert recorder.statements[0].startswith("MERGE INTO") and "RETURNING" not in recorder.statements[0]
    assert recorder.statements[1] == 'SELECT "UID" FROM "Probe"."Probe" WHERE ("Name" = :Name_0: AND "Region" = :Region_0:) OR ("Name" = :Name_1: AND "Region" = :Region_1:)'
    assert recorder.bindings[0] == recorder.bindings[1] and len(frame) == 1

def test_oracle_keyed_select_binds_a_single_row_by_name():
    db = OracleDatabaseAPI(database="Tests")
    assert db._keyed_('"Probe"."Probe"', ["Name"], ["UID", "Name"]) == 'SELECT "UID", "Name" FROM "Probe"."Probe" WHERE ("Name" = :Name:)'

def test_oracle_merge_statement_still_cannot_return():
    with pytest.raises(NotImplementedError): OracleDatabaseAPI(database="Tests")._upsert_('"Probe"."Probe"', ["Name"], ["Name"], returning=["UID"])