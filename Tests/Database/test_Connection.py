"""Tests of connection sharing, `scope`/`attach` and recovery from a connection the server closed.

Most run on mock connections; the last four need a live Postgres with the Tests database.
"""
import pytest
import threading

from Library.Database.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI

class MockCursor:
    """A cursor that only records whether it was closed."""

    def __init__(self, connection) -> None:
        """Keeps the connection it was opened on."""
        self.connection = connection
        self.closed = False

    def close(self) -> None:
        """Marks the cursor closed."""
        self.closed = True

class MockConnection:
    """A driver connection that records its cursors and whether it was closed."""

    def __init__(self, serial) -> None:
        """Numbers the connection by the order it was opened in."""
        self.serial = serial
        self.autocommit = True
        self.closed = False
        self.cursors = []

    def cursor(self) -> MockCursor:
        """Opens and records a cursor."""
        cursor = MockCursor(self)
        self.cursors.append(cursor)
        return cursor

    def close(self) -> None:
        """Marks the connection closed."""
        self.closed = True

@pytest.fixture
def dialed(monkeypatch):
    """Replaces the Postgres driver with mock connections and returns the list of every one opened."""
    opened = []
    def driver(self, admin: bool = False):
        """Opens and records one mock connection."""
        connection = MockConnection(len(opened))
        opened.append(connection)
        return connection
    monkeypatch.setattr(PostgresDatabaseAPI, "_driver_", driver)
    return opened

def origin(**kwargs):
    """Returns a connected handle on the Quant database, to clone from."""
    db = PostgresDatabaseAPI(database="Quant", **kwargs)
    db.connect()
    return db

def descend(db, **kwargs):
    """Returns a connected clone that differs from its origin only in schema and table."""
    # The arguments a forwarded call passes, so the clone is the one the library itself would use
    clone = db.clone(database=db._database_, schema="Market", table="Tick", admin=db._admin_, **kwargs)
    clone.connect()
    return clone

def test_scope_clone_borrows_the_connection(dialed):
    """A clone on another schema and table uses its origin's connection instead of opening one."""
    db = origin()
    clone = descend(db)
    assert len(dialed) == 1
    assert clone._connection_ is db._connection_
    assert clone._borrowed_ is True

def test_scope_clone_keeps_its_own_cursor(dialed):
    """A borrowing clone opens its own cursor, so its results never mix with its origin's."""
    db = origin()
    clone = descend(db)
    assert clone._cursor_ is not db._cursor_

def test_another_database_dials_out(dialed):
    """A clone on another database opens a connection of its own."""
    db = origin()
    clone = db.clone(database="Other", schema="Market", table="Tick", admin=False)
    clone.connect()
    assert len(dialed) == 2
    assert clone._borrowed_ is False

def test_admin_never_borrows(dialed):
    """An administrative clone opens a connection of its own."""
    db = origin()
    clone = db.clone(database="Quant", schema="Market", table="Tick", admin=True)
    clone.connect()
    assert len(dialed) == 2
    assert clone._borrowed_ is False

def test_explicit_admin_connect_never_borrows(dialed):
    """Asking for the administrative connection at connect time also opens a new one."""
    db = origin()
    clone = db.clone(database="Quant", schema="Market", table="Tick", admin=False)
    clone.connect(admin=True)
    assert len(dialed) == 2
    assert clone._borrowed_ is False

def test_transactional_connection_never_borrows(dialed):
    """Without autocommit a clone opens its own connection, so two handles never share a transaction."""
    db = origin(autocommit=False)
    clone = descend(db)
    assert len(dialed) == 2
    assert clone._borrowed_ is False

def test_disconnected_origin_is_not_borrowed_from(dialed):
    """A clone of a disconnected origin opens its own connection."""
    db = origin()
    clone = db.clone(database="Quant", schema="Market", table="Tick", admin=False)
    db.disconnect()
    clone.connect()
    assert clone._borrowed_ is False
    assert clone._connection_ is not None

def test_borrowed_clone_leaves_the_connection_open(dialed):
    """Disconnecting a borrowing clone leaves its origin connected."""
    db = origin()
    clone = descend(db)
    clone.disconnect()
    assert dialed[0].closed is False
    assert db.connected() is True

def test_borrowed_clone_closes_its_own_cursor(dialed):
    """Disconnecting a borrowing clone closes the cursor it opened."""
    db = origin()
    clone = descend(db)
    cursor = clone._cursor_
    clone.disconnect()
    assert cursor.closed is True

def test_origin_closes_the_connection_once(dialed):
    """Disconnecting the origin closes the one connection it shared."""
    db = origin()
    descend(db)
    db.disconnect()
    assert dialed[0].closed is True
    assert len(dialed) == 1

def test_owned_connection_still_closes(dialed):
    """A clone with its own connection closes it, and leaves its origin's open."""
    db = origin()
    clone = db.clone(database="Other", schema="Market", table="Tick", admin=False)
    clone.connect()
    clone.disconnect()
    assert dialed[1].closed is True
    assert dialed[0].closed is False

def test_scope_binds_one_connection(dialed):
    """Every attach inside a scope reuses one connection."""
    with PostgresDatabaseAPI.scope(database="Quant"):
        for _ in range(5):
            with PostgresDatabaseAPI.attach(database="Quant") as db: db.executeone
    assert len(dialed) == 1

def test_scope_is_lazy(dialed):
    """A scope that attaches nothing opens no connection."""
    with PostgresDatabaseAPI.scope(database="Quant"): pass
    assert len(dialed) == 0

def test_scope_releases_on_exit(dialed):
    """A scope closes its connection when the block ends."""
    with PostgresDatabaseAPI.scope(database="Quant"):
        with PostgresDatabaseAPI.attach(database="Quant"): pass
    assert dialed[0].closed is True

def test_scope_releases_when_the_block_raises(dialed):
    """A scope closes its connection when the block raises."""
    with pytest.raises(RuntimeError):
        with PostgresDatabaseAPI.scope(database="Quant"):
            with PostgresDatabaseAPI.attach(database="Quant"): pass
            raise RuntimeError("boom")
    assert dialed[0].closed is True

def test_attach_without_a_scope_opens_its_own(dialed):
    """Outside a scope each attach opens a connection and closes it."""
    for _ in range(3):
        with PostgresDatabaseAPI.attach(database="Quant"): pass
    assert len(dialed) == 3
    assert all(connection.closed for connection in dialed)

def test_scope_does_not_serve_another_database(dialed):
    """An attach on another database does not get the scope's connection."""
    with PostgresDatabaseAPI.scope(database="Quant"):
        with PostgresDatabaseAPI.attach(database="Quant"): pass
        with PostgresDatabaseAPI.attach(database="Other"): pass
    assert len(dialed) == 2

def test_nested_scopes_restore_the_outer_binding(dialed):
    """An inner scope has its own connection, and the outer one is bound again after it."""
    with PostgresDatabaseAPI.scope(database="Quant"):
        with PostgresDatabaseAPI.attach(database="Quant") as outer: first = outer
        with PostgresDatabaseAPI.scope(database="Quant"):
            with PostgresDatabaseAPI.attach(database="Quant") as inner: assert inner is not first
        with PostgresDatabaseAPI.attach(database="Quant") as again: assert again is first
    assert len(dialed) == 2

def test_scope_does_not_leak_across_threads(dialed):
    """A thread started inside a scope does not get the scope's connection."""
    seen = []
    def worker():
        """Attaches from the other thread and records the handle it got."""
        with PostgresDatabaseAPI.attach(database="Quant") as db: seen.append(db)
    with PostgresDatabaseAPI.scope(database="Quant"):
        with PostgresDatabaseAPI.attach(database="Quant") as mine:
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join()
            assert seen[0] is not mine
    assert len(dialed) == 2

def backend(db: PostgresDatabaseAPI) -> int:
    """Returns the process id of the server backend behind a connection."""
    return int(db.executeone(QueryAPI("SELECT pg_backend_pid() AS pid")).fetchall(legacy=False)["pid"][0])

def terminate(pid: int) -> None:
    """Ends a server backend from a second connection, as a server restart would."""
    with PostgresDatabaseAPI(database="Tests") as killer: killer.executeone(QueryAPI("SELECT pg_terminate_backend(:pid:) AS done"), pid=pid).fetchall(legacy=False)

@pytest.mark.usefixtures("db")
def test_a_connection_the_server_closed_is_replaced_on_the_next_call():
    """The call that meets a lost connection raises, and the next one runs on a new connection."""
    with PostgresDatabaseAPI(database="Tests") as db:
        first = backend(db)
        terminate(first)
        with pytest.raises(Exception): db.executeone(QueryAPI("SELECT 1 AS one"))
        assert backend(db) != first

@pytest.mark.usefixtures("db")
def test_a_lost_connection_inside_a_transaction_is_never_replaced_silently():
    """A connection lost inside a transaction keeps raising, its commit included, so lost work is never hidden."""
    with pytest.raises(Exception, match="connection"):
        with PostgresDatabaseAPI(database="Tests", autocommit=False) as db:
            terminate(backend(db))
            with pytest.raises(Exception): db.executeone(QueryAPI("SELECT 1 AS one"))
            with pytest.raises(Exception): db.executeone(QueryAPI("SELECT 1 AS one"))

@pytest.fixture
def ledger(db):
    """Yields the name of a schema holding an empty Entry table, dropped afterwards."""
    name = "Transaction"
    drop = QueryAPI(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
    db.executeone(drop)
    db.executeone(QueryAPI(f'CREATE SCHEMA "{name}"'))
    db.executeone(QueryAPI(f'CREATE TABLE "{name}"."Entry" ("UID" BIGINT PRIMARY KEY)'))
    yield name
    db.executeone(drop)

def entries(db, schema: str) -> list:
    """Returns the committed rows of the ledger, read on another connection."""
    return db.executeone(QueryAPI(f'SELECT "UID" FROM "{schema}"."Entry" ORDER BY "UID"')).fetchall(legacy=False)["UID"].to_list()

def test_a_commit_reaches_the_writes_made_on_another_table(db, ledger):
    """Without autocommit a write to another table waits for the handle's commit, and leaving the block commits it too."""
    with PostgresDatabaseAPI(database="Tests", autocommit=False) as writer:
        writer.insert(schema=ledger, table="Entry", data={"UID": 1})
        assert entries(db, ledger) == []
        writer.commit()
        assert entries(db, ledger) == [1]
        writer.insert(schema=ledger, table="Entry", data={"UID": 2})
    assert entries(db, ledger) == [1, 2]

def test_a_rollback_reaches_the_writes_made_on_another_table(db, ledger):
    """Without autocommit a rollback, or an error that leaves the block, undoes the writes to another table."""
    with pytest.raises(RuntimeError):
        with PostgresDatabaseAPI(database="Tests", autocommit=False) as writer:
            writer.insert(schema=ledger, table="Entry", data={"UID": 1})
            writer.rollback()
            writer.insert(schema=ledger, table="Entry", data={"UID": 2})
            raise RuntimeError("Stopped")
    assert entries(db, ledger) == []