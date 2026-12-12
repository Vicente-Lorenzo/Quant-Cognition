import pytest
from datetime import datetime

from Library.Database.Datapoint import DatapointAPI

def override_databases(cls, db_name):
    cls.Database = db_name
    for sub in cls.__subclasses__():
        override_databases(sub, db_name)

override_databases(DatapointAPI, "Tests")
from Library.Database.Query import QueryAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Universe.Universe import UniverseAPI
from Library.Market.Market import MarketAPI
from Library.Book.Book import BookAPI
from Script.Setup.Enum import OUTPUT_PATH

def pytest_addoption(parser):
    parser.addoption("--golden", action="store_true", default=False, help="Replay every golden under Tests/Golden against the Quant database")
    parser.addoption("--spotware", action="store_true", default=False, help="Run the demo-only live Spotware suite with the cTrader ID stored in the Quant vault")
    parser.addoption("--ctrader", action="store_true", default=False, help="Run every online golden again through cTrader's command line on its demo account and compare it with its recording")
    parser.addoption("--modes", action="store_true", default=False, help="Run every spread, commission, swap, resolution, account, output, Optimization and Learning choice end to end against the Quant database")

def pytest_ignore_collect(collection_path, config):
    if collection_path.name == "test_Golden.py" and not config.getoption("--golden"): return True
    if collection_path.name == "test_cTrader.py" and not config.getoption("--ctrader"): return True
    if collection_path.name == "test_Modes.py" and not config.getoption("--modes"): return True
    if collection_path.name == "test_Live.py" and collection_path.parent.name == "Spotware" and not config.getoption("--spotware"): return True

@pytest.fixture(scope="session")
def db():
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database=DatapointAPI.Database):
            admin.create(database=DatapointAPI.Database)
    finally:
        admin.disconnect()
    conn = PostgresDatabaseAPI(database=DatapointAPI.Database)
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
    from Library.Universe.Category import CategoryAPI
    from Library.Universe.Provider import ProviderAPI, Platform
    from Library.Universe.Ticker import TickerAPI, ContractType
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Timeframe import TimeframeAPI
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
    sec.Contract = contract
    tf = TimeframeAPI(UID="M1", db=db)
    tf.save()
    return {"category": cat, "provider": prov, "ticker": ticker, "contract": contract, "security": sec, "timeframe": tf}

@pytest.fixture(scope="session")
def connector_enums() -> dict:
    if not OUTPUT_PATH.is_file(): pytest.skip("Generated C# enum not present")
    blocks, name = {}, None
    for line in OUTPUT_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("public enum "): name = stripped.split()[2]; blocks[name] = {}
        elif name and stripped.startswith("}"): name = None
        elif name and "=" in stripped:
            member, _, value = stripped.rstrip(",").partition("=")
            blocks[name][member.strip()] = int(value.strip())
    return blocks