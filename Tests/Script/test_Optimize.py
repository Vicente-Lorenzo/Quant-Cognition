"""Tests the nightly table optimization: which tables it takes, and a full pass over the test database."""
from Library.Database import PostgresDatabaseAPI
from Script.Database.Optimize import OptimizeAPI

def test_every_user_table_is_optimized_and_no_hypertable_or_system_table():
    """The list holds user tables only; a hypertable such as the tick tape is left to TimescaleDB."""
    with PostgresDatabaseAPI(database="Tests") as db: tables = OptimizeAPI.tables(db)
    assert tables and all(schema not in ("pg_catalog", "information_schema") and "timescaledb" not in schema for schema, _ in tables)
    assert ("Market", "Tick") not in tables

def test_a_pass_vacuums_every_listed_table():
    """One pass runs a statement per table and reports how many it did."""
    with PostgresDatabaseAPI(database="Tests") as db: expected = len(OptimizeAPI.tables(db))
    done, seconds = OptimizeAPI(database="Tests").run()
    assert done == expected and seconds >= 0