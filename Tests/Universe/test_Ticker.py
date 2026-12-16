"""Tests of `TickerAPI`: symbol normalization, contract detection and construction."""
from Library.Universe.Universe import UniverseAPI
from Library.Universe.Ticker import TickerAPI
from Library.Universe.Category import CategoryAPI

def test_ticker_normalize_prefix():
    """Ticker normalize prefix."""
    assert TickerAPI.normalize("OANDA:EURUSD") == "EURUSD"
    assert TickerAPI.normalize("BINANCE:BTCUSD") == "BTCUSD"

def test_ticker_normalize_suffix():
    """Ticker normalize suffix."""
    assert TickerAPI.normalize("EURUSD.m") == "EURUSD"
    assert TickerAPI.normalize("GBPUSD.pro") == "GBPUSD"
    assert TickerAPI.normalize("AUDUSD.raw") == "AUDUSD"
    assert TickerAPI.normalize("USDJPY.ecn") == "USDJPY"
    assert TickerAPI.normalize("NZDUSD.s") == "NZDUSD"
    assert TickerAPI.normalize("USDCAD.std") == "USDCAD"
    assert TickerAPI.normalize("USDCHF.i") == "USDCHF"
    assert TickerAPI.normalize("EURGBP.ins") == "EURGBP"
    assert TickerAPI.normalize("EURJPY.z") == "EURJPY"
    assert TickerAPI.normalize("EURAUD.v") == "EURAUD"
    assert TickerAPI.normalize("EURCAD.x") == "EURCAD"
    assert TickerAPI.normalize("EURNZD.plus") == "EURNZD"
    assert TickerAPI.normalize("GBPJPY+") == "GBPJPY"
    assert TickerAPI.normalize("GBPCHF-") == "GBPCHF"
    assert TickerAPI.normalize("UK100_sb") == "UK100"
    assert TickerAPI.normalize("US30.c") == "US30"
    assert TickerAPI.normalize("GER40.cfd") == "GER40"

def test_ticker_normalize_special():
    """Ticker normalize special."""
    assert TickerAPI.normalize("AAPL#") == "AAPL"
    assert TickerAPI.normalize("US30..") == "US30"
    assert TickerAPI.normalize("BTCUSD+_") == "BTCUSD"

def test_ticker_normalize_combined():
    """Ticker normalize combined."""
    assert TickerAPI.normalize("FX:EURUSD.m#") == "EURUSD"

def test_ticker_initialization(db):
    """Ticker initialization."""
    db.migrate(schema=UniverseAPI.Schema, table=CategoryAPI.Table, structure=CategoryAPI(db=db).Structure)
    db.migrate(schema=UniverseAPI.Schema, table=TickerAPI.Table, structure=TickerAPI(db=db).Structure)
    CategoryAPI(UID="Forex(Major)", Primary="Forex", Secondary="Major", Alternative="Currency", db=db).save()
    TickerAPI(UID="EURUSD", Category="Forex(Major)", BaseAsset="EUR", QuoteAsset="USD", db=db).save()
    ticker = TickerAPI(UID="oanda:eurusd.m", db=db)
    assert ticker.UID == "EURUSD"

def test_a_ticker_counts_its_volume_in_its_base_asset_or_else_in_itself(db):
    """A ticker counts its volume in its base asset or else in itself."""
    assert TickerAPI(UID="EURUSD", BaseAsset="EUR", QuoteAsset="USD", db=db).Unit == "EUR"
    assert TickerAPI(UID="XAUUSD", BaseAsset="XAU", QuoteAsset="USD", db=db).Unit == "XAU"
    assert TickerAPI(UID="APPLE", BaseAsset="Stock1185", QuoteAsset="USD", db=db).Unit == "APPLE"
    assert TickerAPI(UID="US500", BaseAsset="US 50021499", QuoteAsset="USD", db=db).Unit == "US500"