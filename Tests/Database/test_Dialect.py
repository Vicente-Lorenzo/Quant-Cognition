"""Tests of what differs between the dialects: type names, generated statements and how inserted rows come back.

None connects to a server: the statements go to a recorder or are only built.
"""
import subprocess
import sys

import pytest
from datetime import date
from types import SimpleNamespace

from Library.Database.Dataframe import pl
from Library.Database import QueryAPI, IdentityKey, PrimaryKey, Text
from Library.Utility.Path import traceback_root
from Library.Database.Oracle import OracleDatabaseAPI
from Library.Database.Postgres import PostgresDatabaseAPI
from Library.Database.Microsoft import MicrosoftDatabaseAPI
_DRIVERS_ = (PostgresDatabaseAPI, MicrosoftDatabaseAPI, OracleDatabaseAPI)
_STRUCTURE_ = {"UID": IdentityKey(pl.Int64), "Name": PrimaryKey(pl.String), "Content": Text, "Value": pl.Float64}
_TEXTS_ = {"UID": PrimaryKey(pl.String), "Content": Text, "Note": Text(), "Count": pl.Int64}

class _Recorder_:
    """Stands in for `executeone`: records each statement and its values, and answers a fetch with one row."""

    def __init__(self, rowid: str = "AAAR") -> None:
        """Starts empty, with the ROWID an Oracle cursor would report after an insert."""
        self.statements, self.bindings = [], []
        self._cursor_ = SimpleNamespace(lastrowid=rowid)

    def __call__(self, query, **kwargs):
        """Records a statement and the values it binds, without the target, and returns itself as the executing handle."""
        self.statements.append(str(query))
        self.bindings.append({key: value for key, value in kwargs.items() if key not in ("database", "schema", "table", "admin")})
        return self

    def commit(self):
        """Does nothing; lets a caller chain a commit."""
        return self

    def fetchall(self, legacy=False):
        """Returns one row holding the number of statements so far, so each fetch is told apart."""
        return pl.DataFrame({"UID": [len(self.statements)]})

def recorded(driver, **kwargs):
    """Returns an unconnected handle of a dialect whose executions go to a recorder, and the recorder."""
    instance = driver(database="Tests", schema="Probe", table="Probe")
    recorder = _Recorder_(**kwargs)
    instance.executeone = recorder
    return instance, recorder

def test_microsoft_reads_every_binary_described_type_as_its_value():
    """A date that pymssql describes as BINARY reads as a date, and a real binary still reads as bytes."""
    pymssql = pytest.importorskip("pymssql")
    db = MicrosoftDatabaseAPI()
    db._cursor_ = SimpleNamespace(description=[("Day", pymssql.BINARY, None, None, None, None, None), ("Blob", pymssql.BINARY, None, None, None, None, None)])
    frame = db._frame_([(date(2026, 1, 2), b"x")], legacy=False)
    assert frame["Day"].to_list() == [date(2026, 1, 2)] and frame["Blob"].to_list() == [b"x"]

@pytest.mark.parametrize("driver, declared, checked", ((PostgresDatabaseAPI, "TEXT", "text"), (MicrosoftDatabaseAPI, "NVARCHAR(MAX)", "nvarchar"), (OracleDatabaseAPI, "CLOB", "CLOB")))
def test_text_declares_each_dialects_unbounded_type(driver, declared, checked):
    """`Text`, the class or an instance, creates and checks each dialect's unbounded type, and reads as a string."""
    for dtype in (Text, Text()):
        assert driver._mapped_(driver._CREATE_DATATYPE_MAPPING_, dtype) == declared
        assert driver._mapped_(driver._CHECK_DATATYPE_MAPPING_, dtype) == checked
        assert driver._mapped_(driver._CREATE_DATATYPE_MAPPING_, pl.String) != "CLOB"
    assert driver._normalize_(Text) is pl.String and driver._normalize_(Text()) is pl.String
    assert driver._mapped_(driver._CREATE_DATATYPE_MAPPING_, PrimaryKey(Text())) == declared

def test_oracle_fetches_a_character_lob_as_a_string():
    """Both Oracle fetch handlers read a character LOB as text and leave any other column to the driver."""
    oracledb = pytest.importorskip("oracledb")
    cursor = SimpleNamespace(arraysize=100, var=lambda kind, arraysize: (kind, arraysize))
    for kind in (oracledb.DB_TYPE_CLOB, oracledb.DB_TYPE_NCLOB):
        assert OracleDatabaseAPI._text_(cursor, SimpleNamespace(type_code=kind)) == (oracledb.DB_TYPE_LONG, 100)
        assert OracleDatabaseAPI._bytes_(cursor, SimpleNamespace(type_code=kind)) == (oracledb.DB_TYPE_LONG, 100)
    assert OracleDatabaseAPI._text_(cursor, SimpleNamespace(type_code=oracledb.DB_TYPE_VARCHAR)) is None

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_ddl_builds_a_table_without_a_connection(driver):
    """`ddl` renders the columns in order, the key clause and the named target, without connecting."""
    instance = driver(database="Tests", schema="Probe", table="Probe")
    statement = instance.ddl(structure=_STRUCTURE_)
    assert statement.startswith("CREATE TABLE") and instance._target_("Probe", "Probe") in statement
    assert statement.index(instance._quoted_("UID")) < statement.index(instance._quoted_("Content")) < statement.index(instance._quoted_("Value"))
    assert f"PRIMARY KEY ({instance._quoted_('Name')})" in statement
    assert instance.ddl(schema="Other", table="Other", structure=_STRUCTURE_) == instance.ddl(structure=_STRUCTURE_).replace(instance._target_("Probe", "Probe"), instance._target_("Other", "Other"))
    assert not instance.connected()

@pytest.mark.parametrize("driver, expected", (
    (PostgresDatabaseAPI, 'CREATE TABLE "Probe"."Probe" (\n    "UID" VARCHAR,\n    "Content" TEXT,\n    "Note" TEXT,\n    "Count" BIGINT,\n    PRIMARY KEY ("UID")\n);'),
    (MicrosoftDatabaseAPI, 'CREATE TABLE [Probe].[Probe] (\n    [UID] NVARCHAR(450),\n    [Content] NVARCHAR(MAX),\n    [Note] NVARCHAR(MAX),\n    [Count] BIGINT,\n    PRIMARY KEY ([UID])\n);'),
    (OracleDatabaseAPI, 'CREATE TABLE "Probe"."Probe" (\n    "UID" VARCHAR2(4000),\n    "Content" CLOB,\n    "Note" CLOB,\n    "Count" NUMBER(19),\n    PRIMARY KEY ("UID")\n)')
))
def test_ddl_renders_each_dialect_exactly(driver, expected):
    """Each dialect's statement in full: its quoting, its type names, `Text` as its unbounded type and the key clause."""
    instance = driver(database="Tests")
    assert instance.ddl(schema="Probe", table="Probe", structure=_TEXTS_).strip() == expected
    assert not instance.connected()

def test_ddl_reads_the_handle_structure_and_location():
    """With no arguments `ddl` takes the handle's schema, table and declared structure."""
    instance = PostgresDatabaseAPI(database="Tests", schema="Probe", table="Probe")
    instance._STRUCTURE_ = {"UID": PrimaryKey(pl.Int64)}
    assert instance.ddl().strip() == 'CREATE TABLE "Probe"."Probe" (\n    "UID" BIGINT,\n    PRIMARY KEY ("UID")\n);'

def test_ddl_builds_one_statement_per_table():
    """A list of tables gives one statement each, joined by a line break."""
    statement = PostgresDatabaseAPI(database="Tests").ddl(schema="Probe", table=("First", "Second"), structure={"UID": pl.Int64})
    assert statement.count("CREATE TABLE") == 2 and '"Probe"."First"' in statement and '"Probe"."Second"' in statement

def test_ddl_needs_no_database():
    """The statement never names the database, so a handle without one still builds it."""
    assert PostgresDatabaseAPI().ddl(schema="Probe", table="Probe", structure={"UID": pl.Int64}).startswith("CREATE TABLE")

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_ddl_needs_a_table_and_a_structure(driver):
    """`ddl` raises without a table or without a structure."""
    with pytest.raises(ValueError): driver(database="Tests", schema="Probe").ddl(structure=_STRUCTURE_)
    with pytest.raises(ValueError): driver(database="Tests", schema="Probe", table="Probe").ddl()

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_runs_the_statement_ddl_builds(driver):
    """Creating a missing table runs exactly the statement `ddl` returns."""
    instance, recorder = recorded(driver)
    instance._provision_ = lambda *args: None
    instance.exists = lambda **kwargs: False
    instance.create(structure=_STRUCTURE_)
    assert recorder.statements == [instance.ddl(structure=_STRUCTURE_)]

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_rebuilds_an_empty_mismatched_table(driver):
    """`create` drops and creates again a table that differs and holds no rows."""
    instance, recorder = recorded(driver)
    instance._provision_ = lambda *args: None
    instance.exists = lambda **kwargs: True
    instance.diff = lambda **kwargs: True
    instance.first = lambda **kwargs: None
    instance.create(structure=_STRUCTURE_)
    assert recorder.statements[-1] == instance.ddl(structure=_STRUCTURE_) and len(recorder.statements) == 2

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_create_refuses_to_drop_a_mismatched_table_holding_rows(driver):
    """`create` raises, and runs nothing, on a table that differs and holds rows."""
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
    """`compare` quotes the column for the dialect and passes the value as a parameter, for every operator."""
    instance = driver(database="Tests")
    condition, parameters = instance.compare("StoppedAt", operator, 5)
    (name, value), = parameters.items()
    assert condition == f"{instance._quoted_('StoppedAt')} {operator} {QueryAPI.named(name)}" and value == 5
    assert QueryAPI(condition)(driver._PARAMETER_TOKEN_, **parameters)[2] == (5,)

def test_compare_never_collides_with_where():
    """`compare` and `where` on one column can be joined, since their parameters have different names."""
    db = PostgresDatabaseAPI(database="Tests")
    condition, parameters = db.compare("StoppedAt", "<", 5)
    equal, bound = db.where(StoppedAt=3)
    assert not set(parameters) & set(bound)
    assert QueryAPI(f"{condition} AND {equal}")(PostgresDatabaseAPI._PARAMETER_TOKEN_, **parameters, **bound)[2] == (5, 3)

@pytest.mark.parametrize("operator", ("!=", "IN", "; DROP", "like", ""))
def test_compare_rejects_any_other_operator(operator):
    """An operator outside the fixed set raises, so no SQL gets in through it."""
    with pytest.raises(ValueError): PostgresDatabaseAPI(database="Tests").compare("StoppedAt", operator, 5)

def test_compare_rejects_null():
    """Comparing with None raises and points to `where`."""
    with pytest.raises(ValueError, match="where"): PostgresDatabaseAPI(database="Tests").compare("StoppedAt", "=", None)

def test_postgres_insert_returns_through_returning():
    """On Postgres an insert returns columns with a RETURNING clause at its end."""
    db = PostgresDatabaseAPI(database="Tests")
    statement = db._returning_('"Probe"."Probe"', ["Name"], ["UID"], rows=2)
    assert statement == 'INSERT INTO "Probe"."Probe" ("Name") VALUES (:Name_0:), (:Name_1:) RETURNING "UID"'

def test_microsoft_insert_returns_through_output_before_values():
    """On SQL Server an insert returns columns with an OUTPUT clause before VALUES."""
    db = MicrosoftDatabaseAPI(database="Tests")
    statement = db._returning_("[Probe].[Probe]", ["Name"], ["UID"])
    assert statement == "INSERT INTO [Probe].[Probe] ([Name]) OUTPUT inserted.[UID] VALUES (:Name:);"

@pytest.mark.parametrize("driver", (PostgresDatabaseAPI, MicrosoftDatabaseAPI))
def test_insert_returning_reads_back_every_chunk(driver):
    """A batch past the parameter limit runs as several statements, and the rows of each come back joined."""
    instance, recorder = recorded(driver)
    # One parameter per statement, so each of the three rows is a chunk of its own
    instance._PARAMETER_LIMIT_ = 1
    frame = instance.insert(data=[{"Name": "A"}, {"Name": "B"}, {"Name": "C"}], returning="UID")
    assert len(recorder.statements) == 3 and frame["UID"].to_list() == [1, 2, 3]
    assert recorder.bindings[0] == {"Name": "A"}

def test_insert_returning_needs_named_columns():
    """An insert of positional rows cannot return columns."""
    instance, _ = recorded(PostgresDatabaseAPI)
    with pytest.raises(ValueError): instance.insert(data=[("A",)], returning="UID")

def test_oracle_insert_reads_each_row_back_by_rowid():
    """On Oracle each inserted row is read back by the ROWID its insert reported."""
    instance, recorder = recorded(OracleDatabaseAPI, rowid="AAAR1")
    frame = instance.insert(data=[{"Name": "A"}, {"Name": "B"}], returning=["UID"])
    assert [statement.split()[0] for statement in recorder.statements] == ["INSERT", "SELECT", "INSERT", "SELECT"]
    assert recorder.statements[1] == 'SELECT "UID" FROM "Probe"."Probe" WHERE ROWID = :returning_rowid:'
    assert recorder.bindings[1] == {"returning_rowid": "AAAR1"} and recorder.bindings[2] == {"Name": "B"}
    assert len(frame) == 2

def test_oracle_upsert_selects_the_returning_columns_by_the_natural_key():
    """On Oracle an upsert reads its rows back by key, with the bindings of the merge."""
    instance, recorder = recorded(OracleDatabaseAPI)
    frame = instance.upsert(data=[{"Name": "A", "Region": "X", "Value": 1.0}, {"Name": "B", "Region": "Y", "Value": 2.0}], key=["Name", "Region"], returning="UID")
    assert recorder.statements[0].startswith("MERGE INTO") and "RETURNING" not in recorder.statements[0]
    assert recorder.statements[1] == 'SELECT "UID" FROM "Probe"."Probe" WHERE ("Name" = :Name_0: AND "Region" = :Region_0:) OR ("Name" = :Name_1: AND "Region" = :Region_1:)'
    assert recorder.bindings[0] == recorder.bindings[1] and len(frame) == 1

def test_oracle_upsert_reads_back_once_per_chunk():
    """Rows split over several statements are merged and read back chunk by chunk, and every row is returned."""
    instance, recorder = recorded(OracleDatabaseAPI)
    instance._PARAMETER_LIMIT_ = 2
    frame = instance.upsert(data=[{"Name": name, "Value": 1.0} for name in "ABC"], key="Name", returning="UID")
    assert [statement.split()[0] for statement in recorder.statements] == ["MERGE", "SELECT"] * 3
    assert frame.height == 3

def test_oracle_upsert_reads_a_single_row_back_by_every_key_column():
    """A single row is read back on every column of a composite key, bound by plain name like the merge."""
    instance, recorder = recorded(OracleDatabaseAPI)
    instance.upsert(data={"Name": "A", "Day": 1, "Value": 1.0}, key=["Name", "Day"], returning="UID")
    assert recorder.statements[1] == 'SELECT "UID" FROM "Probe"."Probe" WHERE ("Name" = :Name: AND "Day" = :Day:)'
    assert recorder.bindings[1] == {"Name": "A", "Day": 1, "Value": 1.0}

def test_oracle_keyed_select_compiles_to_numbered_placeholders():
    """The read-back of several rows compiles to Oracle's numbered placeholders, one per key and row in order."""
    sql, configuration = QueryAPI(OracleDatabaseAPI(database="Tests")._keyed_('"Probe"."Probe"', ["Name"], ["UID"], rows=2)).compile(OracleDatabaseAPI._PARAMETER_TOKEN_)
    assert sql == 'SELECT "UID" FROM "Probe"."Probe" WHERE ("Name" = :1) OR ("Name" = :2)' and configuration == ["Name_0", "Name_1"]

def test_oracle_keyed_select_binds_a_single_row_by_name():
    """The Oracle read-back of a single row binds its key under the plain column name."""
    db = OracleDatabaseAPI(database="Tests")
    assert db._keyed_('"Probe"."Probe"', ["Name"], ["UID", "Name"]) == 'SELECT "UID", "Name" FROM "Probe"."Probe" WHERE ("Name" = :Name:)'

def test_oracle_merge_statement_still_cannot_return():
    """Asking the Oracle merge itself to return columns raises."""
    with pytest.raises(NotImplementedError): OracleDatabaseAPI(database="Tests")._upsert_('"Probe"."Probe"', ["Name"], ["Name"], returning=["UID"])

def test_the_package_imports_and_builds_every_dialect_without_any_driver():
    """A machine with one driver, or none, still imports the package; only connecting needs the dialect's own driver."""
    # A None entry in sys.modules makes an import fail as if the driver were not installed; a fresh process starts clean
    script = (
        "import sys\n"
        "for name in ('psycopg', 'oracledb', 'pymssql'): sys.modules[name] = None\n"
        "from Library.Database import PostgresDatabaseAPI, OracleDatabaseAPI, MicrosoftDatabaseAPI\n"
        "for dialect in (PostgresDatabaseAPI, OracleDatabaseAPI, MicrosoftDatabaseAPI):\n"
        "    try: dialect()._driver_(admin=False)\n"
        "    except ImportError: print('missing')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=traceback_root(), capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split().count("missing") == 3

@pytest.mark.parametrize("driver", _DRIVERS_)
@pytest.mark.parametrize("dtype", (pl.Datetime("ms", "UTC"), pl.Datetime("ns", "UTC"), pl.Datetime("us", "Europe/London")))
def test_any_aware_datetime_maps_to_the_aware_type(driver, dtype):
    """An aware Datetime of any unit or zone declares and checks as the dialect's aware type, bare or as a key."""
    aware = pl.Datetime(time_zone="UTC")
    for mapping in (driver._CREATE_DATATYPE_MAPPING_, driver._CHECK_DATATYPE_MAPPING_):
        assert driver._mapped_(mapping, dtype) == mapping[aware]
        assert driver._mapped_(mapping, PrimaryKey(dtype)) == mapping[aware]

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_the_identity_clause_follows_the_type(driver):
    """The identity clause comes right after the type, before any constraint, the only order Oracle accepts."""
    instance = driver(database="Tests")
    for dtype in (IdentityKey(pl.Int64), IdentityKey(pl.Int64, primary=True)):
        for inline in (False, True):
            assert instance._declare_(dtype, inline=inline).startswith(instance._datatype_(dtype, indexed=True) + instance._identity_())
    assert instance._declare_(IdentityKey(pl.Int64)).endswith(" UNIQUE")
    assert instance._declare_(IdentityKey(pl.Int64, primary=True), inline=True).endswith(" PRIMARY KEY")

def test_oracle_templates_end_without_a_semicolon_outside_a_block():
    """oracledb runs one statement without a terminator, so only a PL/SQL block ends in a semicolon: the `END;` it needs."""
    templates = {name: str(query).strip() for name, query in vars(OracleDatabaseAPI).items() if isinstance(query, QueryAPI)}
    assert templates
    for name, text in templates.items():
        block = text.upper().startswith(("BEGIN", "DECLARE"))
        assert text.endswith("END;") if block else not text.endswith(";"), name

def test_oracle_catalog_checks_match_names_exactly():
    """Oracle keeps the case of a quoted name, so its checks compare a mixed-case schema and table as written."""
    db = OracleDatabaseAPI(database="Tests")
    for query in (db._CHECK_SCHEMA_QUERY_, db._CHECK_TABLE_QUERY_, db._CHECK_STRUCTURE_QUERY_):
        sql, _ = query.compile(db._PARAMETER_TOKEN_, schema="Probe", table="Probe", definitions=db._check_({"UID": pl.Int64}))
        assert "'Probe'" in sql and "UPPER('Probe')" not in sql

@pytest.mark.parametrize("driver", _DRIVERS_)
def test_sessions_match_a_database_name_exactly(driver):
    """A session's database is compared by equality, so an underscore in a name is never a wildcard."""
    sql = str(driver._LIST_SESSIONS_QUERY_)
    assert " LIKE " not in sql.upper() and "= :database:" in sql

def test_microsoft_sessions_read_the_statement_text_through_its_handle():
    """`sys.dm_exec_requests` has no text column: the statement comes from `sys.dm_exec_sql_text` over its handle."""
    sql = str(MicrosoftDatabaseAPI._LIST_SESSIONS_QUERY_)
    assert "dm_exec_requests.text" not in sql and "sys.dm_exec_sql_text(" in sql

def test_microsoft_chunks_stay_within_a_thousand_rows():
    """SQL Server takes at most 1,000 rows in one VALUES list, however few columns each row binds."""
    chunks = MicrosoftDatabaseAPI(database="Tests")._chunks_([{"UID": index} for index in range(2500)], ["UID"])
    assert max(len(chunk) for chunk in chunks) <= 1000 and sum(len(chunk) for chunk in chunks) == 2500