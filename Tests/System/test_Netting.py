"""Tests for the netting mode of the backtesting engine: one position per security, volume-weighted entry, oldest-first realization, flips and costs.

Also holds the stub contract, tick and engine builder that the other system tests reuse.
"""
import itertools
import random
from types import SimpleNamespace
from collections import deque
from datetime import datetime, timedelta

import pytest

from Library.Market.Price import Direction
from Library.Book.Account import AccountAPI, MarginMode, StopOutMode
from Library.Logging import LoggingAPI
from Library.Book.Position import PositionType
from Library.Book.Trade import TradeAPI
from Library.Database.Dataframe import np
from Library.Protocol.Action import OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Cost import CommissionAPI, SlippageAPI, SpreadAPI, SwapAPI
from Library.System.Limit import LimitAPI
from Library.Universe.Contract import CommissionMode, CommissionType, ContractAPI, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import Weekday
from Library.Utility.Math import quantize

ASK, BID = 1.10002, 1.10000
TOLERANCE = 1e-9

class _Contract_:
    """Stub contract with fixed specifications and the real lot, tier and margin methods."""

    PointSize = 0.00001
    PipSize = 0.0001
    LotSize = 100000
    VolumeMin = 1000.0
    VolumeMax = 10000000.0
    VolumeStep = 1000.0
    Commission = 45.0
    CommissionMode = CommissionMode.BaseAssetPerMillionVolume
    MinCommission = 0.0
    MinCommissionAsset = "USD"
    ConversionFee = 0.0
    SwapLong = 0.0
    SwapShort = 0.0
    SwapMode = None
    SwapPeriod = 24
    SwapWinterTime = 22
    SwapSummerTime = 21
    SwapExtraDay = Weekday.Wednesday
    Leverage = None
    lots = ContractAPI.lots
    tiers = ContractAPI.tiers
    margin = ContractAPI.margin

class _Price_:
    """Stub price that wraps a value."""

    def __init__(self, price) -> None:
        """Wrap a price.

        Args:
            price: Price value.
        """
        self.Price = price

class _Stamp_:
    """Stub timestamp that wraps a datetime."""

    def __init__(self, moment) -> None:
        """Wrap a moment.

        Args:
            moment: Datetime value.
        """
        self.DateTime = moment

class _Tick_:
    """Stub tick with ask, bid and timestamp and no conversion rates."""

    def __init__(self, ask, bid, moment) -> None:
        """Build a tick.

        Args:
            ask: Ask price.
            bid: Bid price.
            moment: Datetime of the tick.
        """
        self.Ask, self.Bid = _Price_(ask), _Price_(bid)
        self.Timestamp = _Stamp_(moment)
        self.AskBaseConversion = self.BidBaseConversion = None
        self.AskQuoteConversion = self.BidQuoteConversion = None

def _engine_(commission=(CommissionType.Points, 3.5)):
    """Build a bare backtesting engine in netting mode, with stub contract, tick and account, and no data.

    Args:
        commission: Commission type and value.

    Returns:
        The engine.
    """
    engine = object.__new__(BacktestingAPI)
    engine._contract_ = _Contract_()
    engine._spread_cost_, engine._commission_cost_, engine._swap_cost_ = SpreadAPI(), CommissionAPI(*commission), SwapAPI(SwapType.Points, 0.0, 0.0)
    engine._slippage_cost_, engine._modeled_, engine._delay_, engine._asked_, engine._former_, engine._entered_ = SlippageAPI(), False, 0, None, {}, [0]
    engine._account_asset_, engine._base_asset_, engine._quote_asset_ = "EUR", "EUR", "USD"
    engine._digits_, engine._account_digits_ = 5, 2
    engine._positions_, engine._lots_, engine._orders_, engine._relative_, engine._trailing_ = {}, {}, {}, {}, {}
    engine._arm_version_ = 0
    engine._uid_queue_, engine._arg_queue_ = [], []
    engine._tag_ = None
    engine._rolls_, engine._roll_index_, engine._ends_ = (np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)), 0, 0
    engine._pids_, engine._tids_ = itertools.count(1), itertools.count(1)
    engine.account = AccountAPI(MarginMode=MarginMode.Max, MarginUsed=0.0)
    engine.portfolio = SimpleNamespace(Book=SimpleNamespace(Equity=1_000_000.0, UnrealizedPnL=0.0))
    engine._account_leverage_, engine._held_, engine._sides_, engine._account_stop_out_, engine._siblings_, engine._priced_ = 100.0, 0.0, {}, 0.0, [], {}
    engine._stop_out_mode_, engine._margin_calls_, engine._armed_ = StopOutMode.Fair, (), []
    engine._limit_, engine.mandates, engine._mandate_, engine._earned_ = LimitAPI({}), [SimpleNamespace(Limit=LimitAPI({}))], 0, 0.0
    engine._ticking_, engine._openings_, engine._built_, engine._raw_, engine._passed_ = False, deque(), (None, None), None, 0
    engine._log_ = LoggingAPI()
    engine._security_ = SecurityAPI(UID=1)
    engine._bar_ = None
    engine._netting_ = True
    engine._tick_ = _Tick_(ASK, BID, datetime(2024, 1, 1, 12, 0))
    return engine

def _fill_(engine, direction, volume, ask=ASK, bid=BID, minutes=0):
    """Fill a market open through the netting path at the given tick.

    Args:
        engine: Test engine.
        direction: Side of the fill.
        volume: Volume of the fill.
        ask: Ask price of the tick.
        bid: Bid price of the tick.
        minutes: Minutes after the base moment at which the tick arrives.
    """
    engine._tick_ = _Tick_(ask, bid, datetime(2024, 1, 1, 12, 0) + timedelta(minutes=minutes))
    builder = OpenBuyPositionActionAPI if direction == Direction.Buy else OpenSellPositionActionAPI
    action = builder(PositionType=PositionType.Normal, Volume=volume, StopLoss=None, TakeProfit=None)
    engine._emit_net_open_(action, direction, volume, None, None)

def _trades_(engine):
    """Collect the closed trades the engine has queued.

    Args:
        engine: Test engine.

    Returns:
        The queued `TradeAPI` items in order.
    """
    return [item for item in engine._arg_queue_ if isinstance(item, TradeAPI)]

def _signed_(engine):
    """Read the net volume with its sign.

    Args:
        engine: Test engine.

    Returns:
        The position volume, negative for a sell and zero when flat.
    """
    position = engine._net_position_()
    if position is None: return 0.0
    return position.Volume if position.Direction == Direction.Buy else -position.Volume

def test_netting_never_holds_more_than_one_position():
    """After every fill the engine holds at most one position."""
    engine = _engine_()
    for direction, volume in ((Direction.Buy, 2000.0), (Direction.Buy, 3000.0), (Direction.Sell, 1000.0),
                              (Direction.Sell, 9000.0), (Direction.Buy, 4000.0)):
        _fill_(engine, direction, volume)
        assert len(engine._positions_) <= 1

def test_net_volume_equals_the_algebraic_sum_of_fills():
    """The net volume is the signed sum of all fills."""
    engine = _engine_()
    fills = ((Direction.Buy, 2000.0), (Direction.Buy, 3000.0), (Direction.Sell, 1000.0), (Direction.Sell, 2000.0))
    for direction, volume in fills: _fill_(engine, direction, volume)
    expected = sum(volume if direction == Direction.Buy else -volume for direction, volume in fills)
    assert _signed_(engine) == pytest.approx(expected, abs=TOLERANCE)

def test_a_flip_leaves_exactly_the_remainder_on_the_other_side():
    """A fill larger than the held position leaves exactly the remainder on the other side."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 3000.0)
    _fill_(engine, Direction.Sell, 8000.0)
    assert _signed_(engine) == pytest.approx(-5000.0, abs=TOLERANCE)

def test_an_exact_offset_leaves_no_position():
    """A fill equal to the held position closes it and leaves none."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 4000.0)
    _fill_(engine, Direction.Sell, 4000.0)
    assert engine._positions_ == {}
    assert _signed_(engine) == 0.0

def test_entry_price_is_volume_weighted_across_increases():
    """The entry price is the volume-weighted average of the increasing fills."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 2000.0, ask=1.10000, bid=1.09998)
    _fill_(engine, Direction.Buy, 6000.0, ask=1.20000, bid=1.19998)
    expected = (1.10000 * 2000.0 + 1.20000 * 6000.0) / 8000.0
    assert engine._net_position_().EntryPrice.Price == pytest.approx(round(expected, 5), abs=1e-6)

def test_a_partial_close_leaves_the_average_of_the_fills_still_open():
    """A partial close leaves the average of the fills still open, and the entry price becomes the fill itself once one remains."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 2000.0, ask=1.10000, bid=1.09998)
    _fill_(engine, Direction.Buy, 6000.0, ask=1.20000, bid=1.19998)
    _fill_(engine, Direction.Sell, 1000.0, ask=1.30000, bid=1.29998)
    assert engine._net_position_()._average_price_ == pytest.approx((1.10000 * 1000.0 + 1.20000 * 6000.0) / 7000.0, abs=TOLERANCE)
    assert engine._net_position_().EntryPrice.Price == 1.18571
    _fill_(engine, Direction.Sell, 2000.0, ask=1.30000, bid=1.29998)
    assert engine._net_position_().EntryPrice.Price == 1.20000
    assert engine._net_position_()._average_price_ is None
    assert engine._net_position_().Volume == pytest.approx(5000.0, abs=TOLERANCE)

def test_realized_pnl_on_a_reduce_takes_the_oldest_fills_first():
    """A reduction realizes the oldest fills first and books the trade with their average entry and first timestamp."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 2000.0, ask=1.10000, bid=1.09998)
    first = engine._net_position_().EntryTimestamp.DateTime
    _fill_(engine, Direction.Buy, 6000.0, ask=1.20000, bid=1.19998)
    _fill_(engine, Direction.Sell, 3000.0, ask=1.30000, bid=1.29998)
    trade = _trades_(engine)[-1]
    consumed = (2000.0 * 1.10000 + 1000.0 * 1.20000) / 3000.0
    quote = 1.0 / 1.30000
    assert trade.GrossPnL.PnL == pytest.approx(quantize((1.29998 - consumed) * 3000.0 * quote), abs=1e-9)
    assert trade.EntryPrice.Price == pytest.approx(consumed, abs=TOLERANCE)
    assert trade.EntryTimestamp.DateTime == first
    assert engine._net_position_().EntryPrice.Price == 1.20000

def test_an_add_moves_the_levels_to_its_own_fill_and_a_reduction_keeps_them():
    """An add moves the stop loss and take profit to its own fill, and a reduction keeps the levels."""
    engine = _engine_()
    opened = OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=1.8, TakeProfit=None)
    engine._tick_ = _Tick_(1.12136, 1.12134, datetime(2026, 10, 8, 22, 23))
    engine._emit_net_open_(opened, Direction.Buy, 5000.0, engine._round_(1.12136 - engine._span_pips_(1.8)), None)
    added = OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=1.7724283098326823, TakeProfit=3.5448566196653646)
    engine._tick_ = _Tick_(1.12148, 1.12146, datetime(2026, 10, 8, 22, 24))
    engine._emit_net_open_(added, Direction.Buy, 5000.0, engine._round_(1.12148 - engine._span_pips_(1.7724283098326823)), engine._round_(1.12148 + engine._span_pips_(3.5448566196653646)))
    assert (engine._net_position_().StopLossPrice.Price, engine._net_position_().TakeProfitPrice.Price) == (1.1213, 1.12183)
    reduced = OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=1.7724283098326823, TakeProfit=3.5448566196653646)
    engine._tick_ = _Tick_(1.12150, 1.12148, datetime(2026, 10, 8, 22, 25))
    engine._emit_net_open_(reduced, Direction.Sell, 5000.0, engine._round_(1.12148 + engine._span_pips_(1.7724283098326823)), engine._round_(1.12148 - engine._span_pips_(3.5448566196653646)))
    assert (engine._net_position_().StopLossPrice.Price, engine._net_position_().TakeProfitPrice.Price) == (1.1213, 1.12183)

def test_a_currency_without_decimals_books_whole_units():
    """An account currency with no decimals books whole-unit PnL and commission."""
    engine = _engine_()
    engine._account_digits_ = 0
    _fill_(engine, Direction.Buy, 3000.0)
    _fill_(engine, Direction.Sell, 3000.0, ask=1.30000, bid=1.29998)
    trade = _trades_(engine)[-1]
    assert trade.GrossPnL.PnL == quantize((1.29998 - ASK) * 3000.0 / 1.30000, 0) == 461.0
    assert trade.CommissionPnL.PnL == round(trade.CommissionPnL.PnL)

def test_the_deal_books_the_exact_average_and_the_position_reports_it_rounded():
    """A trade books the exact average entry, while the open position reports it rounded to the price digits."""
    engine = _engine_()
    _fill_(engine, Direction.Sell, 10000.0, ask=1.13708, bid=1.13706)
    _fill_(engine, Direction.Sell, 5000.0, ask=1.13709, bid=1.13707)
    exact = (10000.0 * 1.13706 + 5000.0 * 1.13707) / 15000.0
    assert engine._net_position_()._average_price_ == pytest.approx(exact, abs=1e-12)
    assert engine._net_position_().EntryPrice.Price == 1.13706
    _fill_(engine, Direction.Buy, 15000.0, ask=1.13700, bid=1.13698)
    assert _trades_(engine)[-1].EntryPrice.Price == pytest.approx(exact, abs=1e-12)

def test_a_tie_rounds_half_up_like_the_live_server():
    """A rounding tie in the average entry rounds half up, as the live server does."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 5000.0, ask=1.32331, bid=1.32329)
    _fill_(engine, Direction.Buy, 5000.0, ask=1.32338, bid=1.32336)
    assert engine._net_position_().EntryPrice.Price == 1.32335
    assert round(engine._net_position_()._average_price_, 5) == 1.32334

def test_a_reduction_to_one_fill_reports_that_fill_and_to_several_the_rounded_average():
    """After a reduction the entry is the single remaining fill, or the rounded average when several remain."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 10000.0, ask=1.11964, bid=1.11962)
    _fill_(engine, Direction.Buy, 5000.0, ask=1.11950, bid=1.11948, minutes=1)
    _fill_(engine, Direction.Buy, 5000.0, ask=1.11939, bid=1.11937, minutes=2)
    _fill_(engine, Direction.Sell, 10000.0, ask=1.11960, bid=1.11958, minutes=3)
    assert engine._net_position_()._average_price_ == pytest.approx(1.119445, abs=1e-12)
    assert engine._net_position_().EntryPrice.Price == 1.11945
    _fill_(engine, Direction.Sell, 5000.0, ask=1.11960, bid=1.11958, minutes=4)
    assert (engine._net_position_().EntryPrice.Price, engine._net_position_()._average_price_) == (1.11939, None)

def test_commission_is_conserved_across_a_partial_close():
    """The commission of the position plus that of the trade equals the commission opened plus the one charged on the close."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 2000.0)
    opened = engine._net_position_().CommissionPnL.PnL
    _fill_(engine, Direction.Sell, 500.0)
    trade = _trades_(engine)[-1]
    retained = engine._net_position_().CommissionPnL.PnL
    charged = quantize(engine._commission_cost_.amount(engine._contract_, 500.0, engine._mid_rate_(engine._tick_), *engine._conversions_(engine._tick_)))
    assert retained + (trade.CommissionPnL.PnL - charged) == pytest.approx(opened, abs=1e-6)

def test_commission_accrues_on_added_volume_only():
    """Adding volume accrues commission on the added volume only."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 1000.0)
    first = engine._net_position_().CommissionPnL.PnL
    _fill_(engine, Direction.Buy, 1000.0)
    second = engine._net_position_().CommissionPnL.PnL
    assert second == pytest.approx(2.0 * first, abs=1e-6)

def test_a_round_trip_realizes_exactly_the_volume_that_was_opened():
    """A full round trip realizes trades whose volumes sum to the volume opened."""
    engine = _engine_()
    for direction, volume in ((Direction.Buy, 2000.0), (Direction.Buy, 3000.0)): _fill_(engine, direction, volume)
    _fill_(engine, Direction.Sell, 5000.0)
    assert sum(trade.Volume for trade in _trades_(engine)) == pytest.approx(5000.0, abs=TOLERANCE)
    assert engine._positions_ == {}

def test_a_flip_realizes_the_whole_old_side_before_reopening():
    """A flip realizes the whole old side as trades before it opens the remainder on the other side."""
    engine = _engine_()
    _fill_(engine, Direction.Buy, 3000.0)
    _fill_(engine, Direction.Sell, 8000.0)
    assert sum(trade.Volume for trade in _trades_(engine)) == pytest.approx(3000.0, abs=TOLERANCE)
    assert engine._net_position_().Direction == Direction.Sell

def test_a_random_walk_of_fills_keeps_volume_conserved():
    """After each of 120 seeded random fills the net volume equals the signed sum and at most one position exists."""
    engine = _engine_()
    walk = random.Random(20260721)
    exposure = 0.0
    for step in range(120):
        direction = walk.choice((Direction.Buy, Direction.Sell))
        volume = walk.choice((1000.0, 2000.0, 3000.0, 4000.0))
        _fill_(engine, direction, volume, minutes=step)
        exposure += volume if direction == Direction.Buy else -volume
        assert len(engine._positions_) <= 1
        assert _signed_(engine) == pytest.approx(exposure, abs=1e-6)

def test_quantity_tracks_volume_through_every_transition():
    """A position's quantity in lots equals its volume through every add, reduction and flip."""
    engine = _engine_()
    for direction, volume in ((Direction.Buy, 2000.0), (Direction.Buy, 3000.0), (Direction.Sell, 1000.0), (Direction.Sell, 9000.0)):
        _fill_(engine, direction, volume)
        position = engine._net_position_()
        if position is None: continue
        assert position.Quantity == pytest.approx(position.Volume / _Contract_.LotSize, abs=TOLERANCE)

@pytest.mark.parametrize("mode, held_together", [("Hedging", True), ("Hybrid", False)])
def test_a_hybrid_test_strategy_nets_what_the_hedging_one_holds_against_itself(tmp_path, mode, held_together):
    """A backtest in hybrid mode never holds a buy and a sell at once, while the same run in hedging mode does.

    Args:
        tmp_path: Folder for the parameters and the run.
        mode: Position mode of the run.
        held_together: Whether opposite positions overlap in time in that mode.
    """
    from Library.Database.Dataframe import pl
    from Library.Strategy.Syntax import SweepAPI
    from Library.System.Main import SystemCommandAPI
    from Library.Utility.IO import read_yaml, write_yaml
    from Library.Utility.Path import traceback_root
    golden = traceback_root() / "Tests" / "Golden" / "Offline" / "Golden 1"
    parameters = tmp_path / "Parameters.yml"
    data = read_yaml(golden / "Parameters.yml", safe=False, sets=SweepAPI)
    data["PortfolioManagement"] = {"PositionMode": [mode]}
    write_yaml(parameters, data, safe=False, sets=SweepAPI)
    assert SystemCommandAPI().main(["Backtesting", "--strategy", "Test", "--ticker", "EURUSD", "--timeframe", "Hour", "--start", "2023-01-01", "--stop", "2023-03-01", "--account-asset", "EUR", "--parameters", str(parameters), "--contract", str(golden / "Contract.yml"), "--console", "Warning", "--file", "Warning", "--export", "--run", str(tmp_path / "Run")]) == 0
    deals = pl.read_csv(tmp_path / "Run" / "Output" / "Export" / "Deals.csv").with_columns(pl.col("ExitTimestamp").fill_null("9999"))
    spans = lambda side: deals.filter(pl.col("Direction") == side).select("EntryTimestamp", "ExitTimestamp").rows()
    assert any(buy[0] < sell[1] and sell[0] < buy[1] for buy in spans("Buy") for sell in spans("Sell")) is held_together