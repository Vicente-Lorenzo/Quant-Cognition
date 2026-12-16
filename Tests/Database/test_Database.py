"""Tests of `DatabaseAPI` on a live Postgres: structures, rows, migrations, searches and change tokens.

Each test creates its own database through the `db` fixture. The last one needs no server.
"""
import pytest
from datetime import datetime
from Library.Database.Dataframe import pl
from Library.Database.Database import DatabaseAPI
from Library.Database.Microsoft import MicrosoftDatabaseAPI
from Library.Database.Oracle import OracleDatabaseAPI
from Library.Database.Postgres import PostgresDatabaseAPI
from Library.Database import QueryAPI, IdentityKey, PrimaryKey, ForeignKey, Text
# Every database name these tests create: only these are ever dropped, so no other database of the server is touched
_DATABASES_ = (
    "test_database",
    "test_database_renamed",
    "test_db_1",
    "test_db_2",
    "refactor_a",
    "refactor_b",
    "refactor_x",
    "refactor_y"
)

@pytest.fixture
def db(server):
    """Yields the Postgres class, between two cleanups of the databases the tests create: leftovers of an earlier run, then this one's."""
    def _drop_():
        """Ends the sessions of each database the tests name and drops it, skipping one that is not there."""
        admin = PostgresDatabaseAPI(admin=True)
        try:
            admin.connect()
            for name in _DATABASES_:
                try: admin.kill(database=name); admin.delete(database=name)
                except Exception: pass
        finally: admin.disconnect()
    _drop_()
    yield PostgresDatabaseAPI
    _drop_()

def test_exists_only(db):
    """`exists` tells a database that is there from one that is not."""
    api = db(admin=True)
    assert api.exists(database="postgres") is True
    assert api.exists(database="non_existent_db") is False

def test_create_only(db):
    """`create` makes a database."""
    api = db(admin=True)
    api.create(database="test_database")
    assert api.exists(database="test_database") is True

def test_delete_only(db):
    """`delete` drops a database."""
    api = db(admin=True)
    api.create(database="test_database")
    api.delete(database="test_database")
    assert api.exists(database="test_database") is False

def test_list_only(db):
    """`list` finds a new database by name."""
    api = db(admin=True)
    api.create(database="test_database")
    df = api.list(database="test_database")
    assert not df.is_empty()
    assert "test_database" in df["Database"].to_list()

def test_iterable_structures(db):
    """A tuple of databases or schemas creates and checks each one, and `list` shows them all without the system ones."""
    api = db(admin=True)
    api.create(database=("test_db_1", "test_db_2"))
    assert api.exists(database="test_db_1") is True
    assert api.exists(database="test_db_2") is True
    api.create(database="test_db_1", schema=("schema_1", "schema_2"))
    assert api.exists(database="test_db_1", schema=("schema_1", "schema_2")) is True
    api.create(database="test_db_1", schema="schema_1", table="test_table", structure={"id": pl.Int64})
    api.create(database="test_db_1", schema="schema_2", table="test_table", structure={"id": pl.Int64})
    df_all = api.list()
    databases = df_all["Database"].to_list()
    assert "test_db_1" in databases
    assert "test_db_2" in databases
    assert "postgres" not in databases
    schemas = df_all["Schema"].to_list()
    assert "schema_1" in schemas
    assert "schema_2" in schemas
    api.disconnect()

def test_migration(db):
    """Entering a handle with `migrate=True` creates its database, schema and table."""
    api = db(database="test_database", schema="test_schema", table="test_table", migrate=True)
    api._STRUCTURE_ = {"id": pl.Int64, "value": pl.String}
    with api:
        assert api.exists(database="test_database", schema="test_schema", table="test_table") is True
    api.disconnect()

def test_mixed_operations(db):
    """A batch insert reads back through `fetchall`, `fetchone` and `fetchmany`."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database")
    api.create(schema="test_schema")
    structure = {"id": pl.Int64, "name": pl.String, "value": pl.Float64, "ts": pl.Datetime}
    api.create(schema="test_schema", table="test_table", structure=structure)
    assert api.exists(schema="test_schema", table="test_table") is True
    query = QueryAPI("INSERT INTO test_schema.test_table (id, name, value, ts) VALUES (:id:, :name:, :value:, :ts:)")
    data = [
        {"id": 1, "name": "A", "value": 1.1, "ts": datetime(2026, 1, 1)},
        {"id": 2, "name": "B", "value": 2.2, "ts": datetime(2026, 1, 2)}
    ]
    api.executemany(query, data)
    select = QueryAPI("SELECT * FROM test_schema.test_table ORDER BY id")
    df_all = api.execute(select).fetchall()
    assert len(df_all) == 2
    assert df_all["id"].to_list() == [1, 2]
    df_one = api.execute(select).fetchone()
    assert len(df_one) == 1
    assert df_one["id"][0] == 1
    df_many = api.execute(select).fetchmany(n=2)
    assert len(df_many) == 2
    api.disconnect()
    admin.disconnect()

def test_structure_mismatch(db):
    """`create` refuses a table that differs and holds rows, keeping them, and rebuilds it once it is empty."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database")
    api.create(schema="test_schema")
    api.create(schema="test_schema", table="test_table", structure={"id": pl.Int64})
    api.insert(schema="test_schema", table="test_table", data={"id": 1})
    with pytest.raises(RuntimeError, match="migrate"):
        api.create(schema="test_schema", table="test_table", structure={"id": pl.Int64, "name": pl.String})
    df = api.executeone(QueryAPI("SELECT * FROM test_schema.test_table")).fetchall()
    assert df.columns == ["id"] and df["id"].to_list() == [1]
    api.remove(schema="test_schema", table="test_table")
    api.create(schema="test_schema", table="test_table", structure={"id": pl.Int64, "name": pl.String})
    df = api.executeone(QueryAPI("SELECT * FROM test_schema.test_table LIMIT 0")).fetchall()
    assert "name" in df.columns
    api.disconnect()
    admin.disconnect()

def test_create_never_drops_a_table_for_column_order_alone(db):
    """A different column order alone also stops `create` on a filled table; `migrate` reorders it and keeps the rows."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"a": pl.Int64, "b": pl.String})
    api.insert(data={"a": 1, "b": "x"})
    assert api.diff(structure={"b": pl.String, "a": pl.Int64})
    with pytest.raises(RuntimeError, match="migrate"): api.create(structure={"b": pl.String, "a": pl.Int64})
    assert api.records() == [{"a": 1, "b": "x"}]
    api.migrate(structure={"b": pl.String, "a": pl.Int64})
    df = api.select()
    assert df.columns == ["b", "a"] and df.row(0) == ("x", 1)
    api.disconnect()
    admin.disconnect()

def test_create_runs_the_statement_ddl_builds_on_a_live_server(db):
    """The table `ddl` describes is the one `create` makes: run by hand, its statement shows no difference."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    structure = {"UID": IdentityKey(pl.Int64), "Name": PrimaryKey(pl.String), "Content": Text}
    api.create(structure=structure)
    assert not api.diff(structure=structure)
    api.delete()
    api.executeone(QueryAPI(api.ddl(structure=structure)))
    assert not api.diff(structure=structure)
    api.disconnect()
    admin.disconnect()

def test_text_holds_more_than_a_bounded_string_and_reads_back_as_one(db):
    """A `Text` column holds ten thousand characters, reads as a string and differs from a plain string column."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": PrimaryKey(pl.Int64), "body": Text})
    body = "x" * 10_000
    api.insert(data={"id": 1, "body": body})
    df = api.select()
    assert df.schema["body"] == pl.String and df["body"].to_list() == [body]
    assert api.executeone(QueryAPI("SELECT data_type FROM information_schema.columns WHERE table_name = 'test_table' AND column_name = 'body'")).fetchall(legacy=False).item() == "text"
    assert api.diff(structure={"id": PrimaryKey(pl.Int64), "body": pl.String})
    api.disconnect()
    admin.disconnect()

def test_insert_returning_reads_back_a_generated_identity(db):
    """An insert returns the identities the database generated, for a batch and for one row."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"UID": IdentityKey(pl.Int64, primary=True), "Name": pl.String})
    df = api.insert(data=[{"Name": "A"}, {"Name": "B"}], returning=["UID", "Name"])
    assert df["UID"].to_list() == [1, 2] and df["Name"].to_list() == ["A", "B"]
    assert api.insert(data={"Name": "C"}, returning="UID")["UID"].to_list() == [3]
    assert len(api.select()) == 3
    api.disconnect()
    admin.disconnect()

def test_refactor_database(db):
    """`refactor` renames a database."""
    api = db(admin=True)
    api.create(database="test_database")
    api.refactor(database="test_database", name="test_database_renamed")
    assert api.exists(database="test_database") is False
    assert api.exists(database="test_database_renamed") is True
    api.disconnect()

def test_refactor_schema(db):
    """`refactor` renames a schema."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database")
    api.create(schema="old_schema")
    api.refactor(schema="old_schema", name="new_schema")
    assert api.exists(schema="new_schema") is True
    assert api.exists(schema="old_schema") is False
    api.disconnect()
    admin.disconnect()

def test_refactor_table(db):
    """`refactor` renames a table and keeps its rows."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table="old_table", structure={"id": pl.Int64, "name": pl.String})
    setup.executeone(QueryAPI("INSERT INTO test_schema.old_table (id, name) VALUES (:id:, :name:)"), id=1, name="A")
    setup.disconnect()
    api = db(database="test_database", schema="test_schema")
    api.refactor(table="old_table", name="new_table")
    assert api.exists(table="new_table") is True
    assert api.exists(table="old_table") is False
    df = api.executeone(QueryAPI("SELECT * FROM test_schema.new_table")).fetchall()
    assert len(df) == 1
    assert df["name"][0] == "A"
    api.disconnect()
    admin.disconnect()

def test_refactor_lowest_level_default(db):
    """Without a target, `refactor` renames the handle's table rather than its schema or database."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table="t1", structure={"id": pl.Int64})
    setup.disconnect()
    api = db(database="test_database", schema="test_schema", table="t1")
    api.refactor(name="t2")
    assert api.exists(database="test_database", schema="test_schema", table="t2") is True
    assert api.exists(database="test_database", schema="test_schema", table="t1") is False
    api.disconnect()
    admin.disconnect()

def test_refactor_iterable_databases(db):
    """Two databases take two new names, each at its position."""
    api = db(admin=True)
    api.create(database=("refactor_a", "refactor_b"))
    api.refactor(database=("refactor_a", "refactor_b"), name=("refactor_x", "refactor_y"))
    assert api.exists(database=("refactor_x", "refactor_y")) is True
    assert api.exists(database="refactor_a") is False
    assert api.exists(database="refactor_b") is False
    api.disconnect()

def test_refactor_iterable_tables(db):
    """Two tables take two new names, each at its position."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table=("t1", "t2"), structure={"id": pl.Int64})
    setup.disconnect()
    api = db(database="test_database", schema="test_schema")
    api.refactor(table=("t1", "t2"), name=("t1_new", "t2_new"))
    assert api.exists(table=("t1_new", "t2_new")) is True
    assert api.exists(table="t1") is False
    assert api.exists(table="t2") is False
    api.disconnect()
    admin.disconnect()

def test_refactor_validation(db):
    """`refactor` raises without a name, on an incomplete or unknown target, and when names and targets do not pair up."""
    api = db(admin=True)
    with pytest.raises(ValueError): api.refactor(database="x")
    with pytest.raises(ValueError): api.refactor(name="x")
    with pytest.raises(ValueError): api.refactor(schema="s", name="x")
    with pytest.raises(ValueError): api.refactor(table="t", name="x")
    with pytest.raises(ValueError): api.refactor(database="nonexistent_db", name="other")
    with pytest.raises(ValueError): api.refactor(database=("a", "b"), name="single")
    with pytest.raises(ValueError): api.refactor(database=("a", "b"), name=("only_one",))
    api.disconnect()

def test_rename_column(db):
    """`rename` renames a column and keeps its values."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table="test_table", structure={"old_id": pl.Int64, "old_name": pl.String, "value": pl.Float64})
    setup.executeone(QueryAPI("INSERT INTO test_schema.test_table (old_id, old_name, value) VALUES (:id:, :name:, :v:)"), id=1, name="A", v=1.5)
    setup.disconnect()
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.rename(column="old_id", name="new_id")
    df = api.executeone(QueryAPI("SELECT * FROM test_schema.test_table")).fetchall()
    assert "new_id" in df.columns
    assert "old_id" not in df.columns
    assert df["new_id"][0] == 1
    api.disconnect()
    admin.disconnect()

def test_rename_iterable_columns(db):
    """Several columns take several new names, each at its position."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table="test_table", structure={"a": pl.Int64, "b": pl.String, "c": pl.Float64})
    setup.disconnect()
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.rename(column=("a", "b", "c"), name=("alpha", "beta", "gamma"))
    df = api.executeone(QueryAPI("SELECT * FROM test_schema.test_table LIMIT 0")).fetchall()
    assert "alpha" in df.columns
    assert "beta" in df.columns
    assert "gamma" in df.columns
    api.disconnect()
    admin.disconnect()

def test_rename_validation(db):
    """`rename` raises without a column or a name, with lists that do not match, and on an incomplete or unknown table."""
    admin = db(admin=True)
    admin.create(database="test_database")
    setup = db(database="test_database")
    setup.create(schema="test_schema")
    setup.create(schema="test_schema", table="test_table", structure={"id": pl.Int64})
    setup.disconnect()
    api = db(database="test_database", schema="test_schema", table="test_table")
    with pytest.raises(ValueError): api.rename(column="id")
    with pytest.raises(ValueError): api.rename(name="id")
    with pytest.raises(ValueError): api.rename(column=("a", "b"), name="single")
    api2 = db(admin=True)
    with pytest.raises(ValueError): api2.rename(column="a", name="b")
    api3 = db(database="test_database", schema="test_schema", table="nonexistent_table")
    with pytest.raises(ValueError): api3.rename(column="a", name="b")
    api.disconnect()
    api2.disconnect()
    api3.disconnect()
    admin.disconnect()

def test_crud_operations(db):
    """Rows are inserted, selected, updated by a condition on their own column, and removed."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    data = [{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}]
    api.insert(data=data)
    df = api.select()
    assert len(df) == 2
    assert "A" in df["name"].to_list()
    df = api.select(condition="id = 1", limit=1)
    assert len(df) == 1
    assert df["value"][0] == 10.0
    api.update(data=[{"id": 2, "value": 25.0}], condition="id = :id:")
    df = api.select(condition="id = 2")
    assert df["value"][0] == 25.0
    api.remove(condition="id = 1")
    df = api.select()
    assert len(df) == 1
    assert df["id"][0] == 2
    api.disconnect()
    admin.disconnect()

def test_schema_operations(db):
    """Columns are added, dropped and reordered, and the rows keep their values."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64})
    api.add(structure={"name": pl.String, "value": pl.Float64})
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}])
    df = api.select()
    assert "name" in df.columns
    assert "value" in df.columns
    assert len(df) == 1
    api.drop(column="value")
    df = api.select()
    assert "value" not in df.columns
    assert "name" in df.columns
    api.add(structure={"value": pl.Float64})
    api.update(data={"value": 20.0}, condition="id = 1")
    api.reorder(columns=["name", "value", "id"])
    df = api.select()
    assert list(df.columns) == ["name", "value", "id"]
    assert df["value"][0] == 20.0
    api.disconnect()
    admin.disconnect()

def test_crud_positional_operations(db):
    """A tuple, a flat list and a list of tuples insert by position."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.insert(data=(1, "A", 10.0))
    df = api.select()
    assert len(df) == 1
    assert df["name"][0] == "A"
    api.insert(data=[2, "B", 20.0])
    df = api.select()
    assert len(df) == 2
    assert "B" in df["name"].to_list()
    api.insert(data=[(3, "C", 30.0), (4, "D", 40.0)])
    df = api.select()
    assert len(df) == 4
    api.update(data={"value": 25.0}, condition="id = 2")
    df = api.select(condition="id = 2")
    assert df["value"][0] == 25.0
    api.disconnect()
    admin.disconnect()

def test_upsert_operations(db):
    """`upsert` updates the rows whose key exists and inserts the others, for a batch and for one row."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.executeone(QueryAPI("ALTER TABLE test_schema.test_table ADD PRIMARY KEY (id)"))
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}])
    api.upsert(data=[{"id": 2, "name": "B", "value": 25.0}, {"id": 3, "name": "C", "value": 30.0}], key="id")
    df = api.select(order="id")
    assert len(df) == 3
    assert df["value"].to_list() == [10.0, 25.0, 30.0]
    api.upsert(data={"id": 1, "name": "A", "value": 15.0}, key="id")
    df = api.select(condition="id = 1")
    assert df["value"][0] == 15.0
    api.upsert(data=[{"id": 4, "name": "D", "value": 40.0}], key="id")
    df = api.select(order="id")
    assert len(df) == 4
    assert df["name"].to_list() == ["A", "B", "C", "D"]
    api.disconnect()
    admin.disconnect()

def test_upsert_returning_single_row(db):
    """An upsert of one row returns the columns asked for."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.executeone(QueryAPI("ALTER TABLE test_schema.test_table ADD PRIMARY KEY (id)"))
    df = api.upsert(data={"id": 1, "name": "A", "value": 10.0}, key="id", returning=["id", "name"])
    assert len(df) == 1
    assert df["id"][0] == 1
    assert df["name"][0] == "A"
    api.disconnect()
    admin.disconnect()

def test_upsert_returning_batch_all_inserts(db):
    """An upsert of new rows returns one row each, in order."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.executeone(QueryAPI("ALTER TABLE test_schema.test_table ADD PRIMARY KEY (id)"))
    df = api.upsert(data=[{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}, {"id": 3, "name": "C", "value": 30.0}], key="id", returning=["id", "name"])
    assert len(df) == 3
    assert df["id"].to_list() == [1, 2, 3]
    assert df["name"].to_list() == ["A", "B", "C"]
    api.disconnect()
    admin.disconnect()

def test_upsert_returning_batch_with_conflicts(db):
    """An upsert returns updated and inserted rows alike, with their new values."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.executeone(QueryAPI("ALTER TABLE test_schema.test_table ADD PRIMARY KEY (id)"))
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}])
    df = api.upsert(data=[{"id": 2, "name": "B2", "value": 22.0}, {"id": 3, "name": "C", "value": 30.0}], key="id", returning=["id", "name", "value"])
    assert len(df) == 2
    assert df["id"].to_list() == [2, 3]
    assert df["name"].to_list() == ["B2", "C"]
    assert df["value"].to_list() == [22.0, 30.0]
    full = api.select(order="id")
    assert full["name"].to_list() == ["A", "B2", "C"]
    api.disconnect()
    admin.disconnect()

def test_upsert_returning_identity_uid(db):
    """An upsert returns the generated UID of a new row and the existing one of an updated row."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.executeone(QueryAPI('CREATE SCHEMA IF NOT EXISTS test_schema'))
    api.executeone(QueryAPI('CREATE TABLE test_schema.test_table ("UID" BIGSERIAL PRIMARY KEY, "Name" VARCHAR UNIQUE, "Value" DOUBLE PRECISION)'))
    df = api.upsert(data=[{"Name": "A", "Value": 10.0}, {"Name": "B", "Value": 20.0}, {"Name": "C", "Value": 30.0}], key="Name", returning=["UID", "Name"])
    assert len(df) == 3
    assert df["UID"].to_list() == [1, 2, 3]
    df2 = api.upsert(data=[{"Name": "B", "Value": 25.0}, {"Name": "D", "Value": 40.0}], key="Name", returning=["UID", "Name"])
    assert len(df2) == 2
    assert df2["Name"].to_list() == ["B", "D"]
    assert df2.filter(pl.col("Name") == "B")["UID"][0] == 2
    assert df2.filter(pl.col("Name") == "D")["UID"][0] > 3
    api.disconnect()
    admin.disconnect()

def test_upsert_returning_empty_batch(db):
    """An upsert of no rows returns the handle, even when asked for columns."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.executeone(QueryAPI("ALTER TABLE test_schema.test_table ADD PRIMARY KEY (id)"))
    result = api.upsert(data=[], key="id", returning=["id"])
    assert result is api
    api.disconnect()
    admin.disconnect()

def test_dataframe_input(db):
    """A Polars frame can be inserted and can update rows by a condition on its own column."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    df_input = pl.DataFrame({"id": [1, 2], "name": ["A", "B"], "value": [10.0, 20.0]})
    api.insert(data=df_input)
    df = api.select(order="id")
    assert len(df) == 2
    assert df["name"].to_list() == ["A", "B"]
    df_update = pl.DataFrame({"id": [1], "value": [15.0]})
    api.update(data=df_update, condition="id = :id:")
    df = api.select(condition="id = 1")
    assert df["value"][0] == 15.0
    api.disconnect()
    admin.disconnect()

def test_select_columns(db):
    """`select` reads only the columns asked for, and a limit restricts the rows."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}])
    df = api.select(columns=["id", "name"])
    assert list(df.columns) == ["id", "name"]
    assert "value" not in df.columns
    df = api.select(order="id", limit=1)
    assert len(df) == 1
    api.disconnect()
    admin.disconnect()

def test_migrate_add_column(db):
    """Migrating to a wider structure keeps the rows and leaves the new column empty."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
    api.migrate(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    df = api.select(order="id")
    assert len(df) == 2
    assert list(df.columns) == ["id", "name", "value"]
    assert df["id"].to_list() == [1, 2]
    assert df["name"].to_list() == ["A", "B"]
    assert df["value"].to_list() == [None, None]
    api.disconnect()
    admin.disconnect()

def test_migrate_remove_column(db):
    """Migrating to a narrower structure keeps the rows without the removed column."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}])
    api.migrate(structure={"id": pl.Int64, "name": pl.String})
    df = api.select(order="id")
    assert len(df) == 2
    assert list(df.columns) == ["id", "name"]
    assert "value" not in df.columns
    assert df["name"].to_list() == ["A", "B"]
    api.disconnect()
    admin.disconnect()

def test_migrate_add_and_remove_column(db):
    """One migration can drop some columns and add others, keeping the shared ones."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String, "value": pl.Float64})
    api.insert(data=[{"id": 1, "name": "A", "value": 10.0}, {"id": 2, "name": "B", "value": 20.0}])
    api.migrate(structure={"id": pl.Int64, "score": pl.Float64})
    df = api.select(order="id")
    assert len(df) == 2
    assert list(df.columns) == ["id", "score"]
    assert df["id"].to_list() == [1, 2]
    assert df["score"].to_list() == [None, None]
    api.disconnect()
    admin.disconnect()

def test_migrate_no_change(db):
    """Migrating to the same structure leaves the rows alone."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}])
    api.migrate(structure={"id": pl.Int64, "name": pl.String})
    df = api.select()
    assert len(df) == 1
    assert df["id"][0] == 1
    assert df["name"][0] == "A"
    api.disconnect()
    admin.disconnect()

def test_migrate_no_common_columns(db):
    """Migrating to a structure that shares no column empties the table."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}])
    api.migrate(structure={"code": pl.String, "value": pl.Float64})
    df = api.select()
    assert len(df) == 0
    assert list(df.columns) == ["code", "value"]
    api.disconnect()
    admin.disconnect()

def test_migration_nondestructive(db):
    """Entering a handle whose structure gained a column keeps the rows already stored."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table", migrate=True)
    api._STRUCTURE_ = {"id": pl.Int64, "name": pl.String}
    with api:
        api.insert(data=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
    api.disconnect()
    api2 = db(database="test_database", schema="test_schema", table="test_table", migrate=True)
    api2._STRUCTURE_ = {"id": pl.Int64, "name": pl.String, "value": pl.Float64}
    with api2:
        df = api2.select(order="id")
        assert len(df) == 2
        assert "value" in df.columns
        assert df["id"].to_list() == [1, 2]
        assert df["name"].to_list() == ["A", "B"]
    api2.disconnect()
    admin.disconnect()

def test_search_by_column(db):
    """`search` finds the tables that hold a column of a given name."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema")
    api.create(table="t1", structure={"id": pl.Int64, "name": pl.String})
    api.create(table="t2", structure={"id": pl.Int64, "value": pl.Float64})
    df = api.search(database="test_database", schema="test_schema", column="name")
    assert len(df) == 1
    assert df["Table"][0] == "t1"
    assert df["Column"][0] == "name"
    df = api.search(database="test_database", schema="test_schema", column="id")
    assert len(df) == 2
    tables = df["Table"].to_list()
    assert "t1" in tables
    assert "t2" in tables
    api.disconnect()
    admin.disconnect()

def test_search_by_row(db):
    """`search` finds the column that holds a value, with or without the column's name, and nothing for an absent one."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema")
    api.create(table="t1", structure={"id": pl.Int64, "name": pl.String})
    api.create(table="t2", structure={"id": pl.Int64, "code": pl.String})
    api.insert(database="test_database", schema="test_schema", table="t1", data=[{"id": 1, "name": "AAPL"}])
    api.insert(database="test_database", schema="test_schema", table="t2", data=[{"id": 2, "code": "MSFT"}])
    df = api.search(database="test_database", schema="test_schema", column="name", row="AAPL")
    assert len(df) == 1
    assert df["Table"][0] == "t1"
    assert df["Column"][0] == "name"
    df = api.search(database="test_database", schema="test_schema", row="MSFT")
    assert len(df) == 1
    assert df["Table"][0] == "t2"
    assert df["Column"][0] == "code"
    df = api.search(database="test_database", schema="test_schema", row="NONEXISTENT")
    assert df.is_empty()
    api.disconnect()
    admin.disconnect()

def test_search_by_row_numeric(db):
    """`search` finds a number by its text."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema")
    api.create(table="t1", structure={"id": pl.Int64, "value": pl.Float64})
    api.insert(database="test_database", schema="test_schema", table="t1", data=[{"id": 1, "value": 42.5}])
    df = api.search(database="test_database", schema="test_schema", column="id", row=1)
    assert len(df) == 1
    assert df["Table"][0] == "t1"
    api.disconnect()
    admin.disconnect()

def test_primary_key_and_foreign_key(db):
    """Declared keys are enforced: a repeated primary key and a reference to no row both raise."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema")
    api.create(table="users", structure={"id": PrimaryKey(pl.Int64), "name": pl.String})
    api.create(table="orders", structure={"id": PrimaryKey(pl.Int64), "user_id": ForeignKey(pl.Int64, "test_schema.users(id)")})
    api.insert(table="users", data=[{"id": 1, "name": "Alice"}])
    api.insert(table="orders", data=[{"id": 100, "user_id": 1}])
    with pytest.raises(Exception):
        api.insert(table="users", data=[{"id": 1, "name": "Bob"}])
    with pytest.raises(Exception):
        api.insert(table="orders", data=[{"id": 101, "user_id": 999}])
    api.disconnect()
    admin.disconnect()

def test_composite_primary_key(db):
    """Several primary columns form one key, so only a repeated combination raises."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema")
    api.create(table="tenant_users", structure={"tenant_id": PrimaryKey(pl.Int64), "user_id": PrimaryKey(pl.Int64), "name": pl.String})
    api.insert(table="tenant_users", data=[{"tenant_id": 1, "user_id": 1, "name": "Alice"}])
    api.insert(table="tenant_users", data=[{"tenant_id": 1, "user_id": 2, "name": "Bob"}])
    with pytest.raises(Exception):
        api.insert(table="tenant_users", data=[{"tenant_id": 1, "user_id": 1, "name": "Alice 2"}])
    api.disconnect()
    admin.disconnect()

def test_upsert_implicit_key(db):
    """`upsert` without a key uses the primary key of the handle's structure."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api._STRUCTURE_ = {"id": PrimaryKey(pl.Int64), "value": pl.Float64}
    api.create()
    api.insert(data=[{"id": 1, "value": 10.0}])
    api.upsert(data=[{"id": 1, "value": 20.0}])
    df = api.select()
    assert len(df) == 1
    assert df["value"][0] == 20.0
    api.disconnect()
    admin.disconnect()

def test_diff_primary_key(db):
    """`diff` reports a column that should be a primary key and is not."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "value": pl.Float64})
    assert api.diff(structure={"id": PrimaryKey(pl.Int64), "value": pl.Float64}) is True
    api.disconnect()
    admin.disconnect()

def test_python_types_in_structure(db):
    """A structure can be declared with Python's own types."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": int, "name": str, "score": float})
    assert api.exists(table="test_table") is True
    api.insert(data=[{"id": 1, "name": "A", "score": 95.5}])
    df = api.select()
    assert len(df) == 1
    assert df["name"][0] == "A"
    assert isinstance(df["id"][0], int)
    api.disconnect()
    admin.disconnect()

def test_fingerprint_count_fallback(db):
    """On a filtered target the fingerprint is the row count."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
    fp1 = api.fingerprint(schema="test_schema", table="test_table", condition="id > 0")
    assert fp1 == "2"
    api.insert(data=[{"id": 3, "name": "C"}])
    fp2 = api.fingerprint(schema="test_schema", table="test_table", condition="id > 0")
    assert fp2 == "3"
    assert fp2 != fp1
    api.remove(condition="id = 1")
    fp3 = api.fingerprint(schema="test_schema", table="test_table", condition="id > 0")
    assert fp3 == "2"
    api.disconnect()
    admin.disconnect()

def test_fingerprint_column_fold(db):
    """The fingerprint adds the maximum of the column asked for."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
    fp1 = api.fingerprint(schema="test_schema", table="test_table", condition="id > 0", column="id")
    assert fp1 == "2|2"
    api.insert(data=[{"id": 5, "name": "E"}])
    fp2 = api.fingerprint(schema="test_schema", table="test_table", condition="id > 0", column="id")
    assert fp2 == "3|5"
    assert fp2 != fp1
    api.disconnect()
    admin.disconnect()

def test_fingerprint_pg_stat_fast_path(db):
    """On a whole table the fingerprint comes from the server's counters and moves with an insert."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": pl.Int64, "name": pl.String})
    api.insert(data=[{"id": 1, "name": "A"}])
    api.executeone(QueryAPI("SELECT pg_stat_force_next_flush()"))
    # The flush before each reading publishes the counters now instead of a moment later
    fp1 = api.fingerprint(schema="test_schema", table="test_table")
    assert fp1 and fp1.isdigit()
    api.insert(data=[{"id": 2, "name": "B"}])
    api.executeone(QueryAPI("SELECT pg_stat_force_next_flush()"))
    fp2 = api.fingerprint(schema="test_schema", table="test_table")
    assert fp2 != fp1
    api.disconnect()
    admin.disconnect()

def test_binary_reads_a_blob_as_raw_bytes(db):
    """`binary` reads a blob as bytes beside ordinary values, binds parameters and returns None without a row."""
    api = db(admin=True)
    api.connect()
    try:
        assert api.binary(QueryAPI("SELECT DECODE('00ff10', 'hex') AS \"Blob\", 7 AS \"Seven\"")) == (bytes([0, 255, 16]), 7)
        assert api.binary(QueryAPI('SELECT INT8SEND(CAST(:value: AS BIGINT)) AS "Blob"'), value=258) == ((258).to_bytes(8, 'big'),)
        assert api.binary(QueryAPI('SELECT 1 AS "One" WHERE FALSE')) is None
    finally: api.disconnect()

class _Cursor_:
    """A cursor that keeps how it was opened and the handler set on it."""

    def __init__(self, binary: bool = False) -> None:
        """Records whether the binary protocol was asked for."""
        self.binary = binary
        self.arraysize = 100
        self.outputtypehandler = None

    def var(self, kind, arraysize: int) -> tuple:
        """Returns the variable an Oracle output handler asks for, as its type and size."""
        return kind, arraysize

class _Connection_:
    """A connection that opens such cursors for every driver."""

    def cursor(self, binary: bool = False) -> _Cursor_:
        """Opens a cursor."""
        return _Cursor_(binary)

class _Metadata_:
    """The description of a fetched column, as an Oracle output handler receives it."""

    def __init__(self, type_code) -> None:
        """Keeps the column's type code."""
        self.type_code = type_code

def test_binary_asks_each_driver_for_its_own_raw_cursor():
    """The raw cursor is binary on Postgres, reads a BLOB as raw bytes on Oracle and is a plain one on SQL Server."""
    oracledb = pytest.importorskip("oracledb")
    postgres, oracle, microsoft = PostgresDatabaseAPI(database="Main"), OracleDatabaseAPI(database="Main"), MicrosoftDatabaseAPI(database="Main")
    postgres._connection_ = oracle._connection_ = microsoft._connection_ = _Connection_()
    assert postgres._raw_().binary is True
    cursor = oracle._raw_()
    assert cursor.outputtypehandler(cursor, _Metadata_(oracledb.DB_TYPE_BLOB)) == (oracledb.DB_TYPE_LONG_RAW, 100)
    assert cursor.outputtypehandler(cursor, _Metadata_(oracledb.DB_TYPE_VARCHAR)) is None
    assert MicrosoftDatabaseAPI._raw_ is DatabaseAPI._raw_ and microsoft._raw_().binary is False

def test_copy_and_merge_write_to_the_database_they_name(db):
    """`copy` and `merge` given another database write there, never to the handle's own."""
    admin = db(admin=True)
    structure = {"id": PrimaryKey(pl.Int64), "name": pl.String}
    for name in ("test_db_1", "test_db_2"): admin.create(database=name)
    own = db(database="test_db_1", schema="test_schema", table="test_table")
    other = db(database="test_db_2", schema="test_schema", table="test_table")
    own.create(structure=structure)
    other.create(structure=structure)
    own.copy(database="test_db_2", data=[{"id": 1, "name": "A"}])
    own.merge(database="test_db_2", data=[{"id": 1, "name": "B"}, {"id": 2, "name": "C"}], key="id")
    assert own.select().is_empty()
    assert other.select(order="id")["name"].to_list() == ["B", "C"]
    own.disconnect()
    other.disconnect()
    admin.disconnect()

def test_merge_leaves_a_generated_identity_to_the_database(db):
    """`merge` of rows without the generated identity inserts them with new identities and updates the ones whose key exists."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"UID": IdentityKey(pl.Int64), "name": PrimaryKey(pl.String), "value": pl.Float64})
    api.merge(data=[{"name": "A", "value": 1.0}, {"name": "B", "value": 2.0}], key="name")
    api.merge(data=[{"name": "B", "value": 3.0}], key="name")
    df = api.select(order="name")
    assert df["UID"].to_list() == [1, 2] and df["value"].to_list() == [1.0, 3.0]
    api.disconnect()
    admin.disconnect()

def test_execute_with_parameters_returns_the_handle_that_ran(db):
    """`execute` with a row and another database returns the clone that ran it, whose cursor holds the result."""
    admin = db(admin=True)
    for name in ("test_db_1", "test_db_2"): admin.create(database=name)
    api = db(database="test_db_1")
    ran = api.execute(QueryAPI("SELECT current_database() AS name, :value: AS value"), {"value": 7}, database="test_db_2")
    assert ran.fetchall(legacy=False).to_dicts() == [{"name": "test_db_2", "value": 7}]
    api.disconnect()
    admin.disconnect()

def test_size_reports_the_tables_of_another_database(db):
    """`size` from the administrative handle finds a table of another database, under that database's name."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": PrimaryKey(pl.Int64)})
    df = admin.size(database="test_database")
    assert df.filter(pl.col("Table") == "test_table")["Database"].to_list() == ["test_database"]
    api.disconnect()
    admin.disconnect()

def test_list_of_the_handle_database_shows_its_tables(db):
    """`list` on a handle of a database shows that database's tables, not one row without any."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    api.create(structure={"id": PrimaryKey(pl.Int64)})
    own = db(database="test_database")
    df = own.list()
    assert df.filter(pl.col("Table") == "test_table")["Schema"].to_list() == ["test_schema"]
    own.disconnect()
    api.disconnect()
    admin.disconnect()

def test_a_date_time_or_interval_column_outside_the_structure_reads_as_its_type(db):
    """A column the structure does not declare reads as its own temporal type, not as a datetime."""
    admin = db(admin=True)
    sql = ("SELECT CAST('2026-01-02' AS DATE) AS day, CAST('01:02:03' AS TIME) AS moment, CAST('01:02:03+00' AS TIMETZ) AS zoned, "
           "CAST('1 day' AS INTERVAL) AS span, CAST('2026-01-02 01:02:03' AS TIMESTAMP) AS stamp")
    frame = admin.executeone(QueryAPI(sql)).fetchall(legacy=False)
    assert dict(frame.schema) == {"day": pl.Date, "moment": pl.Time, "zoned": pl.Time, "span": pl.Duration("us"), "stamp": pl.Datetime("us")}
    admin.disconnect()

def test_sessions_and_kill_match_a_database_name_exactly(db):
    """An underscore in a database name is a character, not a wildcard: neither call reaches a database it does not name."""
    admin = db(admin=True)
    admin.create(database="test_db_1")
    held = db(database="test_db_1")
    held.connect()
    assert not admin.sessions(database="test_db_1").is_empty()
    assert admin.sessions(database="_est_db_1").is_empty()
    admin.kill(database="_est_db_1")
    assert held.executeone(QueryAPI("SELECT 1 AS one")).fetchall(legacy=False).item() == 1
    held.disconnect()
    admin.disconnect()

def test_reorder_keeps_a_column_left_out_after_the_named_ones(db):
    """`reorder` moves the named columns first and keeps every other one after them, with its values."""
    admin = db(admin=True)
    admin.create(database="test_database")
    api = db(database="test_database", schema="test_schema", table="test_table")
    structure = {"id": PrimaryKey(pl.Int64), "name": pl.String, "value": pl.Float64}
    api.create(structure=structure)
    api.insert(data={"id": 1, "name": "A", "value": 2.5})
    api.reorder(columns=["value", "id"], structure=structure)
    assert api._ordinals_(schema="test_schema", table="test_table") == ["value", "id", "name"]
    assert api.select().to_dicts() == [{"value": 2.5, "id": 1, "name": "A"}]
    api.disconnect()
    admin.disconnect()

def test_a_rebuild_repoints_a_foreign_key_between_lowercase_tables(db):
    """A rebuild re-points an inbound key whose names the catalog prints without quotes, and keeps the rows."""
    admin = db(admin=True)
    admin.create(database="test_database")
    parent = db(database="test_database", schema="test_schema", table="parent")
    child = db(database="test_database", schema="test_schema", table="child")
    parent.create(structure={"id": PrimaryKey(pl.Int64)})
    child.create(structure={"id": PrimaryKey(pl.Int64), "parent": ForeignKey(pl.Int64, reference="test_schema.parent(id)")})
    parent.insert(data={"id": 1})
    child.insert(data={"id": 1, "parent": 1})
    parent.migrate(structure={"id": PrimaryKey(pl.Int64), "name": pl.String})
    keys = child.executeone(QueryAPI("SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint WHERE contype = 'f' AND conrelid = to_regclass('test_schema.child')")).fetchall(legacy=False)
    assert keys["definition"].to_list() == ["FOREIGN KEY (parent) REFERENCES test_schema.parent(id)"]
    assert parent.select()["id"].to_list() == [1]
    child.disconnect()
    parent.disconnect()
    admin.disconnect()