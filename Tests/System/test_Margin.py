"""Tests for margin in the backtesting engine: the leverage tiers, used margin per position, free-margin denials, margin calls and every stop-out mode."""
from types import SimpleNamespace
from datetime import datetime

import pytest

from Library.Book.Account import MarginMode, StopOutMode
from Library.Book.Trade import TradeAPI
from Library.Database.Dataframe import np
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID, IncreaseBuyPositionVolumeActionAPI, DecreaseBuyPositionVolumeActionAPI
from Library.Protocol.Update import UpdateID
from Library.System.Cost import CommissionAPI
from Library.Universe.Contract import CommissionType, ContractAPI
from Library.Universe.Security import SecurityAPI
from Tests.System.test_Hedging import _hedging_, _open_
from Tests.System.test_Mandates import _scripted_, quant
from Tests.System.test_Netting import _Tick_

def _account_(engine, equity: float, asset: str = "EUR", mode: MarginMode = MarginMode.Max, digits: int = 2):
    """Give a test engine a stub total book and the account settings margin depends on.

    Args:
        engine: Test engine.
        equity: Equity of the stub book.
        asset: Account asset.
        mode: Margin mode of the account.
        digits: Decimals of the account asset.

    Returns:
        The same engine.
    """
    engine.portfolio = SimpleNamespace(Book=SimpleNamespace(Equity=equity, UnrealizedPnL=0.0))
    engine.account.MarginMode = mode
    engine._account_asset_, engine._account_digits_ = asset, digits
    return engine

def _denied_(engine) -> list:
    """Collect the `NoMoney` denials queued after an action.

    Args:
        engine: Test engine.

    Returns:
        One `NoMoney` entry per denied action.
    """
    queue = list(engine._arg_queue_)
    return [queue[index + 1] for index, item in enumerate(queue[:-1]) if item in tuple(ActionID) and queue[index + 1] == "NoMoney"]

# The tiers of USDSGD, on which cTrader's own margins were read
TIERS = "10000000:25|100000000:30|1000000000:40"

def test_an_accounts_leverage_caps_the_contracts_and_a_contract_without_tiers_uses_it():
    """The lower of the contract's and the account's leverage holds, and a contract without tiers takes the account's."""
    assert ContractAPI(Leverage="25:20").margin(1.0, 15049.5, 100.0) == pytest.approx(752.475)
    assert ContractAPI(Leverage="1000000:500|5000000:200|10000000:100").margin(44_000.0, 1.0, 100.0) == pytest.approx(440.0)
    assert ContractAPI(Leverage="100:10").margin(150.0, 2.0, 100.0) == pytest.approx(30.0)
    assert ContractAPI().margin(41_000.0, 1.07319, 100.0) == pytest.approx(440.0079)

@pytest.mark.parametrize("volume, leverage, margin", [(1e7, 100.0, 400_000.0), (1.5e7, 100.0, 566_666.67), (5e7, 100.0, 1_733_333.33), (1.2e8, 100.0, 3_900_000.0), (1e9, 100.0, 25_900_000.0), (5e9, 100.0, 125_900_000.0),
                                                      (1.5e7, 30.0, 566_666.67), (1.2e8, 30.0, 4_066_666.67), (5e9, 30.0, 166_733_333.33)])
def test_each_tier_holds_for_the_part_of_the_volume_inside_it(volume, leverage, margin):
    """Only the part of a volume inside a tier takes its leverage, the last tier has no end, and the account's leverage caps each, as cTrader estimates it."""
    assert ContractAPI(Leverage=TIERS).margin(volume, 1.0, leverage) == pytest.approx(margin, abs=0.005)

def test_a_volume_beside_one_already_held_starts_where_that_one_ends():
    """What a further volume takes is worked out from the volume already held on."""
    contract = ContractAPI(Leverage="1000000:500|5000000:200|10000000:100")
    assert contract.margin(1e6, 1.0, 1000.0, held=0.0) == pytest.approx(2_000.0)
    assert contract.margin(1e6, 1.0, 1000.0, held=1e6) == pytest.approx(5_000.0)
    assert contract.margin(1e6, 1.0, 1000.0, held=4.5e6) == pytest.approx(500_000 / 200 + 500_000 / 100)
    assert contract.margin(1e6, 1.0, 1000.0, held=9e7) == pytest.approx(10_000.0)

def test_the_positions_of_a_side_go_through_the_tiers_together():
    """The account holds the margin of a side's whole volume while each position shows what it would hold alone, as cTrader reported opening and closing 5 000 000 at a time."""
    engine = _account_(_hedging_(), 9_000_000.0)
    engine._contract_.Leverage = TIERS
    used, positions = [], []
    for direction in (Direction.Buy, Direction.Sell):
        for _ in range(5):
            positions.append(_open_(engine, direction, 5_000_000.0))
            used.append(engine.account.MarginUsed)
    assert used == [200_000.0, 400_000.0, 566_666.66, 733_333.33, 900_000.0, *[900_000.0] * 5] and {engine._positions_[uid].UsedMargin for uid in positions} == {200_000.0}
    closed = []
    for uid in positions:
        engine._emit_close_(engine._positions_[uid], engine._tick_, UpdateID.ClosedBuyPosition)
        closed.append(engine.account.MarginUsed)
    assert closed == [*[900_000.0] * 5, 733_333.33, 566_666.66, 400_000.0, 200_000.0, 0.0]

def test_an_order_is_afforded_by_what_it_adds_to_the_tiers():
    """An open is judged by the margin the tier it falls in takes: less here than it would take alone."""
    engine = _account_(_hedging_(), 566_700.0)
    engine._contract_.Leverage = TIERS
    engine._equity_at_ = lambda tick, stamp: engine.portfolio.Book.Equity
    for _ in range(3): _open_(engine, Direction.Buy, 5_000_000.0)
    assert len(engine._positions_) == 3 and not _denied_(engine)
    _open_(engine, Direction.Buy, 5_000_000.0)
    assert len(engine._positions_) == 3 and _denied_(engine) == ["NoMoney"]

def test_a_position_shows_its_margin_at_its_own_last_change():
    """Opening a second position prices the whole side anew for the account, while the first position keeps showing what it held, as cTrader reported on AUDSGD."""
    engine = _account_(_hedging_(), 9_000_000.0, asset="USD")
    engine._contract_.Leverage = TIERS
    first, second = _open_(engine, Direction.Buy, 5_000_000.0, ask=0.69, bid=0.68998), _open_(engine, Direction.Buy, 5_000_000.0, ask=0.69033, bid=0.69031)
    assert [engine._positions_[uid].UsedMargin for uid in (first, second)] == [137_996.0, 138_062.0] and engine.account.MarginUsed == 276_124.0

def test_a_position_holds_its_volume_at_the_base_rate_over_the_leverage_rounded_down():
    """A position's used margin is its volume at the base rate over the leverage, rounded down to the account decimals."""
    engine = _account_(_hedging_(), 1_000_000.0, asset="EUR")
    assert engine._positions_[_open_(engine, Direction.Sell, 44_000.0)].UsedMargin == 440.0
    engine = _account_(_hedging_(), 1_000_000.0, asset="USD")
    assert engine._positions_[_open_(engine, Direction.Sell, 41_000.0, ask=1.07321, bid=1.07319)].UsedMargin == 440.0
    assert engine._positions_[_open_(engine, Direction.Buy, 41_000.0, ask=1.07387, bid=1.07384)].UsedMargin == 440.27
    assert engine.account.MarginUsed == 440.27

def test_an_open_beyond_the_free_margin_is_denied_as_no_money():
    """An open that exceeds the free margin is denied as `NoMoney` and leaves the positions and used margin as they were."""
    engine = _account_(_hedging_(), 1_000.0)
    _open_(engine, Direction.Buy, 60_000.0)
    before = dict(engine._positions_)
    _open_(engine, Direction.Buy, 50_000.0)
    assert engine._positions_ == before and _denied_(engine) == ["NoMoney"]
    assert UpdateID.Denied in engine._uid_queue_ and engine.account.MarginUsed == 600.0

def test_under_max_margin_an_opposite_position_up_to_the_larger_side_needs_no_free_margin():
    """Under max margin mode an opposite position up to the larger side adds no margin, while under sum mode it is denied."""
    engine = _account_(_hedging_(), 1_010.0)
    _open_(engine, Direction.Buy, 100_000.0)
    assert engine.account.MarginUsed == 1_000.0
    _open_(engine, Direction.Sell, 60_000.0)
    assert len(engine._positions_) == 2 and not _denied_(engine) and engine.account.MarginUsed == 1_000.0
    engine = _account_(_hedging_(), 1_010.0, mode=MarginMode.Sum)
    _open_(engine, Direction.Buy, 100_000.0)
    _open_(engine, Direction.Sell, 60_000.0)
    assert len(engine._positions_) == 1 and _denied_(engine) == ["NoMoney"]

def test_a_volume_change_reprices_the_whole_position_at_the_current_rate():
    """A volume change reprices the whole position's margin at the current rate, for a decrease and for an increase."""
    engine = _account_(_hedging_(), 1_000_000.0, asset="USD")
    uid = _open_(engine, Direction.Buy, 40_000.0, ask=1.07367, bid=1.07365)
    engine._tick_ = _Tick_(1.07202, 1.07200, datetime(2024, 1, 1, 13, 0))
    engine._emit_target_volume_(DecreaseBuyPositionVolumeActionAPI(PositionID=uid, Volume=20_000.0), Direction.Buy, -1)
    assert engine._positions_[uid].UsedMargin == 214.4
    # The part closed held half of the margin the position was opened with
    assert next(argument for argument in engine._arg_queue_ if isinstance(argument, TradeAPI)).UsedMargin == 214.73
    engine._emit_target_volume_(IncreaseBuyPositionVolumeActionAPI(PositionID=uid, Volume=50_000.0), Direction.Buy, 1)
    assert engine._positions_[uid].UsedMargin == 536.0 and engine.account.MarginUsed == 536.0
def _stop_out_(equity: float, level: float = 30.0):
    """Build a hedging engine with a stop-out level and the tick machinery stubbed for direct liquidation.

    Args:
        equity: Account equity.
        level: Stop-out margin level in percent.

    Returns:
        The engine.
    """
    engine = _account_(_hedging_(), equity)
    engine._account_stop_out_ = level
    engine.portfolio = SimpleNamespace(Book=SimpleNamespace(Equity=equity, UnrealizedPnL=0.0))
    engine._siblings_ = []
    engine._synth_tick_ = lambda timestamp, ask, bid, raw_ask, raw_bid: _Tick_(ask, bid, timestamp)
    engine._cut_ = lambda stamp: None
    engine._ask_above_ = engine._ask_below_ = engine._bid_above_ = engine._bid_below_ = None
    engine._equity_below_ = {}
    return engine

def _liquidate_(engine, ask: float, bid: float) -> list:
    """Run the stop-out check at the given prices.

    Args:
        engine: Test engine.
        ask: Ask price.
        bid: Bid price.

    Returns:
        The margin-call updates that closed whole positions.
    """
    list(engine._liquidate_(datetime(2024, 1, 2), ask, bid, ask, bid))
    return [item for item in engine._uid_queue_ if item in (UpdateID.MarginCallBuyPosition, UpdateID.MarginCallSellPosition)]

def test_a_stop_out_closes_at_the_first_tick_at_or_below_the_level_and_not_before():
    """A stop-out closes the position at the first tick at or below the stop-out level and does nothing before it."""
    engine = _stop_out_(1_000.0)
    _open_(engine, Direction.Sell, 90_000.0, ask=1.06618, bid=1.06616)
    assert engine.account.MarginUsed == 900.0
    assert _liquidate_(engine, 1.0740, 1.0739) == [] and len(engine._positions_) == 1
    assert _liquidate_(engine, 1.0750, 1.0749) == [UpdateID.MarginCallSellPosition] and not engine._positions_

def test_a_fair_stop_out_closes_the_position_holding_most_margin_first_and_stops_once_the_level_recovers():
    """A fair stop-out closes the position holding the most margin first and stops once the margin level recovers."""
    engine = _stop_out_(1_000.0)
    big = _open_(engine, Direction.Sell, 50_000.0, ask=1.06669, bid=1.06667)
    _open_(engine, Direction.Sell, 40_000.0, ask=1.06704, bid=1.06702)
    _open_(engine, Direction.Buy, 10_000.0, ask=1.06772, bid=1.06770)
    assert _liquidate_(engine, 1.0765, 1.0764) == [UpdateID.MarginCallSellPosition]
    assert big not in engine._positions_ and len(engine._positions_) == 2 and engine.account.MarginUsed == 400.0

def test_the_gate_walks_a_bar_whose_worst_price_reaches_the_stop_out():
    """The bar gate reports a bar as reachable only when its worst price reaches the stop-out level."""
    engine = _stop_out_(1_000.0)
    _open_(engine, Direction.Sell, 90_000.0, ask=1.06618, bid=1.06616)
    assert not engine._reachable_(1.0700, 1.0710, 1.0701, 1.0711)
    assert engine._reachable_(1.0700, 1.0760, 1.0701, 1.0761)

def test_a_stop_out_counts_the_other_mandates_at_their_own_latest_tick():
    """The margin level counts the other mandates' floating PnL at each mandate's own latest tick."""
    engine, sibling = _stop_out_(1_000.0), _stop_out_(1_000.0)
    engine.account = sibling.account
    engine._siblings_ = sibling._siblings_ = [engine, sibling]
    sibling._security_ = SimpleNamespace(UID=2)
    engine._tick_at_, sibling._tick_at_ = lambda stamp: engine._tick_, lambda stamp: sibling._tick_
    _open_(sibling, Direction.Buy, 50_000.0, ask=1.06618, bid=1.06616)
    _open_(engine, Direction.Sell, 40_000.0, ask=1.06618, bid=1.06616)
    assert engine.account.MarginUsed == 900.0
    sibling._tick_ = _Tick_(1.0592, 1.0590, datetime(2024, 1, 2))
    assert sibling._floating_(sibling._tick_) < -300.0
    alone = (1_000.0 + engine._floating_(engine._tick_)) / engine.account.MarginUsed * 100.0
    assert engine._level_at_(engine._tick_) == pytest.approx(alone + sibling._floating_(sibling._tick_) / engine.account.MarginUsed * 100.0)

def test_free_margin_counts_every_mandate_at_its_price_of_that_instant():
    """An order is afforded by the equity of its own instant: a loss another mandate has made since its last bar already leaves less room."""
    engine, sibling = _stop_out_(1_000.0), _stop_out_(1_000.0)
    engine.account = sibling.account
    engine._siblings_ = sibling._siblings_ = [engine, sibling]
    sibling._security_ = SimpleNamespace(UID=2)
    engine._tick_at_, sibling._tick_at_ = lambda stamp: engine._tick_, lambda stamp: sibling._tick_
    _open_(sibling, Direction.Buy, 50_000.0, ask=1.06618, bid=1.06616)
    assert engine._affordable_(Direction.Buy, 45_000.0)
    sibling._tick_at_ = lambda stamp: _Tick_(1.0592, 1.0590, datetime(2024, 1, 2))
    assert not engine._affordable_(Direction.Buy, 45_000.0) and engine._affordable_(Direction.Buy, 10_000.0)

def test_the_side_that_changes_is_repriced_at_the_current_rate_and_the_other_side_keeps_its_price():
    """Under sum margin the account holds the whole side that changes at the current rate and the other side as it was, while a position shows its margin at its own last change."""
    engine = _account_(_hedging_(), 1_000_000.0, asset="USD", mode=MarginMode.Sum)
    first = _open_(engine, Direction.Buy, 41_000.0, ask=1.07321, bid=1.07319)
    sell = _open_(engine, Direction.Sell, 41_000.0, ask=1.07321, bid=1.07319)
    assert engine.account.MarginUsed == 880.01
    _open_(engine, Direction.Buy, 41_000.0, ask=1.08002, bid=1.08)
    assert (engine._positions_[first].UsedMargin, engine._positions_[sell].UsedMargin, engine.account.MarginUsed) == (440.0, 440.0, 1325.6)

def _calls_(engine) -> list:
    """Collect the margin-call stop-out updates the engine has queued.

    Args:
        engine: Test engine.

    Returns:
        The queued updates that closed or reduced a position.
    """
    stop_outs = (UpdateID.MarginCallBuyPosition, UpdateID.MarginCallSellPosition, UpdateID.MarginCallDecreasedBuyPositionVolume, UpdateID.MarginCallDecreasedSellPositionVolume)
    return [item for item in engine._uid_queue_ if item in stop_outs]

def _two_sells_(mode: StopOutMode):
    """Open two sell positions, one with the larger margin and one with the larger loss, under a stop-out mode.

    Args:
        mode: Stop-out mode of the engine.

    Returns:
        The engine, the larger position's UID and the more losing position's UID.
    """
    engine = _stop_out_(1_000.0)
    engine._stop_out_mode_ = mode
    large = _open_(engine, Direction.Sell, 50_000.0, ask=1.07602, bid=1.0760)
    losing = _open_(engine, Direction.Sell, 40_000.0, ask=1.06602, bid=1.0660)
    return engine, large, losing

def test_a_smart_stop_out_closes_the_least_volume_in_steps_that_lifts_the_level_above_the_stop_out():
    """A smart stop-out reduces the position by the least volume, in steps, that lifts the margin level above the stop-out."""
    engine = _stop_out_(1_000.0)
    engine._stop_out_mode_, engine._commission_cost_ = StopOutMode.Smart, CommissionAPI(CommissionType.Off)
    uid = _open_(engine, Direction.Sell, 90_000.0, ask=1.06618, bid=1.06616)
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0750, 1.0749, 1.0750, 1.0749))
    assert _calls_(engine) == [UpdateID.MarginCallDecreasedSellPositionVolume]
    assert engine._positions_[uid].Volume == 86_000.0 and engine.account.MarginUsed == 860.0

def test_a_smart_stop_out_closes_the_whole_position_when_a_part_cannot_lift_the_level():
    """A smart stop-out closes the whole position when no partial reduction can lift the margin level."""
    engine = _stop_out_(1_000.0)
    engine._stop_out_mode_ = StopOutMode.Smart
    _open_(engine, Direction.Sell, 90_000.0, ask=1.06618, bid=1.06616)
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0790, 1.0789, 1.0790, 1.0789))
    assert _calls_(engine) == [UpdateID.MarginCallSellPosition] and not engine._positions_

def test_a_fair_stop_out_closes_the_most_margin_and_a_loss_stop_out_the_largest_loss():
    """A fair stop-out closes the position with the most margin first, and a loss stop-out the one with the largest loss."""
    engine, large, losing = _two_sells_(StopOutMode.Fair)
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0810, 1.0809, 1.0810, 1.0809))
    assert list(engine._positions_) == [losing]
    engine, large, losing = _two_sells_(StopOutMode.Loss)
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0810, 1.0809, 1.0810, 1.0809))
    assert list(engine._positions_) == [large]

def test_an_all_stop_out_closes_every_position_at_once():
    """An all stop-out closes every position in one pass."""
    engine, large, losing = _two_sells_(StopOutMode.All)
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0810, 1.0809, 1.0810, 1.0809))
    assert _calls_(engine) == [UpdateID.MarginCallSellPosition, UpdateID.MarginCallSellPosition] and not engine._positions_

def test_a_stop_out_closes_the_position_holding_most_margin_on_any_mandate():
    """A stop-out closes the position holding the most margin on any mandate, and the other mandate is caught up to that moment."""
    engine, sibling = _stop_out_(1_000.0), _stop_out_(1_000.0)
    engine.account = sibling.account
    engine._siblings_ = sibling._siblings_ = [engine, sibling]
    sibling._security_ = SimpleNamespace(UID=2)
    engine._resend_ = sibling._resend_ = {}
    sibling._mandate_, caught = 1, []
    sibling._catch_up_, sibling._tick_at_ = lambda stamp, security: caught.append(stamp), lambda stamp: sibling._tick_
    big = _open_(sibling, Direction.Buy, 50_000.0, ask=1.06618, bid=1.06616)
    _open_(engine, Direction.Sell, 40_000.0, ask=1.06618, bid=1.06616)
    sibling._tick_ = _Tick_(1.0400, 1.0398, datetime(2024, 1, 2))
    list(engine._liquidate_(datetime(2024, 1, 2), 1.0700, 1.0699, 1.0700, 1.0699))
    assert _calls_(sibling) == [UpdateID.MarginCallBuyPosition] and big not in sibling._positions_ and len(engine._positions_) == 1
    assert caught == [engine._epoch_(datetime(2024, 1, 2))] and engine._resend_ == {1: caught[0]}

@pytest.mark.parametrize("security, ask", [(1, 1.0702), (2, 1.0701)], ids=["same", "another"])
def test_an_order_fills_at_the_quote_of_its_instant_only_on_the_security_being_handled(security, ask):
    """While one security's tick is handled, a mandate on that security trades at that tick, and one on another security at its quote before the instant, as cTrader does.

    Args:
        security: The security whose tick is being handled.
        ask: The ask the mandate then trades at.
    """
    engine, moment = _stop_out_(1_000.0), datetime(2024, 1, 2)
    _open_(engine, Direction.Sell, 1_000.0, ask=1.0700, bid=1.0699)
    stamp, engine._walked_, engine._cut_ = engine._epoch_(moment), None, lambda stamp: None
    engine._dataset_, engine._place_ = SimpleNamespace(ExecutionBars=[None]), 0
    engine._effective_ask_bid_ = lambda ask, bid, timestamp: (ask, bid)
    engine._span_ = lambda bar: (np.array([stamp - 5, stamp, stamp + 5]), np.array([1.0701, 1.0702, 1.0703]), np.array([1.0700, 1.0701, 1.0702]))
    engine._catch_up_(stamp, SecurityAPI(UID=security))
    assert engine._tick_.Ask.Price == ask and engine._epoch_(engine._tick_.Timestamp.DateTime) == stamp

def _alarmed_(levels: tuple):
    """Build a stop-out engine with margin-call levels armed and a sell position open.

    Args:
        levels: Margin-call levels in percent, highest first.

    Returns:
        The engine.
    """
    engine = _stop_out_(1_000.0)
    engine._margin_calls_, engine._armed_ = levels, list(levels)
    _open_(engine, Direction.Sell, 90_000.0, ask=1.06618, bid=1.06616)
    return engine

def test_a_margin_call_triggers_once_as_the_level_falls_through_each_armed_level_and_rearms_above_it():
    """A margin call triggers once as the level falls through each armed level and rearms once the level is back above it."""
    engine = _alarmed_((100.0, 50.0))
    assert engine._level_at_(engine._tick_) > 100.0
    list(engine._alarm_(datetime(2024, 1, 2), 1.0680, 1.0679, 1.0680, 1.0679))
    assert engine._uid_queue_.count(UpdateID.MarginCallTrigger) == 1 and engine._armed_ == [50.0]
    list(engine._alarm_(datetime(2024, 1, 2), 1.0681, 1.0680, 1.0681, 1.0680))
    assert engine._uid_queue_.count(UpdateID.MarginCallTrigger) == 1
    list(engine._alarm_(datetime(2024, 1, 2), 1.0740, 1.0739, 1.0740, 1.0739))
    assert engine._uid_queue_.count(UpdateID.MarginCallTrigger) == 2 and engine._armed_ == []
    engine._tick_ = _Tick_(1.0662, 1.0660, datetime(2024, 1, 3))
    engine._rearm_()
    assert engine._armed_ == [100.0, 50.0]

def test_a_margin_call_comes_after_the_stop_out_of_its_tick():
    """The broker stops out before the strategy hears of the tick, so one that falls through both levels at once closes the position and calls for nothing; a tick between them calls."""
    engine = _alarmed_((100.0,))
    engine._account_stop_out_ = 50.0
    list(engine._walk_(datetime(2024, 1, 2), 1.0750, 1.0749))
    assert UpdateID.MarginCallSellPosition in engine._uid_queue_ and UpdateID.MarginCallTrigger not in engine._uid_queue_
    engine = _alarmed_((100.0,))
    engine._account_stop_out_, engine._ask_above_ = 50.0, 1.0680
    engine._uid_queue_.clear()
    list(engine._walk_(datetime(2024, 1, 2), 1.0680, 1.0679))
    assert [event for event in engine._uid_queue_ if event is not UpdateID.Complete] == [UpdateID.AskAboveTarget, UpdateID.MarginCallTrigger]

def test_the_gate_walks_a_bar_that_reaches_an_armed_margin_call_level():
    """The bar gate reports a bar as reachable only when margin-call levels are armed and the bar reaches one."""
    engine = _alarmed_(())
    assert not engine._reachable_(1.0670, 1.0681, 1.0671, 1.0682)
    engine = _alarmed_((100.0,))
    assert engine._reachable_(1.0670, 1.0681, 1.0671, 1.0682)

@pytest.mark.parametrize("margin, held", [(20.0, 1), (60.0, 2), (100.0, 3)])
@pytest.mark.parametrize("steps", [("2 Buy 20000", "3 Buy 20000", "4 Buy 20000"), ("2 Buy 20000",) * 3, ("2 BuyLimit 20000 90", "3 BuyLimit 20000 90", "4 BuyLimit 20000 90"), ("2 BuyLimit 20000 90",) * 3], ids=["filled", "together", "waiting", "waiting together"])
def test_orders_go_on_through_the_tiers_whether_they_have_filled_or_not(quant, monkeypatch, steps, margin, held):
    """The margin limit lets as many orders through one after the other as at once or while they wait, since each goes on where the others end."""
    monkeypatch.setattr(quant[0][0].Contract, "Leverage", "20000:30|100000:5|1000000:4")
    book = _scripted_(quant, {"First": ("EURUSD", steps)}, balance=10_000.0, limits={"Margin": margin}).book
    assert len(book.BuyPositions) + len(book.BuyOrders) == held