"""Tests for what a backtest tells a strategy at one instant: the bars that closed, those that opened and every tick, in the order the Connector sends them.

The expected values are read from the raw tape. The tests need the `Quant` tape and skip when it is unavailable.
"""
from datetime import datetime
from functools import partial

import numpy as np
import pytest

from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Protocol.Action import ActionID, CloseBuyStopOrderActionAPI, OpenBuyPositionActionAPI, OpenBuyStopOrderActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Portfolio.Exposure import ExposureAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System import BacktestingAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

@pytest.fixture(scope="module")
def market() -> dict:
    """Load the securities the backtests trade, their raw ticks of one quiet day and the timeframes.

    Returns:
        Each security by its ticker, its tape under `Tape <ticker>`, and each timeframe by its UID.

    Raises:
        Skipped: When the database or a tape is unavailable.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            found = {ticker: SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD")}
            if any(TapeAPI.first(db, security.UID) is None for security in found.values()): pytest.skip("No tape")
            tapes = {f"Tape {ticker}": TapeAPI.read(db, security.UID, datetime(2023, 1, 2), datetime(2023, 1, 3)) for ticker, security in found.items()}
            return {**found, **tapes, **{uid: TimeframeAPI(UID=uid, db=db, autoload=True) for uid in ("M15", "H1", "T500", "R5")}}
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")

def _listen_(market: dict, *steps: str, events: tuple = (UpdateID.Tick, UpdateID.BarOpened, UpdateID.Complete), tickers: tuple = ("EURUSD",), timeframe: str = "H1", markets: dict = None, portfolio: dict = None, answer=None, arrange=None, **kwargs) -> tuple:
    """Run a script offline over one quiet day and keep everything it is told.

    Args:
        market: The securities and the timeframes.
        *steps: The script.
        events: What the strategy waits for besides its closed bars.
        tickers: The securities traded.
        timeframe: The run's timeframe.
        markets: The `MarketManagement` section, when the run has several markets.
        portfolio: What the `PortfolioManagement` section adds to the position mode.
        answer: A function of each event and its update that returns actions, or `None`.
        arrange: A function that receives the engine before it runs.
        **kwargs: Further arguments of the engine.

    Returns:
        The finished engine and one `(ticker, event, update)` per call, in order.
    """
    told = []

    class Recorder(ScriptStrategyAPI):
        """Script that keeps every update."""

        def _keep_(self, event: UpdateID, update) -> list:
            """Keep an update and answer it.

            Args:
                event: The event.
                update: The update.
            """
            told.append((update.Security.Ticker.UID, event, update))
            return (answer(event, update) or []) if answer is not None else []

        def run(self, update) -> list:
            """Keep a closed bar and run the script on it.

            Args:
                update: The closed bar.
            """
            return [*self._keep_(UpdateID.BarClosed, update), *(super().run(update) or [])]

        def signal_management(self):
            """Build the script's machine and wire the events to keep."""
            machine = super().signal_management()
            for event in events: machine._states_["Running"].on(event=event, action=partial(self._keep_, event))
            return machine

    securities = [market[ticker] for ticker in tickers]
    parameters = {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"], **(portfolio or {})}, **({"MarketManagement": markets} if markets else {})}
    system = BacktestingAPI(strategy=Recorder, security=securities if len(securities) > 1 else securities[0], timeframe=market[timeframe], start="2023-01-02", stop="2023-01-02",
                            **{"resolution": MISSING, "report": False, "export": False, "parameters": Parameter(parameters, "Instant.yml"), "account": ("USD", 10000.0, 30.0, None, "Hedged"), "spread": (SpreadType.Accurate, 0.0),
                               "commission": (CommissionType.Points, 0.0), "swap": (SwapType.Points, 0.0, 0.0), **kwargs})
    if arrange is not None: arrange(system)
    with system: system.run()
    return system, told

def _ticks_(told: list, ticker: str = "EURUSD") -> list:
    """Return the time, ask and bid of every tick a security was told of.

    Args:
        told: What the strategy was told.
        ticker: The security.
    """
    return [(datetime_to_epoch(update.Tick.Timestamp.DateTime), update.Tick.Ask.Price, update.Tick.Bid.Price) for name, event, update in told if event is UpdateID.Tick and name == ticker]

def _raw_(market: dict, since: int, ticker: str = "EURUSD") -> list:
    """Return the time, ask and bid of every tick of the day from an instant on, as the tape holds them.

    Args:
        market: The tapes.
        since: The first instant in epoch milliseconds.
        ticker: The security.
    """
    tape = market[f"Tape {ticker}"]
    return [(int(stamp), float(ask), float(bid)) for stamp, ask, bid in zip(tape.Stamps, tape.Asks, tape.Bids) if stamp >= since]

@pytest.mark.parametrize("timeframe", ["H1", "T500", "R5"])
def test_every_tick_arrives_once_and_in_order(market, timeframe):
    """From the first closed bar on, the strategy is told of every tick the tape holds, on bars of time, of ticks and on bricks."""
    ticks = _ticks_(_listen_(market, timeframe=timeframe)[1])
    assert len(ticks) > 5000 and ticks == _raw_(market, ticks[0][0])

def test_the_ticks_of_two_securities_arrive_in_time_order(market):
    """Each security is told of all of its own ticks, and the run's clock never goes back."""
    told = _listen_(market, tickers=("EURUSD", "GBPUSD"))[1]
    for ticker in ("EURUSD", "GBPUSD"):
        ticks = _ticks_(told, ticker)
        assert ticks and ticks == _raw_(market, ticks[0][0], ticker)
    stamps = [update.Tick.Timestamp.DateTime for _, event, update in told if event is UpdateID.Tick]
    assert stamps == sorted(stamps)

@pytest.mark.parametrize("timeframe, markets", [("H1", None), ("T500", None), ("R5", None), ("M15", {"Signal": "M15", "Filter": "H1"})], ids=["time", "ticks", "bricks", "two"])
def test_a_bar_that_opened_shows_only_its_first_tick(market, timeframe, markets):
    """An opened bar is the tape's price of that instant and holds no volume, so nothing of its future shows, not even the side a brick will take; closed, it is the same bar, and only one that lasts a single tick is not told open."""
    told = _listen_(market, timeframe=timeframe, markets=markets)[1]
    prices = {(stamp, ask, bid) for stamp, ask, bid in _raw_(market, 0)}
    opened, seen = {}, 0
    for place, (_, event, update) in enumerate(told):
        if event not in (UpdateID.BarOpened, UpdateID.BarClosed): continue
        bar, name = update.Bar, update.Market.Name
        first = bar.OpenPoint.BidTick
        if event is UpdateID.BarOpened:
            points = [tick for point in (bar.OpenPoint, bar.HighPoint, bar.LowPoint, bar.ClosePoint) for tick in (point.AskTick, point.MidTick, point.BidTick)]
            assert {(tick.Timestamp.DateTime, tick.Ask.Price, tick.Bid.Price) for tick in points} == {(first.Timestamp.DateTime, first.Ask.Price, first.Bid.Price)}
            assert bar.Volume == 0.0 and update.Market.Bar is not bar and (datetime_to_epoch(first.Timestamp.DateTime), first.Ask.Price, first.Bid.Price) in prices
            told_at = next(later.Tick.Timestamp.DateTime for _, kind, later in told[place:] if kind is UpdateID.Tick)
            assert told_at == first.Timestamp.DateTime
            assert name not in opened
            opened[name] = bar.Timestamp.DateTime, first
        elif name in opened:
            label, tick = opened.pop(name)
            # Of the bricks that one tick completed only the last is told, and it opened and closed on that tick
            if first.Timestamp.DateTime == bar.ClosePoint.BidTick.Timestamp.DateTime != tick.Timestamp.DateTime: continue
            assert (label, tick.Timestamp.DateTime) == (bar.Timestamp.DateTime, first.Timestamp.DateTime)
            assert timeframe == "R5" or tick.Bid.Price == first.Bid.Price
            seen += 1
    assert seen >= 5

@pytest.mark.parametrize("timeframe, markets, order", [
    ("H1", None, ["BarClosed Default", "Complete", "BarOpened Default", "Complete", "Tick", "Complete"]),
    ("M15", {"Signal": "M15", "Filter": "H1"}, ["BarClosed Signal", "BarClosed Filter", "BarOpened Signal", "BarOpened Filter", "Complete", "Tick", "Complete"])], ids=["one", "two"])
def test_closes_come_before_opens_and_opens_before_the_tick(market, timeframe, markets, order):
    """As the Connector sends them: one timeframe's close and open are two cycles, several timeframes' are one, and the tick follows in its own."""
    told = _listen_(market, timeframe=timeframe, markets=markets)[1]
    names = [f"{event.name} {update.Market.Name}" if event in (UpdateID.BarOpened, UpdateID.BarClosed) else event.name for _, event, update in told]
    last = order[1] if markets else order[0]
    starts = [place for place, name in enumerate(names) if name == last]
    assert len(starts) > 5 and all(names[place - order.index(last):place - order.index(last) + len(order)] == order for place in starts)

@pytest.mark.parametrize("spread", [(SpreadType.Accurate, 0.0), (SpreadType.Points, 10.0), (SpreadType.Markup, 10.0), (SpreadType.Random, 30.0, 7), (SpreadType.Percentage, 0.01)], ids=lambda spread: spread[0].name)
def test_an_answer_to_a_tick_fills_at_that_tick(market, spread):
    """An order sent on a tick is priced at what it shows, whatever spread the run charges, not at the bar's close nor at the next tick."""
    chosen = []
    def answer(event, update) -> list:
        """Buy once, on the thousandth tick."""
        if event is not UpdateID.Tick: return []
        chosen.append(update.Tick)
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=10000.0, StopLoss=None, TakeProfit=None)] if len(chosen) == 1000 else []
    system, _ = _listen_(market, answer=answer, spread=spread)
    position, = system.book.BuyPositions
    assert position.EntryPrice.Price == chosen[999].Ask.Price and position.EntryTimestamp.DateTime == chosen[999].Timestamp.DateTime

@pytest.mark.parametrize("resolution", ["Auto", "T1"])
def test_listening_changes_no_trade_and_a_run_that_does_not_listen_skips_its_ticks(market, resolution):
    """The same script gives the same trades to the cent whether its strategy hears the ticks and the opens or not, and without them the walk still skips the bars nothing can reach."""
    steps = ("2 Buy 10000 Stop 5 Target 5", "4 SellLimit 10000 3 Stop 5 Target 5", "6 Buy 20000 Stop 4 Target 8", "9 Sell 10000 Stop 5 Target 5")
    runs = [_listen_(market, *steps, events=events, resolution=resolution)[0] for events in ((), (UpdateID.Tick, UpdateID.BarOpened))]
    first, second = ([(trade.EntryTimestamp.DateTime, trade.EntryPrice.Price, trade.ExitTimestamp.DateTime, trade.ExitPrice.Price, trade.NetPnL.PnL) for trade in (*run.book.BuyTrades, *run.book.SellTrades)] for run in runs)
    assert first and first == second and runs[0].account.Balance == runs[1].account.Balance
    if resolution == "Auto": assert runs[0]._skipped_ > runs[1]._skipped_ == 0

def test_ticks_need_the_tape(market):
    """A resolution coarser than the ticks cannot tell of each, so a strategy that waits for them is refused by name."""
    with pytest.raises(ValueError, match="Resolution M15: Refused · Signal Management waits for every tick · Use Auto or T1"): _listen_(market, resolution=market["M15"])

def test_a_tick_of_the_instant_of_anothers_order_is_still_walked(market):
    """When another product's order makes a walk look again from an instant, the ticks of that very instant it has not walked yet are still to come."""
    system, _ = _listen_(market, events=())
    bar, ticks = next(bar for bar in system._dataset_.ExecutionBars if bar.Volume > 100), system._dataset_.Ticks
    system._ticking_ = True
    stream = system._stream_(ticks, bar, True)
    first = next(stream)
    assert stream.send(first) == first
    assert next(stream)[0] == first and next(stream) >= first

@pytest.mark.parametrize("tickers", [("EURUSD", "GBPUSD"), ("GBPUSD", "EURUSD")], ids="-".join)
def test_the_order_of_one_instant(market, monkeypatch, tickers):
    """Each product's bar is applied, decided, judged by the portfolio and then by the limits, and answered as it comes, whichever product the run names first; what was let through goes out and its fill is told, before the next product's bar."""
    steps, review = [], ExposureAPI.review
    def judged(portfolio, update) -> list:
        """Note the orders the portfolio is handed."""
        if update.Proposals: steps.append(f"Portfolio {' '.join(proposal.Mandate for proposal in update.Proposals)}")
        return review(portfolio, update)
    monkeypatch.setattr(ExposureAPI, "review", judged)
    def arrange(system) -> None:
        """Note each stage of a cycle as the engine reaches it."""
        def noted(name: str, before=None, after=None) -> None:
            """Wrap a method of the engine so that each call is noted before or after it runs."""
            method = getattr(system, name)
            def call(*args):
                """Call the method and note it."""
                if before is not None: before(*args)
                result = method(*args)
                if after is not None: after(result, *args)
                return result
            setattr(system, name, call)
        noted("_bar_update_", after=lambda update, closed: steps.append(f"Applied {update.Security.Ticker.UID}"))
        noted("_enforce_", after=lambda kept, actions: steps.append(f"Limits {len(kept)} of {len(actions)}") if actions else None)
        noted("_process_actions_", before=lambda actions, terminated: steps.extend(f"Sent {action.Security}" for action in actions if action.ActionID is ActionID.OpenBuyPosition))
        noted("_tell_", before=lambda engine, action, reason: steps.append(f"Denied {reason}"))
        noted("receive_update_id", after=lambda event: steps.append(event.name) if event in (UpdateID.OpenedBuyPosition, UpdateID.Denied) else None)
    # At six in the morning of that day GBPUSD ticks 22 seconds before EURUSD
    _listen_(market, "5 Buy 10000", events=(), tickers=tickers, portfolio={"Portfolio": ["Exposure"]}, answer=lambda event, update: steps.append(f"Decided {update.Security.Ticker.UID}"), arrange=arrange, limits={"Positions": 1})
    judged = next(place for place, step in enumerate(steps) if step.startswith("Portfolio"))
    assert steps[judged - 2:judged + 4] == ["Applied GBPUSD", "Decided GBPUSD", "Portfolio GBPUSD", "Limits 1 of 1", "Sent GBPUSD", "OpenedBuyPosition"]
    assert steps[judged + 4:judged + 9] == ["Applied EURUSD", "Decided EURUSD", "Portfolio EURUSD", "Limits 0 of 1", "Denied Positions 1 at 1"]

def test_a_bar_is_decided_before_the_orders_its_next_tick_fills(market):
    """The tick that ends a bar can also reach a waiting order: the strategy decides on the bar first, so an order it takes back there does not fill."""
    tape = market["Tape EURUSD"]
    starts = np.flatnonzero(np.diff(tape.Stamps // 900000)) + 1
    first, after = next((int(first), int(after)) for first, after in zip(starts[4:], starts[5:]) if tape.Asks[after] > tape.Asks[first:after].max())
    placed, ended, price = (int(tape.Stamps[place]) for place in (first, after - 1)), int(tape.Stamps[after]), float(tape.Asks[after])
    opened, closed = placed
    def run(withdrawn: bool):
        """Run with a buy stop that only the bar's next tick reaches, taken back at the bar's close or not."""
        def answer(event, update) -> list:
            """Place the order at the bar's first tick and take it back at its close."""
            if event is UpdateID.Tick and datetime_to_epoch(update.Tick.Timestamp.DateTime) == opened and not update.Book.BuyOrders:
                return [OpenBuyStopOrderActionAPI(Volume=10000.0, StopPrice=price, StopLoss=None, TakeProfit=None, Expiry=None)]
            if withdrawn and event is UpdateID.BarClosed and datetime_to_epoch(update.Bar.ClosePoint.BidTick.Timestamp.DateTime) == closed:
                return [CloseBuyStopOrderActionAPI(OrderID=order.UID) for order in update.Book.BuyOrders]
        return _listen_(market, timeframe="M15", events=(UpdateID.Tick,), answer=answer)[0].book.BuyPositions
    position, = run(False)
    assert datetime_to_epoch(position.EntryTimestamp.DateTime) == ended and position.EntryPrice.Price == price
    assert run(True) == []

@pytest.mark.parametrize("step,event", [("5 BuyLimit 10000 300 Expiry 130", UpdateID.ExpiredBuyLimitOrder), ("2 Buy 10000 Stop 5 Trail", UpdateID.ModifiedBuyPositionStopLoss)], ids=["expired", "trailed"])
def test_an_answer_inside_a_bar_fills_at_the_tick_that_was_told(market, step, event):
    """What answers an order that expired or a stop that moved is priced at the tick where it happened, never at an earlier one."""
    told = []
    def answer(heard, update) -> list:
        """Sell once, on the event."""
        if heard is not event: return []
        told.append(update.Order.LastUpdateTimestamp.DateTime if event is UpdateID.ExpiredBuyLimitOrder else update.Position.EntryTimestamp.DateTime)
        return [OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=None, TakeProfit=None)] if len(told) == 1 else []
    system, _ = _listen_(market, step, events=(event,), answer=answer)
    tape, position = market["Tape EURUSD"], system.book.SellPositions[0]
    place = int(np.searchsorted(tape.Stamps, datetime_to_epoch(position.EntryTimestamp.DateTime)))
    assert position.EntryPrice.Price == float(tape.Bids[place])
    if event is UpdateID.ExpiredBuyLimitOrder: assert position.EntryTimestamp.DateTime == told[0]
    else:
        # The stop first moves when the bid first rises above the one the buy opened at
        opened = int(np.searchsorted(tape.Stamps, datetime_to_epoch(told[0])))
        assert place == opened + int(np.argmax(tape.Bids[opened:] > tape.Bids[opened]))

@pytest.mark.parametrize("tickers", [("EURUSD", "GBPUSD"), ("GBPUSD", "EURUSD")], ids="-".join)
def test_no_tick_is_told_twice_when_another_security_trades_at_its_instant(market, tickers):
    """At 01:44:48.390 both securities tick, for each the last time in its bar; an order of either there makes the other look again and still hear every tick once."""
    moment = datetime(2023, 1, 2, 1, 44, 48, 390000)
    for buyer in tickers:
        def answer(event, update) -> list:
            """Hold a position in each security, then trade one of them at the shared instant."""
            ticker = update.Security.Ticker.UID
            first = event is UpdateID.BarClosed and not update.Book.BuyPositions
            there = event is UpdateID.Tick and ticker == buyer and update.Tick.Timestamp.DateTime == moment and len(update.Book.BuyPositions) < 2
            return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=10000.0, StopLoss=None, TakeProfit=None, Security=ticker)] if first or there else []
        _, told = _listen_(market, timeframe="M15", events=(UpdateID.Tick,), tickers=tickers, answer=answer)
        for ticker in tickers:
            heard = _ticks_(told, ticker)
            assert heard == _raw_(market, heard[0][0], ticker)