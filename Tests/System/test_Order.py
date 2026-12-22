"""Tests for pending orders in the backtesting engine: levels carried through moves and fills, affordability, volume checks and expiry."""
from itertools import count
from datetime import datetime

import pytest

from Library.Book.Order import OrderStatus, TimeInForce
from Library.Book.Position import PositionType
from Library.Market.Price import Direction
from Library.Protocol.Action import OpenBuyLimitOrderActionAPI, OpenSellStopOrderActionAPI, OpenBuyStopLimitOrderActionAPI, ModifyBuyLimitOrderLimitPriceActionAPI, ModifyBuyLimitOrderVolumeActionAPI, ModifyBuyPositionVolumeActionAPI, ModifyBuyStopLimitOrderStopPriceActionAPI, ModifyBuyStopLimitOrderStopLossActionAPI, OpenBuyPositionActionAPI, ModifyBuyLimitOrderExpiryActionAPI
from Library.Protocol.Update import UpdateID
from Tests.System.test_Hedging import _hedging_, _open_
from Tests.System.test_Margin import _account_
from Tests.System.test_Netting import _Tick_, _fill_ as _net_

MOMENT = datetime(2024, 1, 1, 12, 0)

def _book_(equity: float = 1_000_000.0):
    """Build a hedging engine with an account and the order machinery stubbed for direct calls.

    Args:
        equity: Account equity.

    Returns:
        The engine; order ids count down from -1.
    """
    engine = _account_(_hedging_(), equity)
    engine._oids_ = count(start=-1, step=-1)
    engine._synth_tick_ = lambda timestamp, ask, bid, raw_ask, raw_bid: _Tick_(ask, bid, timestamp)
    engine._cut_ = lambda stamp: None
    engine._ask_above_ = engine._ask_below_ = engine._bid_above_ = engine._bid_below_ = None
    return engine

def _place_(engine, action) -> int:
    """Place a pending order through the engine.

    Args:
        engine: Test engine.
        action: Order action to place.

    Returns:
        The UID of the placed order.
    """
    engine._emit_order_(action)
    return next(reversed(engine._orders_))

def _fill_(engine, uid: int, ask: float, bid: float):
    """Fill an order at the given prices.

    Args:
        engine: Test engine.
        uid: UID of the order to fill.
        ask: Ask price of the fill.
        bid: Bid price of the fill.

    Returns:
        The newest position, or `None` when the fill opened none.
    """
    engine._fill_order_(engine._orders_[uid], MOMENT, ask, bid, ask, bid)
    return next(reversed(engine._positions_.values()), None)

def _levels_(item) -> tuple:
    """Read the stop loss and take profit prices of an order or a position.

    Args:
        item: Order or position.

    Returns:
        The `(stop loss, take profit)` prices.
    """
    return item.StopLossPrice.Price, item.TakeProfitPrice.Price

def test_a_moved_order_carries_its_stop_and_target_and_its_position_takes_them_from_the_fill():
    """Moving an order's limit price shifts its stop and target by the same distance, and the position takes levels from the fill price."""
    engine = _book_()
    uid = _place_(engine, OpenBuyLimitOrderActionAPI(Volume=10_000.0, LimitPrice=1.06953, StopLoss=1.06753, TakeProfit=1.07353))
    engine._emit_amend_(ModifyBuyLimitOrderLimitPriceActionAPI(OrderID=uid, LimitPrice=1.07128), "LimitPrice")
    assert _levels_(engine._orders_[uid]) == (1.06928, 1.07528)
    position = _fill_(engine, uid, 1.07110, 1.07100)
    assert position.EntryPrice.Price == 1.0711 and _levels_(position) == (1.0691, 1.0751)

def test_an_untouched_order_keeps_its_levels_through_a_fill_with_slippage():
    """An unmoved order keeps its stop and target absolute through a fill at a slipped price."""
    engine = _book_()
    uid = _place_(engine, OpenSellStopOrderActionAPI(Volume=10_000.0, StopPrice=1.0685, StopLoss=1.0705, TakeProfit=1.0645))
    position = _fill_(engine, uid, 1.0684, 1.0683)
    assert position.EntryPrice.Price == 1.0683 and _levels_(position) == (1.0705, 1.0645)

def test_a_moved_stop_limit_keeps_its_range_and_a_stop_set_after_the_move_stays_where_it_was_set():
    """Moving a stop-limit order shifts its limit, stop and target together, while a stop loss set afterwards stays as set."""
    engine = _book_()
    uid = _place_(engine, OpenBuyStopLimitOrderActionAPI(Volume=10_000.0, StopPrice=1.07753, LimitPrice=1.07803, StopLoss=1.07553, TakeProfit=1.08153))
    engine._emit_amend_(ModifyBuyStopLimitOrderStopPriceActionAPI(OrderID=uid, StopPrice=1.07853), "StopPrice")
    order = engine._orders_[uid]
    assert (order.StopPrice.Price, order.LimitPrice.Price, *_levels_(order)) == (1.07853, 1.07903, 1.07653, 1.08253)
    engine._emit_amend_(ModifyBuyStopLimitOrderStopLossActionAPI(OrderID=uid, StopLoss=1.076), "StopLoss")
    position = _fill_(engine, uid, 1.0786, 1.0785)
    assert _levels_(position) == (1.076, 1.0826)

def test_a_triggered_order_the_account_cannot_afford_is_closed_without_a_fill_or_a_denial():
    """A triggered order the account cannot afford is closed as rejected, with neither a fill nor a denial queued."""
    engine = _book_(equity=50.0)
    uid = _place_(engine, OpenBuyLimitOrderActionAPI(Volume=10_000.0, LimitPrice=1.07, StopLoss=None, TakeProfit=None))
    order = engine._orders_[uid]
    assert _fill_(engine, uid, 1.07, 1.0699) is None
    assert uid not in engine._orders_ and order.OrderStatus == OrderStatus.Rejected
    assert UpdateID.ClosedBuyLimitOrder in engine._uid_queue_ and UpdateID.Denied not in engine._uid_queue_ and UpdateID.FilledBuyLimitOrder not in engine._uid_queue_

@pytest.mark.parametrize("held, volume, affordable", [(None, 10_000.0, False), (Direction.Buy, 1_000.0, True), (Direction.Buy, 2_000.0, False), (Direction.Sell, 1_000.0, True), (Direction.Sell, 20_000.0, False)])
def test_a_netted_fill_needs_margin_only_for_what_it_adds(held, volume, affordable):
    """Under netting a fill needs margin only for the volume it adds beyond what offsets the held position."""
    engine = _book_(equity=60.0)
    engine._netting_ = True
    if held is not None:
        engine.portfolio.Book.Equity = 1_000_000.0
        _net_(engine, held, 5_000.0)
        engine.portfolio.Book.Equity = 60.0
    assert engine._affordable_(Direction.Buy, volume) is affordable
def test_a_volume_outside_the_contract_is_denied_as_bad_volume_on_every_path():
    """An open, an order amendment and a position volume change outside the contract limits are each denied as `BadVolume` and change nothing."""
    engine = _book_()
    contract = engine._contract_
    engine._emit_open_(OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=contract.VolumeMax + contract.VolumeStep, StopLoss=None, TakeProfit=None), Direction.Buy)
    uid = _place_(engine, OpenBuyLimitOrderActionAPI(Volume=10_000.0, LimitPrice=1.07, StopLoss=None, TakeProfit=None))
    engine._emit_amend_(ModifyBuyLimitOrderVolumeActionAPI(OrderID=uid, Volume=contract.VolumeMin / 2.0), "Volume")
    held = _open_(engine, Direction.Buy, 10_000.0)
    engine._emit_target_volume_(ModifyBuyPositionVolumeActionAPI(PositionID=held, Volume=10_500.0), Direction.Buy, 0)
    assert [item for item in engine._arg_queue_ if item == "BadVolume"] == ["BadVolume"] * 3
    assert engine._orders_[uid].Volume == 10_000.0 and engine._positions_[held].Volume == 10_000.0 and len(engine._positions_) == 1

def test_an_order_expires_at_the_first_tick_at_or_after_its_expiry_before_its_trigger_is_checked():
    """An order expires at the first tick at or after its expiry, before its trigger is checked, and never fills."""
    engine = _book_()
    uid = _place_(engine, OpenBuyLimitOrderActionAPI(Volume=10_000.0, LimitPrice=1.07, StopLoss=None, TakeProfit=None, Expiry=datetime(2024, 1, 1, 14)))
    order = engine._orders_[uid]
    assert order.TimeInForce == TimeInForce.GoodTillDate and engine._expiry_() == 1704117600000
    list(engine._walk_(datetime(2024, 1, 1, 13, 59), 1.0705, 1.0703))
    assert uid in engine._orders_
    list(engine._walk_(datetime(2024, 1, 1, 14), 1.0695, 1.0693))
    assert uid not in engine._orders_ and order.OrderStatus == OrderStatus.Expired and not engine._positions_
    assert UpdateID.ExpiredBuyLimitOrder in engine._uid_queue_ and UpdateID.FilledBuyLimitOrder not in engine._uid_queue_

def test_an_order_expiry_can_be_moved_or_removed():
    """An order's expiry can be moved, which postpones expiration, or removed, which makes it good till cancel."""
    engine = _book_()
    uid = _place_(engine, OpenBuyLimitOrderActionAPI(Volume=10_000.0, LimitPrice=1.07, StopLoss=None, TakeProfit=None, Expiry=datetime(2024, 1, 1, 14)))
    engine._emit_amend_(ModifyBuyLimitOrderExpiryActionAPI(OrderID=uid, Expiry=datetime(2024, 1, 1, 16)), "Expiry")
    order = engine._orders_[uid]
    assert order.ExpirationTimestamp.DateTime == datetime(2024, 1, 1, 16) and UpdateID.ModifiedBuyLimitOrderExpiry in engine._uid_queue_
    list(engine._walk_(datetime(2024, 1, 1, 15), 1.0705, 1.0703))
    assert uid in engine._orders_
    engine._emit_amend_(ModifyBuyLimitOrderExpiryActionAPI(OrderID=uid, Expiry=None), "Expiry")
    assert order.ExpirationTimestamp is None and order.TimeInForce == TimeInForce.GoodTillCancel and engine._expiry_() is None