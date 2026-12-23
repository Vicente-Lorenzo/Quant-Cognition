"""Tests for trailing stop losses in the backtesting engine: following the price, manual moves, bar gating and closing."""
from datetime import datetime

import pytest

from Library.Book.Position import PositionType
from Library.Market.Price import Direction
from Library.Protocol.Action import OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID
from Tests.System.test_Hedging import _hedging_
from Tests.System.test_Netting import _Tick_

def _trailing_(direction: Direction, ask: float, bid: float, pips: float):
    """Open a trailing position on a hedging engine.

    Args:
        direction: Side of the position.
        ask: Ask price at entry.
        bid: Bid price at entry.
        pips: Stop loss distance in pips.

    Returns:
        The engine and the position.
    """
    engine = _hedging_()
    engine._ask_above_ = engine._ask_below_ = engine._bid_above_ = engine._bid_below_ = None
    engine._equity_below_ = {}
    engine._tick_ = _Tick_(ask, bid, datetime(2024, 1, 1, 12, 0))
    builder = OpenBuyPositionActionAPI if direction == Direction.Buy else OpenSellPositionActionAPI
    engine._emit_open_(builder(PositionType=PositionType.Normal, Volume=10_000.0, StopLoss=pips, TakeProfit=None, Trailing=True), direction)
    return engine, next(iter(engine._positions_.values()))

def _trail_(engine, ask: float, bid: float) -> list:
    """Run the trailing check at the given prices.

    Args:
        engine: Test engine.
        ask: Ask price.
        bid: Bid price.

    Returns:
        The stop-loss modification updates queued so far.
    """
    list(engine._trail_(ask, bid, 0))
    return [item for item in engine._uid_queue_ if item in (UpdateID.ModifiedBuyPositionStopLoss, UpdateID.ModifiedSellPositionStopLoss)]

def test_a_trailing_buy_keeps_its_distance_from_the_bid_at_entry_and_only_rises():
    """A trailing buy keeps its entry distance from the bid and its stop only rises."""
    engine, position = _trailing_(Direction.Buy, 1.0662, 1.06616, 10.0)
    assert position.StopLossPrice.Price == 1.0652 and engine._trailing_[position.UID] == 0.00096
    assert _trail_(engine, 1.0662, 1.06616) == []
    assert len(_trail_(engine, 1.06621, 1.06617)) == 1 and position.StopLossPrice.Price == 1.06521
    _trail_(engine, 1.06612, 1.0661)
    assert position.StopLossPrice.Price == 1.06521
    _trail_(engine, 1.06633, 1.0663)
    assert position.StopLossPrice.Price == 1.06534

def test_a_trailing_sell_follows_the_ask_down():
    """A trailing sell follows the ask down and its stop only falls."""
    engine, position = _trailing_(Direction.Sell, 1.0662, 1.06616, 10.0)
    assert position.StopLossPrice.Price == 1.06716 and engine._trailing_[position.UID] == 0.00096
    _trail_(engine, 1.06616, 1.06612)
    assert position.StopLossPrice.Price == 1.06712
    _trail_(engine, 1.0661, 1.06608)
    assert position.StopLossPrice.Price == 1.06706

def test_a_stop_set_by_hand_keeps_trailing_at_its_new_distance_and_none_ends_the_trail():
    """A stop set by hand trails at its new distance, and removing the stop ends the trail."""
    engine, position = _trailing_(Direction.Buy, 1.0662, 1.06616, 10.0)
    engine._tick_ = _Tick_(1.0664, 1.0663, datetime(2024, 1, 1, 12, 5))
    engine._emit_modify_(position.UID, "StopLossPrice", 1.0658, UpdateID.ModifiedBuyPositionStopLoss, "Stop Loss")
    assert engine._trailing_[position.UID] == 0.0005
    _trail_(engine, 1.0665, 1.0664)
    assert position.StopLossPrice.Price == 1.0659
    engine._emit_modify_(position.UID, "StopLossPrice", None, UpdateID.ModifiedBuyPositionStopLoss, "Stop Loss")
    assert position.UID not in engine._trailing_

def test_the_gate_walks_a_bar_that_carries_the_trail_and_skips_one_that_cannot():
    """The bar gate reports a bar as reachable only when it can move the trailing stop."""
    engine, position = _trailing_(Direction.Buy, 1.0662, 1.06616, 10.0)
    assert not engine._reachable_(1.0659, 1.06615, 1.06595, 1.0662)
    assert engine._reachable_(1.0659, 1.0662, 1.06595, 1.06625)

def test_a_closed_position_stops_trailing():
    """Closing a position removes it from the trailing set."""
    engine, position = _trailing_(Direction.Buy, 1.0662, 1.06616, 10.0)
    engine._emit_close_(position, engine._tick_, UpdateID.ClosedBuyPosition)
    assert not engine._trailing_