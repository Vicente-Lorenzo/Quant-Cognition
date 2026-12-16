"""Tests of the book API: accounts, account details, positions, orders, trades, PnL and cash flow, including trade paging."""
import pytest
from datetime import datetime, timezone

import Library.Market
import Library.Book
from Library.Spotware.Messages import (
    ProtoOACashFlowHistoryListRes,
    ProtoOADealListRes,
    ProtoOAGetAccountListByAccessTokenRes,
    ProtoOAGetPositionUnrealizedPnLRes,
    ProtoOAOrderDetailsRes,
    ProtoOAOrderListRes,
    ProtoOAReconcileRes,
    ProtoOATraderRes
)

def test_accounts_parses_response(spotware):
    """The accounts frame holds one row per account of the access token, and the request carries that token."""
    res = ProtoOAGetAccountListByAccessTokenRes()
    res.accessToken = "tok"
    a = res.ctidTraderAccount.add(); a.ctidTraderAccountId = 1001; a.isLive = False; a.traderLogin = 9001
    b = res.ctidTraderAccount.add(); b.ctidTraderAccountId = 1002; b.isLive = True; b.traderLogin = 9002
    spotware._responses_.append(res)
    df = spotware.book.accounts()
    assert len(df) == 2
    assert df["AccountID"].to_list() == [1001, 1002]
    assert df["IsLive"].to_list() == [False, True]
    assert type(spotware._sent_[0]).__name__ == "ProtoOAGetAccountListByAccessTokenReq"
    assert spotware._sent_[0].accessToken == "test_token"
def test_account_scales_balance_by_money_digits(spotware):
    """The account detail scales the balance and leverage and decodes the account type and margin mode."""
    res = ProtoOATraderRes()
    res.ctidTraderAccountId = 123
    t = res.trader
    t.ctidTraderAccountId = 123
    t.traderLogin = 9001
    t.brokerName = "Test Broker"
    t.depositAssetId = 1
    t.balance = 1000000
    t.balanceVersion = 1
    t.managerBonus = 0
    t.ibBonus = 0
    t.nonWithdrawableBonus = 0
    t.swapFree = False
    t.leverageInCents = 10000
    t.accountType = 0
    t.totalMarginCalculationType = 0
    t.maxLeverage = 30000
    t.frenchRisk = False
    t.registrationTimestamp = 0
    t.isLimitedRisk = False
    t.moneyDigits = 2
    spotware._responses_.append(res)
    df = spotware.book.account()
    assert len(df) == 1
    assert df["AccountID"][0] == 123
    assert df["Balance"][0] == pytest.approx(10000.0)
    assert df["TraderLogin"][0] == 9001
    assert df["BrokerName"][0] == "Test Broker"
    assert df["AccountType"][0] == "Hedged"
    assert df["MarginMode"][0] == "Max"
    assert df["Leverage"][0] == pytest.approx(100.0)
    assert df["MoneyDigits"][0] == 2
def test_position_filters_by_id(spotware):
    """Requesting one position by ID returns only that position, with its symbol and direction."""
    res = ProtoOAReconcileRes()
    res.ctidTraderAccountId = 123
    p1 = res.position.add()
    p1.positionId = 111
    p1.tradeData.symbolId = 1
    p1.tradeData.volume = 1000
    p1.tradeData.tradeSide = 1
    p1.tradeData.openTimestamp = 1577836800000
    p1.tradeData.guaranteedStopLoss = False
    p1.positionStatus = 1
    p1.price = 1.0
    p1.swap = 0
    p1.commission = -100
    p1.marginRate = 1.0
    p1.mirroringCommission = 0
    p1.guaranteedStopLoss = False
    p1.usedMargin = 10000
    p1.utcLastUpdateTimestamp = 1577836800000
    p1.moneyDigits = 2
    p2 = res.position.add()
    p2.positionId = 222
    p2.tradeData.symbolId = 2
    p2.tradeData.volume = 2000
    p2.tradeData.tradeSide = 2
    p2.tradeData.openTimestamp = 1577836800000
    p2.tradeData.guaranteedStopLoss = False
    p2.positionStatus = 1
    p2.price = 1.2
    p2.swap = 0
    p2.commission = -200
    p2.marginRate = 1.0
    p2.mirroringCommission = 0
    p2.guaranteedStopLoss = False
    p2.usedMargin = 20000
    p2.utcLastUpdateTimestamp = 1577836800000
    p2.moneyDigits = 2
    spotware._responses_.append(res)
    df = spotware.book.position(id=222)
    assert len(df) == 1
    assert df["PositionID"][0] == 222
    assert df["Symbol"][0] == 2
    assert df["Direction"][0] == "Sell"
    assert type(spotware._sent_[0]).__name__ == "ProtoOAReconcileReq"
def test_positions_parses_reconcile(spotware):
    """Positions decode from the reconcile response, with volume, price, commission and margin scaled."""
    res = ProtoOAReconcileRes()
    res.ctidTraderAccountId = 123
    p = res.position.add()
    p.positionId = 555
    p.tradeData.symbolId = 1
    p.tradeData.volume = 10000
    p.tradeData.tradeSide = 1
    p.tradeData.openTimestamp = 1577836800000
    p.tradeData.label = "L1"
    p.tradeData.comment = "c"
    p.tradeData.guaranteedStopLoss = False
    p.positionStatus = 1
    p.swap = 0
    p.price = 1.05
    p.commission = -200
    p.marginRate = 1.0
    p.mirroringCommission = 0
    p.guaranteedStopLoss = False
    p.usedMargin = 50000
    p.utcLastUpdateTimestamp = 1577836800000
    p.moneyDigits = 2
    spotware._responses_.append(res)
    df = spotware.book.positions()
    assert len(df) == 1
    assert df["PositionID"][0] == 555
    assert df["Symbol"][0] == 1
    assert df["Direction"][0] == "Buy"
    assert df["Volume"][0] == pytest.approx(100.0)
    assert df["EntryPrice"][0] == pytest.approx(1.05)
    assert df["CommissionPnL"][0] == pytest.approx(-2.0)
    assert df["UsedMargin"][0] == pytest.approx(500.0)
def test_order_fetches_single_by_id(spotware):
    """Requesting one order by ID sends an order-details request and returns one row."""
    res = ProtoOAOrderDetailsRes()
    res.ctidTraderAccountId = 123
    o = res.order
    o.orderId = 42
    o.tradeData.symbolId = 3
    o.tradeData.volume = 2500
    o.tradeData.tradeSide = 1
    o.tradeData.openTimestamp = 1577836800000
    o.tradeData.guaranteedStopLoss = False
    o.orderType = 2
    o.orderStatus = 3
    o.executedVolume = 2500
    o.baseSlippagePrice = 0
    o.slippageInPoints = 0
    o.closingOrder = False
    o.timeInForce = 1
    spotware._responses_.append(res)
    df = spotware.book.order(id=42)
    assert len(df) == 1
    assert df["OrderID"][0] == 42
    assert df["Symbol"][0] == 3
    assert df["Direction"][0] == "Buy"
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOAOrderDetailsReq"
    assert sent.orderId == 42
def test_orders_pending_via_reconcile(spotware):
    """Pending orders come from a reconcile request."""
    res = ProtoOAReconcileRes()
    res.ctidTraderAccountId = 123
    o = res.order.add()
    o.orderId = 1
    o.tradeData.symbolId = 5
    o.tradeData.volume = 1000
    o.tradeData.tradeSide = 2
    o.tradeData.openTimestamp = 1577836800000
    o.tradeData.guaranteedStopLoss = False
    o.orderType = 1
    o.orderStatus = 1
    o.executedVolume = 0
    o.baseSlippagePrice = 0
    o.slippageInPoints = 0
    o.closingOrder = False
    o.timeInForce = 1
    spotware._responses_.append(res)
    df = spotware.book.orders()
    assert len(df) == 1
    assert df["OrderID"][0] == 1
    assert df["Symbol"][0] == 5
    assert df["Direction"][0] == "Sell"
    assert type(spotware._sent_[0]).__name__ == "ProtoOAReconcileReq"
def test_orders_historical_with_range(spotware):
    """Orders over a time range come from an order-list request that carries the start time."""
    res = ProtoOAOrderListRes()
    res.ctidTraderAccountId = 123
    o = res.order.add()
    o.orderId = 2
    o.tradeData.symbolId = 7
    o.tradeData.volume = 5000
    o.tradeData.tradeSide = 1
    o.tradeData.openTimestamp = 1577836800000
    o.tradeData.guaranteedStopLoss = False
    o.orderType = 2
    o.orderStatus = 3
    o.executedVolume = 5000
    o.baseSlippagePrice = 0
    o.slippageInPoints = 0
    o.closingOrder = False
    o.timeInForce = 1
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.book.orders(
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc)
    )
    assert len(df) == 1
    assert df["OrderID"][0] == 2
    assert df["Direction"][0] == "Buy"
    assert type(spotware._sent_[0]).__name__ == "ProtoOAOrderListReq"
    assert spotware._sent_[0].fromTimestamp == 1577836800000
def test_trade_filters_single_closing_deal_by_id(spotware):
    """Requesting one trade by ID returns only that closing deal, with the direction of its position."""
    res = ProtoOADealListRes()
    res.ctidTraderAccountId = 123
    other = res.deal.add()
    other.dealId = 800
    other.orderId = 3
    other.positionId = 777
    other.volume = 500
    other.filledVolume = 500
    other.symbolId = 1
    other.createTimestamp = 1577836800000
    other.executionTimestamp = 1577836800000
    other.utcLastUpdateTimestamp = 1577836800000
    other.executionPrice = 1.1
    other.tradeSide = 1
    other.dealStatus = 2
    other.moneyDigits = 2
    oc = other.closePositionDetail
    oc.entryPrice = 1.09
    oc.grossProfit = 1000
    oc.swap = 0
    oc.commission = -100
    oc.balance = 100000
    oc.closedVolume = 500
    d = res.deal.add()
    d.dealId = 801
    d.orderId = 4
    d.positionId = 778
    d.volume = 1000
    d.filledVolume = 1000
    d.symbolId = 2
    d.createTimestamp = 1577923200000
    d.executionTimestamp = 1577923200000
    d.utcLastUpdateTimestamp = 1577923200000
    d.executionPrice = 1.21
    d.tradeSide = 2
    d.dealStatus = 2
    d.moneyDigits = 2
    dc = d.closePositionDetail
    dc.entryPrice = 1.20
    dc.grossProfit = 5000
    dc.swap = 0
    dc.commission = -150
    dc.balance = 110000
    dc.closedVolume = 1000
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.book.trade(
        id=801,
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 3, tzinfo=timezone.utc)
    )
    assert len(df) == 1
    assert df["TradeID"][0] == 801
    assert df["PositionID"][0] == 778
    assert df["Symbol"][0] == 2
    assert df["Direction"][0] == "Buy"
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOADealListReq"
def test_trades_filters_to_closing_deals(spotware):
    """Trades keep only the closing deals and derive entry and exit prices, PnL components and exit balance in money units."""
    res = ProtoOADealListRes()
    res.ctidTraderAccountId = 123
    opening = res.deal.add()
    opening.dealId = 699
    opening.orderId = 1
    opening.positionId = 555
    opening.volume = 1000
    opening.filledVolume = 1000
    opening.symbolId = 1
    opening.createTimestamp = 1577836800000
    opening.executionTimestamp = 1577836800000
    opening.utcLastUpdateTimestamp = 1577836800000
    opening.executionPrice = 1.04
    opening.tradeSide = 1
    opening.dealStatus = 2
    opening.moneyDigits = 2
    d = res.deal.add()
    d.dealId = 700
    d.orderId = 2
    d.positionId = 555
    d.volume = 1000
    d.filledVolume = 1000
    d.symbolId = 1
    d.createTimestamp = 1577923200000
    d.executionTimestamp = 1577923200500
    d.utcLastUpdateTimestamp = 1577923200500
    d.executionPrice = 1.05
    d.tradeSide = 2
    d.dealStatus = 2
    d.marginRate = 1.0
    d.commission = -300
    d.baseToUsdConversionRate = 1.0
    d.moneyDigits = 2
    close = d.closePositionDetail
    close.entryPrice = 1.04
    close.grossProfit = 10000
    close.swap = -50
    close.commission = -300
    close.balance = 1009650
    close.quoteToDepositConversionRate = 1.0
    close.closedVolume = 1000
    close.balanceVersion = 2
    res.hasMore = False
    spotware._responses_.append(res)
    df = spotware.book.trades(
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc)
    )
    assert len(df) == 1
    assert df["TradeID"][0] == 700
    assert df["PositionID"][0] == 555
    assert df["Symbol"][0] == 1
    assert df["Direction"][0] == "Buy"
    assert df["EntryPrice"][0] == pytest.approx(1.04)
    assert df["ExitPrice"][0] == pytest.approx(1.05)
    assert df["GrossPnL"][0] == pytest.approx(100.0)
    assert df["CommissionPnL"][0] == pytest.approx(-3.0)
    assert df["SwapPnL"][0] == pytest.approx(-0.5)
    assert df["NetPnL"][0] == pytest.approx(96.5)
    assert df["ExitBalance"][0] == pytest.approx(10096.5)
    sent = spotware._sent_[0]
    assert type(sent).__name__ == "ProtoOADealListReq"
    assert sent.maxRows == 1000
    assert sent.fromTimestamp == 1577836800000
def test_pnl_scales_by_money_digits(spotware):
    """Unrealized PnL values are scaled by the money digits."""
    res = ProtoOAGetPositionUnrealizedPnLRes()
    res.ctidTraderAccountId = 123
    res.moneyDigits = 2
    p = res.positionUnrealizedPnL.add()
    p.positionId = 555
    p.grossUnrealizedPnL = 12500
    p.netUnrealizedPnL = 12300
    spotware._responses_.append(res)
    df = spotware.book.pnl()
    assert len(df) == 1
    assert df["PositionID"][0] == 555
    assert df["GrossPnL"][0] == pytest.approx(125.0)
    assert df["NetPnL"][0] == pytest.approx(123.0)
def test_cashflow_parses_entries(spotware):
    """Cash flow entries decode balance and delta in money units and the operation type by name."""
    res = ProtoOACashFlowHistoryListRes()
    res.ctidTraderAccountId = 123
    h = res.depositWithdraw.add()
    h.operationType = 1
    h.balanceHistoryId = 1
    h.balance = 100000
    h.delta = 50000
    h.changeBalanceTimestamp = 1577836800000
    h.moneyDigits = 2
    spotware._responses_.append(res)
    df = spotware.book.cashflow(
        start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        stop=datetime(2020, 1, 2, tzinfo=timezone.utc)
    )
    assert len(df) == 1
    assert df["Balance"][0] == pytest.approx(1000.0)
    assert df["Delta"][0] == pytest.approx(500.0)
    assert df["OperationType"][0] == "Withdraw"
    assert type(spotware._sent_[0]).__name__ == "ProtoOACashFlowHistoryListReq"
def _closing_(res, deal_id, stamp):
    """Adds a closing deal of position 555 to a deal-list response.

    Args:
        res: The deal-list response to extend.
        deal_id: The deal ID, also used as the order ID.
        stamp: The create, execution and last-update timestamp.
    """
    d = res.deal.add()
    d.dealId, d.orderId, d.positionId, d.volume, d.filledVolume, d.symbolId = deal_id, deal_id, 555, 1000, 1000, 1
    d.createTimestamp = d.executionTimestamp = d.utcLastUpdateTimestamp = stamp
    d.executionPrice, d.tradeSide, d.dealStatus, d.moneyDigits = 1.05, 2, 2, 2
    close = d.closePositionDetail
    close.entryPrice, close.grossProfit, close.swap, close.commission, close.balance = 1.04, 100, 0, 0, 1000000
    close.quoteToDepositConversionRate, close.closedVolume, close.balanceVersion = 1.0, 1000, 2
def _page_(stamps, more):
    """Builds a deal-list page of closing deals.

    Args:
        stamps: The timestamps, one closing deal each, also used as their IDs.
        more: Whether the page reports more data.

    Returns:
        The response message.
    """
    res = ProtoOADealListRes()
    res.ctidTraderAccountId = 123
    for stamp in stamps: _closing_(res, stamp, stamp)
    res.hasMore = more
    return res
def test_trades_follow_has_more_backwards_through_a_newest_first_listing(spotware):
    """While a page reports more data, trades request the next page ending at the oldest stamp, and a deal listed twice is kept once."""
    spotware._responses_.extend([_page_([1577923203000, 1577923202000], True), _page_([1577923202000, 1577923201000], False)])
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3), rows=2)
    assert sorted(df["TradeID"].to_list()) == [1577923201000, 1577923202000, 1577923203000]
    assert spotware._sent_[1].toTimestamp == 1577923202000 and spotware._sent_[1].fromTimestamp == spotware._sent_[0].fromTimestamp
def test_trades_step_past_a_page_the_inclusive_bound_serves_again(spotware):
    """When the inclusive end bound returns the same page again, the next request moves the bound back by one millisecond."""
    spotware._responses_.extend([_page_([1577923203000], True), _page_([1577923203000], True), _page_([1577923202000], True), _page_([1577923202000], True), _page_([1577923201000], False)])
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3), rows=1)
    assert sorted(df["TradeID"].to_list()) == [1577923201000, 1577923202000, 1577923203000]
    assert [sent.toTimestamp for sent in spotware._sent_[1:4]] == [1577923203000, 1577923202999, 1577923202000]
def test_trades_lower_the_bound_even_when_a_page_ignores_it(spotware):
    """The end bound keeps moving back one millisecond at a time even when the server keeps returning the same page."""
    spotware._responses_.extend([_page_([1577923203000], True), _page_([1577923203000], True), _page_([1577923203000], True), _page_([], True)])
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3), rows=1)
    assert df["TradeID"].to_list() == [1577923203000]
    assert [sent.toTimestamp for sent in spotware._sent_[1:]] == [1577923203000, 1577923202999, 1577923202998]
def test_trades_stop_on_an_empty_page(spotware):
    """Paging stops at an empty page."""
    spotware._responses_.extend([_page_([1577923201000], True), _page_([], True)])
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3), rows=1)
    assert df["TradeID"].to_list() == [1577923201000] and len(spotware._sent_) == 2
def test_trades_stop_once_the_bound_passes_the_start(spotware):
    """Paging stops once the end bound reaches the start time."""
    spotware._responses_.extend([_page_([1577836800000], True), _page_([1577836800000], True)])
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3), rows=1)
    assert df["TradeID"].to_list() == [1577836800000] and len(spotware._sent_) == 2
def test_trade_net_pnl_is_summed_in_money_units_before_it_is_decoded(spotware):
    """Net PnL is summed as integers in money units and then scaled, so it carries no float rounding error."""
    res = _page_([1577923201000], False)
    res.deal[0].closePositionDetail.grossProfit, res.deal[0].closePositionDetail.commission = -2, -10
    spotware._responses_.append(res)
    df = spotware.book.trades(start=datetime(2020, 1, 1), stop=datetime(2020, 1, 3))
    assert df["NetPnL"][0] == -0.12 and -0.02 + -0.1 != -0.12