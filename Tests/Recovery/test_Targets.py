"""Tests of the replay of price targets that the tape crossed while the system was down."""
from datetime import datetime
from types import SimpleNamespace

from Library.Database.Dataframe import np
from Library.Market.Tape import TapeAPI
from Library.System.Realtime import RealtimeAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Ticker import TickerAPI
from Library.Utility.Datetime import datetime_to_epoch

START, STOP = datetime(2026, 10, 21, 12, 0), datetime(2026, 10, 21, 13, 0)

def _system_(targets: dict) -> SimpleNamespace:
    """Build a stand-in for the real time system with one EURUSD lane and the given targets."""
    security = SecurityAPI(UID=1, Ticker=TickerAPI(UID="EURUSD", BaseAsset="EUR", QuoteAsset="USD"))
    system = SimpleNamespace(lanes=[SimpleNamespace(Ticker="EURUSD", Index=0, Security=security)], _targets_={"EURUSD": targets}, _db_=None, account=SimpleNamespace(Asset="EUR"), _rates_={})
    system._rate_ = lambda index, tick: RealtimeAPI._rate_(system, index, tick)
    return system

def test_a_target_the_tape_crossed_while_down_is_replayed_at_the_first_tick_at_or_beyond_it(monkeypatch):
    """A crossed target becomes an event at the first tick at or beyond it, with its prices and conversion rates, and uncrossed or empty targets give none."""
    stamps = [datetime(2026, 10, 21, 12, 10), datetime(2026, 10, 21, 12, 20), datetime(2026, 10, 21, 12, 30)]
    tape = SimpleNamespace(Stamps=np.array([datetime_to_epoch(stamp) for stamp in stamps], dtype=np.int64), Asks=np.array([1.1100, 1.1150, 1.1200]), Bids=np.array([1.1098, 1.1148, 1.1198]))
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: tape)
    system = _system_({"AskAboveTarget": {"ActionID": "AskAboveTarget", "Ask": 1.1150}, "BidBelowTarget": {"ActionID": "BidBelowTarget", "Bid": 1.0500}, "BidAboveTarget": {"ActionID": "BidAboveTarget", "Bid": None}})
    events = RealtimeAPI._crossed_(system, START, STOP)
    assert [(event["Update"], event["Time"]) for event in events] == [("AskAboveTarget", stamps[1])]
    tick = events[0]["Tick"]
    assert tick.Ask.Price == 1.1150 and tick.Bid.Price == 1.1148
    assert tick.AskBaseConversion.Price == 1.0 and abs(tick.AskQuoteConversion.Price - 1.0 / 1.1148) < 1e-12

def test_no_target_no_tape_read(monkeypatch):
    """Without targets the tape is not read."""
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("read")))
    assert RealtimeAPI._crossed_(_system_({}), START, STOP) == []