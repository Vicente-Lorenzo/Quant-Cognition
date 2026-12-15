"""Fixtures of the Notification tests: a live local Postgres holding the `Tests` database, or a skip on a machine without one."""
import pytest

from Library.Database.Postgres.Postgres import PostgresDatabaseAPI

@pytest.fixture(scope="session")
def server():
    """Skips the test unless the Postgres driver is installed and a local server accepts the administrative connection, and creates the `Tests` database when missing."""
    psycopg = pytest.importorskip("psycopg")
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database="Tests"): admin.create(database="Tests")
    except psycopg.OperationalError: pytest.skip("No local Postgres server")
    finally: admin.disconnect()