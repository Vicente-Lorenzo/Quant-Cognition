"""End to end tests of a strategy that goes down for a while: the simulated broker lives on and the restarted strategy must catch up with it.

`_BrokerAPI_` is the offline engine keeping the records a real broker answers with. `_DowntimeAPI_` runs a deployed strategy on it, crashes the strategy at one
moment and restarts it at another through the real recovery. Between the two the crashed strategy stays connected with every action refused: it keeps the
broker's records and shows where the recovered one must arrive.
"""
import copy
import json
import contextlib
from itertools import count
from types import SimpleNamespace
from datetime import datetime, timedelta
from typing import Callable, Union

import pytest

from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Indicator.Fundamental.Calendar import CalendarAPI
from Library.Market.Bars import BarsAPI
from Library.Market.Tape import TapeAPI
from Library.Notification import Severity
from Library.Protocol.Action import AskAboveTargetActionAPI, CloseBuyPositionActionAPI, DecreaseBuyPositionVolumeActionAPI, IncreaseBuyPositionVolumeActionAPI, ModifyBuyPositionStopLossActionAPI, OpenBuyPositionActionAPI, WeighActionAPI
from Library.Protocol.Update import ExecutionUpdateAPI, UpdateID
from Library.Strategy import ScriptStrategyAPI, TrendStrategyAPI, Rule
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import ExposureAPI
from Library.System import Realtime
from Library.System.Backtesting import BacktestingAPI
from Library.System.Limit import LimitAPI
from Library.System.Realtime import RealtimeAPI, WarmupAPI
from Library.System.System import SystemAPI, SystemType
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Weight import SteeringAPI

LABEL = "Laboratory"

class _BrokerAPI_(BacktestingAPI):
    """The offline engine as a broker: it numbers positions, orders and trades upward and keeps every deal and order it ever saw."""

    def __init__(self, **kwargs) -> None:
        """Builds the engine with empty records.

        Args:
            **kwargs: The arguments every engine takes; `_setup_` already holds the ones only the offline engine takes.
        """
        self.Deals, self.History = [], {}
        self._volumes_, self._reference_, self._filling_, self._serials_ = {}, [None], [None], count(900001)
        self._called_: list[str] = []
        super().__init__(**kwargs, **self._setup_)

    def _connect_(self) -> None:
        """Connects the engine, then makes its identifiers grow as a broker's do and its mandates keep the same records."""
        BacktestingAPI._connect_(self)
        self._pids_, self._tids_, self._oids_ = count(101), count(1), count(501)
        for executor in self._executors_:
            executor.__class__ = _BrokerAPI_
            executor._pids_, executor._tids_, executor._oids_ = self._pids_, self._tids_, self._oids_
        # The list is shared by all of them
        self._called_[:] = [line.split("|")[0] for line in RealtimeAPI._roster_(self).split("\n")]

    def _charge_(self) -> None:
        """Applies the next swap roll, also to the position a restarted strategy took back, which is another object than the broker's."""
        owed = self._owed_(self._roll_index_)
        super()._charge_()
        held = {position.UID: position for position in self.book.BuyPositions + self.book.SellPositions}
        for position, swap in owed:
            if held.get(position.UID, position) is not position: self.book.charge(held[position.UID], swap=swap)

    def send_action(self, action) -> None:
        """Executes an action, remembering the reference an opening one carries, which the broker keeps in the comment.

        Args:
            action: The action.
        """
        self._reference_[0] = getattr(action, "Reference", None)
        super().send_action(action)

    def _enqueue_(self, update_id, *args) -> None:
        """Keeps the deal or the order behind an update, then queues it.

        Args:
            update_id: The update.
            *args: Its arguments.
        """
        name = update_id.name
        if name.endswith(("Position", "PositionVolume")):
            if name.startswith(("Opened", "Increased")): self._open_(args[1])
            elif not name.startswith("Modified"): self._close_(args[0], args[1], "StopLossTakeProfit" if name.startswith(("StopLoss", "TakeProfit")) else "Market", name.startswith("MarginCall"))
        elif "Order" in name: self._ordered_(args[1], name)
        super()._enqueue_(update_id, *args)

    def _symbol_(self) -> int:
        """Returns the broker's identifier of the traded security."""
        return int(self._security_.Symbol)

    def _comment_(self, kind: str) -> str:
        """Returns the comment the cBot gives a position or an order: its type and reference, and its mandate's name when the handshake gave one.

        Args:
            kind: The position's type.
        """
        name = self._called_[self._mandate_]
        return "|".join((kind, str(self._reference_[0]), *([name] if name else [])))

    def _open_(self, position) -> None:
        """Keeps the deal and the order that opened a position or added to it.

        A market order keeps its levels as distances only, as the broker's history does.

        Args:
            position: The position.
        """
        order, self._filling_[0] = self._filling_[0], None
        opened = position.UID in self._volumes_
        volume = position.Volume - self._volumes_.get(position.UID, 0.0)
        self._volumes_[position.UID] = position.Volume
        if not opened: position.Comment = self._comment_(position.Type.name) if order is None else order["Comment"]
        serial = order["OrderID"] if order is not None else next(self._serials_)
        moment = self._tick_.Timestamp.DateTime
        self.Deals.append({"DealID": next(self._tids_), "OrderID": serial, "PositionID": position.UID, "Symbol": self._symbol_(), "Direction": position.Direction.name, "Volume": volume, "Status": "Filled", "ExecutionPrice": self._lots_of_(position)[-1][1], "ExecutionTimestamp": moment, "Commission": self._lots_of_(position)[-1][3], "Closing": False, "EntryPrice": None, "ClosedVolume": None, "GrossPnL": None, "SwapPnL": None, "ClosingCommission": None})
        self.History[serial] = {**(order or {"OrderID": serial, "Symbol": self._symbol_(), "Direction": position.Direction.name, "Volume": volume, "OrderType": "Market", "ClosingOrder": False, "IsStopOut": False, "LimitPrice": None, "StopPrice": None, "StopLossPrice": None, "TakeProfitPrice": None, "ExpirationTimestamp": None, "Label": LABEL, "Comment": position.Comment}), "PositionID": position.UID, "OrderStatus": "Filled", "LastUpdateTimestamp": moment}

    def _close_(self, position, trade, kind: str, stopped: bool) -> None:
        """Keeps the deal and the order that closed a position or part of it.

        Args:
            position: The position.
            trade: The trade the close made.
            kind: The closing order's type.
            stopped: Whether it was a stop-out.
        """
        serial, moment = next(self._serials_), trade.ExitTimestamp.DateTime
        self._volumes_[position.UID] = self._volumes_[position.UID] - trade.Volume
        side = "Sell" if position.Direction.name == "Buy" else "Buy"
        self.Deals.append({"DealID": trade.UID, "OrderID": serial, "PositionID": position.UID, "Symbol": self._symbol_(), "Direction": side, "Volume": trade.Volume, "Status": "Filled", "ExecutionPrice": trade.ExitPrice.Price, "ExecutionTimestamp": moment, "Closing": True, "EntryPrice": trade.EntryPrice.Price, "ClosedVolume": trade.Volume, "GrossPnL": trade.GrossPnL.PnL, "SwapPnL": trade.SwapPnL.PnL, "ClosingCommission": trade.CommissionPnL.PnL})
        stop, target = (None if level is None else level.Price for level in (position.StopLossPrice, position.TakeProfitPrice))
        held = {"LimitPrice": target, "StopPrice": stop}
        order = {"OrderID": serial, "PositionID": position.UID, "Symbol": self._symbol_(), "Direction": side, "Volume": trade.Volume, "OrderType": kind, "OrderStatus": "Filled", "ClosingOrder": True, "IsStopOut": stopped, "LimitPrice": None, "StopPrice": None, "StopLossPrice": None, "TakeProfitPrice": None, "ExpirationTimestamp": None, "LastUpdateTimestamp": moment, "Label": LABEL, "Comment": position.Comment}
        self.History[serial] = {**order, **held} if kind == "StopLossTakeProfit" else order
        # A position closed in another way leaves its stop-loss and take-profit order canceled
        if kind == "StopLossTakeProfit" or self._volumes_[position.UID] > 0.0 or held == {"LimitPrice": None, "StopPrice": None}: return
        serial = next(self._serials_)
        self.History[serial] = {**order, **held, "OrderID": serial, "OrderType": "StopLossTakeProfit", "OrderStatus": "Cancelled", "IsStopOut": False}

    def _ordered_(self, order, name: str) -> None:
        """Keeps a pending order as it stands, its final status included.

        Args:
            order: The order.
            name: The update's name.
        """
        known = self.History.get(order.UID)
        record = self._plain_record_(order, ("Direction", "OrderType", "OrderStatus", "Volume", "LimitPrice", "StopPrice", "StopLossPrice", "TakeProfitPrice", "ExpirationTimestamp"))
        record["ExpirationTimestamp"] = self._moment_(record["ExpirationTimestamp"])
        self.History[order.UID] = {**record, "OrderID": order.UID, "PositionID": None, "Symbol": self._symbol_(), "ClosingOrder": False, "IsStopOut": False, "EntryTimestamp": order.EntryTimestamp.DateTime, "LastUpdateTimestamp": order.LastUpdateTimestamp.DateTime, "Label": LABEL, "Comment": known["Comment"] if known is not None else self._comment_("Normal")}
        if name.startswith("Filled"): self._filling_[0] = self.History[order.UID]

    def picture(self) -> dict:
        """Returns what the broker answers when asked: the open positions, the pending orders, the order history and the deals."""
        executors, positions, orders = self._executors_ or [self], [], []
        for executor in executors:
            for position in executor._positions_.values():
                record = self._plain_record_(position, ("Direction", "Volume", "EntryTimestamp", "EntryPrice", "StopLossPrice", "TakeProfitPrice", "SwapPnL", "CommissionPnL", "UsedMargin", "Comment"))
                positions.append({**record, "EntryTimestamp": self._moment_(record["EntryTimestamp"]), "PositionID": position.UID, "Symbol": executor._symbol_(), "Label": LABEL})
            orders += [self.History[uid] for uid in executor._orders_]
        return {"Positions": positions, "Orders": orders, "History": list(self.History.values()), "Deals": list(self.Deals)}

class _DowntimeAPI_(RealtimeAPI, _BrokerAPI_):
    """A deployed strategy on the simulated broker, down from one moment to another, once or several times.

    For each downtime `Expected` holds the state of the strategy that stayed connected with its actions refused, taken at the restart, and `Recovered` the state
    of the restarted one once it has caught up; `Wanted` and `Refused` hold the actions each of them wanted meanwhile. `Missed` lists what the broker told the
    first, `Replayed` what the recovery told the second and `Sent` what it then sent.
    """

    def __init__(self, *, setup: dict, downs: tuple, policy: str = "Wait", lost: bool = False, hand: Union[Callable, None] = None, others: Union[dict, None] = None, stops: Union[dict, None] = None, before: Union[Callable, None] = None, **kwargs) -> None:
        """Builds the deployment without a database of its own: its snapshots stay in memory.

        Args:
            setup: The arguments only the offline engine takes: the window, the account and the costs.
            downs: When the strategy crashes, right after sending its actions, and when it is restarted, for each downtime.
            policy: The catch-up policy.
            lost: Whether the crashes hit after the snapshot and before the actions leave.
            hand: Builds, from the open positions, the action someone takes by hand halfway through the first downtime.
            others: The records of another deployment on the same account.
            stops: The mandates a person suspends, or `True` while the whole deployment is paused, by the moment from which it is so.
            before: Changes the state each crash leaves into that of a run with other mandates, which the file had until then.
            **kwargs: The arguments of both engines.
        """
        self._setup_: dict = setup
        self._stops_: dict = stops or {}
        self._altered_: Union[Callable, None] = before
        super().__init__(system=SystemType.Simulation, iid=LABEL, deployment=LABEL, report=False, export=False, **kwargs)
        self._downs_, self._fallen_ = list(downs), None
        self._lost_, self._hand_, self._others_, self._mute_, self._severed_ = lost, hand, others or {}, False, False
        self._task_, self._settings_, self._checked_ = {"Name": LABEL}, SimpleNamespace(catch_up=policy, account=0), float("inf")
        self._limit_, self._notification_ = LimitAPI({}), SimpleNamespace(notify=lambda *args, **kwargs: "Told")
        self.Snapshots, self.Missed, self.Replayed, self.Sent = [], [], [], []
        self._known_: set = set()
        self._told_: dict = {}
        self.Expected, self.Recovered, self.Wanted, self.Refused = [], [], [], []

    def _refresh_(self) -> None:
        """Looks at what a person has asked for by now, in place of the task's arguments."""
        asked = [names for moment, names in self._stops_.items() if moment <= self.now()]
        if asked: self._pause_([], True) if asked[-1] is True else self._pause_(asked[-1])

    def now(self) -> datetime:
        """Returns the simulated moment, the start of the window before the first tick."""
        return self._now_()

    def _now_(self) -> datetime:
        """Returns the platform's time, which is the simulated broker's."""
        return _BrokerAPI_._now_(self)

    def _worth_(self, mandate=None) -> float:
        """Returns the equity as the platform computes it, which is the simulated broker's.

        Args:
            mandate: The mandate whose own it is; the account's when `None`.
        """
        return _BrokerAPI_._worth_(self, mandate)

    def keep(self, **record) -> SimpleNamespace:
        """Keeps a snapshot in memory in place of its table.

        Args:
            **record: The snapshot's fields.
        """
        return SimpleNamespace(save=lambda by: self.Snapshots.append(record))

    @contextlib.contextmanager
    def client(self, number: int):
        """Gives the broker's client, which is this engine itself.

        Args:
            number: The account, unused.
        """
        yield self

    def read(self, client, since: datetime) -> dict:
        """Returns the broker's picture, with the records of the other deployment on the account.

        Args:
            client: The client, unused.
            since: The start of the history and deals.
        """
        picture = self.Picture = self.picture()
        merged = {name: rows + self._others_.get(name, []) for name, rows in picture.items()}
        return {**merged, "History": [row for row in merged["History"] if row["LastUpdateTimestamp"] >= since], "Deals": [row for row in merged["Deals"] if row["ExecutionTimestamp"] >= since]}

    def _connect_(self) -> None:
        """Connects the simulated broker; there is no cBot to bind."""
        _BrokerAPI_._connect_(self)

    def _reveal_(self, name: str, warmup: pl.DataFrame, bars: BarsAPI, results: dict) -> None:
        """Starts a market from its warmup alone, so it takes each bar it is handed, as in the live engine.

        Args:
            name: The market.
            warmup: Its warmup bars.
            bars: The bars that close during the run.
            results: The indicator values shared by the runs of one dataset.
        """
        self.markets[name].init_data(warmup)
        self.indicators[name].Technical.init_data(self.markets[name])

    def _disconnect_(self) -> None:
        """Disconnects the simulated broker."""
        _BrokerAPI_._disconnect_(self)

    def system_management(self):
        """Builds the offline system machine."""
        return _BrokerAPI_.system_management(self)

    def run(self) -> None:
        """Runs the strategy over the whole window."""
        self.deploy()

    def _receive_(self) -> bytes:
        """Reads the broker's next update in place of the cBot's message, whose first byte names it."""
        update_id = _BrokerAPI_.receive_update_id(self)
        # The recovery reads the tape after the tick the strategy went down on; a target that tick reached fires again on the next one
        while self._mute_ and update_id.name.startswith(("Ask", "Bid")) and self.now() <= self._fallen_:
            for _ in range(2 if self._several_ else 1): self._arg_queue_.popleft()
            self._uid_queue_.popleft()
            update_id = _BrokerAPI_.receive_update_id(self)
        # What only wakes the run, `EquityBelowTarget`, is told to no strategy
        if self._mute_ and update_id not in (UpdateID.BarClosed, UpdateID.EquityBelowTarget, UpdateID.Complete): self.Missed.append(update_id.name)
        # A target is told once while its answers are refused, until the strategy moves it
        if self._mute_ and update_id.name.startswith(("Ask", "Bid")):
            executor, field = self._executors_[self._running_] if self._executors_ else self, self._watched_(update_id.name)
            self._told_[(self._running_ if self._executors_ else 0, update_id.name)] = getattr(executor, field)
            setattr(executor, field, None)
            executor._arm_version_ += 1
        return bytes((update_id.value,))

    def _fetch_batch_(self) -> None:
        """Reads one update, whose arguments the broker hands over only when it is their turn."""
        data = self._receive_()
        self._inbox_.append((UpdateID(data[0]), data, MISSING))

    def _brief_(self, engine) -> list:
        """Tells the portfolio of its own markets from the replay or as the simulated broker does.

        Args:
            engine: The dispatcher engine.
        """
        return super()._brief_(engine) if self._replaying_ else _BrokerAPI_._brief_(self, engine)

    def _seen_(self) -> list[dict]:
        """Returns the opening time of the last bar each mandate heard of its markets, by name, and last those of the portfolio's own, by their place."""
        own = {place: self._moment_(self._last_bar_time_(self.portfolio.Products[ticker].Markets[name])) for place, (ticker, name, _) in enumerate(self._briefed_())}
        return [{name: self._moment_(self._last_bar_time_(market)) for name, market in mandate.Markets.items()} for mandate in self.mandates] + [own]

    def _receive_update_complete_(self, offset: int = 1) -> None:
        """Reads nothing: the time and the equity are asked of the broker itself."""

    def _worth_(self, mandate=None) -> float:
        """Returns the equity as the broker computes it."""
        return _BrokerAPI_._worth_(self, mandate)

    def _receive_update_mandate_(self) -> int:
        """Pops the update's mandate from the replay or from the broker."""
        return super()._receive_update_mandate_() if self._replaying_ else _BrokerAPI_._receive_update_mandate_(self)

    def _receive_update_init_(self, offset: int = 1):
        """Builds the update that starts the strategy."""
        return _BrokerAPI_._receive_update_init_(self, offset)

    def _receive_update_market_bar_(self) -> tuple:
        """Pops a closed bar from the replay or from the broker."""
        return super()._receive_update_market_bar_() if self._replaying_ else _BrokerAPI_._receive_update_market_bar_(self)

    def receive_update_account(self, offset: int = 1):
        """Pops the account from the broker."""
        return _BrokerAPI_.receive_update_account(self, offset)

    def receive_update_security(self, offset: int = 1):
        """Pops the security from the broker."""
        return _BrokerAPI_.receive_update_security(self, offset)

    def receive_update_bar(self, offset: int = 1, timeframe=MISSING):
        """Pops a bar from the replay or from the broker."""
        return super().receive_update_bar(offset) if self._replaying_ else _BrokerAPI_.receive_update_bar(self, offset)

    def receive_update_tick(self, offset: int = 1):
        """Pops a tick from the replay or from the broker."""
        return super().receive_update_tick(offset) if self._replaying_ else _BrokerAPI_.receive_update_tick(self, offset)

    def receive_update_order(self, offset: int = 1):
        """Pops an order from the replay or from the broker."""
        return super().receive_update_order(offset) if self._replaying_ else _BrokerAPI_.receive_update_order(self, offset)

    def receive_update_position(self, offset: int = 1):
        """Pops a position from the replay or from the broker."""
        return super().receive_update_position(offset) if self._replaying_ else _BrokerAPI_.receive_update_position(self, offset)

    def receive_update_position_trade(self, offset: int = 1) -> tuple:
        """Pops a position and its trade from the replay or from the broker."""
        return super().receive_update_position_trade(offset) if self._replaying_ else _BrokerAPI_.receive_update_position_trade(self, offset)

    def receive_update_trade(self, offset: int = 1):
        """Pops a trade from the replay or from the broker."""
        return super().receive_update_trade(offset) if self._replaying_ else _BrokerAPI_.receive_update_trade(self, offset)

    def receive_update_denied(self, offset: int = 1) -> tuple:
        """Pops a refusal from the replay or from the broker."""
        return super().receive_update_denied(offset) if self._replaying_ else _BrokerAPI_.receive_update_denied(self, offset)

    def receive_update_margin_call(self, offset: int = 1) -> tuple:
        """Pops a margin call from the broker."""
        return _BrokerAPI_.receive_update_margin_call(self, offset)

    def send_action(self, action) -> None:
        """Sends an action to the simulated broker, unless the crash came first.

        Args:
            action: The action.
        """
        if self._severed_ and self._trading_(action): return
        _BrokerAPI_.send_action(self, action)

    @staticmethod
    def _watched_(name: str) -> str:
        """Returns the attribute in which the broker side keeps a price target, such as `_bid_above_` for `BidAboveTarget`."""
        return f"_{name[:3].lower()}_{name[3:].removesuffix('Target').lower()}_"

    def _disarm_(self) -> None:
        """Takes back every target the broker side watches; a new process has told it of none."""
        self._aimed_ = {}
        for executor in self._executors_ or [self]:
            executor._ask_above_ = executor._ask_below_ = executor._bid_above_ = executor._bid_below_ = None
            executor._equity_below_ = {}
            executor._arm_version_ += 1

    def _reaching_(self) -> bool:
        """Tells whether the current tick has reached a price target the strategy is still to be told about, which it is after the bar the tick closed."""
        executor = self._executors_[self._running_] if self._executors_ else self
        ask, bid = executor._tick_.Ask.Price, executor._tick_.Bid.Price
        above, below = ((ask, executor._ask_above_), (bid, executor._bid_above_)), ((ask, executor._ask_below_), (bid, executor._bid_below_))
        return any(target is not None and price >= target for price, target in above) or any(target is not None and price <= target for price, target in below)

    def _process_actions_(self, actions: list, terminated: bool = False) -> None:
        """Sends a cycle's actions, then crashes or restarts the strategy when its moment has come.

        Args:
            actions: The actions.
            terminated: Whether the strategy has terminated.
        """
        running = self._engine_.System.At.Name == "Execution" and not terminated
        if not self._mute_:
            crash = running and not (self._replaying_ or self._uids_) and bool(self._downs_) and self.now() >= self._downs_[0][0]
            self._severed_ = crash and self._lost_
            super()._process_actions_(actions, terminated)
            if crash: self._crash_(actions)
            return
        for action in self._offset_(actions):
            self._intercept_(action)
            if not action.ActionID.name.endswith("Target"): continue
            # The strategy that stays connected keeps moving its price targets, which trade nothing by themselves
            key, price = (self._mandate_at_(action).Index, action.ActionID.name), action.Ask if hasattr(action, "Ask") else action.Bid
            if price is None: self._told_.pop(key, None)
            if price is None or price != self._told_.get(key): _BrokerAPI_.send_action(self, action)
        if self._uids_ or self._uid_queue_: return
        down, up = self._downs_[0]
        if self._hand_ is not None and self.now() >= down + (up - down) / 2:
            book = self.book
            hand, self._hand_ = self._hand_(sorted(book.BuyPositions + book.SellPositions, key=lambda position: position.UID)), None
            _BrokerAPI_.send_action(self, hand)
        elif self.now() >= up and not self._reaching_(): self._restart_()

    def _crash_(self, actions: list) -> None:
        """Freezes the last snapshot and leaves the strategy connected with its actions refused from here on.

        Args:
            actions: The actions of the cycle the crash interrupts; the ones that never left are answered as refused.
        """
        self._latest_ = self.Snapshots[-1]
        self._saved_ = json.loads(self._latest_["State"])
        if self._altered_ is not None:
            self._latest_ = {**self._latest_, "Layout": "Another"}
            self._altered_(self._saved_)
        self._known_ |= {trade.UID for mandate in self.mandates for trade in mandate.Book.BuyTrades + mandate.Book.SellTrades}
        self._mute_, self._intercepted_, self._fallen_, self._told_ = True, [], self.now(), {}
        if self._severed_:
            for action in actions:
                if self._trading_(action): self._queue_(UpdateID.Denied, self._mandate_at_(action).Index, (action.ActionID, "Recovery"), True)
        self._severed_ = False

    def _restart_(self) -> None:
        """Replaces the strategy with a new one that recovers from the snapshot and the broker's records, as a relaunched process does."""
        self._downs_.pop(0)
        self.Expected.append(self._state_())
        self.Wanted.append(self._wanted_())
        frames, seen = [{name: market.dataframe() for name, market in mandate.Markets.items()} for mandate in self.mandates], self._seen_()
        system = self._engine_.System
        self._mute_, self._intercepted_, self._targets_, self._missed_, self._last_bar_, balances = False, [], {}, [], {}, [mandate.Book.InitialBalance for mandate in self.mandates]
        # A new process has looked at nothing yet
        self._halting_, self._withdrawing_, self._looked_ = True, None, None
        self._disarm_()
        self._assemble_()
        SystemAPI._connect_(self)
        for mandate, executor in zip(self.mandates, self._executors_ or [self]):
            executor.strategy, executor.markets, executor.indicators, executor.market, executor.indicator, executor.book = mandate.Strategy, mandate.Markets, mandate.Indicators, mandate.Market, mandate.Indicator, mandate.Book
            if executor is not self: executor.portfolio = self.portfolio
            # The handshake of a restart brings the account and the security again
            mandate.Book.Account, mandate.Book.Security = self.account, mandate.Security
            mandate.Strategy.Recording, mandate.Strategy.Signals, mandate.Strategy._long_bars_, mandate.Strategy._short_bars_ = False, [], 0, 0
        self.portfolio.Book.Account = self.account
        self._engine_ = self._dispatcher_(system)
        self._warmups_ = [WarmupAPI() for _ in self.mandates]
        self._survey_()
        if self._taped_:
            self._load_feeds_()
            frames = [state.Frames for state in self._warmups_]
        for mandate, own in zip(self.mandates, self._mandate_limits_): mandate.Limit = LimitAPI(own)
        for index in reversed(range(len(self.mandates))):
            self._enter_(index)
            # A bar the clock has ended is still to be told by the broker, so the history of a mandate that joins stops at the last one told
            if self.mandates[index].Name not in self._by_name_(self._saved_): frames[index] = {name: frame.filter(pl.col("Timestamp") <= seen[index][name]) for name, frame in frames[index].items()}
            self._initialize_(self._split_(index, frames[index]))
        self._warm_portfolio_()
        # A bar the clock has ended but whose product had no tick since is still to be told by the broker, whose cBot tells it to nobody twice
        self._missed_ = [(*when, index, name, bar) for *when, index, name, bar in self._missed_ if bar.Timestamp.DateTime <= seen[index][name]]
        # Every machine starts, as in any process, before those of the snapshot go back to where they were
        started = []
        for index in reversed(range(len(self.mandates))):
            self._enter_(index)
            started += self._engine_.deliver(UpdateID.Execution, ExecutionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
        self._recover_()
        self._begin_(started)
        # The broker counts what a mandate earned from the balance its book began with, which is now the one it was saved with
        for mandate, executor, balance in zip(self.mandates, self._executors_ or [self], balances): executor._earned_ -= mandate.Book.InitialBalance - balance
        # The cycle in which a run recovers tells the broker side what to watch for, before anything is replayed
        self._detached_ = False
        for target in self._aims_() if self._aiming_() else (): self.send_action(target)

    def _replayed_(self, event: dict) -> None:
        """Notes the name of a replayed event, then queues it.

        Args:
            event: The event.
        """
        self.Replayed.append(event["Update"])
        super()._replayed_(event)

    def _resume_(self) -> list:
        """Takes the state the recovery arrived at, then chooses what is sent as the policy says."""
        self.Recovered.append(self._state_())
        self.Refused.append(self._wanted_())
        actions = super()._resume_()
        self.Sent += [action.ActionID.name for action in actions if self._trading_(action)]
        return actions

    def _wanted_(self) -> list[dict]:
        """Returns the actions wanted while down, each security's in the order it wanted them; between two securities there is no order to keep."""
        return self._plainly_(sorted((action.record() for action in self._intercepted_), key=lambda record: str(record.get("Security"))))

    @classmethod
    def _plainly_(cls, value):
        """Rounds every number in a record to ten significant digits, under which two ways of summing the same figures agree.

        Args:
            value: The record, or any part of it.
        """
        if isinstance(value, dict): return {key: cls._plainly_(each) for key, each in value.items()}
        if isinstance(value, (list, tuple)): return [cls._plainly_(each) for each in value]
        return float(f"{value:.10g}") if isinstance(value, float) else value

    def _state_(self) -> dict:
        """Returns what must be the same in both strategies: machines, memory, positions, orders, last bars, the trades since the crash and the balance.

        The running P&L of an open position is left out, since the next tick works it out again, but for its swap, which nothing tells again before the position changes.
        """
        state, floating = self._saved_state_(), ("GrossPnL", "SpreadPnL", "NetPnL", "CommissionPnL", "UsedMargin", "Comment", "Label")
        for mandate in state["Mandates"]:
            # The limits follow the account again once the run is back, and what is refused while it is down is no request
            mandate.pop("Limits", None)
            mandate["Products"] = {name: market.Bar.Security.UID for name, market in next(each for each in self.mandates if each.Name == mandate["Mandate"]).Markets.items() if market.Bar is not None}
            mandate["Positions"] = [{key: value for key, value in record.items() if key not in floating} for record in mandate["Positions"]]
            mandate["Orders"] = [{key: value for key, value in record.items() if key not in floating} for record in mandate["Orders"]]
        # A broker's deal does not tell when the volume it closed was opened, so the entry time of a position opened in parts cannot be recovered
        trades = [trade for mandate in self.mandates for trade in mandate.Book.BuyTrades + mandate.Book.SellTrades if trade.UID not in self._known_]
        state["Trades"] = [self._plain_record_(trade, ("UID", "Position", "Direction", "ExitTimestamp", "EntryPrice", "ExitPrice", "Volume", "NetPnL")) for trade in sorted(trades, key=lambda trade: trade.UID)]
        state["Balance"] = self.account.Balance
        return self._plainly_(state)

def _run_(patch, strategy, parameters: Union[dict, list], start: str, stop: str, *downs: tuple, ticker: str = "EURUSD", timeframe: str = "H1", account: tuple = ("EUR", 10000.0, 30.0, None), **kwargs) -> _DowntimeAPI_:
    """Runs a strategy that goes down for a while and returns it at the end of the window.

    Args:
        patch: The fixture that puts the laboratory in place of the clock, the snapshots' table and the broker.
        strategy: The strategy class, or one for each mandate.
        parameters: Its parameters, or one set for each mandate.
        start: The first day.
        stop: The last day.
        *downs: When it crashes and when it is restarted, for each downtime.
        ticker: The traded security, or several separated by commas.
        timeframe: The chart's timeframe, or one for each mandate separated by commas.
        account: The account's currency, balance, leverage and bridge currency.
        **kwargs: The other arguments of the downtime.
    """
    with PostgresDatabaseAPI(database="Quant") as db:
        securities = [SecurityAPI(Provider="Spotware", Ticker=each, db=db, autoload=True) for each in ticker.split(",")]
        charts = [TimeframeAPI(UID=each, db=db, autoload=True) for each in timeframe.split(",")]
    given = [Parameter(each, "Downtime.yml") for each in parameters] if isinstance(parameters, list) else Parameter(parameters, "Downtime.yml")
    setup = dict(resolution=MISSING, start=start, stop=stop, account=account, spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING))
    system = _DowntimeAPI_(setup=setup, strategy=strategy, security=securities if len(securities) > 1 else securities[0], timeframe=charts if len(charts) > 1 else charts[0], parameters=given, downs=downs, **kwargs)
    patch.setattr(Realtime, "utc_now", system.now)
    patch.setattr(Realtime, "SnapshotAPI", lambda db, **record: system.keep(**record))
    patch.setattr(Realtime, "BrokerAPI", type("_ClientAPI_", (), {"__init__": lambda self, database: None, "client": system.client, "read": system.read}))
    with system: system.run()
    return system

def _script_(*steps: str) -> dict:
    """Returns the parameters of a scripted strategy that runs the given steps."""
    return {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"]}}

def _at_(day: int, hour: int) -> datetime:
    """Returns an hour of January 2023, the month every scenario runs in."""
    return datetime(2023, 1, day, hour)

@pytest.fixture(scope="module", autouse=True)
def tape() -> None:
    """Skips the module when the database or the tape of its securities is unavailable."""
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            missing = [ticker for ticker in ("EURUSD", "USDJPY") if TapeAPI.first(db, SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True).UID) is None]
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")
    if missing: pytest.skip(f"No tape · {' · '.join(missing)}")

def _agree_(system: _DowntimeAPI_) -> None:
    """Checks that the recovered strategy is where the one that stayed connected is and that nothing was lost or booked twice by the end of the run."""
    assert system.Recovered and not system._downs_, "The strategy never went down or never came back"
    # The broker itself may have refused an action, which the strategy that stayed connected was told; the recovery tells every refusal at once
    assert [name for name in system.Replayed if name != "Denied"] == [name for name in system.Missed if name != "Denied"]
    assert system.Replayed.count("Denied") >= system.Missed.count("Denied")
    assert system.Refused == system.Wanted
    assert system.Recovered == system.Expected
    closed = [deal for deal in system.Deals if deal["Closing"]]
    booked = {trade.UID for mandate in system.mandates for trade in mandate.Book.BuyTrades + mandate.Book.SellTrades}
    assert booked == {deal["DealID"] for deal in closed} - system._known_
    net = sum(deal["GrossPnL"] + deal["ClosingCommission"] + deal["SwapPnL"] for deal in closed)
    assert system.account.Balance == pytest.approx(system._setup_["account"][1] + net, abs=1e-6)

# Each scenario: the script, when the strategy is down, what the broker does meanwhile and the other arguments of the downtime
SCENARIOS = {
    "nothing happened": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(9, 15), [], {}),
    "held over a night": (("2 Buy 100000 Stop 900",), _at_(9, 5), _at_(10, 9), [], {}),
    "opened and held over a night": (("2 SellLimit 100000 30 Stop 900 Target 900",), _at_(9, 5), _at_(10, 9), ["FilledSellLimitOrder", "OpenedSellPosition"], {}),
    "reduced and held over a night": (("2 Buy 100000 Stop 900", "5 Decrease P1 40000"), _at_(9, 6), _at_(10, 9), ["DecreasedBuyPositionVolume"], {}),
    "sent and held over a night": (("2 Buy 100000 Stop 900",), _at_(9, 3), _at_(10, 9), ["OpenedBuyPosition"], {}),
    "stop moved by hand after a night": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(10, 21), ["ModifiedBuyPositionStopLoss"], {"hand": lambda positions: ModifyBuyPositionStopLossActionAPI(PositionID=positions[0].UID, StopLoss=round(positions[0].EntryPrice.Price - 0.03, 5))}),
    "stop loss": (("2 Sell 10000 Stop 30 Target 400",), _at_(9, 5), _at_(10, 20), ["StopLossSellPosition"], {}),
    "take profit": (("2 Buy 10000 Stop 200 Target 20",), _at_(9, 4), _at_(9, 20), ["TakeProfitBuyPosition"], {}),
    "close by hand": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(9, 15), ["ClosedBuyPosition"], {"hand": lambda positions: CloseBuyPositionActionAPI(PositionID=positions[0].UID)}),
    "partial close by hand": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(9, 15), ["DecreasedBuyPositionVolume"], {"hand": lambda positions: DecreaseBuyPositionVolumeActionAPI(PositionID=positions[0].UID, Volume=4000.0)}),
    "stop moved by hand": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(9, 15), ["ModifiedBuyPositionStopLoss"], {"hand": lambda positions: ModifyBuyPositionStopLossActionAPI(PositionID=positions[0].UID, StopLoss=round(positions[0].EntryPrice.Price - 0.005, 5))}),
    "stop-out": (("2 Sell 900000",), _at_(9, 5), _at_(10, 20), ["MarginCallSellPosition"], {"account": ("EUR", 10000.0, 100.0, None)}),
    "pending order filled": (("2 SellLimit 10000 30 Stop 200 Target 400",), _at_(9, 5), _at_(10, 20), ["FilledSellLimitOrder", "OpenedSellPosition"], {}),
    "pending order expired": (("2 BuyLimit 10000 300 Expiry 300",), _at_(9, 4), _at_(9, 20), ["ExpiredBuyLimitOrder"], {}),
    "open sent without its answer": (("2 Buy 10000 Stop 200",), _at_(9, 3), _at_(9, 15), ["OpenedBuyPosition"], {}),
    "open sent without its answer, stopped since": (("2 Buy 10000 Stop 10",), _at_(9, 3), _at_(9, 15), ["OpenedBuyPosition", "StopLossBuyPosition"], {}),
    "close sent without its answer": (("2 Buy 10000 Stop 200", "5 Close P1"), _at_(9, 6), _at_(9, 15), ["ClosedBuyPosition"], {}),
    "increase by hand": (("2 Buy 10000 Stop 200",), _at_(9, 5), _at_(9, 15), ["IncreasedBuyPositionVolume"], {"hand": lambda positions: IncreaseBuyPositionVolumeActionAPI(PositionID=positions[0].UID, Volume=15000.0)}),
    "increase sent without its answer, stopped since": (("2 Sell 10000 Stop 30 Target 400", "5 Increase P1 15000"), _at_(9, 6), _at_(10, 20), ["IncreasedSellPositionVolume", "StopLossSellPosition"], {}),
    "decrease sent without its answer, stopped since": (("2 Sell 10000 Stop 30 Target 400", "5 Decrease P1 4000"), _at_(9, 6), _at_(10, 20), ["DecreasedSellPositionVolume", "StopLossSellPosition"], {}),
    "stop moved without its answer": (("2 Sell 10000 Stop 60 Target 400", "5 StopLoss P1 200"), _at_(9, 6), _at_(9, 15), ["ModifiedSellPositionStopLoss"], {}),
    "stop moved without its answer, stopped since": (("2 Sell 10000 Stop 200 Target 400", "5 StopLoss P1 25"), _at_(9, 6), _at_(10, 20), ["ModifiedSellPositionStopLoss", "StopLossSellPosition"], {}),
    "target moved without its answer, closed by hand since": (("2 Buy 10000 Stop 200 Target 400", "5 TakeProfit P1 300"), _at_(9, 6), _at_(9, 15), ["ModifiedBuyPositionTakeProfit", "ClosedBuyPosition"], {"hand": lambda positions: CloseBuyPositionActionAPI(PositionID=positions[0].UID)}),
    "stop move that never left, stopped since": (("2 Sell 10000 Stop 30 Target 400", "5 StopLoss P1 200"), _at_(9, 6), _at_(10, 20), ["StopLossSellPosition"], {"lost": True}),
    "close that never left, stopped since": (("2 Sell 10000 Stop 30 Target 400", "5 Close P1"), _at_(9, 6), _at_(10, 20), ["StopLossSellPosition"], {"lost": True}),
    "pending order moved without its answer, filled since": (("2 SellLimit 10000 300 Stop 200 Target 400", "5 Move O1 30"), _at_(9, 6), _at_(10, 20), ["ModifiedSellLimitOrderLimitPrice", "FilledSellLimitOrder", "OpenedSellPosition"], {}),
    "order sent without its answer": (("2 BuyLimit 10000 300",), _at_(9, 3), _at_(9, 15), ["OpenedBuyLimitOrder"], {}),
    "order sent without its answer, filled since": (("2 BuyLimit 10000 10 Stop 200 Target 400",), _at_(9, 3), _at_(9, 20), ["OpenedBuyLimitOrder", "FilledBuyLimitOrder", "OpenedBuyPosition"], {}),
    "order sent without its answer, filled and stopped since": (("2 BuyLimit 10000 5 Stop 8 Target 400",), _at_(9, 3), _at_(9, 20), ["OpenedBuyLimitOrder", "FilledBuyLimitOrder", "OpenedBuyPosition", "StopLossBuyPosition"], {}),
    "order sent without its answer, expired since": (("2 BuyLimit 10000 300 Expiry 300",), _at_(9, 3), _at_(9, 15), ["OpenedBuyLimitOrder", "ExpiredBuyLimitOrder"], {}),
    "open that never left": (("2 Buy 10000 Stop 200",), _at_(9, 3), _at_(9, 15), [], {"lost": True}),
    "close that never left": (("2 Buy 10000 Stop 200", "5 Close P1"), _at_(9, 6), _at_(9, 15), [], {"lost": True}),
    "order that never left": (("2 BuyLimit 10000 300",), _at_(9, 3), _at_(9, 15), [], {"lost": True})
}

@pytest.mark.parametrize("label", SCENARIOS)
def test_a_restarted_strategy_arrives_where_one_that_stayed_connected_is(monkeypatch, label):
    """Whatever the broker did while the strategy was down, the recovery replays exactly that and the strategy ends in the same states, with the same memory, book and balance."""
    steps, down, up, missed, extra = SCENARIOS[label]
    system = _run_(monkeypatch, ScriptStrategyAPI, _script_(*steps), "2023-01-09", "2023-01-14", (down, up), **extra)
    assert system.Missed == missed
    assert system.Replayed.count("Denied") == (1 if extra.get("lost") else 0)
    _agree_(system)

@pytest.mark.parametrize("quoted, down", [(False, _at_(9, 5)), (True, _at_(9, 21) + timedelta(minutes=31))], ids=["no quote for the night", "a clock behind the platform's at the roll"])
def test_the_swap_of_the_broker_is_the_last_word_of_a_recovery(monkeypatch, quoted, down):
    """A night the replay cannot price, or one it charges again because this computer's clock was behind the platform's when the strategy went down, is put right by what the broker says was paid."""
    crash = _DowntimeAPI_._crash_
    def late(self, actions):
        crash(self, actions)
        self._latest_["CreatedAt"] -= timedelta(seconds=90)
    if quoted: monkeypatch.setattr(_DowntimeAPI_, "_crash_", late)
    else: monkeypatch.setattr(_DowntimeAPI_, "_quoted_", lambda self, moment: {})
    system = _run_(monkeypatch, ScriptStrategyAPI, _script_("2 Buy 100000 Stop 900"), "2023-01-09", "2023-01-12", (down, _at_(10, 9)), timeframe="M1")
    paid = [state["Mandates"][0]["Positions"][0]["SwapPnL"] for state in (system.Recovered[0], system.Expected[0])]
    assert paid[0] == paid[1] < 0.0

@pytest.mark.parametrize("policy, entry, leave", [("Wait", [], ["CloseBuyPosition"]), ("Act", ["OpenBuyPosition"], ["CloseBuyPosition"]), ("Alert", [], [])])
def test_the_policy_decides_which_signals_of_the_downtime_are_sent(monkeypatch, policy, entry, leave):
    """An entry signal seen while down is sent only under `Act` and an exit signal under every policy but `Alert`."""
    entered = _run_(monkeypatch, ScriptStrategyAPI, _script_("8 Buy 10000 Stop 100"), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(9, 15)), policy=policy)
    left = _run_(monkeypatch, ScriptStrategyAPI, _script_("2 Buy 10000 Stop 200", "8 Close P1"), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(9, 15)), policy=policy)
    for system in (entered, left): _agree_(system)
    assert [action["ActionID"] for action in entered.Wanted[0]] == ["OpenBuyPosition"] and entered.Sent == entry
    assert [action["ActionID"] for action in left.Wanted[0]] == ["CloseBuyPosition"] and left.Sent == leave

@pytest.mark.parametrize("steps, sent", [(("6 Buy 10000 Stop 100", "9 Sell 20000 Stop 100"), "OpenSellPosition"), (("6 Buy 10000 Stop 100", "8 Sell 20000 Stop 100", "10 Buy 30000 Stop 100"), "OpenBuyPosition")])
def test_only_the_last_entry_of_the_downtime_is_sent(monkeypatch, steps, sent):
    """A strategy that wanted to buy and then to sell while down opens only what it wanted last, never both sides at once."""
    system = _run_(monkeypatch, ScriptStrategyAPI, _script_(*steps), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(9, 15)), policy="Act")
    _agree_(system)
    assert len(system.Wanted[0]) == len(steps) and system.Sent == [sent]

def test_an_entry_left_from_the_downtime_gives_way_to_the_one_of_the_first_bar_after_it(monkeypatch):
    """When the first bar after the restart asks for another entry, only that one is sent, not both in the same cycle."""
    system = _run_(monkeypatch, ScriptStrategyAPI, _script_("8 Buy 10000 Stop 100", "15 Sell 20000 Stop 100"), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(9, 15)), policy="Act")
    _agree_(system)
    assert system.Sent == ["OpenBuyPosition"]
    assert [(deal["Direction"], deal["Volume"]) for deal in system.Deals if not deal["Closing"]] == [("Sell", 20000.0)]

def _resumed_(patch, **values) -> _DowntimeAPI_:
    """Runs a strategy that wants to buy 10,000 while it is down, under `Act`, with its mandate changed when it is back and before that order leaves.

    Args:
        patch: The monkeypatch fixture.
        **values: What changes on the mandate.
    """
    resume = RealtimeAPI._resume_
    def change(system) -> list:
        """Choose what to send, then change the mandate."""
        waiting = resume(system)
        for name, value in values.items(): setattr(system.mandates[0], name, value)
        system._tracking_ = system._halting_ = True
        return waiting
    patch.setattr(RealtimeAPI, "_resume_", change)
    return _run_(patch, ScriptStrategyAPI, _script_("8 Buy 10000 Stop 100"), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(9, 15)), policy="Act")

def test_an_entry_left_from_the_downtime_is_judged_when_it_leaves(monkeypatch):
    """A mandate suspended since then does not open it, and a weight, which already scaled it when it was wanted, does not scale it twice."""
    with monkeypatch.context() as patch: held = _resumed_(patch, Suspended="Weak")
    with monkeypatch.context() as patch: weighed = _resumed_(patch, Weight=0.5)
    assert held.Sent == ["OpenBuyPosition"] and not held.Deals
    assert weighed.Sent == ["OpenBuyPosition"] and weighed.Deals[0]["Volume"] == 10000.0

# Each case: the strategy, its securities, the chart, the window and when the strategy is down
STRATEGIES = {
    "a target crossed and a partial close wanted": (Rule.TestStrategyAPI, "EURUSD", "H1", "2023-01-09", "2023-01-14", _at_(11, 13), _at_(12, 13)),
    "a position replaced, stopped and a target crossed": (Rule.TestStrategyAPI, "EURUSD", "H1", "2023-01-09", "2023-01-14", _at_(12, 9), _at_(13, 9)),
    "a week of a trend strategy": (TrendStrategyAPI, "EURUSD", "H1", "2023-01-09", "2023-02-14", _at_(18, 9), _at_(25, 9)),
    "two securities": (Rule.TestStrategyAPI, "EURUSD,USDJPY", "H1", "2023-01-09", "2023-01-14", _at_(10, 3), _at_(11, 3))
}

@pytest.mark.parametrize("label", STRATEGIES)
def test_a_real_strategy_recovers_with_the_memory_it_would_have_had(monkeypatch, label):
    """Strategies with indicators, price targets and several securities want the same actions and hold the same memory after a recovery."""
    strategy, ticker, timeframe, start, stop, down, up = STRATEGIES[label]
    _agree_(_run_(monkeypatch, strategy, copy.deepcopy(strategy.Defaults["Realtime"]), start, stop, (down, up), ticker=ticker, timeframe=timeframe))

class _CountingAPI_(ExposureAPI):
    """An `Exposure` that counts the closed bars it hears, notes what the first mandate holds is worth at each and doubles or halves its weight every third one.

    At the bar of its setting `Order` it buys the first mandate's product itself, naming nothing but the product.
    """

    def __init__(self, portfolio_management=None) -> None:
        """Starts counting.

        Args:
            portfolio_management: The portfolio parameters.
        """
        super().__init__(portfolio_management)
        self.Bars, self.Worth = {}, 0.0

    def _count_(self, update) -> list:
        """Counts a bar by its market and weighs the first mandate anew.

        Args:
            update: The closed bar.
        """
        self.Bars[update.Market.Name] = self.Bars.get(update.Market.Name, 0) + 1
        first, heard = self.Mandates[0], sum(self.Bars.values())
        self.Worth = round(first.Book.UnrealizedPnL, 6)
        if heard == self._setting_("Order", None): return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=None, TakeProfit=None, Security=first.Ticker)]
        return [WeighActionAPI(Mandate=first.Name, Weight=1.0 if first.Weight == 2.0 else 2.0)] if heard % 3 == 0 else []

    def memory(self) -> dict:
        """Returns what a restart must find: the bars counted and the last worth, beside what every `Exposure` keeps."""
        return {**super().memory(), "Bars": dict(self.Bars), "Worth": self.Worth}

    def recall(self, memory: dict) -> None:
        """Takes back what `memory` returned.

        Args:
            memory: What was saved.
        """
        super().recall(memory)
        self.Bars, self.Worth = dict(memory["Bars"]), memory["Worth"]

    def portfolio_management(self):
        """Builds the reviewing machine, with the bars."""
        return self._reviewer_(self._count_)

def _reading_(*steps: str, **markets) -> dict:
    """Returns the parameters of a scripted strategy that hears the given markets, the first of the product it trades."""
    return {**_script_(*steps), "MarketManagement": markets}

# Each portfolio: the name, product, timeframe and parameters of its mandates, the portfolio's section, when it is down and the other arguments
PORTFOLIOS = {
    "two mandates on one product": (
        [("Fast", "EURUSD", "M30", _script_("2 Buy 10000 Stop 40 Target 40", "5 SellLimit 5000 20 Stop 300", "14 Buy 7000 Stop 30", "18 Close P1", "40 Sell 3000")),
         ("Slow", "EURUSD", "H1", _script_("2 Sell 20000 Stop 35 Target 400", "3 BuyLimit 6000 10 Stop 300 Expiry 200", "8 Sell 9000 Stop 50", "20 Buy 4000"))],
        {"Portfolio": ["Exposure"], "MaxPositions": [6]}, _at_(9, 5), _at_(10, 2), {}),
    "a mandate that hears its product and one that hears another": (
        [("Tick", "EURUSD", "T500", _script_("20 Buy 10000 Stop 15 Target 15", "60 Sell 10000 Stop 15 Target 15", "90 Buy 5000")),
         ("Brick", "EURUSD", "R5", _script_("3 Sell 10000 Stop 40", "9 Buy 10000 Stop 40", "14 Close P1")),
         ("Yen", "EURUSD", "M90", _reading_("5 Buy 8000 Stop 60", "11 Close P1", "15 Sell 8000", Signal="M90", Other=["USDJPY", "M7"], Wall=["USDJPY", "R10"]))],
        None, _at_(9, 5), _at_(9, 19), {}),
    "a portfolio with markets of its own": (
        [("First", "EURUSD", "H1", _script_("2 Buy 10000 Stop 90", "7 Buy 3000", "13 Buy 2000 Stop 100", "20 Sell 1000", "26 Buy 4000")), ("USDJPY", "USDJPY", "H1", _script_("3 Sell 10000 Stop 30", "9 Buy 5000"))],
        {"Portfolio": ["_CountingAPI_"], "MarketManagement": {"Hours": "H1", "Yen": ["USDJPY", "M90"], "Steps": ["EURUSD", "R10"]}}, _at_(9, 5), _at_(9, 19), {}),
    "markets that had heard no bar yet": (
        [("First", "EURUSD", "H1", _reading_("2 Buy 10000 Stop 300", "9 Buy 1000", Signal="H1", Days="D1", Yen=["USDJPY", "H12"]))],
        {"Portfolio": ["_CountingAPI_"], "MarketManagement": {"Days": "D1", "Slow": ["USDJPY", "T100000"]}}, _at_(9, 8), _at_(10, 2), {}),
    "a position reduced and an order filled, both held for nights": (
        [("First", "EURUSD", "H1", _script_("2 Buy 200000 Stop 900", "28 SellLimit 100000 30 Stop 900 Target 900", "29 Decrease P1 80000"))],
        {"Portfolio": ["_CountingAPI_"], "MarketManagement": {"Days": "D1"}}, _at_(10, 6), _at_(11, 23), {}),
    "a rotation": (
        [("First", "EURUSD", "H1", _reading_(Signal="H1", Wall=["USDJPY", "R10"])), ("USDJPY", "USDJPY", "H1", _script_("40 Close P1"))],
        {"Portfolio": ["Rotation"], "Lookback": [5], "Period": [4]}, _at_(9, 9), _at_(9, 19), {}),
    "weights that follow what each made": (
        [("Fast", "EURUSD", "H1", _script_("2 Buy 50000", "28 Close P1", "30 Buy 10000 Stop 60", "50 Sell 10000")), ("Slow", "EURUSD", "M30", _script_("7 Sell 60000", "60 Buy 20000 Stop 90"))],
        {"Portfolio": ["Exposure"], "Tilt": [0.3], "Lookback": [2], "Period": [1], "MinWeight": [0.1]}, _at_(9, 20), _at_(10, 23), {"stop": "2023-01-13"}),
    "a close that waits for another mandate's": (
        [("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 200", "8 Close P1")), ("Slow", "EURUSD", "M30", _script_("7 Sell 20000 Stop 200", "18 Close P1"))],
        {"Portfolio": ["Exposure"], "MaxNetCurrencyRisk": [0.25]}, _at_(9, 9), datetime(2023, 1, 9, 9, 45), {}),
    "orders that never left": (
        [("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 200", "5 Close P1")), ("Slow", "EURUSD", "H1", _script_("2 Sell 20000 Stop 200", "5 StopLoss P1 150", "9 Buy 1000"))],
        None, _at_(9, 6), _at_(9, 15), {"lost": True}),
    "an order of the portfolio that never left": (
        [("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 200"))], {"Portfolio": ["_CountingAPI_"], "Order": [7]}, _at_(9, 8), _at_(9, 15), {"lost": True})
}

def _crew_(patch, mandates: list, portfolio: Union[dict, None], *downs: tuple, stop: str = "2023-01-11", **kwargs) -> _DowntimeAPI_:
    """Runs a portfolio of scripts that goes down for a while, each mandate with a name of its own.

    Args:
        patch: The monkeypatch fixture.
        mandates: The name, product, timeframe and parameters of each.
        portfolio: The portfolio's section; the default one when `None`.
        *downs: When it crashes and when it is restarted, for each downtime.
        stop: The last day.
        **kwargs: The other arguments of the run.
    """
    patch.setattr(CatalogAPI, "PORTFOLIOS", (*CatalogAPI.PORTFOLIOS, _CountingAPI_, SteeringAPI))
    names, tickers, timeframes, parameters = zip(*mandates)
    return _run_(patch, [ScriptStrategyAPI] * len(names), list(parameters), "2023-01-09", stop, *downs, ticker=",".join(tickers), timeframe=",".join(timeframes), names=names,
                 portfolio=Parameter(portfolio, "Portfolio.yml") if portfolio is not None else None, account=("EUR", 100000.0, 30.0, None, "Hedged"), **kwargs)

@pytest.mark.parametrize("label", PORTFOLIOS)
def test_a_portfolio_recovers_mandate_by_mandate(monkeypatch, label):
    """Mandates that share a product, hear any bar or read another product, and a portfolio with markets of its own, are each where they would have been."""
    mandates, portfolio, down, up, extra = PORTFOLIOS[label]
    system = _crew_(monkeypatch, mandates, portfolio, (down, up), **extra)
    _agree_(system)
    assert system.Missed or system.Wanted[0] or system.Replayed, "Nothing happened while it was down"
    assert all(mandate.Book.BuyTrades or mandate.Book.SellTrades or mandate.Book.BuyPositions or mandate.Book.SellPositions for mandate in system.mandates), "A mandate never traded"

def test_a_market_without_a_bar_is_still_without_one_after_a_second_crash(monkeypatch):
    """Down twice before the first bar of the slow markets, the second restart does not take the last bar before the run for one that was heard."""
    mandates, portfolio, down, up, extra = PORTFOLIOS["markets that had heard no bar yet"]
    system = _crew_(monkeypatch, mandates, portfolio, (down, _at_(9, 10)), (_at_(9, 12), up), **extra)
    _agree_(system)
    assert [set(state["PortfolioMemory"]["Bars"]) for state in system.Expected] == [set(), {"Days", "Slow"}]

class _EagerAPI_(ScriptStrategyAPI):
    """A strategy that asks for a position and a price target when it starts after the hour of the crashes, and counts the refusals and the targets it hears of."""

    Level = 1.0745

    def _start_(self, update) -> list:
        """Asks for both.

        Args:
            update: The start.
        """
        if update.Market.dataframe()["Timestamp"][-1] < _at_(9, 6): return []
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=None, TakeProfit=None), AskAboveTargetActionAPI(Ask=self.Level)]

    def _hear_(self, update) -> list:
        """Notes what it is told and takes the target back.

        Args:
            update: The refusal, or the tick that reached the target.
        """
        self.Heard.append(type(update).__name__)
        if not hasattr(update, "Reason"): self.At = update.Tick.Timestamp.DateTime
        return [] if hasattr(update, "Reason") else [AskAboveTargetActionAPI(Ask=None)]

    def signal_management(self):
        """Builds the machine."""
        self.Heard, machine = [], self.machine("Signal Management")
        initialization, running, termination = machine.state(name="Initialization"), machine.state(name="Running"), machine.state(name="Termination", end=True)
        initialization.on(event=UpdateID.Execution, action=self._start_, to=running, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")
        running.on(event=UpdateID.Denied, action=self._hear_)
        running.on(event=UpdateID.AskAboveTarget, action=self._hear_)
        running.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

def _joined_(*names: str) -> Callable:
    """Returns what makes a saved state that of a run which did not have some mandates.

    Args:
        *names: The mandates.
    """
    def before(saved: dict) -> None:
        """Takes them out."""
        saved["Mandates"] = [record for record in saved["Mandates"] if record["Mandate"] not in names]
        for name in names: saved["Layouts"].pop(name), saved["Targets"].pop(name, None)
    return before

def _left_(saved: dict) -> None:
    """Adds to a saved state a mandate that the run no longer has, which held nothing and was suspended by a person, and a price target it had waited for."""
    saved["Mandates"].insert(0, {**saved["Mandates"][0], "Mandate": "Old", "Ticker": "GBPUSD", "Positions": [], "Orders": []})
    saved["Layouts"]["Old"], saved["Stopped"], saved["Targets"]["Old"] = "Its own", ["Old"], {"AskAboveTarget": AskAboveTargetActionAPI(Ask=1.0, Mandate="Old", Security="GBPUSD").record()}

@pytest.mark.parametrize("product, hour, portfolio", [("EURUSD", 16, None), ("USDJPY", 15, None), ("USDJPY", 15, {"Portfolio": ["Exposure"], "Tilt": [0.3], "Lookback": [2], "Period": [1], "MinWeight": [0.1]})], ids=["same product", "another product", "weights that follow"])
def test_a_mandate_that_joins_starts_at_the_restart_and_disturbs_nobody(monkeypatch, product, hour, portfolio):
    """A mandate added to the file begins like at any start, its script from the first bar it hears, and the others go on as if nothing had changed.

    The restart comes with the first tick of the Euro after three, so the bar that ends then is the first one a mandate on the Yen hears and not one on the Euro.
    """
    late, fast = ("Late", product, "H1", _script_("25 Buy 4000 Stop 200")), ("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 40 Target 40", "8 Sell 2000", "20 Sell 3000"))
    system = _crew_(monkeypatch, [late, fast], portfolio, (_at_(9, 5), _at_(9, 15)), stop="2023-01-12", before=_joined_("Late"))
    alone = _crew_(monkeypatch, [fast], portfolio, (_at_(9, 5), _at_(9, 15)), stop="2023-01-12")
    joined, other = system.Recovered[0]["Mandates"]
    assert other == system.Expected[0]["Mandates"][1]
    assert joined["Memory"]["Count"] == 0 and "Initialization" not in joined["Machines"] and not joined["Positions"] and joined["Balance"] == system.Recovered[0]["Balance"]
    dealt = lambda run, volumes: [(deal["ExecutionTimestamp"], deal["Direction"], deal["Volume"], deal["ExecutionPrice"]) for deal in run.Deals if deal["Volume"] in volumes]
    assert dealt(system, (10000.0, 2000.0, 3000.0)) == dealt(alone, (10000.0, 2000.0, 3000.0))
    assert [(moment.replace(second=0, microsecond=0), side) for moment, side, *_ in dealt(system, (4000.0,))][:1] == [(_at_(10, hour), "Buy")]

def test_a_mandate_that_joins_knows_the_history_it_needs(monkeypatch):
    """Its indicators are warm at the first bar it hears, though the snapshot saw no bar of its markets."""
    begin, seen = RealtimeAPI._begin_, []
    def look(self, actions: list) -> list:
        """Notes how many bars each market of the mandate holds and how many its indicators need, then goes on."""
        seen.extend((market.dataframe().height, self._measure_(self.mandates[1].Indicators[name])) for name, market in self.mandates[1].Markets.items())
        return begin(self, actions)
    monkeypatch.setattr(RealtimeAPI, "_begin_", look)
    _run_(monkeypatch, [ScriptStrategyAPI, TrendStrategyAPI], [_script_("2 Buy 10000 Stop 200"), copy.deepcopy(TrendStrategyAPI.Defaults["Realtime"])], "2023-01-09", "2023-01-11", (_at_(9, 5), _at_(9, 15)),
          ticker="EURUSD,USDJPY", timeframe="H1,H1", names=("Fast", "Late"), account=("EUR", 100000.0, 30.0, None, "Hedged"), before=_joined_("Late"))
    assert seen and all(height >= needed > 1 for height, needed in seen)

@pytest.mark.parametrize("policy, opened, level", [("Wait", 0, 1.0745), ("Act", 1, 1.0745), ("Wait", 0, 1.071)])
def test_what_a_mandate_asks_as_it_joins_waits_for_the_others(monkeypatch, policy, opened, level):
    """Its first order is refused while the run recovers and then sent or not as the policy says, and its price target is armed once the run is back; a price reached before the mandate was there is not one it waited for."""
    monkeypatch.setattr(_EagerAPI_, "Level", level)
    system = _run_(monkeypatch, [_EagerAPI_, ScriptStrategyAPI], [_script_(), _script_("2 Buy 10000 Stop 200")], "2023-01-09", "2023-01-11", (_at_(9, 5), _at_(9, 15)),
                   ticker="EURUSD,EURUSD", timeframe="H1,H1", names=("Late", "Fast"), account=("EUR", 100000.0, 30.0, None, "Hedged"), policy=policy, before=_joined_("Late"))
    assert system.mandates[0].Strategy.Heard == ["DeniedUpdateAPI", "TickUpdateAPI"] and system.mandates[0].Strategy.At >= _at_(9, 15)
    assert [deal["Volume"] for deal in system.Deals if not deal["Closing"]].count(1000.0) == opened

@pytest.mark.parametrize("loss, opened", [(5.0, [4000.0, 5000.0]), (0.001, [4000.0])], ids=["of the others", "of its own"])
def test_a_mandate_that_joins_answers_only_for_its_own_losses(monkeypatch, loss, opened):
    """An account a tenth below its starting balance leaves the total loss of a mandate that joins whole, and it counts from there after a second restart too."""
    late, fast = _script_("3 Buy 4000 Stop 5", "20 Buy 5000"), _script_("2 Buy 10000 Stop 200")
    # Only at the first of the two restarts is it new
    changes = iter([_joined_("Late")])
    system = _crew_(monkeypatch, [("Late", "EURUSD", "H1", late), ("Fast", "EURUSD", "H1", fast)], None, (_at_(9, 5), _at_(9, 15)), (_at_(10, 2), _at_(10, 3)), stop="2023-01-12",
                    before=lambda saved: next(changes, lambda state: None)(saved), mandate_limits=[{"TotalLoss": loss, "StartBalance": 110000.0}, {}])
    assert [deal["Volume"] for deal in system.Deals if not deal["Closing"] and deal["Volume"] in (4000.0, 5000.0)] == opened

def test_a_mandate_whose_market_has_another_name_since_hears_what_the_broker_did(monkeypatch):
    """A changed `MarketManagement` gives a kept mandate a market the snapshot does not know; its position was stopped while the run was down, and the strategy hears of it."""
    def renamed(saved: dict) -> None:
        """Has the saved market bear another name."""
        for record in saved["Mandates"]: record["Bars"] = {"Other": next(iter(record["Bars"].values()))}
    system = _crew_(monkeypatch, [("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 40 Target 40"))], None, (_at_(9, 5), _at_(9, 15)), before=renamed)
    assert not system.book.BuyPositions and [trade.Volume for trade in system.book.BuyTrades] == [10000.0]

def test_a_mandate_that_left_holding_nothing_leaves_the_others_as_they_were(monkeypatch):
    """What the snapshot kept of it, a price target included, is dropped, and the others go on."""
    system = _crew_(monkeypatch, [("Fast", "EURUSD", "H1", _script_("2 Buy 10000 Stop 40 Target 40", "8 Sell 2000"))], None, (_at_(9, 5), _at_(9, 15)), before=_left_)
    _agree_(system)
    assert "Old" not in system._targets_

def test_the_only_mandate_of_a_file_recovers_what_it_holds(monkeypatch):
    """A mandate with a name of its own is found again after a restart, also when it is alone in the run."""
    system = _crew_(monkeypatch, [("Fade EURUSD", "EURUSD", "H1", _script_("2 Buy 10000", "3 Buy 20000 Stop 300", "8 Close P1"))], None, (_at_(9, 5), _at_(9, 7)))
    _agree_(system)
    assert [trade.Volume for trade in system.book.BuyTrades] == [10000.0] and [position.Volume for position in system.book.BuyPositions] == [20000.0]

def test_the_limits_of_a_mandate_outlive_a_crash(monkeypatch):
    """A mandate that reached its loss for the day before a crash opens nothing after it until the next day, and one at its cap of positions still is until it closes one."""
    fast, slow = _script_("2 Buy 50000 Stop 8", "4 Buy 50000 Stop 8", "15 Buy 1000", "30 Buy 2000"), _script_("2 Sell 10000 Stop 300", "15 Buy 3000", "20 Close P1", "30 Buy 4000")
    system = _crew_(monkeypatch, [("Fast", "EURUSD", "H1", fast), ("Slow", "EURUSD", "H1", slow)], None, (_at_(9, 11), _at_(9, 13)), mandate_limits=[{"DailyLoss": 0.03}, {"Positions": 1}])
    assert [deal["Volume"] for deal in system.Deals if not deal["Closing"]] == [50000.0, 10000.0, 2000.0, 4000.0]
    assert [name for name in system.Sent if name.startswith("Open")] == [] and system.mandates[0].Book.InitialBalance < 99_970.0 < system.mandates[1].Book.InitialBalance

@pytest.mark.parametrize("limits", [{"limits": {"TotalLoss": [0.2, "Close"]}}, {"mandate_limits": [{"TotalLoss": [0.2, "Close"]}, {}]}], ids=["run", "mandate"])
def test_a_loss_that_closes_is_watched_again_after_a_crash(monkeypatch, limits):
    """The broker's side forgets the result it watched for with the process, so a restarted run tells it again and closes at the tick where one that never went down does."""
    mandates = [("Fast", "EURUSD", "H1", _script_("2 Sell 50000")), ("Slow", "EURUSD", "H1", _script_("2 Buy 1000"))]
    down, whole = (_crew_(monkeypatch, mandates, None, *downs, **limits) for downs in [((_at_(9, 5), _at_(9, 7)),), ()])
    assert [deal for deal in down.Deals if deal["Closing"]] and down.Deals == whole.Deals

@pytest.mark.parametrize("downs", [(), ((_at_(9, 8), _at_(9, 10)),)], ids=["running", "restarted"])
def test_a_person_suspends_one_mandate(monkeypatch, downs):
    """From the next cycle its waiting order is taken back and nothing it opens leaves, whatever its portfolio says, until the person lets it go; it still closes, a restart keeps it so, and the other mandate trades on."""
    fast = _script_("2 Buy 10000 Stop 200", "3 BuyLimit 5000 900", "6 Buy 3000 Stop 200", "11 Close P1", "12 Buy 4000 Stop 200", "16 Buy 2000 Stop 200")
    slow = _script_("6 Sell 1000 Stop 200", "12 Sell 6000 Stop 200")
    steering = {"Portfolio": ["Steering"], "Plan": ["10 Fast Resume"]}
    system = _crew_(monkeypatch, [("Fast", "EURUSD", "H1", fast), ("Slow", "EURUSD", "H1", slow)], steering, *downs, stops={_at_(9, 5): ["Fast"], _at_(9, 15): []})
    assert [(deal["Direction"], deal["Volume"]) for deal in system.Deals if not deal["Closing"]] == [("Buy", 10000.0), ("Sell", 1000.0), ("Sell", 6000.0), ("Buy", 2000.0)]
    assert [deal["Volume"] for deal in system.Deals if deal["Closing"]][:1] == [10000.0]
    assert [(order["OrderStatus"], order["LimitPrice"]) for order in system.History.values() if order["OrderType"] == "Limit"][0][0] == "Cancelled"

@pytest.mark.parametrize("fast, slow, asked", [("1 BuyLimit 5000 900", (), ["Fast"]), ("1 SellLimit 5000 900", (), ["Fast"]), ("1 BuyLimit 5000 900", ("1 SellLimit 6000 900",), True)], ids=["a buy", "a sell", "paused"])
def test_a_waiting_order_goes_within_minutes_of_the_button(monkeypatch, fast, slow, asked):
    """Between two bars of a slow strategy the run still looks at what a person asks while an order waits, so it does not stay until the next bar; a pause takes back those of every mandate."""
    pressed = datetime(2023, 1, 12, 14, 20)
    system = _crew_(monkeypatch, [("Fast", "EURUSD", "D1", _script_(fast)), ("Slow", "EURUSD", "D1", _script_(*slow, "2 Buy 1000"))], None, stop="2023-01-14", stops={pressed: asked})
    gone = {order["Volume"]: order["LastUpdateTimestamp"] for order in system.History.values() if order["OrderStatus"] == "Cancelled"}
    assert set(gone) == ({5000.0, 6000.0} if asked is True else {5000.0}) and all(pressed <= moment < pressed + timedelta(minutes=2) for moment in gone.values())
    assert [deal["Volume"] for deal in system.Deals] == ([] if asked is True else [1000.0])

@pytest.mark.parametrize("scope", ["limits", "mandate_limits"])
@pytest.mark.parametrize("closes", [False, True])
def test_a_reached_loss_limit_is_told_to_a_person_once(monkeypatch, scope, closes):
    """Whoever runs the deployment hears which limit was reached, whose it is and what follows, once, also after a restart."""
    told = []
    limit = {"TotalLoss": [0.2, "Close"] if closes else 0.2}
    monkeypatch.setattr(RealtimeAPI, "_notify_", lambda system, severity, text: told.append((severity, text)))
    _crew_(monkeypatch, [("Fast", "EURUSD", "H1", _script_("2 Sell 50000", "30 Sell 1000")), ("Slow", "EURUSD", "H1", _script_("2 Buy 1000"))], None, (_at_(11, 5), _at_(11, 7)), stop="2023-01-12",
           **{scope: limit if scope == "limits" else [limit, {}]})
    reached = [(severity, text) for severity, text in told if text.startswith("Limit Reached")]
    assert len(reached) == 1 and reached[0][0] is Severity.Critical
    assert reached[0][1].startswith("Limit Reached · " + ("" if scope == "limits" else "Fast · ") + "Total Loss 0.2% · Equity ") and reached[0][1].endswith("What Is Held Closes" if closes else "Nothing New Opens")

def _calendar_(patch, *releases: tuple) -> None:
    """Gives the runs a calendar of their own, in which a release appears at a moment of the simulated broker.

    Args:
        patch: The monkeypatch fixture.
        *releases: The moment each is known from, its time and its currency.
    """
    clock = []
    look = SystemAPI._look_ahead_
    def looking(system) -> None:
        """Keeps the run whose clock tells what is known, then looks."""
        clock[:] = [system]
        look(system)
    def known(cls, db, start, stop) -> pl.DataFrame:
        """Returns the releases known by now, with one in each week that concerns nobody."""
        rows = [(datetime(2023, 1, day), "NZD", "High", "Speech") for day in (2, 9, 16)] + [(moment, currency, "High", "Speech") for since, moment, currency in releases if since <= clock[0].now()]
        return pl.DataFrame(sorted(rows), schema=["Timestamp", "Currency", "Impact", "Title"], orient="row")
    patch.setattr(SystemAPI, "_look_ahead_", looking)
    patch.setattr(CalendarAPI, "releases", classmethod(known))

def _news_(patch, *steps: str, minutes: tuple, downs: tuple = (), timeframe: str = "H1") -> _DowntimeAPI_:
    """Runs a script live, on the week of 9 January 2023, under a news limit that closes.

    Args:
        patch: The monkeypatch fixture.
        *steps: The script.
        minutes: The minutes before and after a release.
        downs: The downtimes.
        timeframe: The chart.
    """
    # The laboratory looks for its windows as a live run does, not over the whole span as a backtest
    patch.setattr(_DowntimeAPI_, "_extent_", SystemAPI._extent_)
    return _run_(patch, ScriptStrategyAPI, {**_script_(*steps), "LimitManagement": {"News": ["High", *minutes, "Close"]}}, "2023-01-09", "2023-01-14", *downs, timeframe=timeframe)

def _ends_(system: _DowntimeAPI_) -> tuple:
    """Returns when the positions closed and when the waiting orders were cancelled."""
    return [deal["ExecutionTimestamp"] for deal in system.Deals if deal["Closing"]], [order["LastUpdateTimestamp"] for order in system.History.values() if order["OrderStatus"] == "Cancelled"]

def _soon_(moments: list, moment: datetime) -> bool:
    """Tells whether there are moments and all of them lie within a minute after one."""
    return bool(moments) and all(moment <= each < moment + timedelta(minutes=1) for each in moments)

@pytest.mark.parametrize("after", [60, 180])
def test_a_run_that_comes_back_inside_a_news_window_acts_at_its_first_tick(monkeypatch, after):
    """What the window would have cancelled and closed while the run was down goes at the first tick after the restart, not on the next bar, by which the window may be over."""
    _calendar_(monkeypatch, (_at_(9, 0), datetime(2023, 1, 12, 13, 30), "USD"))
    back = _at_(12, 14)
    closed, cancelled = _ends_(_news_(monkeypatch, "80 Buy 10000", "81 BuyLimit 10000 300", minutes=(30, after), downs=((datetime(2023, 1, 12, 11, 30), back),)))
    assert _soon_(closed, back) and _soon_(cancelled, back)

def test_a_release_added_inside_its_own_window_acts_at_once(monkeypatch):
    """A release that appears when its window has begun counts from the next look at the calendar, though a window of another currency began later and was already met."""
    _calendar_(monkeypatch, (_at_(9, 0), datetime(2023, 1, 11, 11, 15), "NZD"), (datetime(2023, 1, 11, 11, 30), datetime(2023, 1, 11, 11, 50), "USD"))
    closed, cancelled = _ends_(_news_(monkeypatch, "50 Buy 10000", "51 BuyLimit 10000 300", minutes=(60, 100)))
    assert closed and cancelled and all(datetime(2023, 1, 11, 11, 30) <= each < datetime(2023, 1, 11, 11, 46) for each in closed + cancelled)

def test_a_strategy_of_long_bars_hears_of_a_release_added_since(monkeypatch):
    """The calendar is read every quarter of an hour while something is held, so a daily strategy leaves before a release that was added the same morning."""
    _calendar_(monkeypatch, (_at_(12, 8), _at_(12, 15), "USD"))
    closed, cancelled = _ends_(_news_(monkeypatch, "1 Buy 10000", "1 BuyLimit 10000 600", minutes=(30, 30), timeframe="D1"))
    assert _soon_(closed, datetime(2023, 1, 12, 14, 30)) and _soon_(cancelled, datetime(2023, 1, 12, 14, 30))

def test_a_second_crash_before_the_next_bar_forgets_nothing(monkeypatch):
    """A strategy that crashes again before any bar closes since its recovery still replays, at the second restart, the bars it missed."""
    downs = ((_at_(9, 5), datetime(2023, 1, 9, 5, 20)), (datetime(2023, 1, 9, 5, 25), _at_(9, 15)))
    system = _run_(monkeypatch, ScriptStrategyAPI, _script_("2 Sell 10000 Stop 30 Target 400", "8 Buy 10000 Stop 100", "20 Sell 10000 Stop 100"), "2023-01-09", "2023-01-14", *downs)
    assert len(system.Recovered) == 2 and system.Recovered[1]["Mandates"][0]["Memory"]["Count"] > system.Recovered[0]["Mandates"][0]["Memory"]["Count"] + 5
    _agree_(system)

def test_a_bar_closed_in_the_millisecond_of_the_crash_comes_before_the_stop_that_followed(monkeypatch):
    """Two securities reopen the week in the same millisecond: the crash comes after the first one's bar, and the other's is still told before its stop loss."""
    system = _run_(monkeypatch, TrendStrategyAPI, copy.deepcopy(TrendStrategyAPI.Defaults["Realtime"]), "2023-06-12", "2023-06-21", (datetime(2023, 6, 18), datetime(2023, 6, 18, 22)), ticker="GBPUSD,AUDUSD", policy="Act")
    assert system.Missed == ["StopLossSellPosition"]
    _agree_(system)

def _theirs_(system: _DowntimeAPI_) -> dict:
    """Returns the records of a run as another deployment's on the same account: under its own label and with identifiers of its own."""
    shift = {"DealID", "OrderID", "PositionID"}
    return {name: [{key: value + 10000000 if key in shift and value is not None else "Neighbor" if key == "Label" else value for key, value in row.items()} for row in rows] for name, rows in system.Picture.items()}

def test_two_deployments_on_one_account_recover_without_touching_each_other(monkeypatch):
    """Two deployments that were down together each find only their own positions, orders and trades in the account's records, and end as if they were alone on it."""
    scripts = (("2 Sell 10000 Stop 30 Target 400", "3 BuyLimit 10000 300"), ("2 Buy 20000 Stop 200 Target 20", "4 SellLimit 20000 30 Stop 200"))
    run = lambda steps, others=None: _run_(monkeypatch, ScriptStrategyAPI, _script_(*steps), "2023-01-09", "2023-01-14", (_at_(9, 5), _at_(10, 20)), others=others)
    alone = [run(steps) for steps in scripts]
    for system in alone: _agree_(system)
    assert all(system.Missed and system.Picture["Orders"] + system.Picture["Positions"] for system in alone)
    for steps, system, neighbor in zip(scripts, alone, reversed(alone)):
        beside = run(steps, _theirs_(neighbor))
        _agree_(beside)
        assert beside.Replayed == system.Replayed and beside.Recovered == system.Recovered and beside.Deals == system.Deals