"""Tests of `BarAPI` and `PointAPI`: reading, flattening and rebuilding a bar."""
from datetime import datetime
from Library.Market.Bar import BarAPI
from Library.Market.Point import PointAPI
from Library.Market.Tick import TickAPI
from Library.Utility.Datetime import datetime_to_epoch

AT = datetime(2023, 1, 1, 12)

def _tick_(minute: int, ask: float, bid: float) -> TickAPI:
    """Builds a tick of security 5 at a minute of the test hour.

    Args:
        minute: The minute.
        ask: The ask price.
        bid: The bid price.
    """
    return TickAPI(5, AT.replace(minute=minute), Ask=ask, Bid=bid, Volume=1.0)

def _bar_() -> BarAPI:
    """Builds an H1 bar whose gap, open and close points are one tick and whose high and low points have a tick per side."""
    gap, opened, closed = _tick_(0, 1.0499, 1.0497), _tick_(1, 1.0500, 1.0498), _tick_(59, 1.0505, 1.0503)
    high = PointAPI(AskTick=_tick_(10, 1.0512, 1.0506), BidTick=_tick_(20, 1.0511, 1.0508), MidTick=_tick_(15, 1.0511, 1.0509))
    low = PointAPI(AskTick=_tick_(30, 1.0489, 1.0486), BidTick=_tick_(40, 1.0490, 1.0485), MidTick=_tick_(35, 1.0488, 1.0487))
    return BarAPI(5, "H1", AT, PointAPI(gap, gap, gap), PointAPI(opened, opened, opened), high, low, PointAPI(closed, closed, closed), 6.0)

def test_a_point_reads_its_ask_from_the_ask_tick_and_its_bid_from_the_bid_tick():
    """A point reads its ask from its ask tick and its bid from its bid tick."""
    bar = _bar_()
    assert (bar.HighPoint.Ask.Price, bar.HighPoint.Bid.Price) == (1.0512, 1.0508)
    assert (bar.LowPoint.Ask.Price, bar.LowPoint.Bid.Price) == (1.0489, 1.0485)
    assert bar.ClosePoint.AskTick is bar.ClosePoint.BidTick is bar.ClosePoint.MidTick

def test_a_point_reads_its_mid_from_the_mid_tick():
    """A point reads its mid from its mid tick and has none without one."""
    bar = _bar_()
    assert (bar.HighPoint.Mid.Price, bar.LowPoint.Mid.Price, bar.ClosePoint.Mid.Price) == ((1.0511 + 1.0509) / 2, (1.0488 + 1.0487) / 2, (1.0505 + 1.0503) / 2)
    assert PointAPI(AskTick=_tick_(0, 1.1, 1.0)).Mid is None

def test_every_field_is_reachable_from_the_bar():
    """Every field of a bar's ticks can be read through the bar."""
    bar = _bar_()
    assert bar.HighPoint.AskTick.Timestamp.DateTime == AT.replace(minute=10)
    assert (bar.HighPoint.AskTick.Ask.Price, bar.HighPoint.AskTick.Bid.Price, bar.HighPoint.AskTick.Volume) == (1.0512, 1.0506, 1.0)
    assert (bar.Timestamp.DateTime, bar.Volume, bar.Timeframe.UID, bar.Security.UID) == (AT, 6.0, "H1", 5)

def test_flattening_names_every_tick_of_every_point():
    """Flattening a bar names each tick of each point by a dotted path."""
    row = _bar_().dict(flatten=True)
    assert (row["HighPoint.AskTick.Ask"], row["HighPoint.BidTick.Bid"]) == (1.0512, 1.0508)
    assert row["ClosePoint.AskTick.Timestamp"] == row["ClosePoint.BidTick.Timestamp"] == row["ClosePoint.MidTick.Timestamp"] == AT.replace(minute=59)
    assert (row["HighPoint.MidTick.Ask"], row["HighPoint.MidTick.Bid"]) == (1.0511, 1.0509)
    assert str(BarAPI.OID.HighPoint.AskTick.Ask) == "HighPoint.AskTick.Ask"

def test_a_bar_has_no_identity_of_its_own():
    """A flattened bar carries no UID."""
    assert "UID" not in _bar_().dict(flatten=True)

def test_a_bar_is_marked_by_its_close_and_the_extremes_of_each_side():
    """The marks of a bar are the ask of its ask extremes and the bid of its bid extremes, each with the rate of its own tick."""
    bar = _bar_()
    bar.HighPoint.AskTick.BidQuoteConversion, bar.ClosePoint.BidTick.AskQuoteConversion = 0.9, 0.8
    marks = bar.marks()
    assert (marks.Timestamp, marks.Close, marks.Opened, marks.Closed) == (AT, AT.replace(minute=59), datetime_to_epoch(AT.replace(minute=1)), datetime_to_epoch(AT.replace(minute=59)))
    assert (marks.Ask, marks.Bid, marks.HighAsk, marks.HighBid, marks.LowAsk, marks.LowBid) == (1.0505, 1.0503, 1.0512, 1.0508, 1.0489, 1.0485)
    assert (marks.Rate, marks.HighAskRate, marks.HighBidRate, marks.LowAskRate, marks.LowBidRate) == (0.8, 0.9, 0.8, 0.8, 0.8)
    assert marks.AskFirst and marks.BidFirst

def test_a_side_of_a_bar_went_up_first_only_when_its_own_high_came_first():
    """Each side tells by its own ticks whether its high came before its low."""
    bar = _bar_()
    bar.HighPoint.BidTick, bar.LowPoint.BidTick = bar.LowPoint.BidTick, bar.HighPoint.BidTick
    assert (bar.marks().AskFirst, bar.marks().BidFirst) == (True, False)

def test_a_bar_without_extremes_is_marked_by_its_close():
    """A bar that only has a close takes it for every extreme."""
    closed = _tick_(59, 1.0505, 1.0503)
    marks = BarAPI(5, "H1", AT, ClosePoint=PointAPI(closed, closed, closed)).marks()
    assert (marks.HighAsk, marks.LowAsk, marks.HighBid, marks.LowBid, marks.Rate) == (1.0505, 1.0505, 1.0503, 1.0503, 1.0)
    assert not marks.AskFirst and not marks.BidFirst

def test_a_bar_is_walked_through_its_distinct_ticks_in_time():
    """A bar is walked from its open through the extremes of each side to its close, in time order and each moment once."""
    bar = _bar_()
    moment = lambda minute: datetime_to_epoch(AT.replace(minute=minute))
    assert bar.walk() == [(moment(1), 1.0500, 1.0498), (moment(10), 1.0512, 1.0506), (moment(20), 1.0511, 1.0508), (moment(30), 1.0489, 1.0486), (moment(40), 1.0490, 1.0485), (moment(59), 1.0505, 1.0503)]
    bar.HighPoint.AskTick, bar.HighPoint.BidTick = bar.OpenPoint.BidTick, bar.OpenPoint.BidTick
    assert [stamp for stamp, _, _ in bar.walk()] == [moment(1), moment(30), moment(40), moment(59)]

def test_a_row_shares_a_tick_wherever_two_points_of_a_bar_name_the_same_moment():
    """Rebuilding a bar from a row makes one tick of the sides that name the same timestamp."""
    bar = BarAPI.row(_bar_().dict(flatten=True), None, None)
    assert bar.ClosePoint.MidTick is bar.ClosePoint.BidTick is bar.ClosePoint.AskTick
    assert bar.HighPoint.MidTick is not bar.HighPoint.AskTick and bar.HighPoint.MidTick is not bar.HighPoint.BidTick
    row = _bar_().dict(flatten=True)
    for name in ("Ask", "Bid", "Timestamp"): row[f"LowPoint.MidTick.{name}"] = row[f"LowPoint.AskTick.{name}"]
    bar = BarAPI.row(row, None, None)
    assert bar.LowPoint.MidTick is bar.LowPoint.AskTick and bar.LowPoint.MidTick is not bar.LowPoint.BidTick