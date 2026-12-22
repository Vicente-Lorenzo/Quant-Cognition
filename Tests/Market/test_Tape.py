"""Tests of `TapeAPI` and `ShareAPI`: reads, volumes, bar extremes, session clocks, rates, history windows and shared memory."""
import gc
import pytest

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ProcessPoolExecutor

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI
from Library.Market.Point import PointAPI
from Library.Market.Tape import ShareAPI, TapeAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Runtime import is_windows

def _tape_(*ticks: tuple, security: int = 1) -> TapeAPI:
    """Builds a tape from `(moment, ask, bid)` ticks with unit volumes.

    Args:
        ticks: The ticks.
        security: The security's UID.
    """
    stamps, asks, bids = zip(*ticks)
    return TapeAPI(Security=security, Stamps=np.array([datetime_to_epoch(stamp) for stamp in stamps], dtype=np.int64), Asks=np.array(asks), Bids=np.array(bids), Volumes=np.ones(len(ticks)))

def _labels_(tape: TapeAPI, timeframe: str) -> list:
    """Gives the open of each bar of a timeframe without a time zone.

    Args:
        tape: The tape.
        timeframe: The timeframe's name.
    """
    return [stamp.replace(tzinfo=None) for stamp in tape.materialize(tape.bars(TimeframeAPI(UID=timeframe)), TimeframeAPI(UID=timeframe))["Timestamp"].to_list()]

def _week_() -> TapeAPI:
    """Builds a random tape over nine days with a weekend, a clock change, a day of three ticks and a day of none, bound to a wider window."""
    random, ticks = np.random.default_rng(5), []
    for day, count in ((datetime(2024, 3, 5, 22), 57), (datetime(2024, 3, 6, 22), 3), (datetime(2024, 3, 7, 22), 131), (datetime(2024, 3, 10, 21), 88), (datetime(2024, 3, 12, 21), 40), (datetime(2024, 3, 13, 21), 95)):
        moments = sorted(random.choice(86_399, count, replace=False).tolist())
        ticks += [(day + timedelta(seconds=second), 1.1 + step, 1.0998 + step) for second, step in zip(moments, (random.normal(0, 1e-4, count).cumsum()).tolist())]
    return replace(_tape_(*ticks), Bounds=(datetime_to_epoch(datetime(2024, 2, 1)), datetime_to_epoch(datetime(2024, 4, 1))))

def _stamped_(tape: TapeAPI, bars) -> list:
    """Gives bars with the ticks' stamps in place of their indexes, so bars of two reads compare.

    Args:
        tape: The tape the bars index.
        bars: The bars.
    """
    indexes = [name for name in bars.columns if name not in ("Timestamp", "Volume", "Gap", "Known", "OpenLevel", "CloseLevel")]
    return bars.with_columns([pl.Series(name, tape.Stamps[bars[name].to_numpy()], dtype=pl.Int64) for name in indexes]).drop("Gap", "Known").rows()

def _walk_(size: int = 6000, seed: int = 4) -> TapeAPI:
    """Builds a tape of one tick a second whose bid wanders in whole points and now and then jumps by up to forty pips.

    Args:
        size: The ticks.
        seed: The seed of the walk.
    """
    random = np.random.default_rng(seed)
    points = 110_000 + (random.integers(-6, 7, size) + np.where(random.random(size) < 0.004, random.integers(-400, 401, size), 0)).cumsum()
    bids, asks = points / 100_000, (points + random.integers(1, 9, size)) / 100_000
    stamps = datetime_to_epoch(datetime(2024, 3, 5)) + 1000 * np.arange(size, dtype=np.int64)
    return TapeAPI(Security=1, Stamps=stamps, Asks=asks, Bids=bids, Volumes=np.ones(size), Bounds=(datetime_to_epoch(datetime(2024, 2, 1)), datetime_to_epoch(datetime(2024, 4, 1))))

def _bricks_(tape: TapeAPI, box: int) -> list:
    """Cuts Renko bricks by a plain loop over every tick: the opening tick, the completing tick and the two levels in points.

    Args:
        tape: The tape.
        box: The box in points.
    """
    points = [round(bid * 100_000) for bid in tape.Bids.tolist()]
    level, side, start, bricks = points[0] // box * box, 0, 0, []
    for index, point in enumerate(points):
        while True:
            if side >= 0 and point >= level + box: opening, side = level, 1
            elif side <= 0 and point <= level - box: opening, side = level, -1
            elif side > 0 and point <= level - 2 * box: opening, side = level - box, -1
            elif side < 0 and point >= level + 2 * box: opening, side = level + box, 1
            else: break
            level = opening + side * box
            bricks.append((min(start, index), index, opening, level))
            start = index + 1
    return bricks

def _cut_(tape: TapeAPI, uid: str) -> list:
    """Gives the bricks of a tape as `_bricks_` does.

    Args:
        tape: The tape.
        uid: The timeframe.
    """
    bars = tape.bars(TimeframeAPI(UID=uid), pip=0.0001)
    return list(zip(bars["Open"], bars["Close"], [round(level * 100_000) for level in bars["OpenLevel"]], [round(level * 100_000) for level in bars["CloseLevel"]]))

def test_a_read_is_exact_and_ordered_on_one_connection_or_many(stored):
    """A read returns the same ordered ticks on one connection as on several."""
    db, security, add = stored
    stamps = [datetime(2024, 1, 3, 10), datetime(2024, 2, 7, 11), datetime(2024, 3, 12, 12, 0, 0, 123000), datetime(2024, 4, 16, 13)]
    for index, stamp in enumerate(reversed(stamps)): add(stamp, 1.10585 + index / 100000, 1.10583)
    single = TapeAPI.read(db, security, datetime(2024, 1, 1), datetime(2024, 5, 1), workers=1)
    many = TapeAPI.read(db, security, datetime(2024, 1, 1), datetime(2024, 5, 1), workers=4)
    assert single.Stamps.tolist() == many.Stamps.tolist() == [datetime_to_epoch(stamp) for stamp in stamps]
    assert many.Asks.tolist() == [1.10588, 1.10587, 1.10586, 1.10585] and many.Bids.tolist() == [1.10583] * 4

def test_a_tick_is_worth_the_sides_that_moved_unless_it_carries_a_size(stored):
    """A tick's volume is the number of sides that moved unless a size is stored, and a window's first tick counts against the tick before it."""
    db, security, add = stored
    add(datetime(2024, 6, 3, 9), 1.1000, 1.0998)
    add(datetime(2024, 6, 3, 9, 0, 1), 1.1000, 1.0999)
    add(datetime(2024, 6, 3, 9, 0, 2), 1.1002, 1.1000)
    add(datetime(2024, 6, 3, 9, 0, 3), 1.1003, 1.1000, volume=5.0)
    assert TapeAPI.read(db, security, datetime(2024, 6, 3), datetime(2024, 6, 4)).Volumes.tolist() == [2.0, 1.0, 2.0, 5.0]
    assert TapeAPI.read(db, security, datetime(2024, 6, 3, 9, 0, 1), datetime(2024, 6, 4)).Volumes.tolist() == [1.0, 2.0, 5.0]

def test_a_bar_takes_each_extreme_at_its_first_occurrence_and_its_gap_from_the_last_close():
    """Each extreme falls at its first occurrence, a bar's gap is the previous close, and the frame has the columns of a flattened bar."""
    tape = _tape_((datetime(2024, 6, 3, 10, 0, 1), 1.1003, 1.1001), (datetime(2024, 6, 3, 10, 10), 1.1010, 1.1005), (datetime(2024, 6, 3, 10, 20), 1.1008, 1.1007), (datetime(2024, 6, 3, 10, 25), 1.1009, 1.1007), (datetime(2024, 6, 3, 10, 30), 1.0995, 1.0990), (datetime(2024, 6, 3, 10, 40), 1.0994, 1.0992), (datetime(2024, 6, 3, 10, 59), 1.1000, 1.0998), (datetime(2024, 6, 3, 11, 5), 1.1001, 1.0999))
    bars = tape.bars(TimeframeAPI(UID="H1"))
    assert bars.select("Gap", "Open", "HighAsk", "HighBid", "HighMid", "LowAsk", "LowBid", "LowMid", "Close").rows() == [(0, 0, 1, 2, 3, 5, 4, 4, 6), (6, 7, 7, 7, 7, 7, 7, 7, 7)]
    assert bars["Volume"].to_list() == [7.0, 1.0]
    frame = tape.materialize(bars, TimeframeAPI(UID="H1"))
    assert set(frame.columns) == set(BarAPI(ClosePoint=PointAPI(TickAPI(), TickAPI(), TickAPI()), GapPoint=PointAPI(TickAPI(), TickAPI(), TickAPI()), OpenPoint=PointAPI(TickAPI(), TickAPI(), TickAPI()), HighPoint=PointAPI(TickAPI(), TickAPI(), TickAPI()), LowPoint=PointAPI(TickAPI(), TickAPI(), TickAPI())).dict(flatten=True))
    assert (frame["HighPoint.AskTick.Ask"][0], frame["HighPoint.BidTick.Bid"][0], frame["LowPoint.AskTick.Ask"][0], frame["LowPoint.BidTick.Bid"][0]) == (1.1010, 1.1007, 1.0994, 1.0990)
    assert (frame["HighPoint.MidTick.Ask"][0], frame["HighPoint.MidTick.Bid"][0], frame["LowPoint.MidTick.Ask"][0], frame["LowPoint.MidTick.Bid"][0]) == (1.1009, 1.1007, 1.0995, 1.0990)
    assert frame["GapPoint.BidTick.Timestamp"][1] == frame["ClosePoint.BidTick.Timestamp"][0] == frame["GapPoint.MidTick.Timestamp"][1]

def test_a_mid_extreme_is_its_own_tick_when_neither_side_is_extreme_there():
    """The tick of a mid extreme can differ from the ticks of both side extremes, and a mid extreme is never derived from the two sides."""
    tape = _tape_((datetime(2024, 6, 3, 10, 0, 1), 1.1010, 1.1000), (datetime(2024, 6, 3, 10, 5), 1.1009, 1.1006), (datetime(2024, 6, 3, 10, 10), 1.1007, 1.1007), (datetime(2024, 6, 3, 10, 20), 1.0995, 1.0975), (datetime(2024, 6, 3, 10, 30), 1.0981, 1.0981), (datetime(2024, 6, 3, 10, 40), 1.0982, 1.0979), (datetime(2024, 6, 3, 10, 50), 1.1009, 1.1006), (datetime(2024, 6, 3, 11, 5), 1.1001, 1.0999))
    bars = tape.bars(TimeframeAPI(UID="H1"))
    assert bars.select("HighAsk", "HighBid", "HighMid", "LowAsk", "LowBid", "LowMid").row(0) == (0, 2, 1, 4, 3, 5)
    bar = BarAPI.row(tape.materialize(bars, TimeframeAPI(UID="H1")).to_dicts()[0], None, TimeframeAPI(UID="H1"))
    assert (bar.HighPoint.Mid.Price, bar.LowPoint.Mid.Price) == ((1.1009 + 1.1006) / 2, (1.0982 + 1.0979) / 2)
    assert bar.HighPoint.Mid.Price < (bar.HighPoint.Ask.Price + bar.HighPoint.Bid.Price) / 2 and bar.LowPoint.Mid.Price > (bar.LowPoint.Ask.Price + bar.LowPoint.Bid.Price) / 2
    assert bar.ClosePoint.MidTick is bar.ClosePoint.BidTick is bar.ClosePoint.AskTick

def test_mid_extremes_equal_a_scan_of_every_bar_on_short_and_long_bars():
    """Mid extremes equal a scan of each bar, for bars short and long enough to take both search strategies."""
    generator = np.random.default_rng(7)
    stamps = np.arange(datetime_to_epoch(datetime(2024, 3, 4)), datetime_to_epoch(datetime(2024, 3, 9)), 250, dtype=np.int64)
    bids = 110_000 + np.cumsum(generator.integers(-2, 3, stamps.size))
    asks = bids + generator.integers(0, 4, stamps.size)
    tape = TapeAPI(Security=1, Stamps=stamps, Asks=asks / 100_000.0, Bids=bids / 100_000.0, Volumes=np.ones(stamps.size))
    for uid in ("M1", "H1"):
        bars = tape.bars(TimeframeAPI(UID=uid))
        mids = tape.Asks + tape.Bids
        opens, closes = bars["Open"].to_numpy(), bars["Close"].to_numpy()
        assert bars["HighMid"].to_list() == [int(start + np.argmax(mids[start:stop + 1])) for start, stop in zip(opens, closes)], uid
        assert bars["LowMid"].to_list() == [int(start + np.argmin(mids[start:stop + 1])) for start, stop in zip(opens, closes)], uid

def test_every_timeframe_counts_from_the_new_york_close_through_daylight_saving():
    """Every timeframe opens on the New York session clock in winter and in summer."""
    winter, summer = datetime(2024, 3, 7, 12, 30), datetime(2024, 3, 12, 12, 30)
    tape = _tape_((winter, 1.1, 1.0), (summer, 1.1, 1.0))
    assert _labels_(tape, "H1") == [datetime(2024, 3, 7, 12), datetime(2024, 3, 12, 12)]
    assert _labels_(tape, "H4") == [datetime(2024, 3, 7, 10), datetime(2024, 3, 12, 9)]
    assert _labels_(tape, "H12") == [datetime(2024, 3, 7, 10), datetime(2024, 3, 12, 9)]
    assert _labels_(tape, "D1") == [datetime(2024, 3, 6, 22), datetime(2024, 3, 11, 21)]
    assert _labels_(tape, "W1") == [datetime(2024, 3, 3, 22), datetime(2024, 3, 10, 21)]
    assert _labels_(_tape_((datetime(2024, 11, 15), 1.1, 1.0)), "MN1") == [datetime(2024, 10, 31, 21)]

def test_a_month_that_opens_on_a_daylight_saving_weekend_keeps_its_own_label():
    """A month opening on a weekend of the daylight saving change keeps its own label."""
    assert _labels_(_tape_((datetime(2025, 11, 3, 12), 1.1, 1.0)), "MN1") == [datetime(2025, 10, 31, 21)]

def test_the_floor_of_an_instant_is_its_bar_label():
    """The floor of a moment is the open of its bar."""
    tape = _tape_((datetime(2024, 3, 7), 1.1, 1.0))
    assert tape.floor(datetime(2024, 3, 12, 12, 30), TimeframeAPI(UID="D1")) == datetime(2024, 3, 11, 21)
    assert tape.floor(datetime(2024, 3, 12, 12, 30), TimeframeAPI(UID="M15")) == datetime(2024, 3, 12, 12, 30)

def test_rates_read_the_latest_quote_at_or_before_each_tick():
    """`rates` reads the latest quote at or before each stamp, inverted when asked, and 1 without a source."""
    pair = _tape_((datetime(2024, 1, 1, 0, 0, 1), 2.0, 1.6), (datetime(2024, 1, 1, 0, 0, 3), 4.0, 3.2))
    stamps = np.array([datetime_to_epoch(datetime(2024, 1, 1, 0, 0, second)) for second in (0, 1, 2, 3)], dtype=np.int64)
    asks, bids = TapeAPI.rates(stamps, (pair, False))
    assert np.isnan(asks[0]) and asks[1:].tolist() == [2.0, 2.0, 4.0] and bids[1:].tolist() == [1.6, 1.6, 3.2]
    asks, bids = TapeAPI.rates(stamps, (pair, True))
    assert asks[1:].tolist() == [1 / 1.6, 1 / 1.6, 1 / 3.2] and bids[1:].tolist() == [0.5, 0.5, 0.25]
    assert TapeAPI.rates(stamps, None)[0].tolist() == [1.0] * 4

def _total_(handle: tuple) -> float:
    """Sums every array of a tape attached from a handle, run in a worker process.

    Args:
        handle: The tape's handle.
    """
    tape = TapeAPI.attach(handle)
    return float(tape.Stamps.sum() + tape.Asks.sum() + tape.Bids.sum() + tape.Volumes.sum())

def test_a_span_takes_the_bars_it_is_handed_instead_of_building_them(stored):
    """`span` returns the bars it is handed and reads the window from a shelf tape."""
    db, security, add = stored
    for hour in range(3): add(datetime(2024, 2, 5, 10 + hour), 1.1 + hour / 10000, 1.0998 + hour / 10000)
    tape, bars = TapeAPI.span(db, security, TimeframeAPI(UID="H1"), datetime(2024, 2, 5, 10), datetime(2024, 2, 5, 12))
    handed = bars.head(1)
    again, kept = TapeAPI.span(db, security, TimeframeAPI(UID="H1"), datetime(2024, 2, 5, 10), datetime(2024, 2, 5, 12), shelf=tape, bars=handed)
    assert bars.height == 3 and kept is handed and again.Stamps.tolist() == tape.Stamps.tolist()

def test_a_history_asks_for_the_first_tick_only_when_it_comes_back_short(stored, monkeypatch):
    """`before` asks for the security's first tick only when a read returns fewer bars than wanted."""
    db, security, add = stored
    for day in range(1, 29): add(datetime(2024, 2, day, 12), 1.1 + day / 10000, 1.0998 + day / 10000)
    firsts, first = [], TapeAPI.first.__func__
    monkeypatch.setattr(TapeAPI, "first", classmethod(lambda cls, db, security: firsts.append(security) or first(cls, db, security)))
    tape, bars = TapeAPI.before(db, security, TimeframeAPI(UID="D1"), datetime(2024, 2, 20), 5)
    assert bars.height == 5 and firsts == [] and tape.Stamps[int(bars["Close"][-1])] == datetime_to_epoch(datetime(2024, 2, 19, 12))
    tape, bars = TapeAPI.before(db, security, TimeframeAPI(UID="D1"), datetime(2024, 2, 20), 40)
    assert bars.height == 19 and firsts == [security]
    tape, bars = TapeAPI.before(db, security, TimeframeAPI(UID="D1"), datetime(2024, 1, 20), 5)
    assert bars.height == 0 and not tape.Stamps.size

def test_a_shared_tape_reads_the_same_in_another_mapping_and_cannot_be_written(stored):
    """A tape attached from a shared block equals the private read and is read-only, a cut from it shares the block and a window it does not cover is read from the database."""
    db, security, add = stored
    for second in range(40): add(datetime(2024, 1, 3, 10) + timedelta(seconds=second), 1.10000 + (second % 7) / 100000, 1.09998 + (second % 5) / 100000)
    private = TapeAPI.read(db, security, datetime(2024, 1, 1), datetime(2024, 1, 5))
    share, attached, cut = ShareAPI([TapeAPI.read(db, security, datetime(2024, 1, 1), datetime(2024, 1, 5), shared=True)]), None, None
    try:
        attached = ShareAPI.attach(share.handles())[security]
        for name in ("Stamps", "Asks", "Bids", "Volumes"):
            assert np.array_equal(getattr(attached, name), getattr(private, name)) and not getattr(attached, name).flags.writeable
        start, stop = datetime(2024, 1, 3, 10, 0, 10), datetime(2024, 1, 3, 10, 0, 30)
        cut, direct = TapeAPI.read(db, security, start, stop, shelf=attached), TapeAPI.read(db, security, start, stop)
        for name in ("Stamps", "Asks", "Bids", "Volumes"):
            assert np.array_equal(getattr(cut, name), getattr(direct, name))
        assert cut.Memory is attached.Memory and cut.Stamps.size == 21
        assert TapeAPI.read(db, security, datetime(2023, 12, 1), stop, shelf=attached).Memory is None
    finally:
        del attached, cut
        gc.collect()
        handle = share.handles()[0]
        share.close()
    with pytest.raises(FileNotFoundError):
        TapeAPI.attach(handle)

def test_closing_a_share_while_a_window_is_still_held_frees_it_with_the_window():
    """Closing a share while a view of it is held keeps the data readable and frees the block with the view."""
    tape = TapeAPI._allocate_(7, 5, (0, 10), True)
    tape.Stamps[:], tape.Asks[:], tape.Bids[:], tape.Volumes[:] = [1, 2, 3, 4, 5], [1.1] * 5, [1.0] * 5, [2.0] * 5
    share, window = ShareAPI([tape]), tape.cut(2, 4)
    handle = share.handles()[0]
    del tape
    share.close()
    assert window.Stamps.tolist() == [2, 3, 4]
    # Windows keeps a named block while any mapping holds it; POSIX drops the name at once and only the mapping lives on
    if is_windows(): assert TapeAPI.attach(handle).Stamps.tolist() == [1, 2, 3, 4, 5]
    del window
    gc.collect()
    with pytest.raises(FileNotFoundError):
        TapeAPI.attach(handle)

def test_a_worker_process_reads_the_tape_the_parent_shared():
    """A worker process reads the arrays a parent shared."""
    tape = TapeAPI._allocate_(7, 5, (0, 10), True)
    tape.Stamps[:], tape.Asks[:], tape.Bids[:], tape.Volumes[:] = [1, 2, 3, 4, 5], [1.1] * 5, [1.0] * 5, [2.0] * 5
    share = ShareAPI([tape])
    handle = share.handles()[0]
    del tape
    try:
        with ProcessPoolExecutor(max_workers=1) as pool:
            assert pool.submit(_total_, handle).result() == pytest.approx(15 + 5.5 + 5.0 + 10.0)
    finally:
        share.close()

def test_bar_starts_do_not_depend_on_how_the_tape_is_chunked(monkeypatch):
    """Bars do not depend on how the tape is cut into pieces for threads."""
    stamps = np.arange(datetime_to_epoch(datetime(2024, 3, 8)), datetime_to_epoch(datetime(2024, 3, 13)), 7 * 60_000, dtype=np.int64)
    prices = 1.1 + np.sin(np.arange(stamps.size)) / 1000
    tape = TapeAPI(Security=1, Stamps=stamps, Asks=prices + 0.00002, Bids=prices, Volumes=np.ones(stamps.size))
    expected = {uid: tape.bars(TimeframeAPI(UID=uid)) for uid in ("M5", "H1", "H4", "D1")}
    monkeypatch.setattr(TapeAPI, "_chunks_", staticmethod(lambda low, high, size=4_000_000: [(start, min(start + 7, high)) for start in range(low, high, 7)]))
    for uid, frame in expected.items():
        assert tape.bars(TimeframeAPI(UID=uid)).equals(frame), uid

def test_tick_bars_equal_a_plain_loop():
    """Tick bars count again from each session day's first tick: a day ends its last bar short, and a day without ticks has none."""
    tape, days = _week_(), {}
    for index, stamp in enumerate(tape.Stamps.tolist()):
        moment = datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(ZoneInfo("America/New_York")).replace(tzinfo=None)
        days.setdefault((moment + timedelta(hours=7)).date(), []).append(index)
    expected = [day[at:at + 10] for day in days.values() for at in range(0, len(day), 10)]
    bars = tape.bars(TimeframeAPI(UID="T10"))
    assert len(days) == 6 and list(zip(bars["Open"], bars["Close"])) == [(bar[0], bar[-1]) for bar in expected]
    assert bars["Timestamp"].to_list() == [int(tape.Stamps[bar[0]]) for bar in expected] and bars["Volume"].to_list() == [float(len(bar)) for bar in expected]

def test_tick_bars_do_not_depend_on_where_the_read_starts():
    """From the second session day on, a read that starts later cuts the same tick bars."""
    tape = _week_()
    later, second = tape.slice(7, tape.Stamps.size - 1), datetime_to_epoch(datetime(2024, 3, 6, 22))
    whole, part = (each.bars(TimeframeAPI(UID="T10")).filter(pl.col("Timestamp") >= second) for each in (tape, later))
    assert whole.height > 30 and _stamped_(tape, whole) == _stamped_(later, part)

@pytest.mark.parametrize("uid", ["T10", "R1", "H1", "D1"])
def test_a_tape_cut_at_any_tick_keeps_the_bars_complete_there(uid):
    """The bars complete at a moment are the same whether or not the ticks after it are known."""
    tape, timeframe = _week_(), TimeframeAPI(UID=uid)
    whole = tape.bars(timeframe, pip=0.0001)
    for cut in np.random.default_rng(1).integers(1, tape.Stamps.size, 200).tolist():
        moment = epoch_to_datetime(int(tape.Stamps[cut]))
        known = tape.slice(0, cut - 1)
        bars = known.bars(timeframe, pip=0.0001)
        complete = bars.filter(known.settled(bars, timeframe, moment))
        assert complete.rows() == whole.filter(tape.settled(whole, timeframe, moment)).rows() == whole.head(complete.height).rows()

@pytest.mark.parametrize("uid, first", [("T10", 7), ("R1", 7), ("H1", 8), ("D1", 11)])
def test_a_run_and_the_bars_before_it_meet_without_a_gap_or_a_repeat(uid, first):
    """Whatever moment a run starts at, the bars before it and the bars of the run are the tape's bars, each once."""
    tape, timeframe = _week_(), TimeframeAPI(UID=uid)
    whole, stop = _stamped_(tape, tape.bars(timeframe, pip=0.0001)), datetime(2024, 3, 14, 21)
    for start in np.random.default_rng(2).integers(datetime_to_epoch(datetime(2024, 3, first)), datetime_to_epoch(datetime(2024, 3, 14)), 60).tolist():
        start = epoch_to_datetime(start)
        history, prior = TapeAPI.before(None, 1, timeframe, start, 3, shelf=tape, pip=0.0001)
        run, bars = TapeAPI.span(None, 1, timeframe, start, stop, shelf=tape, pip=0.0001)
        joined = _stamped_(history, prior) + _stamped_(run, bars)
        assert prior.height == 3 and joined == whole[-len(joined):]

@pytest.mark.parametrize("pips", [2, 10])
def test_bricks_equal_a_plain_loop(pips):
    """Bricks have the ticks and the levels of a loop over every tick, through turns and through jumps of several boxes."""
    tape = _walk_()
    expected, bricks = _bricks_(tape, pips * 10), _cut_(tape, f"R{pips}")
    assert len(bricks) >= len(expected) - 6 and bricks == expected[-len(bricks):]
    assert any(first[1] == second[1] for first, second in zip(bricks, bricks[1:])) and len({close > opening for _, _, opening, close in bricks}) == 2

def test_bricks_do_not_depend_on_where_the_read_starts():
    """A read that starts at any tick cuts the bricks of the whole tape, less the few it cannot know yet."""
    tape = _walk_()
    whole, given = _cut_(tape, "R2"), []
    for start in np.random.default_rng(6).integers(1, 4000, 100).tolist():
        part = [(opening + start, close + start, *levels) for opening, close, *levels in _cut_(tape.slice(start, tape.Stamps.size - 1), "R2")]
        assert part == whole[-len(part):]
        # Counted in ticks that complete bricks, since one jump completes many
        given.append(len({close for _, close, *_ in whole if close >= start} - {close for _, close, *_ in part}))
    assert max(given) <= 6

def test_a_read_that_starts_inside_a_pullback_adds_no_brick():
    """A price that falls back less than two boxes and rises again draws no brick, and a read that starts at its low draws none either."""
    path = [0, 10, 20, 30, 40, 50, 60, 45, 50, 60, 70, 80, 90, 100]
    tape = _tape_(*((datetime(2024, 3, 5, 0, 0, second), 1.1003 + points / 100_000, 1.1 + points / 100_000) for second, points in enumerate(path)))
    whole, part = _cut_(tape, "R1"), _cut_(tape.slice(7, len(path) - 1), "R1")
    assert [level for *_, level in whole][-4:] == [110_070, 110_080, 110_090, 110_100] and len(part) > 0
    assert [(opening + 7, close + 7, *levels) for opening, close, *levels in part] == whole[-len(part):]

def test_a_turn_takes_two_boxes():
    """After a rise, a fall of one box draws nothing and a fall of two draws the first brick down, one box long."""
    path = [0, 100, 200, 300, 400, 500, 401, 301, 300]
    tape = _tape_(*((datetime(2024, 3, 5, 0, 0, second), 1.1003 + points / 100_000, 1.1 + points / 100_000) for second, points in enumerate(path)))
    assert _cut_(tape, "R10")[-2:] == [(5, 5, 110_400, 110_500), (6, 8, 110_400, 110_300)]

def test_a_brick_reads_its_levels_and_keeps_the_prices_that_traded():
    """A brick opens and closes on its levels with the spread of the tick, and its high, low and volume are those of its ticks."""
    tape, timeframe = _walk_(), TimeframeAPI(UID="R2")
    bars = tape.bars(timeframe, pip=0.0001)
    frame = tape.materialize(bars, timeframe)
    for bar, row in list(zip(bars.to_dicts(), frame.to_dicts()))[::7]:
        opening, close = bar["Open"], bar["Close"]
        assert row["OpenPoint.BidTick.Bid"] == bar["OpenLevel"] and row["ClosePoint.BidTick.Bid"] == bar["CloseLevel"]
        assert row["ClosePoint.AskTick.Ask"] - row["ClosePoint.AskTick.Bid"] == pytest.approx(tape.Asks[close] - tape.Bids[close])
        assert row["HighPoint.BidTick.Bid"] == tape.Bids[opening:close + 1].max() and row["LowPoint.AskTick.Ask"] == tape.Asks[opening:close + 1].min()
        assert bar["Volume"] == close - opening + 1 and bar["Known"] == close and bar["Timestamp"] == tape.Stamps[opening]

def test_a_bar_of_time_or_ticks_is_known_at_the_first_tick_after_it():
    """Every bar but a brick is known only when the next one starts."""
    tape = _week_()
    for uid in ("T10", "H1"):
        bars = tape.bars(TimeframeAPI(UID=uid))
        assert bars["Known"].to_list() == bars["Open"].to_list()[1:] + [tape.Stamps.size]

def test_a_brick_without_a_pip_size_is_refused():
    """Renko needs the pip size, since its box is a number of pips."""
    with pytest.raises(ValueError, match="Timeframe R10: Refused · No Pip Size"): _walk_().bars(TimeframeAPI(UID="R10"))