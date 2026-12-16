"""Tests of the execution API: order placement for every type and side, amendment, cancellation and closing, batching over sequences, refusals and retries."""
from typing import Union
import pytest
from datetime import datetime, timezone

import Library.Market
import Library.Book
from Library.Book.Order import TimeInForce
from Library.Spotware.Messages import (
    ProtoOAExecutionEvent,
    ProtoOAOrderDetailsRes,
    ProtoOAOrderErrorEvent,
    ProtoOAReconcileRes
)

def _execution(order_id: Union[int, None] = None, position_id: Union[int, None] = None, deal_id: Union[int, None] = None, exec_type: int = 2):
    """Builds an execution event with the given order, position and deal IDs set.

    Args:
        order_id: The order ID, or `None` to leave it unset.
        position_id: The position ID, or `None` to leave it unset.
        deal_id: The deal ID, or `None` to leave it unset; the deal also takes the order and position IDs when given.
        exec_type: The execution type code.

    Returns:
        The execution event.
    """
    ev = ProtoOAExecutionEvent()
    ev.ctidTraderAccountId = 123
    ev.executionType = exec_type
    if order_id is not None: ev.order.orderId = order_id
    if position_id is not None: ev.position.positionId = position_id
    if deal_id is not None:
        ev.deal.dealId = deal_id
        if order_id is not None: ev.deal.orderId = order_id
        if position_id is not None: ev.deal.positionId = position_id
    return ev
def test_market_order_buy_sends_correct_request(spotware):
    """A market buy sends a market order request on the buy side with the volume scaled to wire units, and the frame holds the order, position and deal IDs."""
    spotware._responses_.append(_execution(order_id=11, position_id=101, deal_id=201))
    df = spotware.execution.market_order("BUY", symbol=1, volume=10)
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOANewOrderReq"
    assert sent.orderType == 1
    assert sent.tradeSide == 1
    assert sent.symbolId == 1
    assert sent.volume == 1000
    assert df["OrderID"][0] == 11
    assert df["PositionID"][0] == 101
    assert df["DealID"][0] == 201
def test_market_buy_order_delegates(spotware):
    """The market buy alias sends a market order on the buy side."""
    spotware._responses_.append(_execution(order_id=12))
    spotware.execution.market_buy_order(symbol=2, volume=5)
    sent = spotware._sent_[0]
    assert sent.orderType == 1
    assert sent.tradeSide == 1
    assert sent.symbolId == 2
    assert sent.volume == 500
def test_market_sell_order_delegates(spotware):
    """The market sell alias sends a market order on the sell side."""
    spotware._responses_.append(_execution(order_id=13))
    spotware.execution.market_sell_order(symbol=3, volume=7.5)
    sent = spotware._sent_[0]
    assert sent.orderType == 1
    assert sent.tradeSide == 2
    assert sent.symbolId == 3
    assert sent.volume == 750
def test_range_buy_order_sends_base_price_and_slippage(spotware):
    """A range buy sends the market-range order type with its base price and slippage in points."""
    spotware._responses_.append(_execution(order_id=14))
    spotware.execution.range_buy_order(symbol=1, volume=1000, base_price=1.2345, slippage_points=5)
    sent = spotware._sent_[0]
    assert sent.orderType == 5
    assert sent.tradeSide == 1
    assert sent.baseSlippagePrice == pytest.approx(1.2345)
    assert sent.slippageInPoints == 5
def test_range_sell_order_sets_sell_side(spotware):
    """A range sell uses the sell side."""
    spotware._responses_.append(_execution(order_id=15))
    spotware.execution.range_sell_order(symbol=1, volume=1000, base_price=1.2, slippage_points=3)
    sent = spotware._sent_[0]
    assert sent.orderType == 5
    assert sent.tradeSide == 2
def test_limit_buy_order_sends_limit_price_and_tif(spotware):
    """A limit buy sends its limit price and its time in force."""
    spotware._responses_.append(_execution(order_id=21))
    spotware.execution.limit_buy_order(symbol=1, volume=1000, price=1.1, time_in_force="GoodTillCancel")
    sent = spotware._sent_[0]
    assert sent.orderType == 2
    assert sent.tradeSide == 1
    assert sent.limitPrice == pytest.approx(1.1)
    assert sent.timeInForce == 2
def test_limit_sell_order_with_expiration(spotware):
    """A limit sell with a good-till-date time in force sends the expiration as epoch milliseconds."""
    spotware._responses_.append(_execution(order_id=22))
    expiration = datetime(2030, 1, 1, tzinfo=timezone.utc)
    spotware.execution.limit_sell_order(symbol=1, volume=1000, price=1.2, time_in_force=TimeInForce.GoodTillDate, expiration=expiration)
    sent = spotware._sent_[0]
    assert sent.orderType == 2
    assert sent.tradeSide == 2
    assert sent.limitPrice == pytest.approx(1.2)
    assert sent.timeInForce == 1
    assert sent.expirationTimestamp == 1893456000000
def test_stop_buy_order_sends_stop_price(spotware):
    """A stop buy sends its stop price and no slippage."""
    spotware._responses_.append(_execution(order_id=31))
    spotware.execution.stop_buy_order(symbol=1, volume=1000, price=1.3)
    sent = spotware._sent_[0]
    assert sent.orderType == 3
    assert sent.tradeSide == 1
    assert sent.stopPrice == pytest.approx(1.3)
    assert not sent.HasField("slippageInPoints")
def test_a_side_alias_takes_positional_arguments(spotware):
    """A side alias accepts the symbol, volume and price as positional arguments."""
    spotware._responses_.append(_execution(order_id=33))
    spotware.execution.stop_sell_order(1, 1000, 1.1)
    sent = spotware._sent_[0]
    assert sent.tradeSide == 2 and sent.symbolId == 1 and sent.volume == 100000 and sent.stopPrice == pytest.approx(1.1)
def test_stop_sell_order_sets_sell_side(spotware):
    """A stop sell uses the sell side."""
    spotware._responses_.append(_execution(order_id=32))
    spotware.execution.stop_sell_order(symbol=1, volume=1000, price=1.1)
    sent = spotware._sent_[0]
    assert sent.orderType == 3
    assert sent.tradeSide == 2
def test_stop_limit_buy_order_sends_the_limit_as_slippage(spotware):
    """A stop-limit buy sends its stop price and expresses the limit as slippage in points, with no limit price."""
    spotware._responses_.append(_execution(order_id=41))
    spotware.execution.stop_limit_buy_order(symbol=1, volume=1000, price=1.3, slippage_points=100)
    sent = spotware._sent_[0]
    assert sent.orderType == 6
    assert sent.tradeSide == 1
    assert sent.stopPrice == pytest.approx(1.3)
    assert sent.slippageInPoints == 100
    assert not sent.HasField("limitPrice")
def test_stop_limit_sell_order_sets_sell_side(spotware):
    """A stop-limit sell uses the sell side."""
    spotware._responses_.append(_execution(order_id=42))
    spotware.execution.stop_limit_sell_order(symbol=1, volume=1000, price=1.1, slippage_points=100)
    sent = spotware._sent_[0]
    assert sent.orderType == 6
    assert sent.tradeSide == 2
def test_market_order_passes_relative_sl_tp_and_flags(spotware):
    """Relative stop loss and take profit are sent in wire units instead of absolute prices, with the label, comment, client order ID and the trailing and guaranteed flags."""
    spotware._responses_.append(_execution(order_id=51))
    spotware.execution.market_order("BUY", symbol=1, volume=10, relative_stop_loss=0.005, relative_take_profit=0.01, label="L", comment="C", client_order_id="CID", trailing=True, guaranteed=True)
    sent = spotware._sent_[0]
    assert sent.relativeStopLoss == 500
    assert sent.relativeTakeProfit == 1000
    assert not sent.HasField("stopLoss")
    assert not sent.HasField("takeProfit")
    assert sent.label == "L"
    assert sent.comment == "C"
    assert sent.clientOrderId == "CID"
    assert sent.trailingStopLoss is True
    assert sent.guaranteedStopLoss is True
def _details_(order_id: int, **fields):
    """Builds an order-details response for an order with the given fields set.

    Args:
        order_id: The order ID.
        **fields: Further order fields by name.

    Returns:
        The response message.
    """
    response = ProtoOAOrderDetailsRes()
    response.order.orderId = order_id
    for name, value in fields.items(): setattr(response.order, name, value)
    return response

def _held_(position_id: int, **fields):
    """Builds a reconcile response holding one position with the given fields set.

    Args:
        position_id: The position ID.
        **fields: Further position fields by name.

    Returns:
        The response message.
    """
    response = ProtoOAReconcileRes()
    position = response.position.add()
    position.positionId = position_id
    for name, value in fields.items(): setattr(position, name, value)
    return response

def test_modify_order_sends_amend_request(spotware):
    """Modifying an order fetches its details and then sends an amend request with the new values."""
    spotware._responses_.extend([_details_(61), _execution(order_id=61)])
    spotware.execution.modify_order(order=61, volume=20, limit_price=1.25, stop_loss=1.0, take_profit=1.5, trailing=True)
    assert type(spotware._sent_[0]).__name__ == "ProtoOAOrderDetailsReq" and spotware._sent_[0].orderId == 61
    sent = spotware._sent_[1]
    assert type(sent).__name__ == "ProtoOAAmendOrderReq"
    assert sent.orderId == 61
    assert sent.volume == 2000
    assert sent.limitPrice == pytest.approx(1.25)
    assert sent.stopLoss == pytest.approx(1.0)
    assert sent.takeProfit == pytest.approx(1.5)
    assert sent.trailingStopLoss is True
def test_modify_order_resends_every_field_it_does_not_change(spotware):
    """An amend request repeats the order's current values for every field the caller leaves unchanged."""
    spotware._responses_.extend([_details_(62, limitPrice=1.2, stopLoss=1.0, takeProfit=1.5, expirationTimestamp=1790000000000, trailingStopLoss=True, slippageInPoints=100), _execution(order_id=62)])
    spotware.execution.modify_order(order=62, volume=20, stop_loss=0.9)
    sent = spotware._sent_[1]
    assert sent.volume == 2000 and sent.stopLoss == pytest.approx(0.9)
    assert sent.limitPrice == pytest.approx(1.2) and sent.takeProfit == pytest.approx(1.5) and sent.expirationTimestamp == 1790000000000 and sent.trailingStopLoss is True and sent.slippageInPoints == 100
    assert not sent.HasField("stopPrice") and not sent.HasField("relativeStopLoss")

def test_close_order_sends_cancel_request(spotware):
    """Closing an order sends a cancel request for it."""
    spotware._responses_.append(_execution(order_id=71))
    df = spotware.execution.close_order(order=71)
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOACancelOrderReq"
    assert sent.orderId == 71
    assert df["OrderID"][0] == 71
def test_modify_position_sends_amend_sltp_request(spotware):
    """Modifying a position fetches it and then sends an amend stop-loss and take-profit request."""
    spotware._responses_.extend([_held_(81), _execution(position_id=81)])
    spotware.execution.modify_position(position=81, stop_loss=1.0, take_profit=1.5, trailing=True)
    sent = spotware._sent_[1]
    assert type(sent).__name__ == "ProtoOAAmendPositionSLTPReq"
    assert sent.positionId == 81
    assert sent.stopLoss == pytest.approx(1.0)
    assert sent.takeProfit == pytest.approx(1.5)
    assert sent.trailingStopLoss is True
def test_modify_position_keeps_the_side_it_does_not_change(spotware):
    """Modifying only the stop loss keeps the position's current take profit and trailing flag."""
    spotware._responses_.extend([_held_(82, stopLoss=1.0, takeProfit=1.5, trailingStopLoss=False), _execution(position_id=82)])
    spotware.execution.modify_position(position=82, stop_loss=1.1)
    sent = spotware._sent_[1]
    assert sent.stopLoss == pytest.approx(1.1) and sent.takeProfit == pytest.approx(1.5) and sent.trailingStopLoss is False

def test_close_position_sends_close_request(spotware):
    """Closing a position sends a close request with the volume in wire units."""
    spotware._responses_.append(_execution(position_id=91, deal_id=301))
    df = spotware.execution.close_position(position=91, volume=10)
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOAClosePositionReq"
    assert sent.positionId == 91
    assert sent.volume == 1000
    assert df["PositionID"][0] == 91
    assert df["DealID"][0] == 301
def test_execution_frame_captures_order_error(spotware):
    """An order error answer gives a frame with the response type, error code, order ID and description."""
    err = ProtoOAOrderErrorEvent()
    err.ctidTraderAccountId = 123
    err.errorCode = "MARKET_CLOSED"
    err.orderId = 99
    err.description = "Market is closed"
    spotware._responses_.append(err)
    df = spotware.execution.market_order("BUY", symbol=1, volume=1000)
    assert df["ResponseType"][0] == "ProtoOAOrderErrorEvent"
    assert df["ErrorCode"][0] == "MARKET_CLOSED"
    assert df["OrderID"][0] == 99
    assert df["Description"][0] == "Market is closed"
def _reconcile_positions(items):
    """Builds a reconcile response of open positions.

    Args:
        items: Tuples of position ID, symbol ID, trade side and volume.

    Returns:
        The response message.
    """
    res = ProtoOAReconcileRes()
    res.ctidTraderAccountId = 123
    for pid, symbol_id, side, volume in items:
        p = res.position.add()
        p.positionId = pid
        p.tradeData.symbolId = symbol_id
        p.tradeData.volume = volume
        p.tradeData.tradeSide = side
        p.tradeData.openTimestamp = 1577836800000
        p.tradeData.guaranteedStopLoss = False
        p.positionStatus = 1
        p.price = 1.0
        p.swap = 0
        p.commission = 0
        p.marginRate = 1.0
        p.mirroringCommission = 0
        p.guaranteedStopLoss = False
        p.usedMargin = 0
        p.utcLastUpdateTimestamp = 1577836800000
        p.moneyDigits = 2
    return res
def _reconcile_orders(items):
    """Builds a reconcile response of pending market orders.

    Args:
        items: Tuples of order ID, symbol ID, trade side and volume.

    Returns:
        The response message.
    """
    res = ProtoOAReconcileRes()
    res.ctidTraderAccountId = 123
    for oid, symbol_id, side, volume in items:
        o = res.order.add()
        o.orderId = oid
        o.tradeData.symbolId = symbol_id
        o.tradeData.volume = volume
        o.tradeData.tradeSide = side
        o.tradeData.openTimestamp = 1577836800000
        o.tradeData.guaranteedStopLoss = False
        o.orderType = 1
        o.orderStatus = 1
        o.executedVolume = 0
        o.baseSlippagePrice = 0
        o.slippageInPoints = 0
        o.closingOrder = False
        o.timeInForce = 1
    return res
def test_market_order_batches_symbols_and_volumes(spotware):
    """Sequences of symbols and volumes send one order each and the frame has one row each."""
    spotware._responses_.append(_execution(order_id=101, position_id=201, deal_id=301))
    spotware._responses_.append(_execution(order_id=102, position_id=202, deal_id=302))
    spotware._responses_.append(_execution(order_id=103, position_id=203, deal_id=303))
    df = spotware.execution.market_order("BUY", symbol=[1, 2, 3], volume=[10, 20, 30])
    assert len(df) == 3
    assert len(spotware._sent_) == 3
    assert [s.symbolId for s in spotware._sent_] == [1, 2, 3]
    assert [s.volume for s in spotware._sent_] == [1000, 2000, 3000]
    assert all(s.tradeSide == 1 for s in spotware._sent_)
    assert df["OrderID"].to_list() == [101, 102, 103]
def test_market_order_broadcasts_scalars_against_sequence(spotware):
    """A scalar argument is repeated against a sequence argument."""
    spotware._responses_.append(_execution(order_id=111))
    spotware._responses_.append(_execution(order_id=112))
    spotware.execution.market_order(side=["BUY", "SELL"], symbol=5, volume=10)
    assert len(spotware._sent_) == 2
    assert [s.tradeSide for s in spotware._sent_] == [1, 2]
    assert [s.symbolId for s in spotware._sent_] == [5, 5]
    assert [s.volume for s in spotware._sent_] == [1000, 1000]
def test_batch_mismatched_lengths_raises(spotware):
    """Sequences of different lengths raise a `ValueError`."""
    with pytest.raises(ValueError):
        spotware.execution.market_order("BUY", symbol=[1, 2], volume=[1000, 2000, 3000])
def test_limit_order_batches_prices_and_tif(spotware):
    """A limit order batch sends one order for each price and volume."""
    spotware._responses_.append(_execution(order_id=121))
    spotware._responses_.append(_execution(order_id=122))
    spotware.execution.limit_order(side="BUY", symbol=[1, 2], volume=[5, 6], price=[1.1, 1.2])
    assert len(spotware._sent_) == 2
    assert [s.limitPrice for s in spotware._sent_] == pytest.approx([1.1, 1.2])
    assert [s.volume for s in spotware._sent_] == [500, 600]
def test_modify_order_batches(spotware):
    """Modifying several orders fetches and amends each one in turn."""
    spotware._responses_.extend([_details_(131), _execution(order_id=131), _details_(132), _execution(order_id=132)])
    spotware.execution.modify_order(order=[131, 132], volume=[15, 25])
    amends = spotware._sent_[1::2]
    assert len(spotware._sent_) == 4
    assert all(type(s).__name__ == "ProtoOAAmendOrderReq" for s in amends)
    assert [s.orderId for s in amends] == [131, 132]
    assert [s.volume for s in amends] == [1500, 2500]
def test_modify_position_batches(spotware):
    """Modifying several positions amends each one, repeating a scalar take profit."""
    spotware._responses_.extend([_held_(141), _execution(position_id=141), _held_(142), _execution(position_id=142)])
    spotware.execution.modify_position(position=[141, 142], stop_loss=[1.0, 1.1], take_profit=1.5)
    amends = spotware._sent_[1::2]
    assert len(spotware._sent_) == 4
    assert all(type(s).__name__ == "ProtoOAAmendPositionSLTPReq" for s in amends)
    assert [s.positionId for s in amends] == [141, 142]
    assert [s.stopLoss for s in amends] == pytest.approx([1.0, 1.1])
    assert [s.takeProfit for s in amends] == pytest.approx([1.5, 1.5])
def test_close_order_closes_all_when_no_args(spotware):
    """Closing orders without arguments reconciles and cancels every pending order."""
    spotware._responses_.append(_reconcile_orders([(301, 1, 1, 1000), (302, 2, 2, 2000)]))
    spotware._responses_.append(_execution(order_id=301))
    spotware._responses_.append(_execution(order_id=302))
    df = spotware.execution.close_order()
    assert len(df) == 2
    assert type(spotware._sent_[0]).__name__ == "ProtoOAReconcileReq"
    assert type(spotware._sent_[1]).__name__ == "ProtoOACancelOrderReq"
    assert type(spotware._sent_[2]).__name__ == "ProtoOACancelOrderReq"
    assert [s.orderId for s in spotware._sent_[1:]] == [301, 302]
def test_close_order_batches_ids(spotware):
    """A sequence of order IDs sends one cancel request for each."""
    spotware._responses_.append(_execution(order_id=311))
    spotware._responses_.append(_execution(order_id=312))
    df = spotware.execution.close_order(order=[311, 312])
    assert len(df) == 2
    assert all(type(s).__name__ == "ProtoOACancelOrderReq" for s in spotware._sent_)
    assert [s.orderId for s in spotware._sent_] == [311, 312]
def test_close_position_closes_all_when_no_args(spotware):
    """Closing positions without arguments reconciles and closes every open position at its full volume."""
    spotware._responses_.append(_reconcile_positions([(401, 1, 1, 1000), (402, 2, 2, 2000)]))
    spotware._responses_.append(_execution(position_id=401, deal_id=501))
    spotware._responses_.append(_execution(position_id=402, deal_id=502))
    df = spotware.execution.close_position()
    assert len(df) == 2
    assert type(spotware._sent_[0]).__name__ == "ProtoOAReconcileReq"
    assert type(spotware._sent_[1]).__name__ == "ProtoOAClosePositionReq"
    assert type(spotware._sent_[2]).__name__ == "ProtoOAClosePositionReq"
    assert [s.positionId for s in spotware._sent_[1:]] == [401, 402]
    assert [s.volume for s in spotware._sent_[1:]] == [1000, 2000]
def test_close_position_resolves_full_volume_when_missing(spotware):
    """Closing a position without a volume looks up its open volume."""
    spotware._responses_.append(_reconcile_positions([(411, 1, 1, 7500), (412, 2, 2, 3500)]))
    spotware._responses_.append(_execution(position_id=411, deal_id=601))
    spotware.execution.close_position(position=411)
    assert type(spotware._sent_[0]).__name__ == "ProtoOAReconcileReq"
    assert type(spotware._sent_[1]).__name__ == "ProtoOAClosePositionReq"
    assert spotware._sent_[1].positionId == 411
    assert spotware._sent_[1].volume == 7500
def test_close_position_batches_ids_and_volumes(spotware):
    """Sequences of position IDs and volumes send one close request each."""
    spotware._responses_.append(_execution(position_id=421, deal_id=701))
    spotware._responses_.append(_execution(position_id=422, deal_id=702))
    spotware.execution.close_position(position=[421, 422], volume=[5, 15])
    assert len(spotware._sent_) == 2
    assert all(type(s).__name__ == "ProtoOAClosePositionReq" for s in spotware._sent_)
    assert [s.positionId for s in spotware._sent_] == [421, 422]
    assert [s.volume for s in spotware._sent_] == [500, 1500]
def test_close_position_mismatched_lengths_raises(spotware):
    """Position and volume sequences of different lengths raise a `ValueError`."""
    spotware._responses_.append(_execution(position_id=431, deal_id=801))
    with pytest.raises(ValueError):
        spotware.execution.close_position(position=[431, 432], volume=[500])

def _refusal_(code, description):
    """Builds an order error event with no order or position ID.

    Args:
        code: The error code.
        description: The error description.

    Returns:
        The error event.
    """
    err = ProtoOAOrderErrorEvent()
    err.ctidTraderAccountId, err.errorCode, err.orderId, err.positionId, err.description = 123, code, 0, 0, description
    return err

def test_a_concurrent_modification_is_retried_until_the_order_is_accepted(spotware, monkeypatch):
    """An order refused for a concurrent modification is sent again until the server accepts it, and no subscriber is left registered."""
    # The stop loss reports its cancellation while each refusal is on its way, so neither try waits for the clock
    monkeypatch.setattr(type(spotware.execution), "_patience_", staticmethod(lambda: 60.0))
    def refused(request, api):
        """Pushes a stop-loss cancellation event and answers with a concurrent-modification refusal."""
        api.push(ProtoOAExecutionEvent(ctidTraderAccountId=123, executionType=5))
        return _refusal_("CONCURRENT_MODIFICATION", "Cannot modify position while Stop Loss/Take Profit order is pending execution")
    accepted = ProtoOAExecutionEvent()
    accepted.ctidTraderAccountId, accepted.executionType = 123, 2
    accepted.order.orderId = 77
    spotware._responses_.extend([refused, refused, accepted])
    df = spotware.execution.limit_buy_order(symbol=1, volume=1000, price=1.05)
    assert df["OrderID"][0] == 77 and len(spotware._sent_) == 3
    assert spotware._subscribers_ == []

def test_an_order_whose_stop_loss_never_settles_is_tried_once_more_and_then_refused(spotware, monkeypatch):
    """When the stop loss never settles, the order is tried once more and then returned as refused."""
    monkeypatch.setattr(type(spotware.execution), "_patience_", staticmethod(lambda: 0.05))
    spotware._responses_.extend([_refusal_("CONCURRENT_MODIFICATION", "Pending")] * 2)
    df = spotware.execution.limit_buy_order(symbol=1, volume=1000, price=1.05)
    assert df["ErrorCode"][0] == "CONCURRENT_MODIFICATION" and len(spotware._sent_) == 2

def test_a_refused_order_carries_no_identifier_and_is_not_retried(spotware):
    """A refusal other than a concurrent modification is returned at once, with no order or position ID."""
    spotware._responses_.append(_refusal_("NOT_ENOUGH_MONEY", "Not enough money"))
    df = spotware.execution.market_order("BUY", symbol=1, volume=1000)
    assert df["ErrorCode"][0] == "NOT_ENOUGH_MONEY" and df["OrderID"][0] is None and df["PositionID"][0] is None and len(spotware._sent_) == 1

def test_closing_a_position_that_is_not_open_names_it(spotware):
    """Closing a position that is not open raises a `LookupError` naming it."""
    spotware._responses_.append(ProtoOAReconcileRes(ctidTraderAccountId=123))
    with pytest.raises(LookupError, match="Position 91 is not open"):
        spotware.execution.close_position(position=91)