"""Tests that the backtest and the live engine answer the same: each scenario runs in both, and all that a strategy is told, sends and ends with must be equal.

The live engine runs on the simulated broker of the downtime tests, never down. What only one engine can have stands in `APART` with its reason, so nothing
new can be left out of the other unseen. The tests need the `Quant` tape and skip when it is unavailable.
"""
import re

from argparse import ArgumentParser
from datetime import datetime
from functools import cache
from random import Random

import pytest

import Library.Protocol.Action as Actions
from Library.Book.Account import AccountType
from Library.Database import PostgresDatabaseAPI
from Library.Protocol.Action import ActionID
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import ExposureAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.System.Limit import LimitAPI
from Library.System.Main import SystemCommandAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.Record import RecordAPI
from Library.System.System import SystemAPI, SystemType
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.Recovery.test_Downtime import _run_, _script_, tape

ORDERS = ("BuyLimit", "SellLimit", "BuyStop", "SellStop", "BuyStopLimit", "SellStopLimit")

class _ProbeAPI_(ScriptStrategyAPI):
    """Script that can also set price targets: `<bar> <target> <pips>` with `AskAbove`, `AskBelow`, `BidAbove` or `BidBelow`, measured from the bar's close.

    A target that is reached is taken back, since it would fire at every tick beyond it.
    """

    def signal_management(self):
        """Build the script's machine and wire the price targets."""
        machine = super().signal_management()
        for name in ("AskAbove", "AskBelow", "BidAbove", "BidBelow"):
            machine._states_["Running"].on(event=UpdateID[f"{name}Target"], action=lambda update, name=name: [getattr(Actions, f"{name}TargetActionAPI")(None)])
        return machine

    def _act_(self, update, words: list) -> list:
        """Build a price target, or the script's own action.

        Args:
            update: The closed bar.
            words: The step's words.
        """
        side = words[0][:3]
        if side not in ("Ask", "Bid"): return super()._act_(update, words)
        price, pips = getattr(update.Bar.ClosePoint, side).Price, self._pips_(update, float(words[1]))
        return [getattr(Actions, f"{words[0]}TargetActionAPI")(**{side: self._round_(update, price + pips if words[0].endswith("Above") else price - pips)})]

class _HearingAPI_(_ProbeAPI_):
    """The same script on a machine that also waits for every tick and every bar that opens."""

    def signal_management(self):
        """Build the script's machine and wire the ticks and the opens."""
        machine = super().signal_management()
        for event in (UpdateID.Tick, UpdateID.BarOpened): machine._states_["Running"].on(event=event, action=lambda update: None)
        return machine

def _replying_(**replies: str) -> type:
    """Build a script that also answers events, each the first time it hears it.

    Args:
        **replies: The step to run, without its bar, by the name of the event.
    """
    class _ReplyingAPI_(_ProbeAPI_):
        """Script that answers what it is told."""

        def _reply_(self, name: str, update) -> list:
            """Answer an event once in each security.

            Args:
                name: The event.
                update: Its update.
            """
            heard = self.__dict__.setdefault("_heard_", set())
            if name not in replies or name in heard: return []
            heard.add(name)
            return self._act_(update, replies[name].split())

        def _remember_position_(self, update) -> list:
            """Remember an opened position and answer it.

            Args:
                update: The opened position.
            """
            super()._remember_position_(update)
            return self._reply_(f"Opened{update.Position.Direction.name}Position", update)

        def signal_management(self):
            """Build the script's machine and wire the events that are answered, but the openings it hears already."""
            machine = super().signal_management()
            for name in replies:
                if not name.startswith("Opened"): machine._states_["Running"].on(event=UpdateID[name], action=lambda update, name=name: self._reply_(name, update))
            return machine

    return _ReplyingAPI_

class _TalkingAPI_(_ProbeAPI_):
    """Script that also says a subject to everyone: `<bar> Say <subject>`; whoever hears `Ping` buys and says `Pong`, and whoever hears `Pong` says `Ping` again, without end."""

    def _act_(self, update, words: list) -> list:
        """Say something, or take the script's own step.

        Args:
            update: What it answers.
            words: The step's words.
        """
        return [Actions.MessageActionAPI(Subject=words[1], Value=len(update.Book.BuyPositions))] if words[0] == "Say" else super()._act_(update, words)

    def signal_management(self):
        """Build the script's machine and wire the messages by their subject."""
        machine = super().signal_management()
        machine._states_["Running"].on(event=UpdateID.Message, trigger=lambda update: update.Subject == "Ping", action=lambda update: self._act_(update, ["Buy", "1000"]) + self._act_(update, ["Say", "Pong"]))
        machine._states_["Running"].on(event=UpdateID.Message, action=lambda update: self._act_(update, ["Say", "Ping"]))
        return machine

class _BalancingAPI_(ExposureAPI):
    """An `Exposure` that moves a weight on every closed bar: that of the mandate whose bar it is, down to a half and up to twice in turn."""

    def _balance_(self, update) -> list:
        """Move the weight of the mandate whose bar closed.

        Args:
            update: The closed bar.
        """
        name = next(name for name, each in update.Portfolio.Mandates.items() if each.Ticker == update.Security.Ticker.UID)
        return [Actions.WeighActionAPI(Mandate=name, Weight=2.0 if update.Portfolio.Mandates[name].Weight == 0.5 else 0.5)]

    def portfolio_management(self):
        """Build the reviewing machine, with the bars."""
        return self._reviewer_(self._balance_)

class _HaltingAPI_(ExposureAPI):
    """An `Exposure` that suspends every mandate on its fifth closed bar and resumes it on its tenth."""

    def _halt_(self, update) -> list:
        """Count the bars of the mandate whose bar closed, and suspend or resume it.

        Args:
            update: The closed bar.
        """
        name = next(name for name, each in update.Portfolio.Mandates.items() if each.Ticker == update.Security.Ticker.UID)
        self._bars_ = {**getattr(self, "_bars_", {}), name: getattr(self, "_bars_", {}).get(name, 0) + 1}
        return [Actions.SuspendActionAPI(Mandate=name, Reason="Halted")] if self._bars_[name] == 5 else [Actions.ResumeActionAPI(Mandate=name)] if self._bars_[name] == 10 else []

    def portfolio_management(self):
        """Build the reviewing machine, with the bars."""
        return self._reviewer_(self._halt_)

def _amended_(orders: tuple = ORDERS) -> tuple:
    """Return the steps that place every kind of order far away, change each of its fields and take it back.

    Args:
        orders: The kinds of order.
    """
    steps = [f"2 {kind} 10000 300{' 5' if 'StopLimit' in kind else ''}" for kind in orders]
    for index, kind in enumerate(orders, start=1):
        steps += [f"3 Volume O{index} 20000", f"4 Move O{index} 250", f"5 OrderStop O{index} 40", f"6 OrderTarget O{index} 60", f"7 Expire O{index} 6000", f"9 Cancel O{index}"]
        if "StopLimit" in kind: steps.append(f"8 Range O{index} 9")
    return tuple(steps)

def _managed_(side: str) -> tuple:
    """Return the steps that open a position, change its volume in every way, move its levels, some twice in one cycle, and close it.

    Args:
        side: `Buy` or `Sell`.
    """
    return (f"2 {side} 10000 Stop 200 Target 300", "3 Increase P1 30000", "4 Decrease P1 20000", "5 Resize P1 25000", "6 StopLoss P1 180", "6 Resize P1 15000", "7 TakeProfit P1 250", "7 TakeProfit P1 None", "8 Close P1")

# Each scenario: the script, then what differs from a week of EURUSD on hours without limits
SCENARIOS = {
    "orders changed and cancelled": (_amended_(), {}),
    "orders expired": (tuple(f"2 {kind} 10000 300{' 5' if 'StopLimit' in kind else ''} Expiry 300" for kind in ORDERS), {}),
    "orders filled": (tuple(f"2 {kind} 10000 5{' 20' if 'StopLimit' in kind else ''} Stop 25 Target 25" for kind in ORDERS), {}),
    "a buy managed": (_managed_("Buy"), {}),
    "a sell managed": (_managed_("Sell"), {}),
    "stops and targets": (("2 Buy 10000 Stop 15 Target 15", "2 Sell 10000 Stop 15 Target 15", "20 Buy 10000 Stop 10 Target 40", "20 Sell 10000 Stop 40 Target 10"), {}),
    "trailing stops": (("2 Buy 10000 Stop 15 Trail", "2 Sell 10000 Stop 15 Trail"), {}),
    "a netted account": (("2 Buy 20000 Stop 100", "4 Sell 5000", "6 Buy 10000", "8 Sell 60000 Stop 150", "12 Buy 35000"), {"account": ("USD", 10000.0, 30.0, None, "Netted")}),
    "price targets": (("2 AskAbove 5", "2 BidBelow 5", "4 AskBelow 5", "4 BidAbove 5"), {}),
    "a buy stopped out": (("2 Buy 900000",), {"start": "2023-01-02", "stop": "2023-01-04", "account": ("EUR", 10000.0, 100.0, None, "Hedged", None, 50.0, None, "Fair", (100.0, 60.0))}),
    "a sell stopped out": (("2 Sell 900000",), {"account": ("EUR", 10000.0, 100.0, None, "Hedged", None, 50.0, None, "Fair", (100.0, 60.0))}),
    "a buy stopped out in parts": (("2 Buy 900000",), {"start": "2023-01-02", "stop": "2023-01-04", "account": ("EUR", 10000.0, 100.0, None, "Hedged", None, 50.0, None, "Smart", (100.0, 60.0))}),
    "a sell stopped out in parts": (("2 Sell 900000",), {"account": ("EUR", 10000.0, 100.0, None, "Hedged", None, 50.0, None, "Smart", (100.0, 60.0))}),
    "refused by the broker": (("2 Buy 1", "3 Buy 90000000", "4 Buy 10000", "5 Resize P1 1"), {}),
    "every tick and open": (("2 Buy 10000 Stop 10 Target 10", "6 SellLimit 10000 5"), {"strategy": _HearingAPI_, "start": "2023-01-02", "stop": "2023-01-02"}),
    "two timeframes": (("3 Buy 10000 Stop 20 Target 20",), {"strategy": _HearingAPI_, "timeframe": "M15", "start": "2023-01-02", "stop": "2023-01-02", "markets": {"Signal": "M15", "Filter": "H1"}}),
    "tick bars": (("3 Buy 10000 Stop 10 Target 10", "9 SellStop 10000 3"), {"timeframe": "T500", "stop": "2023-01-10"}),
    "bricks": (("3 Buy 10000 Stop 10 Target 10", "9 SellStop 10000 3"), {"timeframe": "R5", "stop": "2023-01-10"}),
    "a product read": (("3 Buy 10000 Stop 20 Target 20", "9 Sell 10000 Stop 20 Target 20"), {"start": "2023-01-02", "stop": "2023-01-03", "markets": {"Signal": "H1", "Yen": ["USDJPY", "M90"], "Brick": ["USDJPY", "R10"]}}),
    "two securities": (("2 Buy 10000 Stop 30 Target 30", "4 Sell 20000 Stop 30 Target 30", "9 BuyLimit 10000 5"), {"ticker": "EURUSD,USDJPY"}),
    "a portfolio": (("2 Buy 10000 Stop 30 Target 30", "4 Sell 20000 Stop 30 Target 30"), {"ticker": "EURUSD,USDJPY", "portfolio": {"Portfolio": ["Exposure"], "MaxPositions": [1]}}),
    "weights that follow": (("2 Buy 50000", "3 Buy 20000", "20 Sell 30000", "30 Buy 10000", "55 Buy 10000 Stop 40", "70 Sell 20000", "80 Close P1", "90 Buy 10000"), {"ticker": "EURUSD,USDJPY", "portfolio": {"Portfolio": ["Exposure"], "Tilt": [0.4], "Lookback": [2], "Period": [1], "MinWeight": [0.2]}}),
    "a portfolio answered": (("2 Buy 10000", "4 Sell 20000", "9 Buy 10000"), {"ticker": "EURUSD,USDJPY", "strategy": _replying_(Denied="Close P1", Approved="Buy 3000"), "portfolio": {"Portfolio": ["Exposure"], "MaxPositions": [2]}}),
    "approvals answered": (("2 Buy 10000 Stop 30 Target 30", "5 SellLimit 10000 300", "8 Close P1"), {"strategy": _replying_(Approved="Buy 5000")}),
    "weights": (("2 Buy 10000", "3 Buy 10000", "4 SellLimit 10000 5", "6 Sell 3000", "7 Increase P1 20000", "9 Buy 1000", "12 Close P1"),
                {"ticker": "EURUSD,USDJPY", "strategy": _replying_(Denied="Sell 5000"), "portfolio": {"Portfolio": ["_BalancingAPI_"], "MaxCurrencyRisk": [15.0], "MaxNetCurrencyRisk": [12.0]}}),
    "a suspension": (("2 Buy 10000 Stop 40", "3 BuyLimit 10000 90", "4 SellStop 10000 90", "5 Buy 10000", "6 Decrease P1 5000", "7 Increase P1 20000", "8 StopLoss P1 30", "11 SellLimit 10000 90", "12 Close P1"),
                     {"ticker": "EURUSD,USDJPY", "strategy": _replying_(ClosedBuyLimitOrder="Buy 1000", Approved="Sell 1000"), "portfolio": {"Portfolio": ["_HaltingAPI_"], "MaxPositions": [9]}}),
    "messages": (("2 Buy 10000", "4 Say Ping", "9 Say Pong", "12 Close P1"), {"ticker": "EURUSD,USDJPY", "strategy": _TalkingAPI_, "limits": {"RoundsPerInstant": [3], "Positions": [9]}}),
    "exits answered": (("2 Buy 10000 Stop 10 Target 10", "2 Sell 10000 Stop 10 Target 10", "6 Sell 10000", "8 Close P3"), {"strategy": _replying_(StopLossBuyPosition="Buy 5000", StopLossSellPosition="Sell 5000", TakeProfitBuyPosition="Buy 6000 Stop 10", TakeProfitSellPosition="Sell 6000 Stop 10", ClosedSellPosition="Buy 7000")}),
    "orders answered": (("2 BuyLimit 10000 5", "2 SellLimit 10000 300 Expiry 200", "2 Buy 10000 Stop 10 Trail"), {"strategy": _replying_(FilledBuyLimitOrder="Sell 5000", ExpiredSellLimitOrder="Buy 6000", ModifiedBuyPositionStopLoss="Sell 7000")}),
    "limit of volume": (("2 Buy 10000", "3 Buy 20000", "4 Increase P1 15000", "5 Increase P1 25000"), {"limits": {"Volume": [15000.0]}}),
    "limit of positions": (("2 Buy 10000", "2 Sell 10000", "3 Close P1", "4 BuyLimit 10000 300", "5 Buy 10000"), {"limits": {"Positions": [1]}}),
    "limit of exposure": (("2 Buy 10000", "3 Sell 10000", "4 Buy 10000", "5 Close P1", "6 Buy 10000"), {"limits": {"Exposure": [250.0]}}),
    "limit of margin": (("2 Buy 10000", "3 Buy 10000", "4 Buy 10000"), {"limits": {"Margin": [8.0]}}),
    "limit of positions answered": (("2 Buy 10000", "2 Buy 10000", "4 BuyLimit 10000 3"), {"strategy": _replying_(OpenedBuyPosition="Buy 10000", FilledBuyLimitOrder="Sell 10000"), "limits": {"Positions": [3]}}),
    "limit of exposure answered": (("2 Buy 10000", "2 Buy 10000"), {"strategy": _replying_(OpenedBuyPosition="Buy 10000"), "limits": {"Exposure": [220.0]}}),
    "limit of margin answered": (("2 Buy 10000", "2 Buy 10000", "2 Buy 900000"), {"strategy": _replying_(OpenedBuyPosition="Buy 10000", Denied="Buy 10000"), "limits": {"Margin": [12.0]}}),
    "refusals answered": (("2 Buy 10000", "4 Buy 10000", "4 Buy 900000", "4 Sell 10000", "4 Sell 800000", "6 BuyLimit 700000 5", "6 Close P1"), {"strategy": _replying_(Denied="Sell 600000", ClosedBuyPosition="Buy 500000"), "limits": {"Exposure": [350.0]}}),
    "a refusal beside a reduction": (("2 Buy 100000", "20 Resize P1 50000", "20 SellStop 5000 3", "30 Close P1", "30 Sell 900000"), {"limits": {"Positions": [1], "Exposure": [2000.0]}}),
    "limits of a netted account": (("2 Buy 20000", "4 Sell 5000", "6 Sell 40000", "8 Buy 25000", "9 Buy 10000", "9 Buy 10000"), {"account": ("USD", 10000.0, 30.0, None, "Netted"), "limits": {"Positions": [1], "Exposure": [280.0]}}),
    "limits of two securities": (("2 Buy 10000", "2 Buy 10000", "4 Sell 10000", "5 Close P1", "6 Buy 10000"), {"ticker": "EURUSD,USDJPY", "strategy": _replying_(OpenedBuyPosition="Buy 10000"), "limits": {"Positions": [3]}}),
    "limits in a third currency": (("2 Buy 10000", "4 Buy 10000", "6 Sell 60000", "30 Buy 10000", "85 Buy 10000"), {"ticker": "USDJPY", "account": ("EUR", 10000.0, 30.0, None, "Hedged"), "limits": {"Exposure": [400.0], "TotalLoss": [1.0]}}),
    "loss of two securities": (("2 Sell 100000", "30 Buy 10000", "60 Buy 10000", "60 Close P1", "80 Buy 10000"), {"ticker": "EURUSD,GBPUSD", "limits": {"TotalLoss": [3.0]}}),
    "limit of spread": (tuple(f"{bar} Buy 10000" for bar in range(2, 24)), {"limits": {"Spread": [0.05]}}),
    "limit of age": (("10 Buy 10000", "21 Buy 10000", "22 Buy 10000"), {"start": "2023-01-06", "stop": "2023-01-10", "limits": {"Age": [3600.0]}}),
    "limit of requests": (("2 Buy 10000", "2 Buy 10000", "2 Buy 10000", "3 StopLoss P1 50", "3 StopLoss P2 50", "3 StopLoss P1 60", "3 Close P1", "3 Close P2"), {"limits": {"Requests": [2]}}),
    "limit of news": (("80 Buy 20000 Stop 200", "81 BuyLimit 10000 300", "81 SellStop 10000 300", "85 Buy 10000", "85 Decrease P1 10000", "86 Buy 10000", "87 Buy 10000"), {"ticker": "EURUSD,GBPUSD", "limits": {"News": ["High", 40, 45]}}),
    "value at risk": (("2 Buy 20000 Stop 200", "3 SellLimit 20000 30", "4 Buy 10000", "4 Sell 10000", "5 BuyStop 20000 10", "20 Sell 40000", "30 Close P1", "31 Buy 30000"), {"ticker": "EURUSD,GBPUSD", "limits": {"VaR": [6, 90, 60]}}),
    "news that closes": (("60 Buy 20000 Stop 200", "61 BuyLimit 10000 300", "80 Sell 10000", "86 Buy 10000", "100 BuyStop 10000 300"), {"ticker": "EURUSD,GBPUSD", "strategy": _replying_(ClosedBuyPosition="Buy 5000", Denied="Sell 5000"), "limits": {"News": ["Medium", 17, 12, "Close"], "DailyLoss": [2.0], "Zone": ["Asia/Kolkata"]}}),
    "daily loss": (("2 Sell 100000", "30 Buy 10000", "30 Close P1", "60 Buy 10000"), {"limits": {"DailyLoss": [2.0], "Zone": ["Europe/Prague"]}}),
    "total loss": (("2 Sell 100000", "60 Buy 10000", "60 Close P1", "80 Buy 10000"), {"limits": {"TotalLoss": [2.0], "StartBalance": [9900.0]}}),
    "total loss that closes": (("2 Sell 100000", "3 Buy 10000 Stop 200", "4 BuyLimit 10000 300", "5 SellStop 10000 300", "80 Buy 10000"), {"limits": {"TotalLoss": [2.0, "Close"]}}),
    "daily loss that closes": (("2 Sell 100000", "30 Sell 100000", "50 Sell 100000", "60 BuyLimit 10000 400", "70 Sell 100000"), {"ticker": "EURUSD,GBPUSD", "limits": {"DailyLoss": [1.0, "Close"], "Zone": ["Europe/Prague"]}}),
    "a loss that closes answered": (("2 Sell 100000", "2 Buy 20000"), {"strategy": _replying_(ClosedSellPosition="Buy 10000", ClosedBuyPosition="Close P1", Denied="Sell 5000"), "limits": {"TotalLoss": [2.0, "Close"]}}),
    "a mandate's loss that closes": (("2 Sell 100000", "4 SellStop 10000 300", "60 Sell 20000", "80 Buy 10000"), {"ticker": "EURUSD,USDJPY", "own": [{"TotalLoss": [1.5, "Close"]}, {"DailyLoss": 0.5}]}),
    "losses of the run and of a mandate": (("2 Sell 100000", "30 Sell 50000", "60 Buy 10000"), {"ticker": "EURUSD,GBPUSD", "own": [{"DailyLoss": [0.6, "Close"]}, {}], "limits": {"TotalLoss": [2.5, "Close"], "DailyLoss": [1.5]}})}

# What stands in one engine alone, or is no answer to a strategy, with the reason
APART = {
    "update": {
        "Init": "It starts the run before any machine hears",
        "Exception": "The Connector failed at an action, which the simulated broker never does",
        "Complete": "It ends a cycle and tells nothing",
        "EquityBelowTarget": "The run's own loss limits act on it; the strategies hear of what they close"},
    "action": {
        "Init": "It starts the run before any machine speaks",
        "Execution": "The live engine has warmed up; the backtest starts warm",
        "Subscribe": "The Connector sends the ticks and opens it is asked for; the backtest reads what the machines wait for",
        "Unsubscribe": "The same, taken back",
        "Complete": "It ends a cycle and asks for nothing; a refusal decided here needs no answer from the Connector",
        "Message": "It goes from one machine to another and never to the broker",
        "Weigh": "The portfolio moves a weight, which never leaves the run",
        "Suspend": "The portfolio stops a mandate inside the run; the cancellations that follow are actions of their own",
        "Resume": "The same, taken back"},
    "setting": {
        "account": "The broker's account, which the backtest describes with its `--account-*` flags",
        "transport": "How the cBot is reached",
        "catch_up": "What to do after a downtime, which a backtest does not have",
        "timeout": "How long to wait for the cBot",
        "handshake": "How long to wait for the cBot to start",
        "commit": "The version a deployment runs, where a backtest runs the code it is started from",
        "rehearsal": "The backtest that comes before a deployment",
        "paused": "A person's button",
        "suspended": "The same, for one mandate",
        "database": "Where the deployment's records go"}}

class _NotesAPI_:
    """What a run tells its strategy and what the strategy sends, as plain values taken at that moment."""

    def __init__(self) -> None:
        """Start empty."""
        self.Told, self.Sent = [], []
        self._numbers_ = {}

    def _number_(self, item) -> tuple:
        """Number a position or an order by its first appearance, since each engine counts its own way."""
        return self._numbers_.setdefault((type(item).__name__, item.UID), len(self._numbers_)), item.Direction.name, item.Volume

    @staticmethod
    def figures(item, *names: str) -> tuple:
        """Return the named prices and results of an item as numbers.

        Args:
            item: The item.
            *names: Its attributes.
        """
        values = (getattr(item, name) for name in names)
        return tuple(None if value is None else round(getattr(value, "Price", getattr(value, "PnL", value)), 8) for value in values)

    @staticmethod
    def _moment_(value) -> datetime:
        """Return a time as a plain moment."""
        return getattr(value, "DateTime", value)

    def _facts_(self, event: UpdateID, update) -> dict:
        """Return everything an update shows.

        Args:
            event: The event.
            update: The update.
        """
        facts, (position, order, trade, tick) = {}, (getattr(update, name, None) for name in ("Position", "Order", "Trade", "Tick"))
        if position is not None: facts["Position"] = (*self._number_(position), *self.figures(position, "EntryPrice", "StopLossPrice", "TakeProfitPrice", "CommissionPnL", "SwapPnL", "UsedMargin"), self._moment_(position.EntryTimestamp))
        if order is not None: facts["Order"] = (*self._number_(order), order.OrderType, order.OrderStatus, *self.figures(order, "LimitPrice", "StopPrice", "StopLossPrice", "TakeProfitPrice", "ExecutionPrice"), self._moment_(order.ExpirationTimestamp))
        if trade is not None: facts["Trade"] = (trade.Direction, trade.Volume, *self.figures(trade, "EntryPrice", "ExitPrice", "GrossPnL", "CommissionPnL", "SwapPnL", "NetPnL", "UsedMargin"), self._moment_(trade.EntryTimestamp), self._moment_(trade.ExitTimestamp))
        if tick is not None: facts["Tick"] = (self._moment_(tick.Timestamp), *self.figures(tick, "Ask", "Bid"))
        if event in (UpdateID.BarOpened, UpdateID.BarClosed): facts["Bar"] = (update.Market.Name, self._moment_(update.Bar.Timestamp), *(self.figures(getattr(update.Bar, point), "Ask", "Bid") for point in ("OpenPoint", "HighPoint", "LowPoint", "ClosePoint")), update.Bar.Volume)
        if event is UpdateID.Denied: facts["Refusal"] = (update.ActionID.name, update.Reason, update.Action is None)
        if event is UpdateID.Message: facts["Message"] = (update.From, update.To, update.Subject, update.Value)
        if event is UpdateID.Approved: facts["Approval"] = (update.Action.ActionID.name, getattr(update.Action, "Volume", None))
        if event is UpdateID.MarginCallTrigger: facts["Level"] = (update.Level, update.Threshold)
        if event is UpdateID.Proposals: facts["Proposals"] = [(proposal.Mandate, proposal.Action.ActionID.name) for proposal in update.Proposals]
        elif update.Book is not None and update.Book.Account is not None: facts["Book"] = (len(update.Book.BuyPositions), len(update.Book.SellPositions), len(update.Book.BuyOrders), len(update.Book.SellOrders), *self.figures(update.Book.Account, "Balance"), *self.figures(update.Book, "UnrealizedPnL"))
        return facts

    def listen(self, patch) -> None:
        """Note every update on its way to the machines and every action on its way out.

        Args:
            patch: The fixture that puts the notes in between.
        """
        def recording(system, engine, wire=SystemAPI._wire_) -> None:
            """Have the run keep its decisions as one that exports does, without writing anything."""
            system._decisions_ = RecordAPI(system.account.AccountType is AccountType.Netted)
            wire(system, engine)
        patch.setattr(SystemAPI, "_wire_", recording)
        for name in ("perform", "decide", "broadcast", "review", "deliver"):
            def telling(engine, event, update, *rest, told=getattr(DispatcherAPI, name)):
                """Note what the machines are told, then tell them."""
                if event is not UpdateID.Complete: self.Told.extend((event.name, None if each.Security is None else each.Security.Ticker.UID, self._facts_(event, each)) for each in (update if isinstance(update, list) else [update]))
                return told(engine, event, update, *rest)
            patch.setattr(DispatcherAPI, name, telling)
        def sending(engine, action, sent=BacktestingAPI.send_action) -> None:
            """Note an action as the run sends it, not again when it reaches its product's engine."""
            if engine._tag_ is None and action.ActionID is not ActionID.Complete: self.Sent.append(action.ActionID.name)
            sent(engine, action)
        patch.setattr(BacktestingAPI, "send_action", sending)

@cache
def _traced_(label: str, live: bool, waking: bool = False) -> tuple:
    """Run a scenario in one engine and keep all that its strategy was told and sent.

    Args:
        label: The scenario.
        live: Whether to run the live engine on the simulated broker instead of the backtest.
        waking: Whether a live run also wakes between two bars, to read the calendar again and what a person asks, neither of which changes in a backtest.

    Returns:
        What was told, in order, the names of the actions sent, in order, and what the run ended with, its record of decisions included.
    """
    steps, given = SCENARIOS[label]
    given = {"strategy": _ProbeAPI_, "ticker": "EURUSD", "timeframe": "H1", "start": "2023-01-09", "stop": "2023-01-13", "account": ("USD", 10000.0, 30.0, None, "Hedged"), **given}
    parameters, notes = _script_(*steps), _NotesAPI_()
    parameters["PortfolioManagement"].update(given.get("portfolio", {}))
    if "markets" in given: parameters["MarketManagement"] = given["markets"]
    if "limits" in given: parameters["LimitManagement"] = given["limits"]
    with pytest.MonkeyPatch.context() as patch:
        notes.listen(patch)
        patch.setattr(CatalogAPI, "PORTFOLIOS", (*CatalogAPI.PORTFOLIOS, _BalancingAPI_, _HaltingAPI_))
        if not waking: patch.setattr(RealtimeAPI, "_look_", SystemAPI._look_)
        if live: system = _run_(patch, given["strategy"], parameters, given["start"], given["stop"], ticker=given["ticker"], timeframe=given["timeframe"], account=given["account"], mandate_limits=given.get("own", MISSING))
        else:
            with PostgresDatabaseAPI(database="Quant") as db:
                securities, chart = [SecurityAPI(Provider="Spotware", Ticker=each, db=db, autoload=True) for each in given["ticker"].split(",")], TimeframeAPI(UID=given["timeframe"], db=db, autoload=True)
            system = BacktestingAPI(strategy=given["strategy"], security=securities if len(securities) > 1 else securities[0], timeframe=chart, resolution=MISSING, start=given["start"], stop=given["stop"], account=given["account"], parameters=Parameter(parameters, "Mirror.yml"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING), mandate_limits=given.get("own", MISSING), report=False, export=False)
            with system: system.run()
    books = [mandate.Book for mandate in system.mandates]
    held, closed = [(len(book.BuyPositions), len(book.SellPositions), len(book.BuyOrders), len(book.SellOrders)) for book in books], [[notes.figures(trade, "NetPnL") for trade in book.BuyTrades + book.SellTrades] for book in books]
    # Each engine numbers positions and orders its own way
    decided = [(each.Sender, each.Mandate, each.Action, re.sub(r"ID -?\d+", "ID", each.Details), each.Asked, each.Weighted, each.Portfolio, each.Limits, each.Broker, each.Reason) for each in system._decisions_.Decisions]
    return notes.Told, notes.Sent, (notes.figures(system.account, "Balance"), notes.figures(system.portfolio.Book, "Equity"), held, closed, decided)

@pytest.mark.parametrize("label", SCENARIOS)
def test_both_engines_give_the_same_answers(label):
    """All that the strategy is told, with the state each update shows, all that it sends and all that the run ends with are the same in both engines."""
    (told, sent, ended), (told_live, sent_live, ended_live) = _traced_(label, False), _traced_(label, True)
    for place, (offline, live) in enumerate(zip(told, told_live)): assert offline == live, f"Update {place} differs"
    assert len(told) == len(told_live) and sent == sent_live and ended == ended_live

@pytest.mark.parametrize("label", ["limit of news", "news that closes", "orders filled", "orders expired", "two securities", "a suspension"])
def test_looking_again_between_two_bars_changes_nothing_a_run_does(label):
    """The wake that reads the calendar, or while an order waits what a person asks, tells the strategies nothing and moves no order: what they hear, what they send and what the run ends with stay the same."""
    (told, sent, ended), (told_waking, sent_waking, ended_waking) = _traced_(label, True), _traced_(label, True, True)
    trading = lambda names: [name for name in names if name != "EquityBelowTarget"]
    assert len(sent_waking) > len(sent) and trading(sent_waking) == trading(sent)
    assert [each[:2] for each in told_waking] == [each[:2] for each in told] and ended_waking == ended

def _order_(source: Random, waiting: bool) -> str:
    """Write a random opening step, without its bar.

    Args:
        source: The source of chance.
        waiting: Whether it may be an order that waits.
    """
    kind = source.choice(["", "", "", "Limit", "Stop", "StopLimit"]) if waiting else ""
    words = [f"{source.choice(['Buy', 'Sell'])}{kind} {source.choice([5000, 10000, 20000, 60000, 150000])}"]
    if kind: words.append(f"{source.choice([3, 8, 20])}{' 6' if kind == 'StopLimit' else ''}")
    if source.random() < 0.6: words.append(f"Stop {source.choice([5, 12, 30])}{' Trail' if not kind and source.random() < 0.4 else ''}")
    if source.random() < 0.5: words.append(f"Target {source.choice([6, 15, 40])}")
    if kind and source.random() < 0.5: words.append(f"Expiry {source.choice([45, 130, 600])}")
    return " ".join(words)

def _random_(seed: int) -> tuple:
    """Write a random scenario: a script, answers to what it is told, limits, an account and its securities.

    Args:
        seed: The seed.
    """
    source = Random(seed)
    events = ("OpenedBuyPosition", "OpenedSellPosition", "Denied", "StopLossBuyPosition", "StopLossSellPosition", "TakeProfitBuyPosition", "FilledBuyLimitOrder", "FilledSellStopOrder", "ExpiredBuyLimitOrder", "ModifiedBuyPositionStopLoss")
    limits = {"Positions": source.randint(1, 4), "Exposure": source.choice([150.0, 400.0, 900.0]), "Margin": source.choice([5.0, 15.0, 40.0]), "TotalLoss": source.choice([1.0, 3.0]), "DailyLoss": source.choice([0.5, 2.0])}
    steps = tuple(f"{bar} {_order_(source, True)}" for bar in sorted(source.randint(1, 60) for _ in range(source.randint(2, 9))))
    closing = source.random() < 0.5
    drawn = {
        "strategy": _replying_(**{event: _order_(source, False) for event in source.sample(events, source.randint(0, 4))}),
        "limits": {name: [limit, "Close"] if closing and name.endswith("Loss") else [limit] for name, limit in limits.items() if source.random() < 0.35},
        "ticker": source.choice(["EURUSD", "USDJPY", "EURUSD,USDJPY", "EURUSD,GBPUSD"]),
        "account": (source.choice(["USD", "EUR"]), 10000.0, 30.0, None, source.choice(["Hedged", "Netted"]))}
    if source.random() < 0.4: drawn["limits"]["News"] = [source.choice(["Low", "Medium", "High"]), source.choice([0, 7, 45]), source.choice([1, 20, 90]), source.choice(["Stop", "Close"])]
    if source.random() < 0.4: drawn["limits"]["VaR"] = [source.choice([1, 3, 8]), source.choice([75, 90, 95]), source.choice([20, 60])]
    return steps, drawn

@pytest.mark.parametrize("seed", range(20))
def test_both_engines_give_the_same_answers_to_a_random_script(monkeypatch, seed):
    """What nobody thought of writing down is the same in both engines too."""
    monkeypatch.setitem(SCENARIOS, f"random {seed}", _random_(seed))
    (told, *rest), (told_live, *rest_live) = _traced_(f"random {seed}", False), _traced_(f"random {seed}", True)
    for place, (offline, live) in enumerate(zip(told, told_live)): assert offline == live, f"Update {place} differs"
    assert len(told) == len(told_live) and rest == rest_live

@pytest.mark.parametrize("label, count", [("total loss that closes", 4), ("daily loss that closes", 6), ("a mandate's loss that closes", 2)])
def test_a_loss_that_closes_is_met_by_the_runs_own_orders(label, count):
    """The broker side only tells that the result has fallen to the level it was given; the run cancels and closes by actions of its own, which its record holds."""
    for live in (False, True):
        _, sent, ended = _traced_(label, live)
        asked = [(each[2], each[9]) for each in ended[-1] if each[9] == "Loss Limit Reached"]
        assert "EquityBelowTarget" in sent and len(asked) >= count and {name for name, _ in asked} >= {"CloseSellPosition"}, live

def test_every_setting_of_a_deployment_is_one_of_the_backtest():
    """A setting that only a deployment takes stands in `APART` with its reason, both take the file of several strategies, and some scenario uses every limit there is."""
    parser = ArgumentParser()
    SystemCommandAPI().arguments(parser)
    offline = {option.dest for option in parser._subparsers._group_actions[0].choices[SystemType.Backtesting.name]._actions}
    online = {option.dest for option in DeploymentAPI.parser()._actions}
    assert online - offline == set(APART["setting"]) and "portfolio" in online & offline
    assert {key for _, given in SCENARIOS.values() for key in given.get("limits", {})} == {key for key, *_ in LimitAPI._entries_()}

def test_every_event_and_action_is_met_in_both_engines():
    """Every update and every action there is comes up in some scenario, or stands in `APART` with its reason; one that does come up may not stand there."""
    updates, actions = ({name for label in SCENARIOS for name in found(_traced_(label, False))} for found in (lambda run: [each[0] for each in run[0]], lambda run: run[1]))
    for kind, met, known in (("update", updates, UpdateID), ("action", actions, ActionID)):
        assert {each.name for each in known} - met == set(APART[kind]), kind