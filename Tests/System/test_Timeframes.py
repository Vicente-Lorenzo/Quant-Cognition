"""Tests for multi-timeframe backtests over recorded EURUSD data: per-market close order, settling, the daily close and indicator market resolution.

These tests need the `Quant` tape and skip when it is unavailable.
"""
from collections import defaultdict

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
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