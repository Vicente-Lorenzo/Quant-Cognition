"""Tests of the market API: period resolution, trend bars, ticks with paging and depth quotes."""
import pytest
from datetime import datetime, timezone

import Library.Market
import Library.Book
from Library.Spotware.Messages import (
    ProtoOADepthEvent,
    ProtoOAGetTickDataRes,
    ProtoOAGetTrendbarsRes,
    ProtoOASubscribeDepthQuotesRes,
    ProtoOAUnsubscribeDepthQuotesRes
)

def test_period_resolves_wire_and_framework_timeframes(spotware):
    """Timeframe names in any case, framework aliases and wire numbers all resolve to the wire period."""
    assert spotware.market._period_("M1") == 1
    assert spotware.market._period_("m5") == 5
    assert spotware.market._period_("H1") == 9
    assert spotware.market._period_("Hour") == 9
    assert spotware.market._period_("Daily") == 12
    assert spotware.market._period_("W1") == 13
    assert spotware.market._period_("MN1") == 14
    assert spotware.market._period_(7) == 7
def test_bars_decodes_ohlc_from_deltas(spotware):
    """Trend bars decode open, high and close from deltas on the low and the request carries the period and symbol."""
    res = ProtoOAGetTrendbarsRes()
    res.period = 1
    res.symbolId = 1
    b = res.trendbar.add()
    b.low = 100000
    b.deltaOpen = 500
    b.deltaHigh = 1000
    b.deltaClose = 700
    b.volume = 50
    b.utcTimestampInMinutes = 26500000
    b.period = 1
    b2 = res.trendbar.add()
    b2.low = 200000
    b2.deltaOpen = 0
    b2.deltaHigh = 500
    b2.deltaClose = 250
    b2.volume = 25
    b2.utcTimestampInMinutes = 26500001
    b2.period = 1
    spotware._responses_.append(res)
    df = spotware.market.bars(symbol=1, start=datetime(2020, 5, 1, tzinfo=timezone.utc), timeframe="M1")
    assert len(df) == 2
    assert df["Timeframe"][0] == "M1"
    assert df["Symbol"][0] == 1
    assert df["Low"][0] == pytest.approx(1.0)
    assert df["Open"][0] == pytest.approx(1.005)
    assert df["High"][0] == pytest.approx(1.01)
    assert df["Close"][0] == pytest.approx(1.007)
    assert df["Volume"][0] == 50
    assert df["Low"][1] == pytest.approx(2.0)
    assert df["High"][1] == pytest.approx(2.005)
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOAGetTrendbarsReq"
    assert sent.period == 1
    assert sent.symbolId == 1
def test_bars_timestamp_decodes_minutes(spotware):
    """A bar timestamp decodes from minutes since the epoch."""
    res = ProtoOAGetTrendbarsRes()
    res.period = 9
    res.symbolId = 1
    b = res.trendbar.add()
    b.low = 100000; b.deltaOpen = 0; b.deltaHigh = 0; b.deltaClose = 0; b.volume = 1
    b.utcTimestampInMinutes = 27000000
    b.period = 9
    spotware._responses_.append(res)
    df = spotware.market.bars(symbol=1, start=datetime(2021, 1, 1, tzinfo=timezone.utc), timeframe="H1")
    expected = datetime.fromtimestamp(27000000 * 60, tz=timezone.utc)
    assert df["Timestamp"][0].replace(tzinfo=timezone.utc) == expected
    assert df["Timeframe"][0] == "H1"
def test_bars_passes_count(spotware):
    """The bar count is sent in the request."""
    res = ProtoOAGetTrendbarsRes()
    res.period = 1
    res.symbolId = 1
    spotware._responses_.append(res)
    spotware.market.bars(symbol=1, start=datetime(2020, 1, 1, tzinfo=timezone.utc), timeframe="M1", count=100)
    sent = spotware._sent_[0]
    assert sent.count == 100
def test_ticks_accumulates_deltas(spotware):
    """Tick prices and timestamps accumulate from the deltas in the response."""
    res = ProtoOAGetTickDataRes()
    base_ms = 1577836800000
    t = res.tickData.add(); t.timestamp = base_ms; t.tick = 105000
    t = res.tickData.add(); t.timestamp = 1000; t.tick = 5
    t = res.tickData.add(); t.timestamp = 500; t.tick = -2
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.market.ticks(
        symbol=1,
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc),
        quote="BID"
    )
    assert len(df) == 3
    assert df.columns == ["Symbol", "Timestamp", "Bid"]
    assert df["Symbol"].to_list() == [1, 1, 1]
    prices = df.sort("Timestamp")["Bid"].to_list()
    assert prices[0] == pytest.approx(1.05)
    assert prices[1] == pytest.approx(1.05005)
    assert prices[2] == pytest.approx(1.05003)
def test_ticks_quote_type_request(spotware):
    """The requested quote side is sent as the request type."""
    res = ProtoOAGetTickDataRes()
    res.hasMore = False
    spotware._responses_.append(res)
    spotware.market.ticks(
        symbol=7,
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc),
        quote="ASK"
    )
    sent = spotware._sent_[0]
    assert sent.type == 2
    assert sent.symbolId == 7
def test_ticks_empty_response(spotware):
    """An empty tick response gives an empty frame with the standard columns."""
    res = ProtoOAGetTickDataRes()
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.market.ticks(
        symbol=1,
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc)
    )
    assert len(df) == 0
    assert df.columns == ["Symbol", "Timestamp", "Bid"]
def test_ticks_carries_the_symbol_like_bars_and_streaming(spotware):
    """Ticks carry the symbol column and name the price column after the quote side."""
    res = ProtoOAGetTickDataRes()
    t = res.tickData.add(); t.timestamp = 1577836800000; t.tick = 105002
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.market.ticks(symbol=7, start=datetime(2020, 1, 1, tzinfo=timezone.utc), stop=datetime(2020, 1, 2, tzinfo=timezone.utc), quote="ASK")
    assert df.columns == ["Symbol", "Timestamp", "Ask"]
    assert df["Symbol"][0] == 7
    assert df["Ask"][0] == pytest.approx(1.05002)
def test_depth_book_ignores_updates_after_the_limit(spotware):
    """Only the first depth event is kept and the later ones are ignored."""
    def _event_(qid, bid):
        """Builds a depth event with one new quote."""
        ev = ProtoOADepthEvent(ctidTraderAccountId=123, symbolId=1)
        q = ev.newQuotes.add(); q.id = qid; q.size = 100; q.bid = bid
        return ev
    def fire(request, api):
        """Pushes two depth events while answering the subscription."""
        api.push(_event_(100, 105000))
        api.push(_event_(200, 105010))
        return ProtoOASubscribeDepthQuotesRes()
    spotware._responses_.append(fire)
    spotware._responses_.append(ProtoOAUnsubscribeDepthQuotesRes())
    df = spotware.market.depth(symbol=1, timeout=5)
    assert df["Quote"].to_list() == [100]
    assert df["Bid"][0] == pytest.approx(1.05)
def _tick_page_(stamps, prices, more):
    """Builds a tick response page from absolute stamps and prices, newest first, stored as deltas.

    Args:
        stamps: The absolute timestamps in milliseconds, newest first.
        prices: The absolute integer prices, in the same order.
        more: Whether the server reports more data.

    Returns:
        The response message.
    """
    res = ProtoOAGetTickDataRes()
    res.hasMore = more
    for index, (stamp, price) in enumerate(zip(stamps, prices)):
        entry = res.tickData.add()
        entry.timestamp = stamp if index == 0 else stamp - stamps[index - 1]
        entry.tick = price if index == 0 else price - prices[index - 1]
    return res
def test_ticks_page_backwards_to_the_earliest_stamp_which_the_server_excludes(spotware):
    """Tick paging continues from the earliest stamp of a page and merges the pages in time order."""
    spotware._responses_.extend([_tick_page_([1577836805000, 1577836804000, 1577836803000], [110000, 110010, 110020], True), _tick_page_([1577836802999, 1577836801000], [110030, 110040], False)])
    df = spotware.market.ticks(symbol=1, start=datetime(2020, 1, 1), stop=datetime(2020, 1, 1, 0, 1))
    assert len(df) == 5 and df["Timestamp"].is_sorted() and df["Bid"][0] == pytest.approx(1.1004) and df["Bid"][-1] == pytest.approx(1.1)
    assert spotware._sent_[0].toTimestamp == 1577836860000 and spotware._sent_[1].toTimestamp == 1577836803000
def test_ticks_keep_same_millisecond_ticks_in_time_order(spotware):
    """Ticks sharing a millisecond keep their time order."""
    spotware._responses_.append(_tick_page_([1577836802000, 1577836801000, 1577836801000, 1577836800000], [110030, 110020, 110010, 110000], False))
    df = spotware.market.ticks(symbol=1, start=datetime(2020, 1, 1), stop=datetime(2020, 1, 1, 0, 1))
    assert df["Bid"].to_list() == pytest.approx([1.1, 1.1001, 1.1002, 1.1003])

def test_ticks_stop_once_a_page_reaches_the_start(spotware):
    """Paging stops once a page reaches the start time, even if the server reports more data."""
    spotware._responses_.append(_tick_page_([1577836801000, 1577836800000], [110000, 110010], True))
    df = spotware.market.ticks(symbol=1, start=datetime(2020, 1, 1, 0, 0, 1), stop=datetime(2020, 1, 1, 0, 1))
    assert len(df) == 2 and len(spotware._sent_) == 1
def test_tick_prices_decode_to_the_correctly_rounded_price(spotware):
    """Integer tick prices decode to correctly rounded decimal prices."""
    spotware._responses_.append(_tick_page_([1577836801000, 1577836800000], [113774, 108432], False))
    df = spotware.market.ticks(symbol=1, start=datetime(2020, 1, 1), stop=datetime(2020, 1, 1, 0, 1))
    assert df["Bid"].to_list() == [1.08432, 1.13774]