"""Tests for the Market feeds (`Script.Data.History` and `Script.Data.Live`) and the tape they write: merging the two sides, rewriting whole days, coverage, gaps, the live stream, scheduling and the conversion routes."""
import time
import pytest
import threading
from types import SimpleNamespace
from datetime import datetime, timedelta

from Library.Database.Dataframe import pl
from Script.Data.Live import LiveFeedAPI
from Script.Data.History import HistoryFeedAPI, HistoryServiceAPI
from Library.Market.Download import DownloadAPI, DownloadStatus
from Library.Market.Gap import GapAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Provider import ProviderAPI, Platform
from Library.Universe.Security import SecurityAPI
from Library.Universe.Ticker import TickerAPI, ContractType
from Library.Utility.Datetime import epoch_to_datetime, utc_now

DAY = datetime(2026, 3, 10)

class SourceAPI:
    """A broker feed double serving fixed ask and bid ticks, or failing."""

    def __init__(self, asks: list, bids: list, failing: bool = False) -> None:
        """
        Args:
            asks: The `(time, price)` ask ticks.
            bids: The `(time, price)` bid ticks.
            failing: True to raise `ConnectionError` on every request.
        """
        self._sides_ = {"Ask": asks, "Bid": bids}
        self._failing_ = failing

    def ticks(self, symbol: int, start: datetime, stop: datetime, quote: str, legacy: bool = False) -> pl.DataFrame:
        """Returns the ticks of one side within a window, ends included.

        Args:
            symbol: Ignored.
            start: The window's start.
            stop: The window's end.
            quote: `Ask` or `Bid`.
            legacy: Ignored.

        Raises:
            ConnectionError: When the feed is failing.
        """
        if self._failing_: raise ConnectionError("Feed unreachable")
        rows = [{"Timestamp": stamp, quote: price} for stamp, price in self._sides_[quote] if start <= stamp <= stop]
        return pl.DataFrame(rows, schema={"Timestamp": pl.Datetime("ms"), quote: pl.Float64})

@pytest.fixture
def chain(db, universe):
    """Creates a provider with four spot securities that need a bridge currency to convert (BTCUSD, BTCEUR, EURGBP, GBPUSD); yields them by ticker and removes what it created.

    Args:
        db: The open database.
        universe: The universe fixture.
    """
    provider = ProviderAPI(UID="Chain(cTrader)", Platform=Platform.cTrader, Name="Chain", Abbreviation="Chain", db=db)
    provider.save()
    created, securities = [], {}
    for symbol, (ticker, base, quote) in enumerate((("BTCUSD", "BTC", "USD"), ("BTCEUR", "BTC", "EUR"), ("EURGBP", "EUR", "GBP"), ("GBPUSD", "GBP", "USD")), start=1):
        if db.first(schema=TickerAPI.Schema, table=TickerAPI.Table, condition='"UID" = :uid:', parameters={"uid": ticker}) is None:
            TickerAPI(UID=ticker, Category="Forex(Major)", BaseAsset=base, BaseName=base, QuoteAsset=quote, QuoteName=quote, Description=ticker, db=db).save()
            created.append(ticker)
        securities[ticker] = SecurityAPI(Ticker=ticker, Provider=provider.UID, Type=ContractType.Spot, Symbol=symbol, Status="Enabled", Tracked=False, db=db)
        securities[ticker].save()
    yield securities
    db.remove(schema=SecurityAPI.Schema, table=SecurityAPI.Table, condition='"Provider" = :provider:', parameters={"provider": provider.UID})
    for ticker in created: db.remove(schema=TickerAPI.Schema, table=TickerAPI.Table, condition='"UID" = :uid:', parameters={"uid": ticker})
    db.remove(schema=ProviderAPI.Schema, table=ProviderAPI.Table, condition='"UID" = :uid:', parameters={"uid": provider.UID})

class ClientAPI:
    """A broker client double exposing a feed as its market."""

    def __init__(self, feed: SourceAPI) -> None:
        """
        Args:
            feed: The feed to serve.
        """
        self.market = feed

def history(security: int, horizon: datetime = DAY, today: datetime = DAY + timedelta(days=3), **kwargs) -> HistoryFeedAPI:
    """Returns the history side of one security, on a given day and without its threads."""
    feed = HistoryFeedAPI(None, "Pepperstone(cTrader)", {security: (1, "EURUSD")}, horizon=horizon, database="Tests", **kwargs)
    feed._day_ = today
    return feed

def streaming(security: int, today: datetime = DAY, **kwargs) -> LiveFeedAPI:
    """Returns the live side of one security, on a given day and without its threads."""
    feed = LiveFeedAPI(None, "Pepperstone(cTrader)", {security: (1, "EURUSD")}, database="Tests", **kwargs)
    feed._day_ = today
    return feed

def at(seconds: float, day: datetime = DAY) -> datetime:
    """Returns a time on a day at 09:00 plus seconds.

    Args:
        seconds: The offset.
        day: The day.
    """
    return day + timedelta(hours=9, seconds=seconds)

def feed(day: datetime = DAY) -> SourceAPI:
    """Returns a feed with four ask ticks and three bid ticks, two asks in one millisecond.

    Args:
        day: The day of the ticks.
    """
    asks = [(at(0, day), 1.10002), (at(1, day), 1.10004), (at(1, day), 1.10006), (at(3, day), 1.10010)]
    bids = [(at(0, day), 1.10000), (at(2, day), 1.10001), (at(3, day), 1.10005)]
    return SourceAPI(asks, bids)

def test_the_last_state_of_a_millisecond_wins_and_a_missing_side_carries_forward():
    """Merging keeps the last value of each side per millisecond, starts at the first time both sides are known, and takes an earlier state as the carry."""
    asks = pl.DataFrame({"Timestamp": [at(0), at(1), at(1)], "Ask": [1.1, 1.2, 1.3]}, schema={"Timestamp": pl.Datetime("ms"), "Ask": pl.Float64})
    bids = pl.DataFrame({"Timestamp": [at(1), at(2)], "Bid": [1.0, 1.05]}, schema={"Timestamp": pl.Datetime("ms"), "Bid": pl.Float64})
    merged = TapeAPI.merge(asks, bids)
    assert merged.rows() == [(int(at(1).timestamp() * 1000), 130000, 100000), (int(at(2).timestamp() * 1000), 130000, 105000)]
    carried = TapeAPI.merge(asks, bids, carry=(90000, 95000))
    assert carried.rows()[0] == (int(at(0).timestamp() * 1000), 110000, 95000)

def test_a_day_is_written_once_recorded_complete_and_rewritten_in_place(tape):
    """A day is written with both sides carried, recorded as complete, and a second write replaces it without duplicating ticks."""
    db, security = tape
    service = history(security)
    assert service._rewrite_(ClientAPI(feed()), db, security, DAY) is DownloadStatus.Complete
    read = TapeAPI.read(db, security, DAY, DAY + timedelta(days=1))
    assert [round(value * 100_000) for value in read.Asks] == [110002, 110006, 110006, 110010]
    assert [round(value * 100_000) for value in read.Bids] == [110000, 110000, 110001, 110005]
    assert DownloadAPI.settled(db, security) == {DAY: DownloadStatus.Complete.name}
    assert service._rewrite_(ClientAPI(feed()), db, security, DAY) is DownloadStatus.Complete
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).Stamps.size == 4
    assert DownloadAPI.through(db, security) == DAY + timedelta(days=1)

def test_a_day_is_asked_up_to_the_next_midnight_since_the_server_excludes_its_end(tape):
    """The request for a day ends at the next midnight, since the server excludes its end, so the day's last millisecond is read."""
    db, security = tape
    asks, bids = [(DAY + timedelta(days=1) - timedelta(milliseconds=1), 1.1)], [(DAY + timedelta(days=1) - timedelta(milliseconds=1), 1.0)]
    windows = []
    class LastAPI(SourceAPI):
        """A feed double that, like the server, leaves out the tick at the end of the window, and records the windows asked."""

        def ticks(self, symbol, start, stop, quote, legacy=False):
            """Records the window and serves it without its last millisecond."""
            windows.append((start, stop))
            return super().ticks(symbol, start, stop - timedelta(milliseconds=1), quote, legacy)
    assert history(security)._rewrite_(ClientAPI(LastAPI(asks, bids)), db, security, DAY) is DownloadStatus.Complete
    assert windows == [(DAY, DAY + timedelta(days=1))] * 2
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).Stamps.size == 1

def test_a_day_without_ticks_is_empty_and_a_failed_fetch_is_recorded_as_failed(tape):
    """A day without ticks is recorded as empty, a failed request as failed."""
    db, security = tape
    service = history(security)
    assert service._rewrite_(ClientAPI(SourceAPI([], [])), db, security, DAY) is DownloadStatus.Empty
    following = DAY + timedelta(days=1)
    assert service._rewrite_(ClientAPI(SourceAPI([], [], failing=True)), db, security, following) is DownloadStatus.Failed
    assert DownloadAPI.settled(db, security) == {DAY: DownloadStatus.Empty.name, following: DownloadStatus.Failed.name}
    assert DownloadAPI.through(db, security) == following

def test_only_unsettled_days_are_missing_and_a_failed_day_is_retried(tape):
    """Missing days are those not complete or empty, so a failed day is asked again."""
    db, security = tape
    service = history(security)
    service._rewrite_(ClientAPI(feed()), db, security, DAY)
    service._rewrite_(ClientAPI(SourceAPI([], [], failing=True)), db, security, DAY + timedelta(days=1))
    assert service._missing_(db, security) == [DAY + timedelta(days=1), DAY + timedelta(days=2)]

def test_coverage_needs_every_day_of_the_window_settled_through_its_end(tape):
    """A window is covered only when each day it touches is settled and reaches its end."""
    db, security = tape
    service = history(security)
    service._rewrite_(ClientAPI(feed()), db, security, DAY)
    assert DownloadAPI.covers(db, security, at(0), at(3))
    assert not DownloadAPI.covers(db, security, at(0), at(3, DAY + timedelta(days=1)))
    service._rewrite_(ClientAPI(SourceAPI([], [], failing=True)), db, security, DAY + timedelta(days=1))
    assert not DownloadAPI.covers(db, security, at(0), at(3, DAY + timedelta(days=1)))

def test_the_summary_and_the_month_strip_count_each_status(tape):
    """The summary and the month strip count each status and the ticks."""
    db, security = tape
    service = history(security)
    service._rewrite_(ClientAPI(feed()), db, security, DAY)
    service._rewrite_(ClientAPI(SourceAPI([], [])), db, security, DAY + timedelta(days=1))
    service._rewrite_(ClientAPI(SourceAPI([], [], failing=True)), db, security, DAY + timedelta(days=2))
    summary = {row["Security"]: row for row in DownloadAPI.summary(db).to_dicts()}[security]
    assert (summary["Complete"], summary["Empty"], summary["Failed"], summary["Ticks"]) == (1, 1, 1, 4)
    assert summary["First"] == DAY and summary["Last"] == DAY + timedelta(days=2) and summary["Through"] == DAY + timedelta(days=2)
    months = [row for row in DownloadAPI.months(db).to_dicts() if row["Security"] == security]
    assert [(row["Month"], row["Complete"], row["Empty"], row["Failed"]) for row in months] == [(datetime(2026, 3, 1), 1, 1, 1)]

def test_the_previous_state_is_found_near_first_and_across_a_weekend_after(tape):
    """The previous state is unknown before the first tick, and is found again after a weekend of silence."""
    db, security = tape
    history(security)._rewrite_(ClientAPI(feed()), db, security, DAY)
    assert TapeAPI.previous(db, security, at(0)) is None
    assert TapeAPI.previous(db, security, at(1800)) == (110010, 110005)
    assert TapeAPI.previous(db, security, DAY + timedelta(days=3)) == (110010, 110005)

def test_a_day_across_a_chunk_boundary_is_replaced_on_both_sides(tape):
    """A day that straddles a storage chunk boundary is replaced in both chunks."""
    db, security = tape
    boundary = -(-TickAPI.encode(security, DAY) // TapeAPI._interval_()) * TapeAPI._interval_()
    moment = epoch_to_datetime(boundary - (security << TickAPI.bits()))
    day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    around = [moment - timedelta(seconds=1), moment + timedelta(seconds=1)] if moment - timedelta(seconds=1) >= day and moment + timedelta(seconds=1) < day + timedelta(days=1) else pytest.skip("The chunk boundary falls on midnight")
    history(security)._rewrite_(ClientAPI(SourceAPI([(stamp, 1.2) for stamp in around], [(stamp, 1.1) for stamp in around])), db, security, day)
    assert len(TapeAPI._covering_(db, TickAPI.encode(security, day), TickAPI.encode(security, day + timedelta(days=1)) - 1)) == 2
    history(security)._rewrite_(ClientAPI(SourceAPI([(around[1], 1.3)], [(around[1], 1.0)])), db, security, day)
    read = TapeAPI.read(db, security, day, day + timedelta(days=1))
    assert read.Stamps.size == 1 and round(float(read.Asks[0]) * 100_000) == 130_000

def test_a_finished_backfill_compresses_what_came_before_today(tape, monkeypatch):
    """Once the backfill has no backlog, the days before today are compressed."""
    db, security = tape
    service, compressed = history(security, today=DAY + timedelta(days=1)), []
    monkeypatch.setattr(TapeAPI, "compress", classmethod(lambda cls, db, security, before: compressed.append((security, before)) or 0))
    service._backfill_(ClientAPI(feed()), db, security)
    assert DownloadAPI.settled(db, security) == {DAY: DownloadStatus.Complete.name} and compressed == [(security, DAY + timedelta(days=1))]
    assert service.backlog() == 0

def test_a_day_is_replaced_whole_or_not_at_all(tape, monkeypatch):
    """A write that fails midway leaves the stored day unchanged."""
    db, security = tape
    history(security)._rewrite_(ClientAPI(feed()), db, security, DAY)
    frame = TapeAPI.merge(*[pl.DataFrame({"Timestamp": [at(5)], side: [1.2]}, schema={"Timestamp": pl.Datetime("ms"), side: pl.Float64}) for side in ("Ask", "Bid")])
    def interrupted(self, **kwargs):
        """Fails like a copy that loses its connection."""
        raise ConnectionError("Copy interrupted")
    monkeypatch.setattr(type(db), "copy", interrupted)
    with pytest.raises(ConnectionError): TapeAPI.write(db, security, frame, DAY, DAY + timedelta(days=1), "Tester")
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).Stamps.size == 4

def test_a_compressed_month_reads_the_same_and_still_takes_a_rewrite(tape):
    """A compressed month reads back identically, is not compressed twice and still accepts a rewrite."""
    db, security = tape
    history(security)._rewrite_(ClientAPI(feed()), db, security, DAY)
    before = TapeAPI.read(db, security, DAY, DAY + timedelta(days=1))
    assert TapeAPI.compress(db, security, datetime(2026, 6, 1)) >= 1
    after = TapeAPI.read(db, security, DAY, DAY + timedelta(days=1))
    assert (after.Stamps == before.Stamps).all() and (after.Asks == before.Asks).all() and (after.Bids == before.Bids).all()
    assert TapeAPI.compress(db, security, datetime(2026, 6, 1)) == 0
    assert history(security)._rewrite_(ClientAPI(feed()), db, security, DAY) is DownloadStatus.Complete
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).Stamps.size == 4

def test_a_conversion_takes_the_direct_pair_either_way_round(tape, universe):
    """A conversion uses the direct pair, inverted when it is quoted the other way round, and fails without a pair or a bridge."""
    db, _ = tape
    security = universe["security"]
    assert TapeAPI.route(db, security, "USD", "USD") == []
    assert TapeAPI.route(db, security, "EUR", "USD") == [(security.UID, False, "EURUSD")]
    assert TapeAPI.route(db, security, "USD", "EUR") == [(security.UID, True, "EURUSD")]
    with pytest.raises(ValueError, match="no pair and no bridge"): TapeAPI.route(db, security, "JPY", "CHF")

def test_a_conversion_without_a_pair_chains_through_the_first_bridge_in_alphabetical_order_as_the_server_does(db, chain):
    """A conversion without a direct pair chains through the first bridge in alphabetical order, or the bridge asked for, and fails when none exists."""
    leg = lambda ticker, inverse: (chain[ticker].UID, inverse, ticker)
    security = chain["BTCUSD"]
    assert TapeAPI.route(db, security, "BTC", "GBP") == [leg("BTCEUR", False), leg("EURGBP", False)]
    assert TapeAPI.route(db, security, "GBP", "BTC") == [leg("EURGBP", True), leg("BTCEUR", True)]
    assert TapeAPI.route(db, security, "BTC", "GBP", bridge="USD") == [leg("BTCUSD", False), leg("GBPUSD", True)]
    with pytest.raises(ValueError, match="no chain through JPY"): TapeAPI.route(db, security, "BTC", "GBP", bridge="JPY")
    with pytest.raises(ValueError, match="no pair and no bridge"): TapeAPI.route(db, security, "BTC", "CHF")

def test_a_day_written_after_its_successor_rewrites_the_successor_with_the_true_carry(tape):
    """A day written after its successor makes the successor be rewritten with the true carry from that day."""
    db, security = tape
    following = DAY + timedelta(days=1)
    asks = [(at(0), 1.10002), (following + timedelta(hours=8), 1.10020), (following + timedelta(hours=9), 1.10030)]
    bids = [(at(0), 1.10000), (following + timedelta(hours=9), 1.10025)]
    service = history(security)
    assert service._rewrite_(ClientAPI(SourceAPI(asks, bids)), db, security, following) is DownloadStatus.Complete
    assert TapeAPI.read(db, security, following, following + timedelta(days=1)).Stamps.size == 1
    while service.backlog(): service._backfill_(ClientAPI(SourceAPI(asks, bids)), db, security)
    read = TapeAPI.read(db, security, following, following + timedelta(days=1))
    assert [(round(float(ask) * 100_000), round(float(bid) * 100_000)) for ask, bid in zip(read.Asks, read.Bids)] == [(110020, 110000), (110030, 110025)]
    assert DownloadAPI.settled(db, security) == {DAY: DownloadStatus.Complete.name, following: DownloadStatus.Complete.name, DAY + timedelta(days=2): DownloadStatus.Empty.name}

def test_the_successor_skips_empty_days_and_stops_at_an_unsettled_one(tape):
    """The successor of a day is the next day with ticks; none when an unsettled day comes first or the limit is reached."""
    db, security = tape
    service = history(security)
    service._rewrite_(ClientAPI(feed()), db, security, DAY)
    service._rewrite_(ClientAPI(SourceAPI([], [])), db, security, DAY + timedelta(days=1))
    service._rewrite_(ClientAPI(feed(DAY + timedelta(days=2))), db, security, DAY + timedelta(days=2))
    assert DownloadAPI.successor(db, security, DAY, DAY + timedelta(days=5)) == DAY + timedelta(days=2)
    assert DownloadAPI.successor(db, security, DAY, DAY + timedelta(days=2)) is None
    assert DownloadAPI.successor(db, security, DAY + timedelta(days=2), DAY + timedelta(days=5)) is None

def spot(stamp: datetime, ask: float = None, bid: float = None) -> dict:
    """Builds a streamed tick of the test symbol.

    Args:
        stamp: The tick's time.
        ask: The ask, or None when the tick carries only a bid.
        bid: The bid, or None when the tick carries only an ask.
    """
    return {"Symbol": 1, "Timestamp": stamp, "Ask": ask, "Bid": bid}

def midnight(moment: datetime) -> datetime:
    """Returns the start of a datetime's day.

    Args:
        moment: The datetime.
    """
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)

def test_streamed_ticks_are_the_ones_the_history_gives(tape):
    """A day streamed as one side at a time, even splitting a millisecond across writes, ends identical to the history's."""
    db, security = tape
    history(security)._rewrite_(ClientAPI(feed()), db, security, DAY)
    expected = TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).frame().rows()
    TapeAPI.write(db, security, TapeAPI.merge(*[pl.DataFrame(schema={"Timestamp": pl.Datetime("ms"), side: pl.Float64}) for side in ("Ask", "Bid")]), DAY, DAY + timedelta(days=1), "Tester")
    live = streaming(security)
    # The same day as the stream sends it: one side at a time, and one millisecond split between two writes
    for batch in ([spot(at(0), 1.10002, 1.10000), spot(at(1), 1.10004)], [spot(at(1), 1.10006), spot(at(2), bid=1.10001), spot(at(3), 1.10010)], [spot(at(3), bid=1.10005)]):
        live._stream_.extend(batch)
        live._drain_(db)
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).frame().rows() == expected and not live._stream_

def test_a_tick_without_both_sides_a_finished_day_or_a_known_symbol_is_not_written(tape):
    """A tick is not written while one side is unknown, before the day, without a time or for another symbol."""
    db, security = tape
    live = streaming(security)
    live._stream_.extend([spot(at(0), ask=1.2), spot(DAY - timedelta(seconds=1), 9.0, 9.0), spot(None, 9.0, 9.0), {**spot(at(1), 9.0, 9.0), "Symbol": 2}])
    assert live._drain_(db) == 0 and live._drain_(db) == 0

def test_ticks_wait_in_order_for_a_database_that_fails(tape, monkeypatch):
    """Ticks stay queued in order while the database fails and are all written once it works."""
    db, security = tape
    live, append = streaming(security), TapeAPI.append
    live._stream_.extend([spot(at(0), 1.2, 1.1), spot(at(1), bid=1.15)])
    monkeypatch.setattr(TapeAPI, "append", classmethod(lambda cls, *args: 1 / 0))
    with pytest.raises(ZeroDivisionError): live._drain_(db)
    live._stream_.append(spot(at(2), ask=1.3))
    monkeypatch.setattr(TapeAPI, "append", append)
    assert live._drain_(db) == 3
    read = TapeAPI.read(db, security, DAY, DAY + timedelta(days=1))
    assert [(round(float(ask), 2), round(float(bid), 2)) for ask, bid in zip(read.Asks, read.Bids)] == [(1.2, 1.1), (1.2, 1.15), (1.3, 1.15)]

def test_the_coverage_never_passes_a_gap_and_moves_on_once_it_is_filled(tape):
    """The coverage stops at an open gap, a gap that grew while it was read stays open, and the coverage moves on once the gap is closed."""
    db, security = tape
    through = lambda: {row["Security"]: row["Through"] for row in DownloadAPI.reached(db, DAY)}[security]
    DownloadAPI.cover(db, [security], DAY, at(0), "Tester")
    assert through() == at(0)
    GapAPI.open(db, {security: at(10)}, at(20), "Tester")
    DownloadAPI.cover(db, [security], DAY, at(60), "Tester")
    assert through() == at(10)
    # Made longer while it was being read: what was read does not close it
    GapAPI.open(db, {security: at(10)}, at(30), "Tester")
    GapAPI.close(db, security, at(10), at(20))
    assert GapAPI.pending(db) == [(security, at(10), at(30))]
    GapAPI.close(db, security, at(10), at(30))
    DownloadAPI.cover(db, [security], DAY, at(60), "Tester")
    assert through() == at(60) and GapAPI.pending(db) == []

def test_a_gap_is_filled_with_the_history_and_closed(tape):
    """Filling a gap writes the history's ticks and closes it."""
    db, security = tape
    GapAPI.open(db, {security: at(0)}, at(3600), "Tester")
    GapAPI.open(db, {security: DAY - timedelta(hours=1)}, DAY, "Tester")
    service = history(security, today=DAY)
    for gap in GapAPI.pending(db): service._fill_(ClientAPI(feed()), db, *gap)
    assert TapeAPI.read(db, security, DAY, DAY + timedelta(days=1)).Stamps.size == 4 and GapAPI.pending(db) == []

def test_a_check_saves_only_the_ticks_that_differ_from_the_history(tape):
    """A check rewrites only the live ticks that differ from the history, then does nothing more for the checked span, or when the feed fails."""
    db, security = tape
    live, service = streaming(security), history(security, today=DAY)
    live._stream_.extend([spot(at(0), 1.10002, 1.10000), spot(at(1), 9.9), spot(at(3), 1.10010, 1.10005)])
    live._drain_(db)
    DownloadAPI.cover(db, [security], DAY, at(60), "Tester")
    assert service._compare_(ClientAPI(feed()), db, security) == 2
    service._checked_.clear()
    assert service._compare_(ClientAPI(feed()), db, security) == 0 and service._checked_[security] == at(60)
    assert service._compare_(ClientAPI(SourceAPI([], [], failing=True)), db, security) == 0

def test_gaps_come_first_then_the_due_check_then_the_shortest_backlog(tape):
    """The history works on gaps first, then on a due check of a security without a gap, then on the shortest backlog."""
    db, security = tape
    service = history(security, today=midnight(utc_now()), check=0.0)
    service._securities_ = {security: (1, "EURUSD"), -1: (2, "Old"), -2: (3, "New")}
    service._pending_ = dict.fromkeys((-2, -1))
    service._backfills_ = {-2: SimpleNamespace(Days=range(4000)), -1: SimpleNamespace(Days=range(1))}
    GapAPI.open(db, {security: utc_now() - timedelta(seconds=60)}, utc_now() - timedelta(seconds=1), "Tester")
    GapAPI.open(db, {security: utc_now()}, utc_now() + timedelta(hours=1), "Tester")
    work, *chosen = service._next_(db)
    assert work == service._fill_ and chosen[0] == security and not service.ready({security})
    # The security is taken, and one with an open gap is not compared
    assert service._next_(db) == (service._compare_, -1)
    service._check_ = 3_600.0
    assert service._next_(db) == (service._backfill_, -2)
    assert service._next_(db) is None
    service._busy_.clear()
    db.remove(schema=GapAPI.Schema, table=GapAPI.Table, condition='"Security" = :security:', parameters={"security": security})
    assert service._next_(db) == (service._backfill_, -1)

def test_a_new_day_sends_every_security_to_be_downloaded_again(tape, monkeypatch):
    """Shortly after midnight every security is queued for download again."""
    db, security = tape
    service = history(security, today=DAY)
    service._pending_.clear()
    monkeypatch.setattr("Script.Data.History.utc_now", lambda: DAY + timedelta(days=1, seconds=14))
    assert service._next_(db) is None and service.ready(set())
    monkeypatch.setattr("Script.Data.History.utc_now", lambda: DAY + timedelta(days=1, seconds=15))
    assert service._next_(db) == (service._backfill_, security) and service._day_ == DAY + timedelta(days=1)

class StreamAPI:
    """A broker connection whose stream sends what the test says and ends with it."""

    def __init__(self) -> None:
        """Starts without a callback, restores, silence or opened subscriptions."""
        self.streaming, self.market = SimpleNamespace(ticks=self._ticks_), None
        self.restored, self.silence, self.opened = 0, 0.0, []
        self._callback_, self._done_ = None, threading.Event()

    def _ticks_(self, symbols, callback, opened) -> None:
        """Subscribes: remembers the callback, reports the symbols and blocks until the connection is closed.

        Args:
            symbols: The symbols subscribed.
            callback: The function to call with each tick.
            opened: The function to call once the stream is open.
        """
        self._callback_ = callback
        self.opened.append(symbols)
        opened()
        self._done_.wait(30)

    def send(self, *rows) -> None:
        """Delivers ticks to the callback as the stream would."""
        for row in rows: self._callback_(row)

    def session(self):
        """Returns how many times the connection was restored."""
        return self.restored

    def heard(self) -> float:
        """Returns the seconds since the stream last spoke."""
        return self.silence

    def connected(self) -> bool:
        """Tells that the connection is up."""
        return True

    def close(self) -> None:
        """Ends the blocked subscription."""
        self._done_.set()

def until(condition, timeout: float = 10.0) -> None:
    """Waits for something another thread does, failing when it never happens."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "The live side never got there"
        time.sleep(0.01)

def test_the_live_side_saves_the_stream_and_leaves_what_it_missed_to_the_history(tape):
    """The live side records a gap from midnight, saves the streamed ticks, holds the coverage while the connection is silent and opens a gap from the last complete point when the connection returns."""
    db, security = tape
    live, api, other = streaming(security, today=midnight(utc_now()), poll=0.01, record=0.01, overlap=0.0, pause=0.01), StreamAPI(), type(db)(database="Tests")
    thread = threading.Thread(target=lambda: live._work_(api, other), daemon=True)
    with other:
        thread.start()
        try:
            # What came before the stream opened is a gap from midnight
            until(lambda: live.ready({security}))
            assert [(uid, start) for uid, start, _ in GapAPI.pending(db)] == [(security, midnight(utc_now()))]
            for gap in GapAPI.pending(db): GapAPI.close(db, *gap)
            stamp = utc_now()
            api.send(spot(stamp, 1.2, 1.1))
            until(lambda: TapeAPI.read(db, security, stamp - timedelta(seconds=1), stamp + timedelta(seconds=1)).Stamps.size == 1)
            # A silent connection proves nothing: the coverage stands still
            api.silence = 1e6
            time.sleep(0.1)
            before = live._covered_
            time.sleep(0.1)
            assert live._covered_ == before
            # The connection came back on its own: the gap starts where the ticks were last known to be complete
            api.silence, api.restored = 0.0, 1
            until(lambda: GapAPI.pending(db))
            assert GapAPI.pending(db)[0][:2] == (security, before) and api.opened == [[1]]
        finally:
            live.stop()
            thread.join(10)
            api.close()

def test_an_interruption_is_recorded_even_when_the_first_write_fails(tape, monkeypatch):
    """A gap is recorded even when its first write fails, since the write is retried."""
    db, security = tape
    live, api, other, opening, failed = streaming(security, today=midnight(utc_now()), poll=0.01, pause=0.01), StreamAPI(), type(db)(database="Tests"), GapAPI.open, []
    def refuse(cls, *args):
        """Fails the first opening of a gap, then passes the others on."""
        if failed: return opening(*args)
        failed.append(True)
        raise ConnectionError("Database unreachable")
    monkeypatch.setattr(GapAPI, "open", classmethod(refuse))
    thread = threading.Thread(target=lambda: live._work_(api, other), daemon=True)
    with other:
        thread.start()
        try: until(lambda: GapAPI.pending(db))
        finally:
            live.stop()
            thread.join(10)
            api.close()
    assert failed and GapAPI.pending(db)[0][0] == security

def test_a_new_security_is_streamed_without_touching_the_others(tape):
    """A security added later is subscribed on its own, once, and the existing subscription stays."""
    db, security = tape
    live, api = streaming(security), StreamAPI()
    live._subscribe_(api)
    live.update({security: (1, "EURUSD"), -1: (7, "New")})
    live._subscribe_(api)
    live._subscribe_(api)
    until(lambda: len(api.opened) == 2)
    assert sorted(api.opened) == [[1], [7]]
    api.close()

def test_a_security_is_caught_up_only_once_its_live_ticks_pass_the_start(tape):
    """A security counts as caught up only when its live coverage passes the start and no gap is open."""
    db, security = tape
    service = history(security, today=midnight(utc_now()))
    service._pending_.clear()
    service._next_(db)
    # Nothing live yet: the live side may not have recorded its gap
    assert not service.ready({security})
    DownloadAPI.cover(db, [security], midnight(utc_now()), utc_now() + timedelta(seconds=1), "Tester")
    GapAPI.open(db, {security: service._started_ - timedelta(seconds=5)}, utc_now(), "Tester")
    DownloadAPI.cover(db, [security], midnight(utc_now()), utc_now() + timedelta(seconds=1), "Tester")
    service._next_(db)
    assert not service.ready({security})
    for gap in GapAPI.pending(db): GapAPI.close(db, *gap)
    DownloadAPI.cover(db, [security], midnight(utc_now()), utc_now() + timedelta(seconds=1), "Tester")
    service._next_(db)
    assert service.ready({security})

def test_the_history_service_waits_only_for_securities_it_held_before(tape):
    """The history service waits only for securities that already hold downloaded days."""
    db, security = tape
    service = HistoryServiceAPI(horizon=DAY, database="Tests", vault="Tests")
    assert security not in service._required_(db)
    history(security)._rewrite_(ClientAPI(feed()), db, security, DAY)
    assert security in service._required_(db)
    service._report_(db)