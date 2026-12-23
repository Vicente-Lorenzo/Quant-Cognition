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
    """Build a stand-in for the real time system with one mandate, `Fast` on EURUSD, and the given targets."""
    security = SecurityAPI(UID=1, Ticker=TickerAPI(UID="EURUSD", BaseAsset="EUR", QuoteAsset="USD"))
    system = SimpleNamespace(mandates=[SimpleNamespace(Name="Fast", Ticker="EURUSD", Index=0, Security=security)], _targets_={"Fast": targets}, _db_=None, _joined_=(), account=SimpleNamespace(Asset="EUR"), _live_rates_={}, _tapes_={}, _reached_=START, _horizon_=STOP, _fired_={}, _target_price_=RealtimeAPI._target_price_)
    system._latest_ = {"CreatedAt": START}
    system._absence_ = lambda security: RealtimeAPI._absence_(system, security)
    system._rate_ = lambda tick: RealtimeAPI._rate_(system, tick)
    return system

def test_a_target_the_tape_crossed_while_down_is_replayed_at_the_first_tick_at_or_beyond_it(monkeypatch):
    """A crossed target becomes an event at the first tick at or beyond it, with its prices and conversion rates, and uncrossed or empty targets give none."""
    stamps = [datetime(2026, 10, 21, 12, 10), datetime(2026, 10, 21, 12, 20), datetime(2026, 10, 21, 12, 30)]
    tape = SimpleNamespace(Stamps=np.array([datetime_to_epoch(stamp) for stamp in stamps], dtype=np.int64), Asks=np.array([1.1100, 1.1150, 1.1200]), Bids=np.array([1.1098, 1.1148, 1.1198]))
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: tape)
    system = _system_({"AskAboveTarget": {"ActionID": "AskAboveTarget", "Ask": 1.1150}, "BidBelowTarget": {"ActionID": "BidBelowTarget", "Bid": 1.0500}, "BidAboveTarget": {"ActionID": "BidAboveTarget", "Bid": None}})
    events = RealtimeAPI._crossed_(system, START, STOP)
    assert [(event["Mandate"], event["Update"], event["Time"]) for event in events] == [("Fast", "AskAboveTarget", stamps[1])]
    tick = events[0]["Tick"]
    assert tick.Ask.Price == 1.1150 and tick.Bid.Price == 1.1148
    assert tick.AskBaseConversion.Price == 1.0 and abs(tick.AskQuoteConversion.Price - 1.0 / 1.1148) < 1e-12

def test_only_the_next_moment_a_target_is_reached_is_told(monkeypatch):
    """Of two targets the earlier one is told first, both when one tick reaches both, and the span excludes its end, so a walk over spans meets every tick once."""
    stamps = [datetime(2026, 10, 21, 12, 10), datetime(2026, 10, 21, 12, 20), datetime(2026, 10, 21, 12, 30)]
    tape = SimpleNamespace(Stamps=np.array([datetime_to_epoch(stamp) for stamp in stamps], dtype=np.int64), Asks=np.array([1.1100, 1.1150, 1.1200]), Bids=np.array([1.1098, 1.1148, 1.1198]))
    reads = []
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: reads.append(args) or tape)
    system = _system_({"AskAboveTarget": {"ActionID": "AskAboveTarget", "Ask": 1.1190}, "BidAboveTarget": {"ActionID": "BidAboveTarget", "Bid": 1.1148}})
    walk = lambda start, stop: [(event["Update"], event["Time"]) for event in RealtimeAPI._crossed_(system, start, stop)]
    assert walk(START, stamps[1]) == [] and walk(stamps[1], stamps[1]) == []
    assert walk(START, STOP) == walk(stamps[1], stamps[2]) == [("BidAboveTarget", stamps[1])]
    assert walk(stamps[2], STOP) == [("AskAboveTarget", stamps[2]), ("BidAboveTarget", stamps[2])]
    system._fired_[("Fast", "BidAboveTarget")] = 1.1148
    assert walk(START, STOP) == [("AskAboveTarget", stamps[2])]
    system._targets_["Fast"]["BidAboveTarget"]["Bid"] = 1.1190
    assert walk(START, STOP) == [("AskAboveTarget", stamps[2]), ("BidAboveTarget", stamps[2])]
    assert len(reads) == 1

def test_no_target_no_tape_read(monkeypatch):
    """Without targets the tape is not read."""
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("read")))
    assert RealtimeAPI._crossed_(_system_({}), START, STOP) == []

def test_a_bar_closes_with_the_first_tick_after_it(monkeypatch):
    """A missed bar is dated at the first tick from its end on, that end included, and at its end when no tick came or the security is not stored."""
    stamps = [datetime(2026, 10, 21, 12, 10), datetime(2026, 10, 21, 12, 20, 0, 313000)]
    monkeypatch.setattr(TapeAPI, "read", lambda *args, **kwargs: SimpleNamespace(Stamps=np.array([datetime_to_epoch(stamp) for stamp in stamps], dtype=np.int64)))
    system = _system_({})
    security = system.mandates[0].Security
    assert RealtimeAPI._closes_at_(system, security, datetime(2026, 10, 21, 12, 20)) == stamps[1]
    assert RealtimeAPI._closes_at_(system, security, stamps[0]) == stamps[0]
    assert RealtimeAPI._closes_at_(system, security, datetime(2026, 10, 21, 12, 30)) == datetime(2026, 10, 21, 12, 30)
    assert RealtimeAPI._closes_at_(system, None, stamps[0]) == stamps[0]