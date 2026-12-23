"""Tests for the slippage of a run: what each deal is priced, how it is shown, and that a target or a limit order never fills beyond its level."""
from datetime import datetime

import pytest

from Library.Book.Statistic import aggregate_trades, deal_view, generate_net_report, position_view, trade_view
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np
from Library.Market.Price import Direction
from Library.Market.Tape import TapeAPI
from Library.Protocol.Update import UpdateID
from Library.System.Cost import SlippageAPI
from Library.Universe.Contract import SlippageType
from Library.Utility.Datetime import datetime_to_epoch
from Tests.System.test_Hedging import _hedging_, _open_
from Tests.System.test_Mandates import _scripted_, quant
from Tests.System.test_Netting import _Tick_, _engine_, _fill_, _trades_

POINT = 0.00001

def _slipping_(engine, kind: SlippageType = SlippageType.Points, value: float = 3.0):
    """Give a test engine an account in dollars and a slippage.

    Args:
        engine: The engine.
        kind: The slippage's type.
        value: Its number.
    """
    engine._account_asset_, engine._needs_conversion_ = "USD", False
    engine._slippage_cost_, engine._modeled_ = SlippageAPI(kind, value), value > 0.0
    return engine

@pytest.mark.parametrize("direction, entry, exit, gross", [(Direction.Buy, 1.10005, 1.10097, 92.0), (Direction.Sell, 1.09997, 1.10105, -108.0)])
def test_every_deal_is_worse_than_its_quote_and_the_result_carries_it(direction, entry, exit, gross):
    """A buy pays three points above the ask and a sell gets three below the bid, at the open and at the close; the gross holds it and the slippage shows it, beside a spread that stays what it was."""
    engine = _slipping_(_hedging_())
    position = engine._positions_[_open_(engine, direction, 100_000.0)]
    assert (position.EntryPrice.Price, position.GrossPnL.PnL, position.SpreadPnL.PnL, position.SlippagePnL.PnL) == pytest.approx((entry, -5.0, -2.0, -3.0))
    engine._emit_close_(position, _Tick_(1.10102, 1.10100, datetime(2024, 1, 1, 13)), UpdateID.ClosedBuyPosition)
    trade, = _trades_(engine)
    assert (trade.EntryPrice.Price, trade.ExitPrice.Price, trade.GrossPnL.PnL, trade.SpreadPnL.PnL, trade.SlippagePnL.PnL) == pytest.approx((entry, exit, gross, -2.0, -6.0))

def test_an_order_that_turns_a_position_around_is_one_deal():
    """Four lots against a long of one are priced once, by the four: the close and the new short get the same price."""
    engine = _slipping_(_engine_(), SlippageType.Impact, 1.0)
    _fill_(engine, Direction.Buy, 100_000.0)
    assert engine._net_position_().EntryPrice.Price == 1.10003
    _fill_(engine, Direction.Sell, 400_000.0)
    trade, position = _trades_(engine)[0], engine._net_position_()
    assert (trade.ExitPrice.Price, position.EntryPrice.Price, position.Volume) == (1.09998, 1.09998, 300_000.0)
    assert (trade.SlippagePnL.PnL, position.SlippagePnL.PnL) == pytest.approx((-1.0 - 2.0, -6.0))

def test_added_and_closed_volumes_carry_their_own_share():
    """What an addition lost is added, and a partial close takes the share of the fills it closes, first in first out, plus its own."""
    engine = _slipping_(_engine_())
    _fill_(engine, Direction.Buy, 100_000.0)
    engine._slippage_cost_ = SlippageAPI(SlippageType.Points, 5.0)
    _fill_(engine, Direction.Buy, 100_000.0)
    assert engine._net_position_().SlippagePnL.PnL == pytest.approx(-8.0)
    _fill_(engine, Direction.Sell, 150_000.0)
    assert (_trades_(engine)[0].SlippagePnL.PnL, engine._net_position_().SlippagePnL.PnL) == pytest.approx((-3.0 - 2.5 - 7.5, -2.5))

def test_a_stop_is_measured_from_its_level():
    """The stop lies ten pips from the price the position got, and what it loses beyond that level is slippage, the gap of the quote and the run's own alike."""
    engine = _slipping_(_hedging_())
    position = engine._positions_[_open_(engine, Direction.Buy, 100_000.0, stop=10.0)]
    assert position.StopLossPrice.Price == 1.09905
    engine._fill_stop_(position, datetime(2024, 1, 1, 13), 1.09905, 1.09902, 1.09900, 1.09902, 1.09900, 0.00002, UpdateID.StopLossBuyPosition)
    trade, = _trades_(engine)
    assert trade.ExitPrice.Price == 1.09897 and trade.SlippagePnL.PnL == pytest.approx(-3.0 - 8.0)

def test_a_run_without_slippage_says_nothing_of_it():
    """The field stays empty when nothing is modeled."""
    engine = _slipping_(_hedging_(), SlippageType.Off, 0.0)
    position = engine._positions_[_open_(engine, Direction.Buy, 100_000.0)]
    engine._emit_close_(position, engine._tick_, UpdateID.ClosedBuyPosition)
    assert position.SlippagePnL is None and _trades_(engine)[0].SlippagePnL is None and position.EntryPrice.Price == 1.10002

@pytest.fixture(scope="module")
def tape(quant):
    """Read the quotes of EURUSD over the week of the runs."""
    with PostgresDatabaseAPI(database="Quant") as db: return TapeAPI.read(db, quant[0][0].UID, datetime(2023, 1, 1), datetime(2023, 1, 8))

def _quotes_(tape: TapeAPI, moment: datetime) -> tuple[set, set]:
    """Return the asks and the bids of one instant.

    Args:
        tape: The quotes.
        moment: The instant.
    """
    place = tape.Stamps == datetime_to_epoch(moment)
    return set(tape.Asks[place].round(5).tolist()), set(tape.Bids[place].round(5).tolist())

STEPS = "2 Buy 10000 Stop 9 Target 4", "3 Sell 20000", "5 BuyLimit 10000 5 Stop 9 Target 8", "9 Increase P2 30000", "20 Close P2", "26 SellStop 10000 5 Stop 9", "30 SellLimit 10000 6 Target 5", "40 BuyStop 20000 4 Stop 8", "50 Buy 10000 Stop 7", "60 Sell 30000 Target 3"
MARKET = "2 Buy 10000", "3 Sell 20000", "9 Increase P2 30000", "20 Close P2"

@pytest.mark.parametrize("kind", ["Hedged", "Netted"])
def test_every_deal_of_a_run_is_worse_than_the_tape_by_the_slippage(quant, tape, kind):
    """On real ticks, market orders, stops, targets and waiting orders are all priced four points beyond the quote of their instant."""
    steps = STEPS if kind == "Hedged" else tuple(step for step in STEPS if "P2" not in step)
    system = _scripted_(quant, {"First": ("EURUSD", steps)}, kind=kind, slippage=(SlippageType.Points, 4.0))
    trades = system.book.BuyTrades + system.book.SellTrades
    assert len(trades) > 4
    ways = {(trade.IsLong, trade.StopLossPrice is not None and abs(trade.ExitPrice.Price - trade.StopLossPrice.Price) < 5 * POINT, trade.TakeProfitPrice is not None and abs(trade.ExitPrice.Price - trade.TakeProfitPrice.Price) < 5 * POINT) for trade in trades}
    assert kind == "Netted" or len(ways) > 3, "Stops and targets of both sides are not all met"
    checked = 0
    for trade in trades:
        for moment, price, buys in ((trade.EntryTimestamp, trade.EntryPrice, trade.IsLong), (trade.ExitTimestamp, trade.ExitPrice, trade.IsShort)):
            asks, bids = _quotes_(tape, moment.DateTime)
            # The entry of several fills is their average, which no quote has
            if abs(price.Price / POINT - round(price.Price / POINT)) > 1e-4: continue
            assert round(price.Price - 4 * POINT, 5) in asks if buys else round(price.Price + 4 * POINT, 5) in bids
            checked += 1
    assert checked >= 2 * len(trades) - 2

@pytest.mark.parametrize("slip", [0.0, 9.0])
def test_a_target_and_a_limit_order_wait_until_their_level_holds_with_the_slippage(quant, tape, slip):
    """A target fills at the first tick that still gives its level once the slippage is taken, and so does a limit order."""
    system = _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000 Target 6", "30 SellLimit 10000 2"))}, slippage=(SlippageType.Points, slip))
    trade, = system.book.BuyTrades
    level = round(trade.EntryPrice.Price + 0.0006, 5)
    after = tape.Stamps > datetime_to_epoch(trade.EntryTimestamp.DateTime)
    first = np.flatnonzero(after & (tape.Bids - slip * POINT >= level - 1e-9))[0]
    assert datetime_to_epoch(trade.ExitTimestamp.DateTime) == tape.Stamps[first] and trade.ExitPrice.Price == pytest.approx(tape.Bids[first] - slip * POINT)
    position, order = system.book.SellPositions[0], next(order for order in system.book.Orders.to_dicts() if order["LimitPrice"])
    sent = np.flatnonzero(tape.Stamps >= datetime_to_epoch(order["EntryTimestamp"]))[0]
    first = sent + np.flatnonzero(tape.Bids[sent:] - slip * POINT >= order["LimitPrice"] - 1e-9)[0]
    assert datetime_to_epoch(position.EntryTimestamp.DateTime) == tape.Stamps[first] and position.EntryPrice.Price == pytest.approx(tape.Bids[first] - slip * POINT)
    assert position.EntryPrice.Price >= order["LimitPrice"] - 1e-9

def test_on_bars_a_target_fills_at_its_level(quant):
    """A walk that only sees a bar's points knows the level was reached, not at which price, so a target takes nothing beyond it."""
    system = _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000 Target 6",))}, slippage=(SlippageType.Points, 4.0), resolution="M1")
    trade, = system.book.BuyTrades
    assert trade.ExitPrice.Price == trade.TakeProfitPrice.Price

def test_a_stop_out_is_worse_than_its_quote_by_the_slippage(quant, tape):
    """The broker closes at the market like anyone, so what it closes pays the slippage too."""
    system = _scripted_(quant, {"First": ("EURUSD", ("30 Buy 30000",))}, balance=1_090.0, stop=90.0, slippage=(SlippageType.Points, 9.0))
    trade, = system.book.BuyTrades
    bids = _quotes_(tape, trade.ExitTimestamp.DateTime)[1]
    assert system.portfolio.Book.StopOuts == 1 and round(trade.ExitPrice.Price + 0.00009, 5) in bids

def test_a_run_takes_a_model_of_ones_own(quant):
    """A slippage of ten pips written as a subclass is what every deal of the run pays."""
    own = type("Own", (SlippageAPI,), {"amount": lambda self, contract, volume, price, stamp: 0.0010})
    plain, slipped = (_scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000", "9 Close P1"))}, slippage=slippage).book.BuyTrades[0] for slippage in ((SlippageType.Off, 0.0), own()))
    assert slipped.EntryPrice.Price - plain.EntryPrice.Price == pytest.approx(0.0010) and plain.ExitPrice.Price - slipped.ExitPrice.Price == pytest.approx(0.0010)

def test_the_report_shows_the_slippage_of_a_run_that_has_it(quant):
    """The tables gain a column and the report a row, whose total is that of every deal; a run without slippage keeps its tables and rows.

    Nine points a lot are 3 points on 10 000 (0.3 dollars), 4 on 20 000 (0.8), 3 on the 10 000 added (0.3) and 5 on the 30 000 closed (1.5).
    """
    start, stop = datetime(2023, 1, 2).date(), datetime(2023, 1, 6).date()
    shown = []
    for settings in ({}, {"slippage": (SlippageType.Impact, 9.0)}):
        book = _scripted_(quant, {"First": ("EURUSD", MARKET)}, **settings).book
        tables = [position_view(book.Positions), trade_view(book.Trades), deal_view(aggregate_trades(book.Trades))]
        report = generate_net_report(book.Positions, book.Trades, book._account_, start, stop)
        shown.append((tables, dict(zip(report["Statistical Metrics"], report["Net Total Metrics (Individual)"]))))
    (plain, before), (tables, after) = shown
    assert all("SlippagePnL" not in table.columns for table in plain) and "Slippage P&L" not in before
    assert all([column for column in table.columns if column != "SlippagePnL"] == former.columns and "SlippagePnL" in table.columns for table, former in zip(tables, plain))
    assert after["Slippage P&L"] == pytest.approx(sum(table["SlippagePnL"].sum() for table in tables[:2])) == pytest.approx(-2.9)
    assert after["Net P&L"] == pytest.approx(before["Net P&L"] - 2.9, abs=0.02)
    assert [label for label in after if label != "Slippage P&L"] == list(before)
    assert tables[2]["SlippagePnL"].sum() == pytest.approx(tables[1]["SlippagePnL"].sum())