"""Fixtures of the Database tests: a live local Postgres, or a skip on a machine without one."""
import pytest

from Library.Database.Query import QueryAPI
from Library.Database.Postgres import PostgresDatabaseAPI

@pytest.fixture(scope="session")
def server():
    """Skips the test unless the Postgres driver is installed and a local server accepts the administrative connection."""
    psycopg = pytest.importorskip("psycopg")
    admin = PostgresDatabaseAPI(admin=True)
    try: admin.connect()
    except psycopg.OperationalError: pytest.skip("No local Postgres server")
    finally: admin.disconnect()

@pytest.fixture(scope="session")
def db(server):
    """Yields one connection to the `Tests` database, created when missing; each test cleans up the schema it makes."""
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database="Tests"): admin.create(database="Tests")
    finally: admin.disconnect()
    connection = PostgresDatabaseAPI(database="Tests")
    try:
        connection.connect()
        yield connection
    finally: connection.disconnect()

@pytest.fixture
def scratch(db):
    """Yields the `Tests` connection holding an empty `Scratch` schema, dropped afterwards."""
    db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Scratch" CASCADE'))
    db.executeone(QueryAPI('CREATE SCHEMA "Scratch"'))
    db.commit()
    yield db
    db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Scratch" CASCADE'))
    db.commit()