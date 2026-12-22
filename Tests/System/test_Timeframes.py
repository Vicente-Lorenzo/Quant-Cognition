"""Tests for multi-timeframe backtests over recorded EURUSD data: per-market close order, settling, the daily close, indicator market resolution and mixes of any bars.

These tests need the `Quant` tape and skip when it is unavailable.
"""
from collections import defaultdict
from datetime import datetime

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Protocol.Action import AskAboveTargetActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Strategy import StrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

MARKETS = {"Signal": "H1", "Four": "H4", "Daily": "D1"}

class _Recorder_(StrategyAPI):
    """Strategy that records every bar closed on each of its markets and the filters of its daily indicator."""

    def __init__(self, *args, **kwargs) -> None:
        """Create the strategy with empty records.

        Args:
            *args: Positional arguments of the strategy.
            **kwargs: Keyword arguments of the strategy.
        """
        super().__init__(*args, **kwargs)
        self.Seen, self.Filters = [], []

    def risk_management(self) -> None:
        """Declare no risk management.

        Returns:
            `None`.
        """
        return None

    def signal_management(self):
        """Build the signal machine that records every closed bar and ends on shutdown.

        Returns:
            The machine.
        """
        machine = self.machine("Signal Management")
        watching, termination = machine.state(name="Watching"), machine.state(name="Termination", end=True)
        watching.on(event=UpdateID.BarClosed, action=self._record_)
        watching.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

    def _record_(self, update) -> None:
        """Record the closing market, its bar, the last bar of every market and the daily trend's filters.

        Args:
            update: Bar-closed update.
        """
        self.Seen.append((update.Market.Name, update.Bar, {name: getattr(update.Market, name).Bar for name in self.Markets}))
        trend = update.Technical.Daily.Trend
        self.Filters.append((trend.filter_buy(), trend.filter_buy(update.Market.Daily), trend.signal_sell(), trend.signal_sell(update.Market.Daily)))

class _Averager_(StrategyAPI):
    """Strategy that records the hourly average at every hourly close."""

    def __init__(self, *args, **kwargs) -> None:
        """Create the strategy with no value recorded.

        Args:
            *args: Positional arguments of the strategy.
            **kwargs: Keyword arguments of the strategy.
        """
        super().__init__(*args, **kwargs)
        self.Values = []

    def risk_management(self) -> None:
        """Declare no risk management."""
        return None

    def signal_management(self):
        """Build the signal machine that records the average and ends on shutdown.

        Returns:
            The machine.
        """
        machine = self.machine("Signal Management")
        watching, termination = machine.state(name="Watching"), machine.state(name="Termination", end=True)
        watching.on(event=UpdateID.BarClosed, market="Signal", action=lambda update: self.Values.append((update.Bar.Timestamp.DateTime, update.Technical.Signal.Trend.Result.last(0))))
        watching.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

class _Watcher_(StrategyAPI):
    """Strategy that records every closed bar of every market, with the last bar of each market at that moment."""

    def __init__(self, *args, **kwargs) -> None:
        """Create the strategy with nothing recorded.

        Args:
            *args: Positional arguments of the strategy.
            **kwargs: Keyword arguments of the strategy.
        """
        super().__init__(*args, **kwargs)
        self.Seen = []

    def risk_management(self) -> None:
        """Declare no risk management."""
        return None

    def signal_management(self):
        """Build the signal machine that records every closed bar and ends on shutdown.

        Returns:
            The machine.
        """
        machine = self.machine("Signal Management")
        watching, termination = machine.state(name="Watching"), machine.state(name="Termination", end=True)
        self._listen_(watching)
        watching.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

    def _listen_(self, state) -> None:
        """Wait for the bars of every market.

        Args:
            state: The state that waits.
        """
        state.on(event=UpdateID.BarClosed, action=self._record_)

    def _record_(self, update) -> None:
        """Record the closing market, its bar and, for every market, its last bar and the last close its table shows.

        Args:
            update: Bar-closed update.
        """
        last = {name: getattr(update.Market, name) for name in self.Markets}
        self.Seen.append((update.Market.Name, update.Bar, {name: (market.Bar, market.ClosePoints.BidTick.Bid.last()) for name, market in last.items()}))

class _Reader_(_Watcher_):
    """Strategy that decides on the bars of `Signal` only and reads the other markets."""

    def _listen_(self, state) -> None:
        """Wait for the bars of `Signal`.

        Args:
            state: The state that waits.
        """
        state.on(event=UpdateID.BarClosed, market="Signal", action=self._record_)

class _Sentry_(_Reader_):
    """Strategy that sets a price target a little above each hourly close and records the minute market when the price gets there."""

    def __init__(self, *args, **kwargs) -> None:
        """Create the strategy with no target reached.

        Args:
            *args: Positional arguments of the strategy.
            **kwargs: Keyword arguments of the strategy.
        """
        super().__init__(*args, **kwargs)
        self.Reached = []

    def _listen_(self, state) -> None:
        """Wait for the bars of `Signal` and for the target.

        Args:
            state: The state that waits.
        """
        state.on(event=UpdateID.BarClosed, market="Signal", action=lambda update: [AskAboveTargetActionAPI(Ask=update.Bar.ClosePoint.Ask.Price + 0.0002)])
        state.on(event=UpdateID.AskAboveTarget, action=self._reach_)

    def _reach_(self, update) -> None:
        """Record the moment of the target, the last minute bar and the last close the minute table shows.

        Args:
            update: Target update.
        """
        fast = update.Market.Fast
        self.Reached.append((update.Tick.Timestamp.DateTime, fast.Bar, fast.ClosePoints.BidTick.Bid.last()))

def _run_(strategy: type, security: SecurityAPI, markets: dict, start: str, stop: str) -> BacktestingAPI:
    """Backtest a recording strategy on some markets, on the timeframe of the first.

    Args:
        strategy: The strategy.
        security: The security.
        markets: The timeframe of each market.
        start: The start.
        stop: The stop.

    Returns:
        The system, run.
    """
    with PostgresDatabaseAPI(database="Quant") as db: timeframe = TimeframeAPI(UID=next(iter(markets.values())), db=db, autoload=True)
    system = BacktestingAPI(strategy=strategy, security=security, timeframe=timeframe, resolution=MISSING, parameters=Parameter({"MarketManagement": markets}, "."), start=start, stop=stop,
                            account=("USD", 10000.0, 30.0, None), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING),
                            report=False, export=False)
    with system: system.run()
    return system

def _close_(bar):
    """Read the closing moment of a bar.

    Args:
        bar: Bar to read.

    Returns:
        The timestamp of the bar's closing bid tick.
    """
    return bar.ClosePoint.BidTick.Timestamp.DateTime

@pytest.fixture(scope="module")
def recorded():
    """Backtest two weeks of EURUSD hourly, four-hour and daily markets once per module.

    Returns:
        The recorded bars, the security and the recorded filters.

    Raises:
        Skipped: When the database or the EURUSD tape is unavailable.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            security = SecurityAPI(Provider="Spotware", Ticker="EURUSD", db=db, autoload=True)
            timeframe = TimeframeAPI(UID="H1", db=db, autoload=True)
            if TapeAPI.first(db, security.UID) is None: pytest.skip("No EURUSD tape")
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")
    system = BacktestingAPI(strategy=_Recorder_, security=security, timeframe=timeframe, resolution=MISSING, parameters=Parameter({"MarketManagement": MARKETS, "TechnicalManagement": {"Daily": {"Trend": ["SMA", 3]}}}, "test.yml"),
                            start="2024-03-03", stop="2024-03-16", account=("USD", 10000.0, 30.0, None), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False)
    with system: system.run()
    return system.strategy.Seen, security, system.strategy.Filters

def test_every_market_closes_on_its_own_clock(recorded):
    """Each market closes bars on its own clock: the counts of daily, four-hour and hourly bars keep their ratios."""
    seen = recorded[0]
    counts = defaultdict(int)
    for name, _, _ in seen: counts[name] += 1
    assert counts["Daily"] in (9, 10) and 5 * counts["Daily"] <= counts["Four"] <= 6 * counts["Daily"] + 6 and 20 * counts["Daily"] <= counts["Signal"]

def test_no_handler_ever_sees_a_bar_that_closes_after_its_event(recorded):
    """No handler sees a bar of another market that closes after the bar that raised the event."""
    seen = recorded[0]
    for _, bar, others in seen:
        assert all(other is None or _close_(other) <= _close_(bar) for other in others.values())

def test_bars_closing_together_are_all_settled_before_any_handler_and_decided_in_declaration_order(recorded):
    """When three markets close together, all are settled before any handler runs and handlers run in declaration order."""
    seen = recorded[0]
    instants = defaultdict(list)
    for name, bar, others in seen: instants[_close_(bar)].append((name, others))
    shared = [events for events in instants.values() if len(events) == 3]
    assert len(shared) >= 9
    for events in shared:
        assert [name for name, _ in events] == list(MARKETS)
        assert all(_close_(others[name]) == _close_(events[0][1]["Signal"]) for _, others in events for name in MARKETS)

def test_a_daily_bar_closes_at_17_new_york_with_an_hourly_bar(recorded):
    """A daily bar closes with an hourly bar, at 17:00 New York time."""
    seen = recorded[0]
    hourly = {_close_(bar) for name, bar, _ in seen if name == "Signal"}
    assert all(_close_(bar) in hourly for name, bar, _ in seen if name == "Daily")
    assert all(bar.Timestamp.DateTime.hour in (21, 22) for name, bar, _ in seen if name == "Daily")

def test_a_context_market_delivers_exactly_the_bars_a_run_on_its_own_timeframe_builds(recorded):
    """The daily bars of a context market equal the bars built from the tape on that timeframe."""
    seen, security = recorded[:2]
    with PostgresDatabaseAPI(database="Quant") as db:
        tape, bars = TapeAPI.span(db, security.UID, TimeframeAPI(UID="D1"), *(min(_close_(bar) for _, bar, _ in seen), max(_close_(bar) for _, bar, _ in seen)))
    labels = {int(label): (int(close), int(high)) for label, close, high in zip(bars["Timestamp"], bars["Close"], bars["HighBid"])}
    daily = [bar for name, bar, _ in seen if name == "Daily"]
    for bar in daily:
        close, high = labels[datetime_to_epoch(bar.Timestamp.DateTime)]
        assert bar.ClosePoint.Bid.Price == tape.Bids[close] and bar.HighPoint.Bid.Price == tape.Bids[high]

def test_an_indicator_reads_its_own_market_without_being_told(recorded):
    """An indicator filter and signal read its own market when none is given and agree with an explicit one."""
    filters = recorded[2]
    assert filters and all(bare == told and bare_cross == told_cross for bare, told, bare_cross, told_cross in filters)
    assert any(bare for bare, _, _, _ in filters) and not all(bare for bare, _, _, _ in filters)

def test_a_bigger_timeframe_beside_a_run_leaves_its_warm_up_as_it_is(recorded):
    """An hourly average starts from the same bars whether or not a daily market is read beside it."""
    values = []
    with PostgresDatabaseAPI(database="Quant") as db: timeframe = TimeframeAPI(UID="H1", db=db, autoload=True)
    for markets in ({"Signal": "H1"}, {"Signal": "H1", "Daily": "D1"}):
        system = BacktestingAPI(strategy=_Averager_, security=recorded[1], timeframe=timeframe, resolution=MISSING, parameters=Parameter({"MarketManagement": markets, "TechnicalManagement": {"Signal": {"Trend": ["SMA", 20]}}}, "test.yml"),
                                start="2024-03-06 09:00:00", stop="2024-03-07", account=("USD", 10000.0, 30.0, None), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                                swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False)
        with system: system.run()
        values.append(system.strategy.Values)
    assert len(values[0]) > 5 and values[0] == values[1]

def test_bars_that_end_together_give_one_decision(recorded):
    """Bars of 30 and of 45 minutes run together; every 90 minutes both are in their markets before either is decided on."""
    seen = _run_(_Watcher_, recorded[1], {"Signal": "M30", "Slow": "M45"}, "2024-03-05 09:00:00", "2024-03-06 09:00:00").strategy.Seen
    closes = {name: [_close_(bar) for market, bar, _ in seen if market == name] for name in ("Signal", "Slow")}
    together = set(closes["Signal"]) & set(closes["Slow"])
    assert 45 <= len(closes["Signal"]) <= 48 and 29 <= len(closes["Slow"]) <= 32 and 14 <= len(together) <= 16
    for name, bar, last in seen:
        assert last[name][0] is bar and all(_close_(other) <= _close_(bar) for other, _ in last.values() if other is not None)
        if _close_(bar) in together: assert {_close_(other) for other, _ in last.values()} == {_close_(bar)}
    order = [name for name, bar, _ in seen if _close_(bar) in together]
    assert order == ["Signal", "Slow"] * len(together)

@pytest.mark.parametrize("markets", [{"Signal": "H1", "Brick": "R5", "Count": "T500"}, {"Brick": "R5", "Signal": "M15"}, {"Count": "T500", "Daily": "D1"}], ids=["hours first", "bricks first", "ticks first"])
def test_any_mix_of_bars_gives_each_market_its_own_bars(recorded, markets):
    """Bars of time, ticks and bricks run together in any order, and each market receives exactly the bars its timeframe builds, in order.

    Args:
        recorded: The recorded run, for its security.
        markets: The markets.
    """
    security = recorded[1]
    system = _run_(_Watcher_, security, markets, "2024-03-05 09:00:00", "2024-03-07 09:00:00")
    seen, first, last = system.strategy.Seen, int(system._dataset_.Clock.Moments[0]), datetime_to_epoch(datetime(2024, 3, 7, 9))
    moments = [_close_(bar) for _, bar, _ in seen]
    assert all(later >= sooner for sooner, later in zip(moments, moments[1:]))
    for name, timeframe in markets.items():
        got = [datetime_to_epoch(bar.Timestamp.DateTime) for market, bar, _ in seen if market == name]
        with PostgresDatabaseAPI(database="Quant") as db:
            tape, bars = TapeAPI.span(db, security.UID, TimeframeAPI(UID=timeframe), datetime(2024, 3, 5, 9), datetime(2024, 3, 7, 9), pip=security.Contract.PipSize)
        whole = bars.filter(bars["Known"] < tape.Stamps.size)
        # A market decides once on the bricks that one tick completed together, on the last of them
        expected = {int(moment): label for moment, label in zip(tape.Stamps[whole["Known"].to_numpy()], whole["Timestamp"]) if first < moment <= last}
        assert got == list(expected.values()) and got

def test_a_market_no_machine_waits_for_is_read_up_to_the_moment(recorded):
    """A minute market that only is read leaves the hourly decisions as they are, and at each one shows the last minute known then."""
    window = "2024-03-05 09:00:00", "2024-03-06 09:00:00"
    alone, beside = (_run_(_Reader_, recorded[1], markets, *window) for markets in ({"Signal": "H1"}, {"Signal": "H1", "Fast": "M1"}))
    assert [bar.Timestamp.DateTime for _, bar, _ in beside.strategy.Seen] == [bar.Timestamp.DateTime for _, bar, _ in alone.strategy.Seen] and len(alone.strategy.Seen) > 20
    assert len(beside._dataset_.ExecutionBars) == len(alone._dataset_.ExecutionBars)
    for name, bar, last in beside.strategy.Seen:
        minute, close = last["Fast"]
        assert name == "Signal" and _close_(minute) == _close_(bar) and close == minute.ClosePoint.Bid.Price

def test_the_equity_keeps_one_point_for_each_bar_of_the_run(recorded):
    """A finer market beside the run's timeframe adds steps, and the equity still holds one point for each bar of the run."""
    system = _run_(_Watcher_, recorded[1], {"Signal": "H1", "Fast": "M20"}, "2024-03-05 09:00:00", "2024-03-06 09:00:00")
    labels = [bar.Timestamp.DateTime for name, bar, _ in system.strategy.Seen if name == "Signal"]
    points = system.book.EquityCurve.Stamps
    assert len(points) == len(set(points)) and set(labels) <= set(points) and len(points) <= len(labels) + 2

def test_a_price_event_inside_a_bar_finds_the_market_it_reads_up_to_date(recorded):
    """A target reached in the middle of an hour finds in the minute market every minute known by that tick, and none after it."""
    security = recorded[1]
    reached = _run_(_Sentry_, security, {"Signal": "H1", "Fast": "M1"}, "2024-03-05 09:00:00", "2024-03-06 09:00:00").strategy.Reached
    with PostgresDatabaseAPI(database="Quant") as db: tape, bars = TapeAPI.span(db, security.UID, TimeframeAPI(UID="M1"), datetime(2024, 3, 5, 9), datetime(2024, 3, 6, 9))
    whole = bars.filter(bars["Known"] < tape.Stamps.size)
    known, labels = tape.Stamps[whole["Known"].to_numpy()], whole["Timestamp"].to_numpy()
    assert len(reached) > 5 and any(moment.minute not in (0, 59) for moment, _, _ in reached)
    for moment, minute, close in reached:
        assert datetime_to_epoch(minute.Timestamp.DateTime) == labels[known <= datetime_to_epoch(moment)][-1] and close == minute.ClosePoint.Bid.Price