"""Tests of `BarsAPI`: a table of bars as plain numbers, whose bars and columns are built when asked for and equal the ones built in full."""
import pytest

from datetime import datetime

from Library.Database.Dataframe import np
from Library.Market.Bar import BarAPI
from Library.Market.Bars import BarsAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Typing import MISSING

def _tape_(seed: int = 4, size: int = 4000) -> TapeAPI:
    """Builds a tape of one tick every five seconds that wanders by a few points.

    Args:
        seed: The seed of the walk.
        size: The ticks.
    """
    random = np.random.default_rng(seed)
    bids = (110_000 + random.integers(-6, 7, size).cumsum()) / 100_000
    start = datetime_to_epoch(datetime(2024, 3, 5))
    return TapeAPI(Security=7, Stamps=start + 5000 * np.arange(size, dtype=np.int64), Asks=bids + random.integers(1, 9, size) / 100_000, Bids=bids, Volumes=random.integers(1, 5, size).astype(float), Bounds=(start - 86_400_000, start + 86_400_000))

def _cut_(uid: str, tape: TapeAPI, base, quote) -> tuple:
    """Cuts a tape into bars and gives them as a table and as the indexes they were cut at.

    Args:
        uid: The timeframe.
        tape: The tape.
        base: The conversion source of the base currency.
        quote: The conversion source of the quote currency.
    """
    timeframe = TimeframeAPI(UID=uid)
    indexes = tape.bars(timeframe, pip=0.0001)
    return BarsAPI.cut(tape, indexes, SecurityAPI(UID=7), timeframe, base, quote), indexes

@pytest.mark.parametrize("rated", [False, True])
@pytest.mark.parametrize("uid", ["T10", "R1", "M15"])
def test_a_bar_built_on_demand_equals_one_built_from_its_row(uid, rated):
    """For time, tick and Renko bars, with rates and without, a bar of the table has every field of the one built from its row, in the same order, the same marks and the same walk."""
    tape = _tape_()
    bars, _ = _cut_(uid, tape, *((None, (_tape_(9), True)) if rated else (MISSING, MISSING)))
    rows = bars.frame().to_dicts()
    assert len(bars) == len(rows) > 20
    for index in range(0, len(rows), 7):
        built, asked = BarAPI.row(rows[index], SecurityAPI(UID=7), TimeframeAPI(UID=uid)), bars[index]
        assert isinstance(asked, BarAPI) and asked.data(flatten=True) == built.data(flatten=True) and asked.marks() == built.marks() and asked.walk() == built.walk()
        assert (asked.HighPoint.AskTick is asked.HighPoint.BidTick) == (built.HighPoint.AskTick is built.HighPoint.BidTick) and asked.OpenPoint is asked.OpenPoint
    assert [bar.marks() for bar in bars][-1] == bars[-1].marks()

@pytest.mark.parametrize("uid", ["T10", "M15"])
def test_the_columns_are_the_ticks_the_bars_were_cut_at(uid):
    """Every column reads the tape at the indexes of the bars, whichever is asked for first."""
    tape = _tape_()
    bars, indexes = _cut_(uid, tape, None, MISSING)
    for point, side, source in (("Gap", "Bid", "Gap"), ("Open", "Ask", "Open"), ("High", "Ask", "HighAsk"), ("High", "Mid", "HighMid"), ("Low", "Bid", "LowBid"), ("Close", "Mid", "Close")):
        at, prefix = indexes[source].to_numpy(), f"{point}Point.{side}Tick"
        assert bars.column(f"{prefix}.Ask").to_list() == tape.Asks[at].tolist() and bars.column(f"{prefix}.Bid").to_list() == tape.Bids[at].tolist()
        assert bars.column(f"{prefix}.Volume").to_list() == tape.Volumes[at].tolist() and bars.column(f"{prefix}.UID").to_list() == ((7 << TickAPI.bits()) | tape.Stamps[at]).tolist()
        assert bars.column(f"{prefix}.AskBaseConversion").to_list() == [1.0] * len(bars) and bars.column(f"{prefix}.BidQuoteConversion").null_count() == len(bars)
    frame = bars.frame()
    assert frame.columns == bars.columns and all(frame[name].equals(bars.column(name)) for name in bars.columns)

def test_a_table_survives_the_trip_through_a_frame():
    """A table built from its own frame has the same columns, bars and marks, and a part of it is a table too."""
    bars, _ = _cut_("M15", _tape_(), None, (_tape_(9), False))
    again = BarsAPI.of(bars.frame(), SecurityAPI(UID=7), TimeframeAPI(UID="M15"))
    assert again.frame().equals(bars.frame()) and [bar.marks() for bar in again] == [bar.marks() for bar in bars]
    part = bars.slice(3, 9)
    assert len(part) == 6 and part.frame().equals(bars.frame()[3:9]) and part[0].marks() == bars[3].marks()
    with pytest.raises(IndexError): bars[len(bars)]

def test_marking_and_walking_a_bar_builds_no_tick(monkeypatch):
    """The plain numbers of a bar are read without building a single tick; reading a point builds that point's alone."""
    built, original = [], TickAPI.__post_init__
    monkeypatch.setattr(TickAPI, "__post_init__", lambda self, *args: built.append(1) or original(self, *args))
    bars, _ = _cut_("M15", _tape_(), None, MISSING)
    marks = [bar.marks() for bar in bars]
    assert len(marks) == len(bars) and built == []
    assert bars[4].ClosePoint.Bid.Price == marks[4].Bid and len(built) == 1

def test_a_table_costs_less_than_a_kilobyte_a_bar_and_lets_its_tape_go():
    """The numbers of a bar take less than 1 KB, conversions included, and none of them belongs to the tape."""
    tape = _tape_()
    bars, _ = _cut_("T10", tape, (_tape_(8), False), (_tape_(9), True))
    arrays = [array for value in vars(bars).values() for array in (value if isinstance(value, tuple) else (value,)) if isinstance(array, np.ndarray)]
    assert len(arrays) == 10 and sum(array.nbytes for array in arrays) / len(bars) < 1000
    assert not any(np.shares_memory(array, column) for array in arrays for column in (tape.Stamps, tape.Asks, tape.Bids, tape.Volumes))

def test_a_table_without_bars_is_empty():
    """A window without a bar gives an empty table with every column."""
    bars, _ = _cut_("M15", _tape_(), None, None)
    empty = bars.slice(0, 0)
    assert not empty and list(empty) == [] and empty.frame().columns == bars.columns and empty.frame().height == 0