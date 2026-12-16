"""The suite-wide test session: one test session per machine at a time, the opt-in command-line options, and the fixtures that build the `Tests` database.

Every session shares the one `Tests` database and drops its schemas on start, so a second session running at the same
time (the nightly environment check while a developer runs tests) would break both. `pytest_sessionstart` therefore
takes a machine-wide file lock in the temporary tier, waiting for any session holding it, and `pytest_unconfigure`
releases it; being the operating system's own lock, it is also released when a session's process dies. The fixtures
here serve the framework's own tests; a shared module's tests take fixtures only from their own folder.
"""
import sys
from datetime import datetime

import pytest

from Library.Database.Query import QueryAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Universe.Universe import UniverseAPI
from Library.Market.Market import MarketAPI
from Library.Book.Book import BookAPI
from Library.Utility.File import LockAPI
from Library.Utility.Path import inspect_temporary
from Script.Setup.Enum import OUTPUT_PATH

# The database every session builds its schemas in
DATABASE = "Tests"
# Where the session keeps its lock between the start and the end of the run
_LOCK_ = pytest.StashKey[LockAPI]()

def pytest_addoption(parser):
    """Adds the opt-in options for the suites that need live services or a long run; each is off unless given."""
    parser.addoption("--golden", action="store_true", default=False, help="Replay every golden under Tests/Golden against the Quant database")
    parser.addoption("--spotware", action="store_true", default=False, help="Run the demo-only live Spotware suite with the cTrader ID stored in the Quant vault")
    parser.addoption("--ctrader", action="store_true", default=False, help="Run every online golden again through cTrader's command line on its demo account and compare it with its recording")
    parser.addoption("--modes", action="store_true", default=False, help="Run every spread, commission, swap, resolution, account, output, Optimization and Learning choice end to end against the Quant database")

def pytest_sessionstart(session):
    """Takes the machine-wide session lock, waiting as long as another session holds it and saying so once."""
    path = inspect_temporary("Tests", f"{DATABASE}.lock")
    lock = LockAPI(path)
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    def waiting() -> None:
        """Tells the user this session waits, on the terminal or, without a terminal reporter, on standard error."""
        message = f"Test Session: Waiting · Another Test Session Holds the Lock ({path})"
        # Flushed, or a piped session (a nightly check, a log) would wait without ever saying so
        if reporter is not None:
            reporter.write_line(message)
            reporter.flush()
        else: print(message, file=sys.stderr, flush=True)
    lock.start(waiting=waiting)
    session.config.stash[_LOCK_] = lock

def pytest_unconfigure(config):
    """Releases the session lock; called however the session ended, even when it never got as far as taking it."""
    lock = config.stash.get(_LOCK_, None)
    if lock is not None: lock.stop()

def pytest_ignore_collect(collection_path, config):
    """Leaves out the opt-in suites whose option was not given.

    Returns:
        True to leave a file out, else nothing: False would be a decision that also overrides pytest's own `--ignore`.
    """
    if collection_path.name == "test_Golden.py" and not config.getoption("--golden"): return True
    if collection_path.name == "test_cTrader.py" and not config.getoption("--ctrader"): return True
    if collection_path.name == "test_Modes.py" and not config.getoption("--modes"): return True
    if collection_path.name == "test_Live.py" and collection_path.parent.name == "Spotware" and not config.getoption("--spotware"): return True

@pytest.fixture(scope="session")
def db():
    """Yields a connection to the `Tests` database, created when missing, with the Universe, Market and Book schemas emptied.

    The schemas are dropped and recreated at the start of every session, so no row survives from an earlier run.
    """
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database=DATABASE):
            admin.create(database=DATABASE)
    finally:
        admin.disconnect()
    conn = PostgresDatabaseAPI(database=DATABASE)
    try:
        conn.connect()
        conn.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{UniverseAPI.Schema}" CASCADE'))
        conn.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{MarketAPI.Schema}" CASCADE'))
        conn.executeone(QueryAPI(f'DROP SCHEMA IF EXISTS "{BookAPI.Schema}" CASCADE'))
        conn.commit()
        conn.executeone(QueryAPI(f'CREATE SCHEMA "{UniverseAPI.Schema}"'))
        conn.executeone(QueryAPI(f'CREATE SCHEMA "{MarketAPI.Schema}"'))
        conn.executeone(QueryAPI(f'CREATE SCHEMA "{BookAPI.Schema}"'))
        conn.commit()
        yield conn
    finally:
        conn.disconnect()

@pytest.fixture(scope="session")
def universe(db):
    """Saves the smallest universe the framework's tests trade in: one category, provider, ticker, security, contract and timeframe.

    Returns:
        The saved rows by role: `category`, `provider`, `ticker`, `contract`, `security` and `timeframe`.
    """
    from Library.Universe.Category import CategoryAPI
    from Library.Universe.Provider import ProviderAPI, Platform
    from Library.Universe.Ticker import TickerAPI, ContractType
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Timeframe import TimeframeAPI
    # The tables are created from each class's own structure, so the fixture follows any change to them
    db.migrate(schema=UniverseAPI.Schema, table=CategoryAPI.Table, structure=CategoryAPI(db=None).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=ProviderAPI.Table, structure=ProviderAPI(db=None).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=TickerAPI.Table, structure=TickerAPI(db=None).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=SecurityAPI.Table, structure=SecurityAPI(db=None).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=ContractAPI.Table, structure=ContractAPI(db=None).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=TimeframeAPI.Table, structure=TimeframeAPI(db=None).Structure)
    cat = CategoryAPI(UID="Forex(Major)", Primary="Forex", Secondary="Major", Alternative="Currency", db=db)
    cat.save()
    prov = ProviderAPI(UID="Pepperstone(cTrader)", Platform=Platform.cTrader, Name="Pepperstone Europe", Abbreviation="Pepperstone", db=db)
    prov.save()
    ticker = TickerAPI(UID="EURUSD", Category="Forex(Major)", BaseAsset="EUR", BaseName="Euro", QuoteAsset="USD", QuoteName="US Dollar", Description="Euro vs US Dollar", db=db)
    ticker.save()
    sec = SecurityAPI(Ticker="EURUSD", Provider="Pepperstone(cTrader)", Type=ContractType.Spot, Symbol=1, Status="Enabled", Tracked=True, db=db)
    sec.save()
    contract = ContractAPI(Security=sec.UID, Timestamp=datetime(2026, 1, 1), PipSize=0.0001, PointSize=0.00001, Digits=5, LotSize=100000, db=db)
    contract.save()
    # Attached in memory too, so a test reads the contract through the security without a query
    sec.Contract = contract
    tf = TimeframeAPI(UID="M1", db=db)
    tf.save()
    return {"category": cat, "provider": prov, "ticker": ticker, "contract": contract, "security": sec, "timeframe": tf}

@pytest.fixture(scope="session")
def connector_enums() -> dict:
    """Reads the enumerations of the generated C# connector file, so tests can check them against the Python ones.

    Returns:
        Each enumeration's members and values, by enumeration name.
    """
    if not OUTPUT_PATH.is_file(): pytest.skip("Generated C# enum not present")
    blocks, name = {}, None
    # A line-by-line reading of the generated layout: `public enum Name`, one `Member = value,` per line, then `}`
    for line in OUTPUT_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("public enum "): name = stripped.split()[2]; blocks[name] = {}
        elif name and stripped.startswith("}"): name = None
        elif name and "=" in stripped:
            member, _, value = stripped.rstrip(",").partition("=")
            blocks[name][member.strip()] = int(value.strip())
    return blocks