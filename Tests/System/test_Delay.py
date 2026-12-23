"""Tests for the delay of a run: an order fills at the quote in force once it has passed, what is not in force yet is not reached, and nothing is priced before its time."""
from datetime import datetime, timedelta

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np
from Library.Market.Tape import TapeAPI
from Library.Protocol.Action import CloseBuyPositionActionAPI, OpenBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Book.Position import PositionType
from Library.Strategy.Hybrid.DDPG import DDPGStrategyAPI
from Library.System.Learning import LearningAPI
from Library.Universe.Contract import CommissionType, SlippageType, SpreadType, SwapType
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.IO import read_yaml
from Library.Utility.Parameter import Parameter
from Library.Utility.Path import traceback_root
from Tests.System.test_Instant import _listen_, market
from Tests.System.test_Mandates import _scripted_, quant

POINT = 0.00001

@pytest.fixture(scope="module")
def tapes(quant):
    """Read the quotes of EURUSD and GBPUSD over the week of the runs."""
    with PostgresDatabaseAPI(database="Quant") as db: return {security.Ticker.UID: TapeAPI.read(db, security.UID, datetime(2023, 1, 1), datetime(2023, 1, 8)) for security in quant[0][:2]}

def _quote_(tape: TapeAPI, stamp: int) -> tuple[float, float]:
    """Return the ask and the bid in force at an instant.

    Args:
        tape: The quotes.
        stamp: The instant.
    """
    index = int(np.searchsorted(tape.Stamps, stamp, side="right")) - 1
    return round(float(tape.Asks[index]), 5), round(float(tape.Bids[index]), 5)

def _filled_(tape: TapeAPI, since: int, reached, delay: int, holds=None) -> int:
    """Return when what waits for a price fills: the delay after the first tick that reaches it, or after the next one when the price no longer holds by then.

    Args:
        tape: The quotes.
        since: The moment from which it is in force.
        reached: Tells for arrays of asks and bids which reach the price.
        delay: The delay in milliseconds.
        holds: Tells whether an ask and a bid still give the price; anything does when missing.
    """
    place = int(np.searchsorted(tape.Stamps, since, side="left"))
    for index in np.flatnonzero(reached(tape.Asks[place:].round(5), tape.Bids[place:].round(5))) + place:
        moment = int(tape.Stamps[index]) + delay
        if holds is None or holds(*_quote_(tape, moment)): return moment
    raise AssertionError("The price is never reached")

def _epochs_(trade) -> tuple[int, int]:
    """Return when a trade opened and closed."""
    return datetime_to_epoch(trade.EntryTimestamp.DateTime), datetime_to_epoch(trade.ExitTimestamp.DateTime)

def _deals_(system) -> list:
    """Return every deal of a run's trades, as `(moment, price, whether it buys)`, in order."""
    trades = [trade for mandate in system.mandates for trade in mandate.Book.BuyTrades + mandate.Book.SellTrades]
    return sorted([(_epochs_(trade)[0], trade.EntryPrice.Price, trade.IsLong) for trade in trades] + [(_epochs_(trade)[1], trade.ExitPrice.Price, trade.IsShort) for trade in trades])

@pytest.mark.parametrize("delay", [300, 45_000])
def test_a_market_order_fills_at_the_quote_in_force_when_it_arrives(quant, tapes, delay):
    """An open and a close each take effect the delay after they were sent, at the last quote by then; what the wait lost is slippage."""
    steps = {"First": ("EURUSD", ("2 Buy 10000", "9 Close P1", "12 Sell 20000", "20 Close P2"))}
    plain, late = _scripted_(quant, steps), _scripted_(quant, steps, delay=delay)
    sent, filled = _deals_(plain), _deals_(late)
    assert len(sent) == len(filled) == 4
    for (moment, former, buys), (arrived, price, _) in zip(sent, filled):
        assert arrived == moment + delay and price == _quote_(tapes["EURUSD"], arrived)[0 if buys else 1]
    trade, = late.book.BuyTrades
    assert trade.SlippagePnL.PnL == pytest.approx(((sent[0][1] - filled[0][1]) + (filled[1][1] - sent[1][1])) * 10_000.0)
    assert (delay < 1_000 or any(former != price for (_, former, _), (_, price, _) in zip(sent, filled))) and all(trade.SlippagePnL is None for trade in plain.book.BuyTrades)

def test_two_orders_of_one_exchange_wait_for_each_other(quant, tapes):
    """The second order of a bar leaves when the first is done, and the third after both."""
    steps = {"First": ("EURUSD", ("2 Buy 10000", "2 Sell 20000", "2 Buy 30000", "9 Close P1", "9 Close P2", "9 Close P3"))}
    sent, filled = _deals_(_scripted_(quant, steps)), _deals_(_scripted_(quant, steps, delay=2_000))
    assert [moment for moment, _, _ in filled] == [moment + 2_000 * (place % 3 + 1) for place, (moment, _, _) in enumerate(sorted(sent))]
    assert all(price == _quote_(tapes["EURUSD"], moment)[0 if buys else 1] for moment, price, buys in filled)

def test_the_orders_of_two_mandates_wait_for_each_other(quant, tapes):
    """All mandates trade through one connection, so an order sent while another mandate's is under way leaves after it."""
    steps, delay = {"First": ("EURUSD", ("2 Buy 10000", "9 Close P1")), "Second": ("GBPUSD", ("2 Buy 10000", "9 Close P1"))}, 60_000
    plain, late = _scripted_(quant, steps), _scripted_(quant, steps, delay=delay)
    sent = sorted((moment, mandate, buys) for mandate in range(2) for trade in plain.mandates[mandate].Book.BuyTrades for moment, buys in zip(_epochs_(trade), (True, False)))
    busy, expected = 0, []
    for moment, mandate, buys in sent:
        busy = max(moment, busy) + delay
        expected.append((busy, mandate, _quote_(tapes[("EURUSD", "GBPUSD")[mandate]], busy)[0 if buys else 1]))
    filled = sorted((moment, mandate, price) for mandate in range(2) for trade in late.mandates[mandate].Book.BuyTrades for moment, price in zip(_epochs_(trade), (trade.EntryPrice.Price, trade.ExitPrice.Price)))
    assert filled == expected and any(later - former == delay for (former, _, _), (later, _, _) in zip(expected, expected[1:]))

@pytest.mark.parametrize("delay", [300, 5_400_000])
@pytest.mark.parametrize("slip", [0.0, 3.0])
def test_a_stop_and_a_target_fill_after_the_tick_that_reaches_them(quant, tapes, delay, slip):
    """A stop takes the quote it finds after the delay; a target only one that still gives its level, or it waits for the next tick that reaches it. Neither is reached before the position opened, however long the order took."""
    tape, slippage = tapes["EURUSD"], (SlippageType.Points, slip)
    system = _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000 Stop 3", "14 Sell 10000 Target 3", "40 Buy 20000 Target 4", "44 Sell 20000 Stop 2"))}, delay=delay, slippage=slippage)
    trades = sorted(system.book.BuyTrades + system.book.SellTrades, key=_epochs_)
    assert len(trades) == 4
    for trade in trades:
        opened, closed = _epochs_(trade)
        ask, bid = _quote_(tape, opened)
        assert trade.EntryPrice.Price == pytest.approx(ask + slip * POINT if trade.IsLong else bid - slip * POINT)
        stop, target = (level.Price if level else None for level in (trade.StopLossPrice, trade.TakeProfitPrice))
        level = stop or target
        reached = (lambda asks, bids: bids <= level if stop else bids >= level) if trade.IsLong else (lambda asks, bids: asks >= level if stop else asks <= level)
        holds = None if stop else (lambda ask, bid: bid - slip * POINT >= level - 1e-9) if trade.IsLong else (lambda ask, bid: ask + slip * POINT <= level + 1e-9)
        assert closed == _filled_(tape, opened, reached, delay, holds)
        ask, bid = _quote_(tape, closed)
        price = bid - slip * POINT if trade.IsLong else ask + slip * POINT
        assert trade.ExitPrice.Price == pytest.approx(price) and (stop or (price >= level - 1e-9 if trade.IsLong else price <= level + 1e-9))

@pytest.mark.parametrize("delay", [300, 5_400_000])
def test_a_waiting_order_is_in_force_once_it_arrives_and_fills_after_its_tick(quant, tapes, delay):
    """A limit and a stop order are placed after one delay and fill after another, a limit order never beyond its price."""
    tape, steps = tapes["EURUSD"], {"First": ("EURUSD", ("5 BuyLimit 10000 2", "30 SellStop 10000 3"))}
    sent = sorted(datetime_to_epoch(row["EntryTimestamp"]) for row in _scripted_(quant, steps).book.Orders.to_dicts())
    system = _scripted_(quant, steps, delay=delay)
    orders = sorted(system.book.Orders.to_dicts(), key=lambda row: row["EntryTimestamp"])
    assert [datetime_to_epoch(row["EntryTimestamp"]) for row in orders] == [moment + delay for moment in sent]
    for row, position in zip(orders, (system.book.BuyPositions[0], system.book.SellPositions[0])):
        since, limit = datetime_to_epoch(row["EntryTimestamp"]), row["LimitPrice"]
        reached = (lambda asks, bids: asks <= limit) if limit else (lambda asks, bids: bids <= row["StopPrice"])
        moment = _filled_(tape, since, reached, delay, (lambda ask, bid: ask <= limit) if limit else None)
        assert datetime_to_epoch(position.EntryTimestamp.DateTime) == moment and position.EntryPrice.Price == _quote_(tape, moment)[0 if limit else 1] == row["ExecutionPrice"]

def test_an_answer_leaves_when_its_question_was_answered(market):
    """A close sent on hearing of an open leaves at the moment that open took place, not at the tick it was sent on."""
    def answer(event, update) -> list:
        """Buy at the hundredth tick and close in the cycle that tells of the position."""
        if event is UpdateID.Complete: return [CloseBuyPositionActionAPI(PositionID=position.UID) for position in update.Book.BuyPositions]
        if event is UpdateID.Tick: heard.append(update.Tick)
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=10_000.0, StopLoss=None, TakeProfit=None)] if event is UpdateID.Tick and len(heard) == 100 else []
    heard = []
    system, _ = _listen_(market, answer=answer, delay=700, events=(UpdateID.Tick, UpdateID.Complete))
    trade, = system.book.BuyTrades
    sent = heard[99].Timestamp.DateTime
    assert (trade.EntryTimestamp.DateTime, trade.ExitTimestamp.DateTime) == (sent + timedelta(milliseconds=700), sent + timedelta(milliseconds=1_400))

def test_a_changed_stop_is_looked_at_once_it_arrives(quant, tapes):
    """A stop moved to where the price already goes is in force from the moment the change arrives."""
    tape, delay = tapes["EURUSD"], 1_800_000
    system = _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000 Stop 60", "6 StopLoss P1 1"))}, delay=delay)
    trade, plain = system.book.BuyTrades[0], _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000", "6 Buy 10000"))})
    arrived = max(datetime_to_epoch(position.EntryTimestamp.DateTime) for position in plain.book.BuyPositions) + delay
    assert _epochs_(trade)[1] == _filled_(tape, arrived, lambda asks, bids: bids <= trade.StopLossPrice.Price, delay)

@pytest.mark.parametrize("steps", [("20 Buy 10000", "24 Close P1"), ("14 Buy 10000", "20 Close P1")], ids=["opened", "closed"])
def test_a_swap_is_charged_on_what_is_held_at_the_roll(quant, steps):
    """A position that arrives after the roll escapes it, and one whose close arrives after the roll pays it, although both orders were sent before."""
    system = _scripted_(quant, {"First": ("EURUSD", tuple(steps))}, delay=7_200_000, swap=(SwapType.Amount, -1.0, -1.0))
    trade, = system.book.BuyTrades
    stamps, days = system._rolls_ if not system._executors_ else system._executors_[0]._rolls_
    opened, closed = _epochs_(trade)
    sent = [moment - 7_200_000 for moment in (opened, closed)]
    held = lambda first, last: int(days[(stamps > first) & (stamps <= last)].sum())
    assert trade.SwapPnL.PnL == pytest.approx(-held(opened, closed)) and held(opened, closed) != held(*sent)

def test_a_learning_run_waits_as_a_backtest_does(quant, tapes):
    """A learning run with a delay walks the ticks and opens its first position the delay after it was sent, at the quote in force by then."""
    golden = traceback_root() / "Tests" / "Golden" / "Consistency" / "DDPG"
    data, delay, first = read_yaml(golden / "Parameters.yml"), 45_000, []
    data["SignalManagement"]["Weights"] = [str(golden / "Weights")]
    security, timeframe = LearningAPI._resolve_({"provider": "Spotware(cTrader)", "ticker": "EURUSD", "timeframe": "H1"})
    for delayed in (0, delay):
        learner = LearningAPI(strategy=DDPGStrategyAPI, security=security, timeframe=timeframe, parameters=Parameter(data, "."), start="2023-01-02", stop="2023-01-07", account=("USD", 10000.0, 30.0, None), spread=(SpreadType.Accurate, None),
                              commission=(CommissionType.Points, 0.0), swap=(SwapType.Points, 0.0, 0.0), delay=delayed, reward="LogReturn", episodes=1, report=False, export=False)
        learner._pass_(learner._range_start_, learner._range_stop_, False)
        first.append(min(learner.book.BuyTrades + learner.book.SellTrades, key=_epochs_))
    sent, arrived = (_epochs_(trade)[0] for trade in first)
    assert arrived == sent + delay and first[1].EntryPrice.Price == _quote_(tapes["EURUSD"], arrived)[0 if first[1].IsLong else 1]

def test_a_delay_needs_every_tick(quant):
    """On bars no quote is known after a delay shorter than they are, so the run is refused and says what to use."""
    with pytest.raises(ValueError, match="Delay 300 Milliseconds: Refused · Resolution H1 skips ticks · Use Auto or T1"): _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000",))}, delay=300, resolution="H1")

def test_a_negative_delay_is_refused(quant):
    """An order cannot arrive before it is sent."""
    with pytest.raises(ValueError, match="Delay -5 Milliseconds: Refused · Nothing arrives before it is sent"): _scripted_(quant, {"First": ("EURUSD", ("2 Buy 10000",))}, delay=-5)

def test_the_spread_limit_judges_the_quote_an_order_leaves_on(quant, tapes):
    """The second order of an exchange, decided at a narrow quote, is judged again by the one it leaves on, after the first is done."""
    tape, steps = tapes["EURUSD"], ("10 Buy 10000", "10 Buy 20000")
    moment = datetime_to_epoch(_scripted_(quant, {"First": ("EURUSD", steps)}).book.BuyPositions[0].EntryTimestamp.DateTime)
    pips = lambda stamp: (lambda ask, bid: (ask - bid) / 0.0001)(*_quote_(tape, stamp))
    # The order is decided on the last quote before the bar opens and leaves on the one that opens it
    widest = max(pips(moment - 1), pips(moment)) + 0.05
    delay = next(delay for delay in range(1_000, 3_600_000, 1_000) if pips(moment + delay) > widest)
    system = _scripted_(quant, {"First": ("EURUSD", steps)}, delay=delay, limits={"Spread": widest})
    assert [position.Volume for position in system.book.BuyPositions] == [10_000.0]