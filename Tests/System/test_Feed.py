"""Tests of `FeedAPI`: a live market whose history comes from the stored ticks goes on with the bars of the tape, none missed and none told from its middle."""
import pytest

from datetime import datetime, timedelta

from Library.Database.Dataframe import np
from Library.Market.Bars import BarsAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Tape import TapeAPI
from Library.System import Feed
from Library.System.Feed import FeedAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime

RATES = (1.0, 1.0, 0.9, 0.8)
MOMENT = datetime(2024, 5, 14, 13, 7, 23)

class _StoreAPI_:
    """The stored ticks of one security, which reach only so far."""

    def __init__(self, monkeypatch) -> None:
        """Puts a random tape of four days in the place of the database.

        Args:
            monkeypatch: The fixture that puts it there.
        """
        random, start = np.random.default_rng(3), datetime(2024, 5, 13)
        stamps = np.sort(random.choice(np.arange(datetime_to_epoch(start), datetime_to_epoch(start + timedelta(days=4))), 40_000, replace=False))
        points = 110_000 + random.integers(-6, 7, stamps.size).cumsum()
        bounds = datetime_to_epoch(start - timedelta(days=60)), datetime_to_epoch(start + timedelta(days=60))
        self.Tape = TapeAPI(Security=1, Stamps=stamps, Asks=(points + random.integers(1, 9, stamps.size)) / 100_000, Bids=points / 100_000, Volumes=random.integers(1, 3, stamps.size).astype(float), Bounds=bounds)
        self.Reach, self.Time, self.Reads = datetime.max, 0.0, 0
        monkeypatch.setattr(TapeAPI, "gather", classmethod(lambda cls, db, windows, *args, **kwargs: {security: self._read_(*window) for security, window in windows.items()}))
        monkeypatch.setattr(DownloadAPI, "through", classmethod(lambda cls, db, security: min(self.Reach, epoch_to_datetime(bounds[1]))))
        monkeypatch.setattr(TapeAPI, "first", staticmethod(lambda db, security: epoch_to_datetime(int(stamps[0]))))
        monkeypatch.setattr(Feed.time, "monotonic", lambda: self.Time)
        monkeypatch.setattr(Feed.time, "sleep", self.wait)

    def _read_(self, start: datetime, stop: datetime) -> TapeAPI:
        """Gives a window of the ticks stored so far."""
        self.Reads += 1
        held = self.Tape.cut(datetime_to_epoch(start), datetime_to_epoch(min(stop, max(self.Reach, start))))
        return TapeAPI(Security=1, Stamps=held.Stamps, Asks=held.Asks, Bids=held.Bids, Volumes=held.Volumes, Bounds=(datetime_to_epoch(start), datetime_to_epoch(stop)))

    def wait(self, seconds: float) -> None:
        """Lets time pass, and the stored ticks with it."""
        self.Time += seconds
        if self.Reach < datetime.max: self.Reach += timedelta(seconds=seconds)

    def ticks(self, start: datetime, stop: datetime = datetime(2024, 5, 17)) -> list[tuple]:
        """Gives the ticks of a window as they travel on the wire."""
        held = self.Tape.cut(datetime_to_epoch(start), datetime_to_epoch(stop))
        return [(stamp, ask, bid, *RATES, volume) for stamp, ask, bid, volume in zip(held.Stamps.tolist(), held.Asks.tolist(), held.Bids.tolist(), held.Volumes.tolist())]

    def feed(self, timeframe: str, built: bool, moment: datetime = MOMENT, count: int = 5) -> tuple[FeedAPI, list]:
        """Starts a market at a moment and gives it with the opens of its history."""
        period = TimeframeAPI(UID=timeframe)
        feed = FeedAPI(None, SecurityAPI(UID=1), period, built, 0.0001)
        tape, bars = TapeAPI.before(None, 1, period, moment, count, pip=0.0001)
        feed.resume(tape, bars)
        return feed, bars["Timestamp"].to_list()

    def expected(self, timeframe: str, after: int, until: int) -> dict:
        """Cuts the whole tape and gives the bars that open after one and are complete by a moment, by their open and order."""
        period = TimeframeAPI(UID=timeframe)
        frame = self.Tape.bars(period, pip=0.0001)
        table = BarsAPI.cut(self.Tape, frame, SecurityAPI(UID=1), period, None, None)
        done = self.Tape.settled(frame, period, epoch_to_datetime(until + 1)).to_list()
        return [_facts_(table[row]) for row in range(frame.height) if done[row] and frame["Timestamp"][row] > after]

def _facts_(bar) -> tuple:
    """Gives the open, the volume and the prices of a bar at each of its points, for a comparison."""
    points = bar.GapPoint, bar.OpenPoint, bar.HighPoint, bar.LowPoint, bar.ClosePoint
    return bar.Timestamp.DateTime, bar.Volume, *((tick.Timestamp.DateTime, tick.Ask.Price, tick.Bid.Price) for point in points for tick in (point.AskTick, point.MidTick, point.BidTick))

@pytest.fixture
def store(monkeypatch) -> _StoreAPI_:
    """The stored ticks."""
    return _StoreAPI_(monkeypatch)

@pytest.mark.parametrize("timeframe", ["M1", "M7", "M90", "D1", "T100", "R5"])
def test_a_built_market_goes_on_from_its_history(store, timeframe):
    """The ticks between the history and the first live one are read when that one comes, so the bars are those of the whole tape; only the last open is told."""
    feed, history = store.feed(timeframe, True)
    live = store.ticks(MOMENT + timedelta(seconds=95))
    closed, opened = feed.take(live[0])
    assert feed.Joined and len(opened) <= 1
    for tick in live[1:9000]: closed += feed.take(tick)[0]
    assert [_facts_(bar) for bar in closed] == store.expected(timeframe, history[-1], live[8999][0])

def test_live_ticks_wait_for_the_stored_ones(store):
    """The tape runs a little behind the platform: the live ticks wait for it, it is asked now and then, and the bars come out the same."""
    feed, history = store.feed("M1", True)
    store.Reach = MOMENT + timedelta(seconds=1)
    live = store.ticks(MOMENT + timedelta(seconds=2))
    reads, told = store.Reads, []
    for tick in live[:3]: told += feed.take(tick)[0]
    assert told == [] and not feed.Joined and store.Reads == reads + 1
    store.wait(150.0 - 124.0)
    for tick in live[3:2000]: told += feed.take(tick)[0]
    assert feed.Joined and [_facts_(bar) for bar in told] == store.expected("M1", history[-1], live[1999][0])

def test_a_tape_that_stands_still_stops_the_run(store):
    """Without the ticks between the history and the present the bars would be wrong, so the run stops and says so."""
    feed, _ = store.feed("M1", True)
    store.Reach = MOMENT
    live = store.ticks(MOMENT + timedelta(minutes=5))
    feed.take(live[0])
    store.Time += 31.0
    with pytest.raises(RuntimeError, match="Market Feed: Failed · M1 · The stored ticks stop short of 2024-05-14 13:12"): feed.take(live[1])

def test_the_first_live_tick_is_recognized_when_the_clocks_differ(store):
    """The platform may stamp a tick a little later than the tape does, and a bar of ticks must not count it twice."""
    feed, history = store.feed("T100", True)
    live = store.ticks(MOMENT + timedelta(seconds=95))
    shifted, closed = [(tick[0] + 40, *tick[1:]) for tick in live[:2000]], []
    for tick in shifted: closed += feed.take(tick)[0]
    told = store.expected("T100", history[-1], live[1999][0])
    assert [bar.ClosePoint.Ask.Price for bar in closed] == [facts[-3][1] for facts in told] and [bar.Volume for bar in closed] == [facts[1] for facts in told]

def _seen_(store, timeframe: str, start: datetime, label: datetime, stop: datetime) -> tuple[int, list, float]:
    """Gives a bar as the platform tells it when it is seen from a moment on: its open, its nine ticks and its volume."""
    ticks = store.ticks(max(start, label), stop - timedelta(milliseconds=1))
    gap = ticks[0] if start > label else store.ticks(label - timedelta(hours=1), label - timedelta(milliseconds=1))[-1]
    middle = lambda tick: tick[1] + tick[2]
    nine = [gap, ticks[0], max(ticks, key=lambda tick: tick[1]), max(ticks, key=lambda tick: tick[2]), max(ticks, key=middle), min(ticks, key=lambda tick: tick[1]), min(ticks, key=lambda tick: tick[2]), min(ticks, key=middle), ticks[-1]]
    return datetime_to_epoch(label), nine, sum(tick[-1] for tick in store.ticks(label, stop - timedelta(milliseconds=1)))

@pytest.mark.parametrize("timeframe, seen, label, stop", [("H1", MOMENT + timedelta(seconds=2), datetime(2024, 5, 14, 13), datetime(2024, 5, 14, 14)),
                                                          ("M1", MOMENT + timedelta(seconds=150), datetime(2024, 5, 14, 13, 9), datetime(2024, 5, 14, 13, 10)),
                                                          ("H1", datetime(2024, 5, 14, 12, 59), datetime(2024, 5, 14, 14), datetime(2024, 5, 14, 15))])
def test_the_first_bar_of_the_platform_is_completed(store, timeframe, seen, label, stop):
    """A bar the platform saw from its middle gets its gap, its open and its extremes from the tape, and the bars missed before it are told with it."""
    feed, history = store.feed(timeframe, False)
    told = feed.complete(*_seen_(store, timeframe, seen, label, stop))
    assert feed.Joined and [_facts_(bar) for bar in told] == store.expected(timeframe, history[-1], datetime_to_epoch(stop))

def test_a_bar_the_history_holds_is_not_told_again(store):
    """A bar that closes right at the start is already in the history."""
    feed, history = store.feed("H1", False, datetime(2024, 5, 14, 14))
    assert feed.complete(*_seen_(store, "H1", MOMENT, datetime(2024, 5, 14, 13), datetime(2024, 5, 14, 14))) == [] and not feed.Joined
    told = feed.complete(*_seen_(store, "H1", MOMENT, datetime(2024, 5, 14, 14), datetime(2024, 5, 14, 15)))
    assert [_facts_(bar) for bar in told] == store.expected("H1", history[-1], datetime_to_epoch(datetime(2024, 5, 14, 15)))

def test_a_bar_told_before_the_tape_holds_its_start_waits_for_it(store):
    """The platform can close a bar a moment before the tape holds the tick it was first seen at."""
    feed, history = store.feed("M1", False)
    store.Reach = MOMENT
    told = feed.complete(*_seen_(store, "M1", MOMENT + timedelta(seconds=20), datetime(2024, 5, 14, 13, 7), datetime(2024, 5, 14, 13, 8)))
    assert store.Time >= 20.0 and [_facts_(bar) for bar in told] == store.expected("M1", history[-1], datetime_to_epoch(datetime(2024, 5, 14, 13, 8)))

@pytest.mark.parametrize("behind", [False, True], ids=["stored", "behind"])
def test_a_market_that_starts_between_two_distant_ticks_joins_its_history(store, behind):
    """The platform stamps the quote it starts with at the moment of the start, though it is older: the tape has no tick there, and only has to have passed it."""
    first = int(np.searchsorted(store.Tape.Stamps, datetime_to_epoch(MOMENT)))
    place = next(place for place in range(first, first + 500) if store.Tape.Stamps[place + 1] - store.Tape.Stamps[place] > 9000 and store.Tape.Stamps[place + 1] // 60000 == store.Tape.Stamps[place] // 60000)
    start = epoch_to_datetime(int(store.Tape.Stamps[place]) + 4000)
    label = start.replace(second=0, microsecond=0)
    feed, history = store.feed("M1", False, start)
    quote = datetime_to_epoch(start), *store.ticks(start - timedelta(hours=1), start)[-1][1:]
    ticks = [quote, *store.ticks(start, label + timedelta(seconds=59, milliseconds=999))]
    middle = lambda tick: tick[1] + tick[2]
    nine = [quote, quote, max(ticks, key=lambda tick: tick[1]), max(ticks, key=lambda tick: tick[2]), max(ticks, key=middle), min(ticks, key=lambda tick: tick[1]), min(ticks, key=lambda tick: tick[2]), min(ticks, key=middle), ticks[-1]]
    if behind: store.Reach = start
    told = feed.complete(datetime_to_epoch(label), nine, sum(tick[-1] for tick in store.ticks(label, label + timedelta(seconds=59, milliseconds=999))))
    assert store.Time < 3.0 and [_facts_(bar) for bar in told] == store.expected("M1", history[-1], datetime_to_epoch(label + timedelta(minutes=1)))

def test_the_ticks_read_carry_the_rates_of_the_first_live_one(store):
    """The stored ticks have no rates to the account's currency, so those of the first live tick stand in."""
    feed, _ = store.feed("M1", True)
    closed, _ = feed.take(store.ticks(MOMENT + timedelta(seconds=200))[0])
    assert closed and all((tick.AskBaseConversion.Price, tick.BidBaseConversion.Price, tick.AskQuoteConversion.Price, tick.BidQuoteConversion.Price) == RATES for bar in closed for tick in (bar.OpenPoint.AskTick, bar.ClosePoint.BidTick))