"""Tests of the book lifecycle: opening, updating, modifying and closing orders, positions and trades."""
import pytest
from datetime import datetime, timedelta
from Library.Universe.Contract import ContractAPI
from Library.Universe.Security import SecurityAPI
from Library.Market.Tick import TickAPI
from Library.Market.Bar import BarAPI
from Library.Market.Point import PointAPI
from Library.Market.Price import Direction
from Library.Book.Account import AccountAPI
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI, PositionType
from Library.Book.Trade import TradeAPI
from Library.Book.PnL import PnLAPI
from Library.Book.Order import OrderAPI, OrderType, OrderStatus, TimeInForce

ENTRY_DT = datetime(2026, 5, 1, 12, 0, 0)
EXIT_DT = datetime(2026, 5, 1, 14, 0, 0)

@pytest.fixture
def env():
    """Builds a book with a EURUSD-like contract, a security and a 10000 account.

    Returns:
        A dictionary with the `account`, `security`, `contract` and `book`.
    """
    contract = ContractAPI(PipSize=0.0001, PointSize=0.00001, Digits=5, LotSize=100000)
    security = SecurityAPI()
    security._contract_ = contract
    account = AccountAPI(Balance=10000.0)
    book = BookAPI()
    book._account_ = account
    book._security_ = security
    return {"account": account, "security": security, "contract": contract, "book": book}

def make_position(env, uid=1001, direction=Direction.Buy, volume=100000.0, entry=1.0500, sl=None, tp=None):
    """Builds a normal position on the environment's security.

    Args:
        env: The environment fixture.
        uid: The position identifier.
        direction: The position direction.
        volume: The position volume.
        entry: The entry price.
        sl: The stop-loss price.
        tp: The take-profit price.

    Returns:
        The position, entered at `ENTRY_DT` with a commission of -2.
    """
    return PositionAPI(
        UID=uid,
        Type=PositionType.Normal,
        Direction=direction,
        Volume=volume,
        Quantity=1.0,
        Security=env["security"],
        EntryTimestamp=ENTRY_DT,
        EntryPrice=entry,
        StopLossPrice=sl,
        TakeProfitPrice=tp,
        GrossPnL=0.0,
        CommissionPnL=-2.0,
        SwapPnL=0.0,
        NetPnL=0.0,
    )

def make_tick(env, ts, ask, bid):
    """Builds a tick on the environment's security.

    Args:
        env: The environment fixture.
        ts: The tick timestamp.
        ask: The ask price.
        bid: The bid price.

    Returns:
        The tick.
    """
    return TickAPI(Security=env["security"], Timestamp=ts, Ask=ask, Bid=bid)

def make_point(env, ts, ask, bid):
    """Builds a point whose ask and bid come from one tick.

    Args:
        env: The environment fixture.
        ts: The tick timestamp.
        ask: The ask price.
        bid: The bid price.

    Returns:
        The point.
    """
    tick = make_tick(env, ts, ask, bid)
    return PointAPI(AskTick=tick, BidTick=tick)

def make_bar(env, ts, open_ask, open_bid, high_ask, high_bid, low_ask, low_bid, close_ask, close_bid):
    """Builds a bar from the open, high, low and close points, each given as an ask and a bid.

    Args:
        env: The environment fixture.
        ts: The bar timestamp.
        open_ask: The open ask price.
        open_bid: The open bid price.
        high_ask: The high ask price.
        high_bid: The high bid price.
        low_ask: The low ask price.
        low_bid: The low bid price.
        close_ask: The close ask price.
        close_bid: The close bid price.

    Returns:
        The bar.
    """
    return BarAPI(Security=env["security"], Timestamp=ts, OpenPoint=make_point(env, ts, open_ask, open_bid), HighPoint=make_point(env, ts, high_ask, high_bid), LowPoint=make_point(env, ts, low_ask, low_bid), ClosePoint=make_point(env, ts, close_ask, close_bid))

def make_trade(env, uid=2001, direction=Direction.Buy, volume=100000.0, entry=1.0500, exit_price=1.0550, net=500.0, gross=502.0, comm=-2.0, exit_ts=EXIT_DT):
    """Builds a normal trade on the environment's security, entered at `ENTRY_DT`.

    Args:
        env: The environment fixture.
        uid: The trade identifier.
        direction: The trade direction.
        volume: The closed volume.
        entry: The entry price.
        exit_price: The exit price.
        net: The net profit and loss.
        gross: The gross profit and loss.
        comm: The commission profit and loss.
        exit_ts: The exit timestamp.

    Returns:
        The trade.
    """
    return TradeAPI(
        UID=uid,
        Type=PositionType.Normal,
        Direction=direction,
        Volume=volume,
        Quantity=1.0,
        Security=env["security"],
        EntryTimestamp=ENTRY_DT,
        EntryPrice=entry,
        ExitTimestamp=exit_ts,
        ExitPrice=exit_price,
        GrossPnL=gross,
        CommissionPnL=comm,
        SwapPnL=0.0,
        NetPnL=net,
    )

def test_open_position_initializes_entry_and_mid_balance(env):
    """Opening a position stamps its entry and mid balances with the account balance and stores it."""
    pf = env["book"]
    pos = make_position(env)
    pf.open_position(order_uid=999, position=pos)
    assert pos.EntryBalance == 10000.0
    assert pos.MidBalance == 10000.0
    assert pos.UID in pf._positions_

def test_open_position_consumes_pending_order(env):
    """Opening a position removes the pending order that produced it."""
    pf = env["book"]
    order = OrderAPI(UID=42, Direction=Direction.Buy, OrderType=OrderType.Market, OrderStatus=OrderStatus.Accepted, TimeInForce=TimeInForce.GoodTillCancel, Volume=100000.0, Security=env["security"])
    pf.open_order(order)
    assert 42 in pf._orders_
    pos = make_position(env)
    pf.open_position(order_uid=42, position=pos)
    assert 42 not in pf._orders_

def test_update_data_tick_long_creates_runup_drawdown(env):
    """A tick marks a long position at the bid and starts its run-up and drawdown extremes."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    tick = make_tick(env, ENTRY_DT + timedelta(minutes=5), ask=1.0560, bid=1.0555)
    pf.update_data(tick)
    assert pos.MaxEquityRunupPrice is not None and pos.MaxEquityRunupPrice.Price == pytest.approx(1.0555)
    assert pos.MaxEquityDrawdownPrice is not None and pos.MaxEquityDrawdownPrice.Price == pytest.approx(1.0555)
    assert pos.MaxEquityRunupPnL is not None and pos.MaxEquityRunupPnL.PnL is not None
    assert pos.MaxEquityDrawdownPnL is not None and pos.MaxEquityDrawdownPnL.PnL is not None
    assert pos.NetPnL.PnL == pytest.approx((1.0555 - 1.0500) * 100000.0 - 2.0)

def test_update_data_marks_an_averaged_position_at_its_exact_average(env):
    """An averaged position is marked against its exact average price while its entry price stays as reported."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.32335)
    pos._average_price_ = 1.323345
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=5), ask=1.32347, bid=1.32345))
    assert pos.NetPnL.PnL == pytest.approx((1.32345 - 1.323345) * 100000.0 - 2.0)
    assert pos.EntryPrice.Price == 1.32335

def test_update_data_tick_short_uses_ask(env):
    """A tick marks a short position at the ask."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Sell, entry=1.0500)
    pf.open_position(0, pos)
    tick = make_tick(env, ENTRY_DT + timedelta(minutes=5), ask=1.0480, bid=1.0475)
    pf.update_data(tick)
    assert pos.NetPnL.PnL == pytest.approx((1.0500 - 1.0480) * 100000.0 - 2.0)
    assert pos.MaxEquityRunupPrice.Price == pytest.approx(1.0480)
    assert pos.MaxEquityDrawdownPrice.Price == pytest.approx(1.0480)

def test_update_data_running_extremes_track_correctly(env):
    """The run-up and drawdown extremes keep the best and worst prices across ticks."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0560, bid=1.0555))
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=2), ask=1.0480, bid=1.0475))
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=3), ask=1.0520, bid=1.0515))
    assert pos.MaxEquityRunupPrice.Price == pytest.approx(1.0555)
    assert pos.MaxEquityDrawdownPrice.Price == pytest.approx(1.0475)
    assert pos.MaxEquityRunupPnL.PnL > 0
    assert pos.MaxEquityDrawdownPnL.PnL < 0

def test_update_data_bar_uses_high_low_extremes_long(env):
    """A bar marks a long position at its close and takes its extremes from the bar high and low bids."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    bar = make_bar(env, ENTRY_DT + timedelta(minutes=10), open_ask=1.0510, open_bid=1.0508, high_ask=1.0600, high_bid=1.0598, low_ask=1.0420, low_bid=1.0418, close_ask=1.0530, close_bid=1.0528)
    pf.update_data(bar)
    assert pos.MaxEquityRunupPrice.Price == pytest.approx(1.0598)
    assert pos.MaxEquityDrawdownPrice.Price == pytest.approx(1.0418)
    assert pos.NetPnL.PnL == pytest.approx((1.0528 - 1.0500) * 100000.0 - 2.0)

def test_update_data_bar_uses_high_low_extremes_short(env):
    """A bar takes the extremes of a short position from the bar low and high asks."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Sell, entry=1.0500)
    pf.open_position(0, pos)
    bar = make_bar(env, ENTRY_DT + timedelta(minutes=10), open_ask=1.0510, open_bid=1.0508, high_ask=1.0600, high_bid=1.0598, low_ask=1.0420, low_bid=1.0418, close_ask=1.0530, close_bid=1.0528)
    pf.update_data(bar)
    assert pos.MaxEquityRunupPrice.Price == pytest.approx(1.0420)
    assert pos.MaxEquityDrawdownPrice.Price == pytest.approx(1.0600)

def test_update_data_skips_positions_without_netpnl(env):
    """A position without a net profit and loss is left unmarked by an update."""
    pf = env["book"]
    pos = PositionAPI(UID=1, Type=PositionType.Normal, Direction=Direction.Buy, Volume=100000.0, Security=env["security"], EntryTimestamp=ENTRY_DT, EntryPrice=1.0500)
    pf._positions_[1] = pos
    tick = make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0560, bid=1.0555)
    pf.update_data(tick)
    assert pos.NetPnL is None

def test_close_position_full_propagates_state(env):
    """A full close removes the position, stores the trade with the position's extremes and balances, and updates the account balance."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    for ask, bid in [(1.0560, 1.0555), (1.0480, 1.0475), (1.0520, 1.0515)]:
        pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=ask, bid=bid))
    trade = make_trade(env, exit_price=1.0550, net=498.0)
    pf.close_position(pos.UID, None, trade)
    assert pos.UID not in pf._positions_
    assert trade in pf._trades_
    assert trade.MaxEquityRunupPrice is not None and trade.MaxEquityRunupPrice.Price == pytest.approx(1.0555)
    assert trade.MaxEquityDrawdownPrice is not None and trade.MaxEquityDrawdownPrice.Price == pytest.approx(1.0475)
    assert trade.MaxEquityRunupPnL is not None
    assert trade.MaxEquityDrawdownPnL is not None
    assert trade.EntryBalance == 10000.0
    assert trade.ExitBalance == pytest.approx(10498.0)
    assert trade.MidBalance == pytest.approx(10498.0)
    assert env["account"].Balance == pytest.approx(10498.0)
    assert trade.Position is pos

def test_close_position_inherits_entry_state_from_position(env):
    """A closing trade inherits its direction, type, security and entry from the position."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    trade = TradeAPI(UID=2001, Volume=100000.0, ExitTimestamp=EXIT_DT, ExitPrice=1.0550, GrossPnL=502.0, CommissionPnL=-2.0, SwapPnL=0.0, NetPnL=500.0)
    pf.close_position(pos.UID, None, trade)
    assert trade.Direction == Direction.Buy
    assert trade.Type == PositionType.Normal
    assert trade.Security is env["security"]
    assert trade.EntryTimestamp.DateTime == ENTRY_DT
    assert trade.EntryPrice.Price == pytest.approx(1.0500)

def test_close_position_exit_price_extends_extremes(env):
    """The exit price of a trade extends its run-up price extreme."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0510, bid=1.0508))
    trade = make_trade(env, exit_price=1.0700, net=1998.0)
    pf.close_position(pos.UID, None, trade)
    assert trade.MaxEquityRunupPrice.Price == pytest.approx(1.0700)

def test_close_position_exit_pnl_extends_extremes(env):
    """The exit profit of a trade extends its run-up profit extreme."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0510, bid=1.0508))
    trade = make_trade(env, exit_price=1.0700, net=1998.0)
    pf.close_position(pos.UID, None, trade)
    assert trade.MaxEquityRunupPnL.PnL == pytest.approx(1998.0)

def test_close_position_partial_single_partial(env):
    """A partial close keeps the remaining position with the original entry balance and the realized mid balance."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500, volume=100000.0)
    pf.open_position(0, pos)
    trade = make_trade(env, volume=50000.0, exit_price=1.0520, net=20.0, gross=22.0, comm=-2.0)
    remaining = PositionAPI(UID=pos.UID, Volume=50000.0)
    pf.close_position(pos.UID, remaining, trade)
    assert pos.UID in pf._positions_
    assert pf._positions_[pos.UID] is remaining
    assert trade.EntryBalance == 10000.0
    assert trade.MidBalance == pytest.approx(10020.0)
    assert trade.ExitBalance == pytest.approx(10020.0)
    assert remaining.EntryBalance == 10000.0
    assert remaining.MidBalance == pytest.approx(10020.0)
    assert remaining.Volume == 50000.0
    assert env["account"].Balance == pytest.approx(10020.0)

def test_close_position_partial_three_step_user_scenario(env):
    """Three successive closes accumulate the mid balance, keep the entry balance and leave the account at the sum of the profits."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500, volume=100000.0)
    pf.open_position(0, pos)
    trade1 = make_trade(env, uid=1, volume=50000.0, exit_price=1.0520, net=20.0)
    remaining1 = PositionAPI(UID=pos.UID, Volume=50000.0)
    pf.close_position(pos.UID, remaining1, trade1)
    assert trade1.EntryBalance == 10000.0
    assert trade1.MidBalance == pytest.approx(10020.0)
    assert trade1.ExitBalance == pytest.approx(10020.0)
    trade2 = make_trade(env, uid=2, volume=30000.0, exit_price=1.0510, net=10.0)
    remaining2 = PositionAPI(UID=pos.UID, Volume=20000.0)
    pf.close_position(pos.UID, remaining2, trade2)
    assert trade2.EntryBalance == 10000.0
    assert trade2.MidBalance == pytest.approx(10030.0)
    assert trade2.ExitBalance == pytest.approx(10030.0)
    trade3 = make_trade(env, uid=3, volume=20000.0, exit_price=1.0505, net=5.0)
    pf.close_position(pos.UID, None, trade3)
    assert trade3.EntryBalance == 10000.0
    assert trade3.MidBalance == pytest.approx(10035.0)
    assert trade3.ExitBalance == pytest.approx(10035.0)
    assert env["account"].Balance == pytest.approx(10035.0)
    assert pos.UID not in pf._positions_
    assert len(pf._trades_) == 3
    assert all(t.EntryBalance == 10000.0 for t in pf._trades_)

def test_close_position_partial_preserves_runup_drawdown_through_partials(env):
    """A partial close passes the position's run-up and drawdown extremes to both the trade and the remaining position."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500, volume=100000.0)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0560, bid=1.0555))
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=2), ask=1.0440, bid=1.0438))
    runup_before = pos.MaxEquityRunupPrice.Price
    drawdown_before = pos.MaxEquityDrawdownPrice.Price
    trade1 = make_trade(env, uid=1, volume=50000.0, exit_price=1.0520, net=20.0)
    remaining = PositionAPI(UID=pos.UID, Volume=50000.0)
    pf.close_position(pos.UID, remaining, trade1)
    assert remaining.MaxEquityRunupPrice is not None and remaining.MaxEquityRunupPrice.Price == runup_before
    assert remaining.MaxEquityDrawdownPrice is not None and remaining.MaxEquityDrawdownPrice.Price == drawdown_before
    assert trade1.MaxEquityRunupPrice.Price == runup_before
    assert trade1.MaxEquityDrawdownPrice.Price == drawdown_before

def test_close_position_loss_decreases_account_and_balances(env):
    """A losing close lowers the account balance and the trade's mid and exit balances."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    trade = make_trade(env, exit_price=1.0450, net=-502.0, gross=-500.0)
    pf.close_position(pos.UID, None, trade)
    assert env["account"].Balance == pytest.approx(9498.0)
    assert trade.MidBalance == pytest.approx(9498.0)
    assert trade.ExitBalance == pytest.approx(9498.0)

def test_modify_position_preserves_runup_drawdown_and_balance(env):
    """Modifying a position keeps its extremes, balances, direction and entry price."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0560, bid=1.0555))
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=2), ask=1.0440, bid=1.0438))
    runup_before = pos.MaxEquityRunupPrice.Price
    drawdown_before = pos.MaxEquityDrawdownPrice.Price
    midbal_before = pos.MidBalance
    new_pos = PositionAPI(UID=pos.UID, StopLossPrice=1.0400)
    pf.modify_position(new_pos)
    assert pf._positions_[pos.UID] is new_pos
    assert new_pos.MaxEquityRunupPrice.Price == runup_before
    assert new_pos.MaxEquityDrawdownPrice.Price == drawdown_before
    assert new_pos.EntryBalance == 10000.0
    assert new_pos.MidBalance == midbal_before
    assert new_pos.Direction == Direction.Buy
    assert new_pos.EntryPrice.Price == pytest.approx(1.0500)

def test_modify_position_keeps_explicit_overrides(env):
    """A value set on the modified position, such as its volume, is kept."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500, volume=100000.0)
    pf.open_position(0, pos)
    new_pos = PositionAPI(UID=pos.UID, Volume=50000.0)
    pf.modify_position(new_pos)
    assert new_pos.Volume == 50000.0

def test_open_modify_close_order_lifecycle(env):
    """An order is stored on open, replaced on modify, and moved to the history on close."""
    pf = env["book"]
    o = OrderAPI(UID=7, Direction=Direction.Buy, OrderType=OrderType.Limit, OrderStatus=OrderStatus.Accepted, TimeInForce=TimeInForce.GoodTillCancel, Volume=100000.0, Security=env["security"], LimitPrice=1.0400)
    pf.open_order(o)
    assert pf._orders_[7] is o
    o2 = OrderAPI(UID=7, Direction=Direction.Buy, OrderType=OrderType.Limit, OrderStatus=OrderStatus.Accepted, TimeInForce=TimeInForce.GoodTillCancel, Volume=100000.0, Security=env["security"], LimitPrice=1.0410)
    pf.modify_order(o2)
    assert pf._orders_[7] is o2
    o2.OrderStatus = OrderStatus.Filled
    pf.close_order(o2)
    assert 7 not in pf._orders_ and pf._history_ == [o2]
    assert pf.Orders["OrderStatus"].to_list() == ["Filled"]

def test_book_aggregate_realized_unrealized_net(env):
    """The book's realized and unrealized profits add up to its net profit."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=1), ask=1.0560, bid=1.0555))
    unrealized_open = pf.UnrealizedPnL
    trade = make_trade(env, exit_price=1.0550, net=498.0)
    pf.close_position(pos.UID, None, trade)
    pos2 = make_position(env, uid=1002, direction=Direction.Sell, entry=1.0600)
    pf.open_position(0, pos2)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(minutes=10), ask=1.0590, bid=1.0588))
    assert pf.RealizedPnL == pytest.approx(498.0)
    assert pf.UnrealizedPnL == pos2.NetPnL.PnL
    assert pf.NetPnL == pytest.approx(pf.RealizedPnL + pf.UnrealizedPnL)
    assert unrealized_open != 0

def test_side_equity_curves_decompose_the_account_curve(env):
    """The buy and sell equity curves add up to the account curve minus the opening balance, at every point."""
    pf = env["book"]
    pf.Account = env["account"]
    pf._initial_balance_ = env["account"].Balance
    buy = make_position(env, uid=1001, direction=Direction.Buy, entry=1.0500)
    sell = make_position(env, uid=1002, direction=Direction.Sell, entry=1.0600)
    pf.open_position(0, buy)
    pf.open_position(0, sell)
    pf.update_data(make_bar(env, ENTRY_DT + timedelta(hours=1), 1.0510, 1.0508, 1.0580, 1.0578, 1.0490, 1.0488, 1.0550, 1.0548))
    pf.update_data(make_bar(env, ENTRY_DT + timedelta(hours=2), 1.0550, 1.0548, 1.0620, 1.0618, 1.0530, 1.0528, 1.0600, 1.0598))
    pf.close_position(buy.UID, None, make_trade(env, uid=2001, direction=Direction.Buy, exit_price=1.0598, net=978.0))
    pf.update_data(make_bar(env, ENTRY_DT + timedelta(hours=3), 1.0600, 1.0598, 1.0650, 1.0648, 1.0560, 1.0558, 1.0570, 1.0568))
    origin = pf.InitialBalance
    total, long, short = pf.EquityCurve.Values, pf.BuyEquityCurve.Values, pf.SellEquityCurve.Values
    assert len(total) == len(long) == len(short) == 3
    assert all(abs(first + second - origin - value) < 1e-9 for first, second, value in zip(long, short, total))
    points = zip(pf.BuyEquityCurve._points_, pf.SellEquityCurve._points_, pf.EquityCurve._points_)
    assert all(abs(first + second - origin - value) < 1e-9 for first, second, value in points)
    assert pf.BuyRealizedPnL == 978.0 and pf.SellRealizedPnL == 0.0
    assert pf.SellEquityCurve.MaxDrawdownValue > 0.0 and pf.BuyEquityCurve.MaxRunupValue > 0.0
    assert pf.EquityCurve.MaxDrawdownValue <= pf.SellEquityCurve.MaxDrawdownValue + pf.BuyEquityCurve.MaxDrawdownValue

def test_position_annualized_metrics_via_netpnl(env):
    """A position's net profit carries the duration and reference that give its annualized metrics."""
    pf = env["book"]
    pos = make_position(env, direction=Direction.Buy, entry=1.0500)
    pf.open_position(0, pos)
    pf.update_data(make_tick(env, ENTRY_DT + timedelta(days=10), ask=1.0700, bid=1.0698))
    assert pos.NetPnL.Duration == pytest.approx(10 * 86400.0)
    assert pos.NetPnL.Reference == pytest.approx(10000.0)
    assert pos.AnnualizedReturn is not None
    assert pos.AnnualizedLogReturn is not None
    assert pos.AnnualizedPercentage is not None
    assert pos.AnnualizedLogPercentage is not None

def test_pnl_returns_basic():
    """A profit and loss with a reference and a duration reports its return, percentage, log return and annualized return."""
    p = PnLAPI(PnL=100.0, Reference=10000.0, Duration=86400.0)
    assert p.Return == pytest.approx(0.01)
    assert p.Percentage == pytest.approx(1.0)
    assert p.LogReturn is not None
    assert p.AnnualizedReturn is not None

def test_pnl_returns_handle_none():
    """A profit and loss without a reference reports `None` returns."""
    p = PnLAPI(PnL=100.0)
    assert p.Return is None
    assert p.LogReturn is None
    assert p.Percentage is None
    assert p.AnnualizedReturn is None

def test_close_position_when_position_missing_still_records_trade(env):
    """A close for an unknown position still stores the trade and leaves the balance unchanged."""
    pf = env["book"]
    trade = make_trade(env, net=500.0)
    pf.close_position(99999, None, trade)
    assert trade in pf._trades_
    assert env["account"].Balance == 10000.0

def test_a_close_for_a_position_never_opened_moves_neither_the_balance_nor_the_side_curves(env):
    """A close for an unknown position moves neither the account balance nor the side curves, which still add up to the account curve."""
    pf = env["book"]
    pf.Account = env["account"]
    pf.update_data(make_bar(env, ENTRY_DT + timedelta(hours=1), 1.0510, 1.0508, 1.0580, 1.0578, 1.0490, 1.0488, 1.0550, 1.0548))
    pf.close_position(4242, None, make_trade(env, uid=3001, direction=Direction.Buy, exit_price=1.0598, net=500.0))
    pf.update_data(make_bar(env, ENTRY_DT + timedelta(hours=2), 1.0550, 1.0548, 1.0620, 1.0618, 1.0530, 1.0528, 1.0600, 1.0598))
    origin = pf.InitialBalance
    assert env["account"].Balance == 10000.0 and pf.RealizedPnL == 0.0
    assert all(abs(first + second - origin - value) < 1e-9 for first, second, value in zip(pf.BuyEquityCurve.Values, pf.SellEquityCurve.Values, pf.EquityCurve.Values))