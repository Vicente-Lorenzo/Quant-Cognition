"""Tests of `BuilderAPI`: bars built from ticks as they come are the ones the tape cuts, told at the same ticks."""
import pytest

from dataclasses import replace
from datetime import datetime, timedelta

from Library.Database.Dataframe import np
from Library.Market.Bars import BarsAPI
from Library.Market.Builder import BuilderAPI
from Library.Market.Tape import TapeAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime

def _walk_(*days: tuple, seed: int = 7) -> TapeAPI:
    """Builds a random tape whose bid now and then jumps by several pips, bound to a wider window.

    Args:
        days: The `(first moment, last moment, ticks)` of each stretch, in order.
        seed: The seed of the walk.
    """
    random = np.random.default_rng(seed)
    stamps = np.concatenate([np.sort(random.choice(np.arange(datetime_to_epoch(start), datetime_to_epoch(stop)), count, replace=False)) for start, stop, count in days])
    points = 110_000 + (random.integers(-6, 7, stamps.size) + np.where(random.random(stamps.size) < 0.01, random.integers(-400, 401, stamps.size), 0)).cumsum()
    bounds = datetime_to_epoch(days[0][0] - timedelta(days=100)), datetime_to_epoch(days[-1][1] + timedelta(days=60))
    return TapeAPI(Security=1, Stamps=stamps, Asks=(points + random.integers(1, 9, stamps.size)) / 100_000, Bids=points / 100_000, Volumes=random.integers(1, 3, stamps.size).astype(float), Bounds=bounds)

def _spring_() -> TapeAPI:
    """Builds a tape from a Thursday to a Wednesday over the weekend on which New York's clocks go forward, with ticks through the change itself."""
    return _walk_((datetime(2024, 3, 7, 15), datetime(2024, 3, 8, 22), 800), (datetime(2024, 3, 10, 5), datetime(2024, 3, 10, 9), 200), (datetime(2024, 3, 10, 21), datetime(2024, 3, 13, 9), 1200))

def _autumn_() -> TapeAPI:
    """Builds a tape over the weekend on which New York's clocks go back, with ticks through the hour that repeats, into the next month's bar."""
    return _walk_((datetime(2024, 10, 30, 15), datetime(2024, 11, 1, 21), 800), (datetime(2024, 11, 3, 4), datetime(2024, 11, 3, 8), 200), (datetime(2024, 11, 3, 22), datetime(2024, 11, 6, 3), 1200), seed=8)

def _facts_(bar) -> tuple:
    """Gives everything a bar holds, for a comparison.

    Args:
        bar: The bar.
    """
    def told(tick) -> tuple:
        """Gives the numbers of one tick."""
        rates = tick.AskBaseConversion, tick.BidBaseConversion, tick.AskQuoteConversion, tick.BidQuoteConversion
        return tick.Timestamp.DateTime, tick.Ask.Price, tick.Bid.Price, tick.Volume, *(rate.Price for rate in rates)
    points = bar.GapPoint, bar.OpenPoint, bar.HighPoint, bar.LowPoint, bar.ClosePoint
    return bar.Timestamp.DateTime, bar.Timeframe.UID, bar.Security.UID, bar.Volume, *(told(tick) for point in points for tick in (point.AskTick, point.MidTick, point.BidTick))

def _expected_(tape: TapeAPI, timeframe: TimeframeAPI) -> tuple[dict, dict]:
    """Cuts the bars of a whole tape and gives what is told at each tick.

    Args:
        tape: The tape.
        timeframe: The timeframe.

    Returns:
        The closed bars by the tick that makes them known, and the opened ones by their first tick, less those that open and close at once.
    """
    frame = tape.bars(timeframe, pip=0.0001)
    table = BarsAPI.cut(tape, frame, SecurityAPI(UID=1), timeframe, None, (tape, True))
    everything = BarsAPI.cut(tape, tape.bars(TimeframeAPI(UID="T1")), SecurityAPI(UID=1), timeframe, None, (tape, True))
    closed, opened = {}, {}
    for row, (first, known) in enumerate(zip(frame["Open"].to_list(), frame["Known"].to_list())):
        if known < tape.Stamps.size: closed.setdefault(known, []).append(_facts_(table[row]))
        if first < known: opened[first] = [_facts_(table.opening(row, everything[first].OpenPoint.BidTick))]
    return closed, opened

def _told_(builder: BuilderAPI, ticks: list, start: int = 0) -> tuple[dict, dict]:
    """Feeds ticks to a builder and gives what it tells at each.

    Args:
        builder: The builder.
        ticks: The ticks.
        start: The place of the first one in the whole tape.
    """
    closed, opened = {}, {}
    for place, tick in enumerate(ticks, start):
        done, begun = builder.add(tick)
        if done: closed[place] = [_facts_(bar) for bar in done]
        if begun: opened[place] = [_facts_(bar) for bar in begun]
    return closed, opened

@pytest.mark.parametrize("season", [_spring_, _autumn_])
@pytest.mark.parametrize("uid", ["T1", "T10", "T137", "R1", "R5", "R20", "M7", "M90", "H1", "H4", "D1", "D2", "D3", "W1", "MN1"])
def test_a_builder_tells_the_bars_the_tape_cuts_at_the_same_ticks(uid, season):
    """Every kind of bar is the tape's, in all its ticks and rates, over a weekend and a change of the clocks."""
    tape, timeframe = season(), TimeframeAPI(UID=uid)
    closed, opened = _expected_(tape, timeframe)
    done, begun = _told_(BuilderAPI(SecurityAPI(UID=1), timeframe, 0.0001), BuilderAPI.ticks(tape, None, (tape, True)))
    assert done == closed and sum(map(len, closed.values())) >= (0 if uid in ("W1", "MN1") else 1)
    # The tape leaves out the brick being drawn, which the builder has already told open
    assert {place: bars for place, bars in begun.items() if place in opened} == opened and len(begun) - len(opened) in ((0, 1, 2) if timeframe.IsRenko else (0,))

@pytest.mark.parametrize("uid", ["T10", "T137", "R5", "R20", "M7", "M90", "D2", "W1"])
def test_a_builder_goes_on_from_the_stored_bars_at_any_tick(uid, monkeypatch):
    """Whatever tick the stored tape ends at, the bars after it are those of the whole tape: none twice, none missing and none cut short."""
    tape, timeframe = _spring_(), TimeframeAPI(UID=uid)
    closed, _ = _expected_(tape, timeframe)
    ticks = BuilderAPI.ticks(tape, None, (tape, True))
    monkeypatch.setattr(TapeAPI, "first", classmethod(lambda cls, db, security: epoch_to_datetime(int(tape.Stamps[0]))))
    for cut in np.random.default_rng(3).integers(600, tape.Stamps.size - 1, 5).tolist():
        moment = epoch_to_datetime(int(tape.Stamps[cut]))
        known = replace(tape.slice(0, cut - 1), Bounds=tape.Bounds)
        history, bars = TapeAPI.before(None, 1, timeframe, moment, 2, shelf=known, pip=0.0001)
        builder = BuilderAPI(SecurityAPI(UID=1), timeframe, 0.0001)
        builder.resume(history, bars, None, (tape, True))
        # The history of a bar of time ends where the bar being built starts, whose ticks so far follow
        since = int(np.searchsorted(tape.Stamps, history.Bounds[1], side="right"))
        assert not any(builder.add(tick)[0] for tick in ticks[since:cut])
        done, _ = _told_(builder, ticks[cut:], cut)
        # A bar already complete is in the history, though the tick that would tell it had not come
        full = {_facts_(bar) for bar in BarsAPI.cut(history, bars, SecurityAPI(UID=1), timeframe, None, (tape, True))}
        assert done == {place: kept for place, group in closed.items() if place >= cut and (kept := [bar for bar in group if bar not in full])}

def test_a_builder_without_a_history_draws_no_brick_it_cannot_know():
    """Started from its first tick alone, a builder leaves out the bricks that depend on what came before, as the tape does."""
    tape, timeframe = _spring_(), TimeframeAPI(UID="R5")
    whole, _ = _expected_(tape, timeframe)
    ticks = BuilderAPI.ticks(tape, None, (tape, True))
    for start in (1, 500, 1233):
        done, _ = _told_(BuilderAPI(SecurityAPI(UID=1), timeframe, 0.0001), ticks[start:], start)
        later, _ = _expected_(tape.slice(start, tape.Stamps.size - 1), timeframe)
        # Only the gap of the first brick told may differ, since the tick before the start is not known
        assert [place - start for place in done] == list(later) and list(done.values())[1:] == [whole[place] for place in done][1:]

def test_a_builder_of_bricks_needs_a_pip_size():
    """A box is a number of pips, so without a pip size the builder is refused."""
    with pytest.raises(ValueError, match="No Pip Size"): BuilderAPI(SecurityAPI(UID=1), TimeframeAPI(UID="R5"))