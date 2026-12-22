"""Tests for `ClockAPI`: the moments of a run made of the bars of all its timeframes, and the steps between them."""
from datetime import datetime

import pytest

from Library.Database.Dataframe import np, pl
from Library.Market.Clock import ClockAPI
from Library.Market.Tape import TapeAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch

START = datetime_to_epoch(datetime(2024, 3, 5, 9, 10))

def _tape_(moves: np.ndarray, every: int = 60_000) -> TapeAPI:
    """Build a tape that starts at midnight UTC and moves by whole points.

    Args:
        moves: The move of the bid at each tick, in points.
        every: The milliseconds between two ticks.

    Returns:
        The tape.
    """
    bids = np.round(1.1 + moves.cumsum() / 100_000, 5)
    stamps = datetime_to_epoch(datetime(2024, 3, 5)) + every * np.arange(moves.size, dtype=np.int64)
    return TapeAPI(Security=1, Stamps=stamps, Asks=np.round(bids + 0.0001, 5), Bids=bids, Volumes=np.ones(moves.size))

def _bars_(tape: TapeAPI, *timeframes: str) -> dict:
    """Build the bars of some timeframes from a tape.

    Args:
        tape: The tape.
        *timeframes: The timeframes, the run's own first.

    Returns:
        The bars by timeframe.
    """
    return {timeframe: tape.bars(TimeframeAPI(UID=timeframe), workers=2, pip=0.0001) for timeframe in timeframes}

@pytest.fixture(scope="module")
def tape() -> TapeAPI:
    """Build three days of minute ticks that wander.

    Returns:
        The tape.
    """
    return _tape_(np.random.default_rng(5).integers(-12, 13, 3 * 1440))

@pytest.mark.parametrize("timeframe", ["T10", "R5", "M30", "H1"])
def test_one_market_is_its_own_clock(tape, timeframe):
    """With one timeframe, a moment is when one of its bars is known, from the first bar that opens at the start or later.

    Args:
        tape: The tape.
        timeframe: The timeframe.
    """
    bars = _bars_(tape, timeframe)
    clock, frame = ClockAPI(tape, bars, START), bars[timeframe]
    first, known = int(np.searchsorted(frame["Timestamp"].to_numpy(), START)), frame["Known"].to_numpy()
    whole = known[first:][known[first:] < tape.Stamps.size]
    assert clock.Moments.tolist() == np.unique(tape.Stamps[whole]).tolist() and clock.Moments.size > 10
    assert clock.Revealed[timeframe].tolist() == [int((known <= tick).sum()) for tick in np.unique(whole)]
    assert clock.known(timeframe) == clock.Revealed[timeframe][0] > first

@pytest.mark.parametrize("timeframe", ["T10", "M30", "H1"])
def test_the_steps_of_one_market_are_its_bars(tape, timeframe):
    """Between two moments of one market of time or ticks lies exactly its next bar, the last unfinished one included.

    Args:
        tape: The tape.
        timeframe: The timeframe.
    """
    bars = _bars_(tape, timeframe)
    clock = ClockAPI(tape, bars, START)
    assert clock.steps(tape).equals(bars[timeframe].slice(clock.known(timeframe)))

def test_a_nested_mix_is_the_finest_markets_clock(tape):
    """Four-hour and daily bars beside hourly ones add no moment, and each is revealed with the hourly bar it ends with."""
    bars = _bars_(tape, "H1", "H4", "D1")
    alone, clock = ClockAPI(tape, {"H1": bars["H1"]}, START), ClockAPI(tape, bars, START)
    assert clock.Moments.tolist() == alone.Moments.tolist() and clock.steps(tape).equals(alone.steps(tape))
    ended = {timeframe: np.flatnonzero(np.diff(clock.Revealed[timeframe])) for timeframe in bars}
    assert set(ended["D1"]) < set(ended["H4"]) < set(ended["H1"]) and len(ended["D1"]) == 3

def test_bars_that_end_together_share_one_moment(tape):
    """Bars of 30 and of 45 minutes make one clock, and at every 90 minutes both are known at the same moment."""
    bars = _bars_(tape, "M30", "M45")
    clock = ClockAPI(tape, bars, START)
    ended = {timeframe: set(clock.Moments[1:][np.diff(clock.Revealed[timeframe]) > 0].tolist()) for timeframe in bars}
    together = ended["M30"] & ended["M45"]
    assert set(clock.Moments[1:].tolist()) == ended["M30"] | ended["M45"] and np.unique(clock.Moments).size == clock.Moments.size
    assert len(together) > 20 and set(np.diff(sorted(together)).tolist()) == {90 * 60_000}

def test_the_steps_of_a_mix_cover_every_tick_once_and_carry_the_runs_bars(tape):
    """The steps of a mix follow one another without a gap to the tape's end, with their own extremes and the open of the run's bar they lie in."""
    bars = _bars_(tape, "M30", "M45")
    clock = ClockAPI(tape, bars, START)
    steps, run = clock.steps(tape), bars["M30"]
    opens, closes = steps["Open"].to_numpy(), steps["Close"].to_numpy()
    assert steps.columns == run.columns and steps.schema == run.schema and steps.height == clock.Moments.size
    assert tape.Stamps[opens].tolist() == clock.Moments.tolist() and closes.tolist() == [*(opens[1:] - 1), tape.Stamps.size - 1]
    assert tape.Bids[steps["HighBid"].to_numpy()].tolist() == [tape.Bids[low:high + 1].max() for low, high in zip(opens, closes)]
    assert steps["Volume"].to_list() == (closes - opens + 1).tolist() and steps["Gap"].to_list() == (opens - 1).tolist()
    holding = np.searchsorted(run["Open"].to_numpy(), opens, side="right") - 1
    assert steps["Timestamp"].to_list() == run["Timestamp"].to_numpy()[holding].tolist() and steps["Timestamp"].n_unique() < steps.height

def test_the_steps_of_a_run_on_bricks_carry_the_moment_the_brick_began(tape):
    """A brick has no grid, so the steps of a run on bricks carry the moment the last one was completed, one for each."""
    bars = _bars_(tape, "R5", "H1")
    clock = ClockAPI(tape, bars, START)
    known = tape.Stamps[bars["R5"]["Known"].to_numpy()]
    began = [int(known[known <= moment].max()) for moment in clock.Moments]
    assert clock.steps(tape)["Timestamp"].to_list() == began and "OpenLevel" not in clock.steps(tape).columns

def test_a_gap_of_several_bricks_is_one_moment():
    """A price that jumps five boxes completes several bricks at one tick, and all of them are known at that one moment."""
    moves = np.zeros(600, dtype=np.int64)
    moves[560:] = 10
    moves[590] = 260
    tape = _tape_(moves)
    bars = _bars_(tape, "R5")
    clock = ClockAPI(tape, bars, START)
    jump = int(np.searchsorted(clock.Moments, tape.Stamps[590]))
    assert clock.Moments[jump] == tape.Stamps[590] and clock.Revealed["R5"][jump] - clock.Revealed["R5"][jump - 1] >= 5

def test_a_quiet_timeframe_makes_no_moment_and_its_bars_are_still_counted(tape):
    """Bars that no machine waits for add no moment; at each one, every one of them known by then is counted."""
    bars = _bars_(tape, "H1", "T10")
    alone, clock = ClockAPI(tape, {"H1": bars["H1"]}, START), ClockAPI(tape, bars, START, quiet={"T10"})
    assert clock.Moments.tolist() == alone.Moments.tolist() and clock.steps(tape).equals(alone.steps(tape))
    ticks = np.searchsorted(tape.Stamps, clock.Moments)
    assert clock.Revealed["T10"].tolist() == [int((bars["T10"]["Known"] <= tick).sum()) for tick in ticks]
    assert np.diff(clock.Revealed["T10"]).min() > 1

def test_a_window_without_a_whole_bar_has_no_moment(tape):
    """When no bar that opens at the start or later is known before the tape ends, there is no moment and every bar counts as known."""
    bars = _bars_(tape, "D1")
    clock = ClockAPI(tape, bars, int(tape.Stamps[-1]) - 3_600_000)
    assert not clock.Moments.size and not clock.steps(tape).height and clock.known("D1") == bars["D1"].height

def test_an_empty_tape_has_no_moment():
    """A tape without ticks gives a clock without moments."""
    tape = TapeAPI.empty(1)
    clock = ClockAPI(tape, _bars_(tape, "H1", "R5"), START)
    assert not clock.Moments.size and clock.steps(tape).height == 0 == clock.known("R5") and isinstance(clock.steps(tape), pl.DataFrame)