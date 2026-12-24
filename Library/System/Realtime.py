"""The live engine: `RealtimeAPI` runs a strategy against the Connector cBot over shared memory, decoding its updates and sending its actions, and `WarmupAPI` holds one mandate's warmup state.

A deployed run also keeps a snapshot of its state, holds its actions to the deployment's limits and recovers from a restart by replaying what it missed.
"""
from __future__ import annotations

import os
import json
import time
import uuid
import contextlib

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime, timedelta
from typing import Sequence, Union, TYPE_CHECKING

from Library.Database.Database import DatabaseAPI
from Library.Database.Dataframe import np, pl
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Engine import MachineAPI
from Library.Market.Bar import BarAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Market import MarketAPI
from Library.Market.Point import PointAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Price import Direction
from Library.Market.Tick import TickAPI
from Library.Book.Account import AccountAPI, AccountType, MarginMode
from Library.Book.Order import OrderAPI, OrderType
from Library.Book.Position import PositionAPI, PositionType
from Library.Book.Trade import TradeAPI
from Library.Notification import NotificationAPI, Severity
from Library.Protocol.Action import ActionAPI, ActionID, Stream, CompleteActionAPI, InitActionAPI, ExecutionActionAPI, ShutdownActionAPI, SubscribeActionAPI, UnsubscribeActionAPI
from Library.Protocol.Binary import BinaryAPI
from Library.Protocol.Transport import TransportAPI, PeerExit
from Library.Protocol.Update import UpdateID, CompleteUpdateAPI, InitUpdateAPI, BarUpdateAPI, SecurityUpdateAPI
from Library.Recovery import BrokerAPI, CatchUp, ReconcileAPI, SnapshotAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.System.Feed import FeedAPI
from Library.System.Limit import LimitAPI
from Library.System.Mandate import MandateAPI
from Library.System.System import SystemAPI, SystemType
from Library.Universe.Contract import ContractAPI, CommissionMode, SwapMode, TradingMode
from Library.Universe.Security import SecurityAPI
from Library.Universe.Ticker import TickerAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime, timestamp_to_datetime, utc_now, Weekday
from Library.Utility.File import PruneAPI
from Library.Utility.Math import quantize
from Library.Utility.Profiler import timer
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter
    from Library.Strategy.Strategy import StrategyAPI
    from Library.Universe.Timeframe import TimeframeAPI

@dataclass(slots=True)
class WarmupAPI:
    """The warmup state of one mandate: the bars streamed before execution starts and the history read from the database to complete them.

    `Window` is the bars the indicators need, `Frame` and `Stamps` the stored history and `Database` how much of it is
    usable (0 when it does not join the stream). `Frames` and `Buffers` hold the same for the coarser markets, `Moments` when each
    bar of a frame cut from the stored ticks became known, `Behind` the bars missed since the last snapshot, and `Ready` whether the
    mandate has enough bars to start.
    """

    Bars: list = field(default_factory=list)
    Window: Union[int, None] = None
    Frame: Union[pl.DataFrame, None] = None
    Database: int = 0
    Stamps: list = field(default_factory=list)
    Ready: bool = False
    Frames: dict = field(default_factory=dict)
    Buffers: dict = field(default_factory=dict)
    Moments: dict = field(default_factory=dict)
    Behind: int = 0

class RealtimeAPI(SystemAPI):
    """The engine of `Live`, `Simulation` and `Testing` runs, a sibling of `BacktestingAPI` under `SystemAPI`.

    The Connector cBot launches it and exchanges binary messages with it through shared memory: every update is decoded into the
    objects the strategy reads, and every action is framed with its mandate and sent back. P&L, margin and contract terms come
    from the wire as cTrader computes them. A run started from a deployment also limits its actions, saves a snapshot before sending
    them and, when it restarts, reconciles with the broker and replays what happened while it was down.
    """

    _MARKET_CLOSURE_ = timedelta(days=4)
    _CONNECTOR_ = "Connector"

    _DIRECTION_ = {0: Direction.Buy, 1: Direction.Sell}
    _ORDER_TYPE_ = {0: OrderType.Limit, 1: OrderType.Stop, 2: OrderType.StopLimit}
    _WEEKDAY_ = {0: Weekday.Sunday, 1: Weekday.Monday, 2: Weekday.Tuesday, 3: Weekday.Wednesday, 4: Weekday.Thursday, 5: Weekday.Friday, 6: Weekday.Saturday}
    _TRADING_MODE_ = {0: TradingMode.Enabled, 1: TradingMode.CloseOnlyMode, 2: TradingMode.DisabledWithPendingsExecution, 3: TradingMode.DisabledWithoutPendingsExecution}

    _binary_init_ = BinaryAPI('i')
    _binary_denied_ = BinaryAPI('B', 's')
    _binary_exception_ = BinaryAPI('s')
    _binary_held_ = BinaryAPI('B', 'd', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd')

    _binary_account_ = BinaryAPI('s', 's', 'B', 's', 'B', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'B')
    _binary_security_ = BinaryAPI('q', 's', 's', 's', 'i', 'd', 'd', 'q', 'd', 'd', 'd', 'B', 'd', 'B', 'd', 'd', 'i', 'B', 's')

    _binary_tick_ = BinaryAPI('q', 'd', 'd', 'd', 'd', 'd', 'd', 'd')

    _binary_order_ = BinaryAPI('i', 'B', 'B', 'd', 'd', 'D', 'D', 'D', 'q', 's')
    _binary_position_ = BinaryAPI('i', 'B', 'B', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'D', 'D', 's')
    _binary_margin_call_ = BinaryAPI('d', 'd')
    _binary_trade_ = BinaryAPI('i', 'i', 'B', 'B', 'q', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 's')

    _bar_payload_ = 2 + 8 + 9 * _binary_tick_._size_ + 8

    def __init__(self,
                 system: SystemType,
                 strategy: type[StrategyAPI],
                 security: SecurityAPI,
                 timeframe: TimeframeAPI,
                 parameters: Parameter,
                 iid: str,
                 symbols: Union[Sequence[str], Missing] = MISSING,
                 database: str = "Quant",
                 risk_free: float = 0.0,
                 benchmark: Union[str, list, None] = None,
                 report: bool = True,
                 export: bool = True,
                 plot: bool = False,
                 run: Union[str, Path, None] = None,
                 description: Union[str, None] = None,
                 timeout: float = 0.0,
                 deployment: Union[str, None] = None,
                 limits: Union[dict, Missing] = MISSING,
                 names: Union[Sequence[str], Missing] = MISSING,
                 portfolio: Union[Parameter, None, Missing] = MISSING,
                 mandate_limits: Union[dict, Sequence[dict], Missing] = MISSING,
                 weights: Union[float, Sequence[float], Missing] = MISSING) -> None:
        """Reads the run's settings and starts unbound.

        Args:
            system: The kind of live run.
            strategy: The strategy class, or one for each mandate.
            security: The traded security, or the list of them for a run of several.
            timeframe: The chart's timeframe, or one for each mandate.
            parameters: The resolved parameters, or one set for each mandate.
            iid: The identifier of the shared memory the cBot opened.
            symbols: The products as the platform spells them, for those it does not spell as here.
            database: The database to read history from and save snapshots to.
            risk_free: The annual risk-free rate the ratios use.
            benchmark: The benchmark securities of the report.
            report: Whether to print the report.
            export: Whether to export the tables.
            plot: Whether to plot the run.
            run: The run folder.
            description: The run's description.
            timeout: The seconds to wait for the cBot to bind; 0 waits without limit.
            deployment: The UID of the deployment's task, for a deployed run.
            limits: The hard limits given beside the parameters; those of the deployment win over them.
            names: The name of each mandate; without them each is named after its security.
            portfolio: The section that names the run's portfolio and its settings; the first mandate's `PortfolioManagement` when missing.
            mandate_limits: The hard limits of each mandate over its own book; none when missing.
            weights: The weight each mandate starts with; one when missing.
        """
        super().__init__(strategy=strategy, security=security, timeframe=timeframe, parameters=parameters, risk_free=risk_free, benchmark=benchmark, report=report, export=export, plot=plot, run=run, description=description,
                         limits=limits or None, names=names, portfolio=portfolio, mandate_limits=mandate_limits, weights=weights)

        self._system_: SystemType = system
        self._iid_: str = iid
        self._timeout_: float = timeout
        self._deployment_: Union[str, None] = deployment
        self._symbols_: dict = {TickerAPI.normalize(symbol): symbol for symbol in symbols or ()}
        self._database_: str = database

        self._db_: Union[DatabaseAPI, None] = None
        self._stack_: Union[contextlib.ExitStack, None] = None
        self._transport_: Union[TransportAPI, None] = None
        self._last_update_data_: bytes = b""
        self._exc_info_: tuple = (None, None, None)

        self._warmups_: list[WarmupAPI] = [WarmupAPI() for _ in self._securities_]
        self._overview_: WarmupAPI = WarmupAPI()
        self._initial_account_: Union[AccountAPI, None] = None
        self._start_timestamp_: Union[datetime, None] = None
        self._stop_timestamp_: Union[datetime, None] = None

        self._metrics_: dict = {"Ticks": 0, "Bars": 0, "Accounts": 0, "Orders": 0, "Positions": 0, "Trades": 0, "Actions": 0}

        self._task_: Union[dict, None] = None
        self._settings_ = None
        self._latest_: Union[dict, None] = None
        self._saved_: Union[dict, None] = None
        self._sequence_: int = 0
        self._written_: Union[str, None] = None
        self._layout_: Union[str, None] = None
        self._layouts_: dict[str, str] = {}
        self._joined_: tuple = ()
        self._strangers_: list[str] = []
        self._announced_: bool = False
        self._checked_: float = 0.0
        self._looked_: Union[datetime, None] = None
        self._notification_: Union[NotificationAPI, None] = None
        self._untold_: list[tuple[Severity, str]] = []
        self._unsaved_: bool = False
        self._uids_: deque = deque()
        self._args_: deque = deque()
        self._replaying_: bool = False
        self._detached_: bool = False
        self._recovering_: bool = False
        self._outgoing_: list = []
        self._restored_: bool = False
        self._missed_: list = []
        self._backlog_: deque = deque()
        self._briefs_: dict = {}
        self._tapes_: dict = {}
        self._reached_: Union[datetime, None] = None
        self._rolled_: Union[datetime, None] = None
        self._charged_swaps_: dict[int, Union[float, None]] = {}
        self._horizon_: Union[datetime, None] = None
        self._crossings_: int = 0
        self._fired_: dict = {}
        self._last_bar_: dict = {}
        self._intercepted_: list = []
        self._pending_: list = []
        self._clock_: Union[datetime, None] = None
        self._results_: dict[int, float] = {}
        self._quotes_: dict[int, TickAPI] = {}
        self._targets_: dict = {}
        self._live_rates_: dict = {}

        self._taped_: bool = False
        self._reading_: dict[str, SecurityAPI] = {}
        self._feeds_: dict[tuple[int, int], FeedAPI] = {}
        self._inbox_: deque = deque()
        self._later_: deque = deque()
        self._made_: Union[tuple, Missing] = MISSING
        self._briefing_: list[tuple] = []

    @staticmethod
    def _offered_(timeframe: TimeframeAPI) -> bool:
        """Tells whether cTrader makes the bars of a timeframe by the rule of the stored ones; it cuts M7, D2 and D3 differently and has no others.

        Args:
            timeframe: The timeframe.
        """
        return timeframe.UID in {"M1", "M2", "M3", "M4", "M5", "M6", "M8", "M9", "M10", "M15", "M20", "M30", "M45", "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "W1", "MN1"}

    @staticmethod
    def _nests_(coarse: TimeframeAPI, fine: TimeframeAPI) -> bool:
        """Tells whether the bars of a coarse timeframe close only when a bar of a fine one closes.

        Args:
            coarse: The coarser timeframe.
            fine: The finer timeframe.
        """
        if coarse.UID == fine.UID: return True
        if fine.Unit in ("D", "W", "MN"): return fine.UID == "D1" and coarse.Unit in ("D", "W", "MN")
        if coarse.Unit in ("D", "W", "MN"): return 1440 % fine.Minutes == 0
        return coarse.Minutes % fine.Minutes == 0

    def _streamable_(self) -> bool:
        """Tells whether the platform's own bars can warm the run up as they come.

        They can when every mandate hears the same markets of its own product, the chart's timeframe the finest of them and the others closing only with it.
        """
        if self.portfolio.Products or any(market.Securities for markets, *_ in self._declared_ for market in markets): return False
        if any(markets != self._markets_ for markets, *_ in self._declared_): return False
        finest = min(self._timeframes_.values())
        return finest.UID == self._timeframe_.UID and all(self._offered_(each) and self._nests_(each, finest) for each in self._timeframes_.values())

    def _untaped_(self, ticker: str) -> Union[str, None]:
        """Tells why a product's stored ticks cannot start the run, `None` when they can.

        Args:
            ticker: The product.
        """
        security = self._reading_[ticker]
        if security.UID is None or TapeAPI.first(self._db_, security.UID) is None: return f"{ticker} has no stored Ticks"
        if self._system_ is not SystemType.Live: return None
        through = DownloadAPI.through(self._db_, security.UID)
        if through is not None and utc_now() - through < timedelta(minutes=2): return None
        return self._stopped_(ticker, through)

    @staticmethod
    def _stopped_(ticker: str, through: Union[datetime, None]) -> str:
        """Says how far the stored ticks of a product reach.

        Args:
            ticker: The product.
            through: The moment they are complete up to, `None` when nothing follows them.
        """
        return f"The stored Ticks of {ticker} stop at {through:%Y-%m-%d %H:%M:%S}" if through is not None else f"The stored Ticks of {ticker} are not followed"

    def _survey_(self) -> None:
        """Finds the products the run hears and decides whether it starts from their stored ticks.

        A live run does whenever they are current, so it waits for no bar. In cTrader's backtester only a run does that the platform's own bars cannot warm up.

        Raises:
            ValueError: If the provider has no such product, or if the run needs the stored ticks and they are missing.
        """
        streamable = self._streamable_()
        if streamable and self._system_ is not SystemType.Live: return
        self._reading_ = {mandate.Ticker: mandate.Security for mandate in self.mandates}
        for name, ticker in [item for mandate in self.mandates for item in mandate.Reads.items()] + [(next(iter(product.Markets)), ticker) for ticker, product in self.portfolio.Products.items()]:
            if ticker in self._reading_: continue
            try: security = SecurityAPI(Provider=self._security_.Provider, Ticker=ticker, db=self._db_, autoload=True)
            except ValueError: security = None
            if security is None or security.UID is None: raise ValueError(f"Market {name}: Refused · {ticker} is not a product of {self._security_.Provider.Name}")
            self._reading_[ticker] = security
        reason = next(filter(None, map(self._untaped_, self._reading_)), None)
        self._taped_ = reason is None
        if self._taped_: return
        if not streamable: raise ValueError(f"Phase Warmup: Refused · {reason}")
        self._log_.warning(lambda: f"Phase Warmup: Waiting for Bars · {reason}")

    def _connect_(self) -> None:
        """Binds the shared memory and opens the database, then connects the system.

        When a deployment is named its task, limits and last snapshot are loaded. A failure after the cBot bound tells it to shut down.
        """
        stack = contextlib.ExitStack()
        stack.__enter__()
        self._stack_ = stack
        try:
            self._transport_ = TransportAPI(iid=self._iid_, create=False, timeout=self._timeout_)
            self._stack_.callback(lambda: self._transport_.close() if self._transport_ else None)
            self._log_.debug(lambda: f"Connect Operation: Bound Shared Memory (iid {self._iid_})")
            self._assemble_()
            self._db_ = self._stack_.enter_context(PostgresDatabaseAPI(database=self._database_))
            if self._deployment_: self._load_deployment_()
            self._survey_()
        except Exception:
            if self._transport_ is not None: self._refuse_()
            self._stack_.__exit__(None, None, None)
            raise
        super()._connect_()

    def _wire_(self, engine: DispatcherAPI) -> None:
        """Checks the strategies' machines as every engine does, then refuses what a backtest cannot tell, so that whatever runs live can be tested first.

        Args:
            engine: The dispatcher engine.

        Raises:
            ValueError: As every engine, or if a machine waits for the opening of a brick of a product that is only read.
        """
        super()._wire_(engine)
        for mandate, (_, timeframes, *_) in zip(self.mandates, self._declared_):
            waited = [sources for machine in engine.mandate(mandate.Index)[1:] for _, sources in machine.wiring(UpdateID.BarOpened)]
            for name in mandate.Reads:
                if timeframes[name].IsRenko and any(sources is None or name in sources for sources in waited):
                    raise ValueError(f"Market {name}: Refused · The opening of a brick is told only of the security traded")

    @classmethod
    def _decline_(cls, transport: TransportAPI, log) -> None:
        """Tells the cBot to shut down before the run starts.

        It reads until the cBot's first `Complete`, takes its process id for the watchdog and answers with `Shutdown`; a cBot that
        does not answer is left alone.

        Args:
            transport: The bound transport.
            log: The logger that records the outcome.
        """
        try:
            while (update_id := UpdateID((data := transport.receive(timeout=10.0))[0])) != UpdateID.Complete:
                if update_id == UpdateID.Init: transport.watchdog(cls._binary_init_.unpack(data, 2)[0])
            transport.send(cls._framed_(ShutdownActionAPI(), 0))
            log.debug("Refusal Operation: Delivered (Shutdown)")
        except (Exception, SystemExit) as error:
            log.debug(lambda error=error: f"Refusal Operation: Undelivered · {error}")

    @classmethod
    def refuse(cls, iid: str, log) -> None:
        """Refuses a run that failed before it bound the channel, so the cBot that launched it does not wait for it.

        Args:
            iid: The identifier of the shared memory.
            log: The logger that records the outcome.
        """
        transport = TransportAPI(iid=iid, create=False)
        try:
            if transport.bound(): cls._decline_(transport, log)
        finally: transport.close()

    def _refuse_(self) -> None:
        """Refuses the run on the channel it is bound to, at once when the cBot already waits for an answer."""
        if not self._inbox_:
            self._decline_(self._transport_, self._log_)
            return
        self._inbox_.clear()
        self._transport_.send(self._framed_(ShutdownActionAPI(), 0))

    def __exit__(self, exc_type, exc_value, exc_traceback):
        """Remembers the exception that ends the run, so the connection's stack closes with it, then exits the system.

        Args:
            exc_type: The exception type, if any.
            exc_value: The exception, if any.
            exc_traceback: The traceback, if any.
        """
        self._exc_info_ = (exc_type, exc_value, exc_traceback)
        return super().__exit__(exc_type, exc_value, exc_traceback)

    def _disconnect_(self) -> None:
        """Disconnects the system and closes the shared memory and the database."""
        super()._disconnect_()
        if self._stack_: self._stack_.__exit__(*self._exc_info_)
        self._log_.debug(lambda: f"Disconnect Operation: Closed (iid {self._iid_})")

    def _summary_(self) -> None:
        """Logs the rates of the execution and the totals of what was received and sent."""
        m = self._metrics_
        exec_delta = self._execution_timer_.delta() if self._execution_timer_._stop_ else 0.0
        bars_per_sec = (m["Bars"] / exec_delta) if exec_delta > 0 else 0.0
        ticks_per_sec = (m["Ticks"] / exec_delta) if exec_delta > 0 else 0.0
        self._log_.info(lambda: f"Phase Execution: {ticks_per_sec:.1f} Ticks/s · {bars_per_sec:.1f} Bars/s")
        self._log_.info(lambda: "Summary: " + " · ".join(f"{k} {v}" for k, v in m.items()))

    def label(self) -> str:
        """Names the run: its deployment, else its run folder, else its channel.

        Returns:
            The text that labels the orders and identifies the run to the cBot.
        """
        if self._deployment_: return self._deployment_
        return self._run_.name if self._run_ is not None else self._iid_

    def _roster_(self) -> str:
        """Writes the mandates as the cBot is told of them (`InitActionAPI`)."""
        def heard(ticker: str, timeframe: TimeframeAPI) -> str:
            """Writes a market: every tick when its bars are built here."""
            return f"{self._symbols_.get(ticker, ticker)} {timeframe.UID if self._offered_(timeframe) else 'T1'}"
        lines = []
        for mandate, (markets, timeframes, *_) in zip(self.mandates, self._declared_):
            # The orders of a mandate carry its name, which one that is called like its product does not need
            name = mandate.Name if mandate.Name != mandate.Ticker else ""
            lines.append("|".join((name, self._symbols_.get(mandate.Ticker, mandate.Ticker), *(heard(mandate.Reads.get(market.Name, mandate.Ticker), timeframes[market.Name]) for market in markets))))
        overseen = [heard(ticker, timeframe) for ticker, product in self.portfolio.Products.items() for timeframe in product.Timeframes.values()]
        return "\n".join(lines + ["|".join(("", "", *overseen))] if overseen else lines)

    @staticmethod
    def _framed_(action: ActionAPI, mandate: int) -> bytes:
        """Serializes an action and inserts its mandate after its identity byte.

        Args:
            action: The action.
            mandate: The mandate's position.

        Returns:
            The message.
        """
        payload = action.serialize()
        return payload[:1] + bytes((mandate,)) + payload[1:]

    def send_action(self, action: ActionAPI) -> None:
        """Sends an action to the cBot, or keeps it when the run is replaying what happened while it was down.

        Args:
            action: The action.
        """
        if self._detached_:
            self._intercept_(action)
            return
        # What a recovery leaves to send, and the levels of the loss limits after it, do not wait for the market's next event
        if action.ActionID is ActionID.Complete: action.Again = bool(self._later_) or self._restored_
        self._transport_.send(self._framed_(action, self._mandate_at_(action).Index if action.Mandate or action.Security else 0))
        self._metrics_["Actions"] += 1

    def _receive_(self) -> bytes:
        """Waits for the next message from the cBot."""
        return self._transport_.receive()

    def receive_update_id(self) -> UpdateID:
        """Reads the next update's identifier.

        What a recovery has to replay comes first, one step at a time. Once it is done the actions that were wanted meanwhile are
        resumed, and later updates come from the cBot.

        Returns:
            The update.
        """
        if self._uids_ or self._replay_next_():
            update_id, self._detached_ = self._uids_.popleft()
            self._replaying_ = True
            return update_id
        # Replayed updates are done: the actions wanted while down are decided now, before the first live update
        if self._restored_:
            self._restored_, self._tapes_ = False, {}
            # What the broker charged by the restart is worth more than what the replay worked out, which a night without a stored quote leaves short
            for mandate in self.mandates:
                for position in (*mandate.Book.BuyPositions, *mandate.Book.SellPositions):
                    if (paid := self._charged_swaps_.get(position.UID)) is not None: mandate.Book.charge(position, swap=paid - (position.SwapPnL.PnL if position.SwapPnL else 0.0))
            self._rolled_ = self._horizon_
            self._pending_ = self._resume_() + self._pending_
            self._announced_ = True
            self._log_.info(lambda: f"Recovery Operation: Completed · {self._crossings_} Targets Crossed · {len(self._intercepted_)} Actions Wanted While Down · {len(self._pending_)} To Send")
            self._notify_(Severity.Info, f"Recovered · {len(self._intercepted_)} actions wanted while down · {len(self._pending_)} sent now")
        self._replaying_, self._detached_ = False, False
        if not self._inbox_: self._fetch_batch_()
        update_id, self._last_update_data_, self._made_ = self._inbox_.popleft()
        return update_id

    def _fetch_batch_(self) -> None:
        """Reads the cBot's next batch, up to its `Complete`, and lines up the updates it comes to.

        A batch that only brought ticks of bars still being built is answered at once, since nobody is told anything. The empty one this side asked for
        (`CompleteActionAPI.Again`) brings the opens that were kept back.
        """
        while not self._inbox_:
            batch = [self._receive_()]
            while batch[-1][0] not in (UpdateID.Complete.value, UpdateID.Shutdown.value): batch.append(self._receive_())
            last = self._last_update_data_ = batch.pop()
            if last[0] == UpdateID.Complete.value: self._receive_update_complete_()
            if self._later_ and not batch: updates = self._later_.popleft()
            else: updates = self._unpack_(batch)
            if updates is None: self._transport_.send(self._framed_(CompleteActionAPI(Again=bool(self._later_)), 0))
            else: self._inbox_.extend((*updates, (UpdateID(last[0]), last, MISSING)))

    def _heard_bars_(self, update_id: UpdateID, data: bytes) -> tuple[list, list]:
        """Gives the bars a record closes and those it opens, with `MISSING` for the one the record itself holds.

        Args:
            update_id: `BarClosed` or `BarOpened`.
            data: The record.
        """
        feed, size = self._feeds_.get((data[1], data[2])), self._binary_tick_._size_
        if update_id is UpdateID.BarOpened: return [], [MISSING]
        if feed is None: return [] if self._partial_(data) else [MISSING], []
        if not feed.Built and feed.Joined: return [MISSING], []
        if feed.Built:
            self._metrics_["Ticks"] += 1
            closed, opened = feed.take(self._binary_tick_.unpack(data, 3))
        else:
            ticks = [self._binary_tick_.unpack(data, 11 + size * order) for order in range(9)]
            closed, opened = feed.complete(BinaryAPI.INT64.unpack_from(data, 3)[0], ticks, BinaryAPI.FLOAT64.unpack_from(data, 11 + size * 9)[0]), []
        self._metrics_["Bars"] += len(closed)
        return closed, opened

    def _partial_(self, data: bytes) -> bool:
        """Tells whether a record holds the first bar of the chart's timeframe, seen from its middle, which a run that warms up on the platform's bars leaves out.

        Args:
            data: The record.
        """
        markets, timeframes, *_ = self._declared_[data[1]]
        # The gap tick of a whole bar is the last of the bar before
        return timeframes[markets[data[2]].Name].UID == self._timeframe_.UID and BinaryAPI.INT64.unpack_from(data, 11)[0] >= BinaryAPI.INT64.unpack_from(data, 3)[0]

    def _alone_(self, index: int) -> bool:
        """Tells whether a mandate hears a single timeframe of a single product.

        Args:
            index: The mandate's position.
        """
        mandate, timeframes = self.mandates[index], self._declared_[index][1]
        return len({(mandate.Reads.get(name), timeframe.UID) for name, timeframe in timeframes.items()}) == 1

    def _unpack_(self, records: list[bytes]) -> Union[list[tuple], None]:
        """Turns the records of a batch into updates, with the bars completed or built from the ticks that came in their place.

        The portfolio's bars are kept apart for `_brief_`. Closes come before opens, and opens in the order of the markets, as in a backtest.

        Args:
            records: The records.

        Returns:
            The `(update, record, built bar)` of each, `None` when there was nothing but ticks of bars still being built.
        """
        updates, opens, idle = [], [], bool(records)
        for data in records:
            update_id, index = UpdateID(data[0]), data[1]
            if update_id not in (UpdateID.BarClosed, UpdateID.BarOpened):
                updates.append((update_id, data, MISSING))
                continue
            (closed, opened), feed = self._heard_bars_(update_id, data), self._feeds_.get((index, data[2]))
            idle = idle and feed is not None and feed.Built
            if index == len(self.mandates):
                self._last_update_data_ = data
                self._briefing_ += [(data[2], self.receive_update_bar(3, feed.Timeframe, feed.Security) if bar is MISSING else bar) for bar in closed]
                continue
            streams, name = self.mandates[index].Strategy.Subscription, self._declared_[index][0][data[2]].Name
            if Stream.BarClosed in streams: updates += [(UpdateID.BarClosed, data, bar if bar is MISSING else (name, bar)) for bar in closed]
            if Stream.BarOpened in streams: opens += [(data[2], (UpdateID.BarOpened, data, bar if bar is MISSING else (name, bar))) for bar in opened]
        opens = [update for _, update in sorted(opens, key=lambda each: each[0])]
        if idle and not (updates or opens or self._briefing_): return None
        # What the closes of a mandate's only market order is carried out before the open is told; several markets share one cycle
        if not (updates and opens and self._alone_(records[-1][1])): return updates + opens
        self._later_.append(opens)
        return updates
    def _receive_update_complete_(self, offset: int = 2) -> None:
        """Decodes the end of a batch: the platform's time and, for each mandate that holds a position, its open result and its product's quote.

        Args:
            offset: Where the payload starts in the message.
        """
        self._clock_ = timestamp_to_datetime(BinaryAPI.INT64.unpack_from(self._last_update_data_, offset)[0], milliseconds=True)
        self._results_, self._quotes_ = {}, {}
        for start in range(offset + 8, len(self._last_update_data_), self._binary_held_._size_):
            index, result = self._binary_held_.unpack(self._last_update_data_, start)[:2]
            self._results_[index], self._quotes_[index] = result, self._deserialize_tick_(self._last_update_data_, start + 9, self.mandates[index].Security)
        self._overnight_(self._clock_)

    def _receive_update_mandate_(self) -> int:
        """Returns the mandate the update belongs to: from the queue when replaying, otherwise from the message."""
        if self._replaying_: return self._args_.popleft()
        return self._last_update_data_[1]

    def _receive_update_init_(self, offset: int = 2) -> InitUpdateAPI:
        """Decodes the handshake.

        Args:
            offset: Where the payload starts in the message.
        """
        pid = self._binary_init_.unpack(self._last_update_data_, offset)[0]
        return InitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ProcessID=pid)

    def receive_update_account(self, offset: int = 2) -> AccountAPI:
        """Decodes the account, refusing the run when its strategy cannot run on it.

        Args:
            offset: Where the payload starts in the message.

        Returns:
            The account.

        Raises:
            ValueError: If the strategy's position mode does not accept the account type.
        """
        number, environment, account_type, asset, digits, balance, equity, credit, leverage, margin_used, margin_free, margin_level, margin_stop, margin_mode = self._binary_account_.unpack(self._last_update_data_, offset)
        self._metrics_["Accounts"] += 1
        kind = AccountType(account_type)
        self._log_.info(lambda: f"Account Operation: Received ({kind.name}) · {asset} · Leverage 1:{leverage:g} · Stop-Out {margin_stop:g}% · Margin {MarginMode(margin_mode).name}")
        self._annotate_(Currency=asset, AccountType=kind.name, AssetDigits=digits, Leverage=leverage, StopOut=margin_stop, MarginMode=MarginMode(margin_mode).name)
        try: self._admit_(kind)
        except ValueError:
            self._refuse_()
            raise
        return AccountAPI(
            Timestamp=utc_now(),
            Number=number,
            Provider=self._security_.Provider if self._security_ else None,
            Environment=environment,
            AccountType=kind,
            Asset=asset,
            AssetDigits=digits,
            Balance=balance,
            Equity=equity,
            Credit=credit,
            Leverage=leverage,
            MarginUsed=margin_used,
            MarginFree=margin_free,
            MarginLevel=margin_level,
            MarginStopLevel=margin_stop,
            MarginMode=MarginMode(margin_mode),
            db=self._db_
        )

    def receive_update_security(self, offset: int = 2) -> SecurityAPI:
        """Decodes the security's contract terms and stores them in the mandate's security.

        Args:
            offset: Where the payload starts in the message.

        Returns:
            The security.
        """
        (symbol, base_asset, quote_asset, description, digits, point_size, pip_size, lot_size, volume_min, volume_max, volume_step,
         commission_mode, commission, swap_mode, swap_long, swap_short, swap_extra_day, trading_mode, leverage
        ) = self._binary_security_.unpack(self._last_update_data_, offset)
        security = self.mandates[self._mandate_].Security if self.mandates else self._security_
        if security:
            security.Symbol = symbol
            if security.Ticker:
                security.Ticker.BaseAsset = base_asset
                security.Ticker.QuoteAsset = quote_asset
                security.Ticker.Description = description
            contract = security.Contract if security.Contract is not None else ContractAPI(Security=security.UID)
            contract.Digits = digits
            contract.PointSize = point_size
            contract.PipSize = pip_size
            contract.LotSize = lot_size
            contract.VolumeMin = volume_min
            contract.VolumeMax = volume_max
            contract.VolumeStep = volume_step
            contract.CommissionMode = CommissionMode(commission_mode)
            contract.Commission = commission
            contract.SwapMode = SwapMode(swap_mode)
            contract.SwapLong = swap_long
            contract.SwapShort = swap_short
            contract.SwapExtraDay = self._WEEKDAY_.get(swap_extra_day)
            contract.TradingMode = self._TRADING_MODE_[trading_mode]
            contract.Leverage = leverage or None
            contract.UpdatedAt = utc_now()
            contract.UpdatedBy = self._CONNECTOR_
            security.Contract = contract
            self._record_contract_(security)
        return security

    def receive_update_order(self, offset: int = _bar_payload_) -> OrderAPI:
        """Decodes a pending order.

        Args:
            offset: Where the payload starts in the message.
        """
        if self._replaying_: return self._args_.popleft()
        uid, order_type_id, direction_id, volume, target_price, stop_loss, take_profit, limit_range, expiration_ts, label = self._binary_order_.unpack(self._last_update_data_, offset)
        self._metrics_["Orders"] += 1
        order_type, direction = self._ORDER_TYPE_[order_type_id], self._DIRECTION_[direction_id]
        contract = self.security.Contract
        match order_type:
            case OrderType.Limit: limit = target_price
            case OrderType.StopLimit: limit = round(target_price + (1 if direction == Direction.Buy else -1) * (limit_range or 0.0) * contract.PipSize, contract.Digits)
            case _: limit = None
        return OrderAPI(
            UID=uid,
            Account=self.account,
            Security=self.security,
            Direction=direction,
            OrderType=order_type,
            Volume=volume,
            LimitPrice=limit,
            StopPrice=target_price if order_type != OrderType.Limit else None,
            StopLossPrice=stop_loss,
            TakeProfitPrice=take_profit,
            ExpirationTimestamp=timestamp_to_datetime(expiration_ts, milliseconds=True) if expiration_ts != 0 else None,
            Label=label,
            db=self._db_
        )

    def _spread_(self, volume: float) -> float:
        """Computes the spread a volume pays, from the tick the message carries.

        Args:
            volume: The volume in units.

        Returns:
            The loss at the bid and ask, in the account's asset.
        """
        _, ask, bid, _, _, _, rate, _ = self._binary_tick_.unpack(self._last_update_data_, 2 + 8 + 8 * self._binary_tick_._size_)
        return (bid - ask) * volume * (rate if rate == rate else 1.0)

    @staticmethod
    def _portion_(value, volume: float, total: float) -> Union[float, None]:
        """Takes a share of a P&L component.

        Args:
            value: The component, or `None`.
            volume: The volume of the share.
            total: The volume the component belongs to.

        Returns:
            The share, or `None` when the component or the total is missing.
        """
        return value.PnL * volume / total if value is not None and total else None

    def _position_spread_(self, uid: int, volume: float) -> Union[float, None]:
        """Works out the spread paid by a position, which the wire does not carry.

        Args:
            uid: The position's identifier.
            volume: The position's volume after the update.

        Returns:
            The spread of the whole volume on an open, the held spread plus the spread of the added volume on an increase, or the remaining share on a decrease; `None` for an unknown position.
        """
        held = self.book.position(uid) if self.book is not None else None
        if UpdateID(self._last_update_data_[0]) in (UpdateID.OpenedBuyPosition, UpdateID.OpenedSellPosition): return self._spread_(volume)
        if held is None: return None
        if volume > held.Volume: return (held.SpreadPnL.PnL if held.SpreadPnL else 0.0) + self._spread_(volume - held.Volume)
        return self._portion_(held.SpreadPnL, volume, held.Volume)

    def _trade_spread_(self, position: int, volume: float) -> Union[float, None]:
        """Works out the spread of a closed volume, as a share of its position's.

        Args:
            position: The position's identifier.
            volume: The volume closed.
        """
        held = self.book.position(position) if self.book is not None else None
        return self._portion_(held.SpreadPnL, volume, held.Volume) if held is not None else None

    def _trade_margin_(self, position: int, volume: float) -> Union[float, None]:
        """Works out the margin a closed volume held, as a share of its position's.

        Args:
            position: The position's identifier.
            volume: The volume closed.
        """
        held = self.book.position(position) if self.book is not None else None
        return round(held.UsedMargin * volume / held.Volume, self.account.AssetDigits) if held is not None and held.UsedMargin is not None and held.Volume else None

    def receive_update_position(self, offset: int = _bar_payload_) -> PositionAPI:
        """Decodes a position, keeping the account's margin the broker reports.

        Args:
            offset: Where the payload starts in the message.
        """
        if self._replaying_: return self._args_.popleft()
        uid, pos_type_id, direction_id, entry_ts, entry_price, volume, quantity, gross_pnl, commission_pnl, swap_pnl, net_pnl, used_margin, account_margin, stop_loss, take_profit, label = self._binary_position_.unpack(self._last_update_data_, offset)
        self._metrics_["Positions"] += 1
        if self.account is not None: self.account.MarginUsed = account_margin
        pos_type = PositionType(pos_type_id)
        return PositionAPI(
            UID=uid,
            Account=self.account,
            Security=self.security,
            Type=pos_type,
            Direction=self._DIRECTION_[direction_id],
            EntryTimestamp=timestamp_to_datetime(entry_ts, milliseconds=True),
            EntryPrice=entry_price,
            Volume=volume,
            Quantity=quantity,
            GrossPnL=gross_pnl,
            SpreadPnL=self._position_spread_(uid, volume),
            CommissionPnL=commission_pnl,
            SwapPnL=swap_pnl,
            NetPnL=net_pnl,
            UsedMargin=used_margin,
            StopLossPrice=stop_loss,
            TakeProfitPrice=take_profit,
            Label=label,
            Comment=pos_type.name,
            db=self._db_
        )

    def receive_update_position_trade(self, offset: int = _bar_payload_) -> tuple[PositionAPI, TradeAPI]:
        """Decodes a position and the trade that follows it in the same message.

        Args:
            offset: Where the position starts in the message.
        """
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        pos = self.receive_update_position(offset)
        # The trade follows the position in the same message: its fixed 102 bytes, the label's length prefix and the label
        trade_offset = offset + 102 + 2 + (len(pos.Label.encode('utf-8')) if pos.Label else 0)
        trade = self.receive_update_trade(trade_offset)
        return pos, trade

    def receive_update_trade(self, offset: int = 2) -> TradeAPI:
        """Decodes a trade.

        Args:
            offset: Where the payload starts in the message.
        """
        if self._replaying_: return self._args_.popleft()
        uid, position_id, pos_type_id, direction_id, entry_ts, exit_ts, entry_price, exit_price, volume, quantity, gross_pnl, commission_pnl, swap_pnl, net_pnl, label = self._binary_trade_.unpack(self._last_update_data_, offset)
        self._metrics_["Trades"] += 1
        pos_type = PositionType(pos_type_id)
        return TradeAPI(
            UID=uid,
            Position=position_id,
            Account=self.account,
            Security=self.security,
            Type=pos_type,
            Direction=self._DIRECTION_[direction_id],
            EntryTimestamp=timestamp_to_datetime(entry_ts, milliseconds=True),
            ExitTimestamp=timestamp_to_datetime(exit_ts, milliseconds=True),
            EntryPrice=entry_price,
            ExitPrice=exit_price,
            Volume=volume,
            Quantity=quantity,
            UsedMargin=self._trade_margin_(position_id, volume),
            GrossPnL=gross_pnl,
            SpreadPnL=self._trade_spread_(position_id, volume),
            CommissionPnL=commission_pnl,
            SwapPnL=swap_pnl,
            NetPnL=net_pnl,
            Label=label,
            Comment=pos_type.name,
            db=self._db_
        )

    def receive_update_tick(self, offset: int = 2) -> TickAPI:
        """Decodes a tick.

        Args:
            offset: Where the payload starts in the message.
        """
        if self._replaying_: return self._args_.popleft()
        self._metrics_["Ticks"] += 1
        return self._deserialize_tick_(self._last_update_data_, offset, self.security)

    def _deserialize_tick_(self, data: bytes, offset: int, security: Union[SecurityAPI, None]) -> TickAPI:
        """Decodes one tick of a message.

        Args:
            data: The message.
            offset: Where the tick starts.
            security: The tick's security.
        """
        ts, ask, bid, ask_base, bid_base, ask_quote, bid_quote, volume = self._binary_tick_.unpack(data, offset)
        timestamp = timestamp_to_datetime(ts, milliseconds=True)
        return TickAPI(
            Security=security,
            Timestamp=timestamp,
            Ask=ask,
            Bid=bid,
            AskBaseConversion=ask_base,
            BidBaseConversion=bid_base,
            AskQuoteConversion=ask_quote,
            BidQuoteConversion=bid_quote,
            Volume=volume
        )

    def _receive_update_market_bar_(self) -> tuple[str, BarAPI]:
        """Decodes a closed bar and the market it belongs to.

        Returns:
            The market's name and the bar.
        """
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        if self._made_ is not MISSING: return self._made_
        place = self._last_update_data_[2]
        market, feed = self._markets_[place], self._feeds_.get((self._mandate_, place))
        return market.Name, self.receive_update_bar(offset=3, timeframe=self._timeframes_[market.Name], security=MISSING if feed is None else feed.Security)

    def receive_update_bar(self, offset: int = 2, timeframe: Union[TimeframeAPI, Missing] = MISSING, security: Union[SecurityAPI, Missing] = MISSING) -> BarAPI:
        """Decodes a bar from its nine ticks and its volume.

        Args:
            offset: Where the payload starts in the message.
            timeframe: The bar's timeframe; the chart's when missing.
            security: The bar's security; the running mandate's when missing.
        """
        if self._replaying_: return self._args_.popleft()
        data, security = self._last_update_data_, self.security if security is MISSING else security
        bar_ts = BinaryAPI.INT64.unpack_from(data, offset)[0]
        tick_size = self._binary_tick_._size_
        off = offset + 8
        gap = self._deserialize_tick_(data, off, security); off += tick_size
        opn = self._deserialize_tick_(data, off, security); off += tick_size
        high_ask = self._deserialize_tick_(data, off, security); off += tick_size
        high_bid = self._deserialize_tick_(data, off, security); off += tick_size
        high_mid = self._deserialize_tick_(data, off, security); off += tick_size
        low_ask = self._deserialize_tick_(data, off, security); off += tick_size
        low_bid = self._deserialize_tick_(data, off, security); off += tick_size
        low_mid = self._deserialize_tick_(data, off, security); off += tick_size
        close = self._deserialize_tick_(data, off, security); off += tick_size
        volume = BinaryAPI.FLOAT64.unpack_from(data, off)[0]
        self._metrics_["Ticks"] += 9
        self._metrics_["Bars"] += 1
        return BarAPI(
            Security=security,
            Timeframe=self._timeframe_ if timeframe is MISSING else timeframe,
            Timestamp=timestamp_to_datetime(bar_ts, milliseconds=True),
            GapPoint=PointAPI(AskTick=gap, MidTick=gap, BidTick=gap),
            OpenPoint=PointAPI(AskTick=opn, MidTick=opn, BidTick=opn),
            HighPoint=PointAPI(AskTick=high_ask, MidTick=high_mid, BidTick=high_bid),
            LowPoint=PointAPI(AskTick=low_ask, MidTick=low_mid, BidTick=low_bid),
            ClosePoint=PointAPI(AskTick=close, MidTick=close, BidTick=close),
            Volume=volume
        )

    def receive_update_denied(self, offset: int = 2) -> tuple[ActionID, str]:
        """Decodes a refusal.

        Args:
            offset: Where the payload starts in the message.

        Returns:
            The refused action and the reason.
        """
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        action_id, reason = self._binary_denied_.unpack(self._last_update_data_, offset)
        return ActionID(action_id), reason or ""

    def receive_update_exception(self, offset: int = 2) -> str:
        """Decodes the cBot's exception message.

        Args:
            offset: Where the payload starts in the message.
        """
        (reason,) = self._binary_exception_.unpack(self._last_update_data_, offset)
        return reason or ""

    def receive_update_margin_call(self, offset: int = 2) -> tuple[float, float]:
        """Decodes a margin call.

        Args:
            offset: Where the payload starts in the message.

        Returns:
            The margin level and the threshold.
        """
        return self._binary_margin_call_.unpack(self._last_update_data_, offset)

    @staticmethod
    def _splice_(frame: pl.DataFrame, stream: Union[pl.DataFrame, None]) -> pl.DataFrame:
        """Joins a stored history to the bars streamed after it.

        Args:
            frame: The stored bars.
            stream: The streamed bars, or `None`.

        Returns:
            The stored bars before the first streamed one, then the streamed bars.
        """
        if stream is None: return frame
        if not frame.height: return stream
        column = str(BarAPI.ID.Timestamp)
        return pl.concat([frame.filter(pl.col(column) < stream[column].min()), stream], how="diagonal_relaxed").select(stream.columns)

    def _warmup_horizon_(self) -> timedelta:
        """Returns the longest gap between two consecutive bars that still counts as continuous: one bar plus the market closure of a weekend."""
        step = self._timeframe_.Seconds or 0.0
        return timedelta(seconds=step) + self._MARKET_CLOSURE_

    def _warmup_database_clean_(self, state: WarmupAPI) -> bool:
        """Tells whether a mandate's stored history is long enough and joins the streamed bars without a gap.

        Args:
            state: The mandate's warmup state.
        """
        database = state.Stamps
        if state.Window is None or not state.Bars: return False
        if len(database) < state.Window:
            self._log_.debug(lambda: f"Phase Warmup: Database Insufficient · {len(database)} of {state.Window} Bars{self._mandate_note_()}")
            return False
        # A gap longer than a bar plus a market closure means missing history, so the stored bars cannot be joined to the stream
        horizon = self._warmup_horizon_()
        sequence = [*database, state.Bars[0].Timestamp.DateTime]
        for earlier, later in zip(sequence, sequence[1:]):
            if not earlier < later <= earlier + horizon:
                self._log_.debug(lambda: f"Phase Warmup: Database Discontinuous · After {earlier} Got {later} · Beyond {horizon}{self._mandate_note_()}")
                return False
        return True

    def _notify_(self, severity: Severity, text: str) -> None:
        """Sends a notification about the deployment, after those that still wait; a run without a deployment sends none.

        Args:
            severity: The notification's severity.
            text: The message.
        """
        if self._task_ is None: return
        self._untold_.append((severity, f"{self._task_['Name']} · {text}"))
        self._retell_()

    def _retell_(self) -> None:
        """Sends the notifications in their order, up to the first the database cannot take, which waits for the next time."""
        while self._untold_ and self._notification_.notify("Operations", *self._untold_[0], source=self._deployment_) is not None: del self._untold_[0]

    def _halt_(self, reason: str) -> None:
        """Halts the deployment, so it is not restarted, and stops the run.

        Args:
            reason: Why.

        Raises:
            RuntimeError: Always, with the reason.
        """
        self._notify_(Severity.Critical, f"Halted · {reason}")
        try: ManagerAPI(database=self._database_).halt(self._deployment_, reason)
        except Exception as error: self._log_.error(lambda error=error: f"Recovery Halt: Failed · {error}")
        raise RuntimeError(f"Recovery Operation: Halted · {reason}")

    def _refresh_(self) -> None:
        """Reads again what a person asks of the deployment, a pause or the suspension of some mandates, at most every ten seconds, and sends the notifications that could not be sent."""
        now = time.monotonic()
        if now - self._checked_ < 10.0: return
        self._checked_ = now
        self._retell_()
        try:
            settings = DeploymentAPI.load(self._db_, self._deployment_)[1]
            self._pause_(DeploymentAPI.suspended(settings), settings.paused)
        except (Exception, SystemExit) as error: self._log_.warning(lambda error=error: f"Deployment Refresh: Failed · {error}")

    def _pause_(self, names: list[str], paused: bool = False) -> None:
        """Suspends the mandates a person names, or all of them while the deployment is paused, and lets go the others; what the portfolio suspends is apart.

        Args:
            names: The mandates; one the run does not have, as one that has left it, is told once.
            paused: Whether the whole deployment is paused.
        """
        for mandate in self.mandates:
            asked, before = paused or mandate.Name in names, mandate.Stopped
            mandate.Stopped = asked
            if asked != before: self._log_.info(lambda mandate=mandate, asked=asked: f"Mandate Operation: {'Suspended' if asked else 'Released'} ({mandate.Name} · By a Person)")
            # Its waiting orders are taken back in this same cycle
            if asked: self._halting_ = True
        known = [mandate.Name for mandate in self.mandates]
        unknown = [name for name in names if name not in known]
        if unknown and unknown != self._strangers_: self._log_.warning(lambda: f"Mandate Operation: Ignored ({' · '.join(unknown)}) · Not in the Run · {' · '.join(known)}")
        self._strangers_ = unknown

    def _reach_(self, moment: datetime, patience: float = 60.0) -> None:
        """Waits until the stored ticks of every product are complete up to a moment, which live takes them some seconds.

        Args:
            moment: The moment.
            patience: How many seconds they may take.

        Raises:
            RuntimeError: If they take longer.
        """
        if self._system_ is not SystemType.Live: return
        since = time.monotonic()
        for ticker, security in self._reading_.items():
            while (through := DownloadAPI.through(self._db_, security.UID)) is None or through < moment:
                if time.monotonic() - since > patience: raise RuntimeError(f"Phase Warmup: Failed · {self._stopped_(ticker, through)}")
                time.sleep(0.5)

    @staticmethod
    def _finest_(mandate: MandateAPI, timeframes: dict[str, TimeframeAPI]) -> TimeframeAPI:
        """Returns the finest timeframe a mandate hears of the product it trades.

        Args:
            mandate: The mandate.
            timeframes: Its timeframes by market name.
        """
        return min(timeframe for name, timeframe in timeframes.items() if name not in mandate.Reads)

    @staticmethod
    def _pip_of_(security: SecurityAPI) -> Union[float, Missing]:
        """Returns the pip size of a security, which sizes a Renko box; `MISSING` without a contract.

        Args:
            security: The security.
        """
        return security.Contract.PipSize if security.Contract is not None else MISSING

    def _recent_bars_(self, ticker: str, timeframe: TimeframeAPI, moment: datetime, count: int) -> tuple[TapeAPI, pl.DataFrame]:
        """Reads the last bars of a product complete at a moment.

        Args:
            ticker: The product.
            timeframe: The timeframe.
            moment: The moment.
            count: The number of bars.

        Returns:
            As `TapeAPI.before`.
        """
        security = self._reading_[ticker]
        return TapeAPI.before(self._db_, security.UID, timeframe, moment, count, pip=self._pip_of_(security))

    def _load_feeds_(self) -> None:
        """Reads the history of every market, the portfolio's own included, up to the platform's time, from which its bars go on.

        After a restart it goes back to the last bar the snapshot saw of each market, so that what was missed since can be replayed.

        Raises:
            RuntimeError: If the stored ticks do not reach that time.
        """
        moment, listeners, saved = self._now_(), [], self._by_name_(self._saved_) if self._saved_ is not None else {}
        self._reach_(moment)
        for mandate, (markets, timeframes, *_) in zip(self.mandates, self._declared_):
            for place, market in enumerate(markets):
                timeframe, ticker = timeframes[market.Name], mandate.Reads.get(market.Name, mandate.Ticker)
                # As in a backtest, the markets of one product and timeframe start with the history the widest of them needs
                alike = [name for name, each in timeframes.items() if each.UID == timeframe.UID and mandate.Reads.get(name, mandate.Ticker) == ticker]
                window, state = max(self._reread_(mandate.Name), *(self._measure_(mandate.Indicators[name]) for name in alike)), self._warmups_[mandate.Index]
                mark = self._mark_of_(saved.get(mandate.Name, {}).get("Bars"), market.Name)
                listeners.append(((mandate.Index, place), market.Name, ticker, timeframe, window, mark, state.Frames, state.Moments))
        for place, (ticker, name, timeframe) in enumerate(self._briefed_()):
            product = self.portfolio.Products[ticker]
            window = max(int(self._saved_ is not None), *(self._measure_(product.Indicators[other]) for other, each in product.Timeframes.items() if each.UID == timeframe.UID))
            listeners.append(((len(self.mandates), place), name, ticker, timeframe, window, self._seen_by_portfolio_(ticker, name), self._overview_.Frames, self._overview_.Moments))
        # A backtest gives a market its window before the start and tells it every bar after; here that start is the earliest last bar of the mandates' finest markets, so both hold the same bars
        opened = [last["Timestamp"][0] for mandate, (_, timeframes, *_) in zip(self.mandates, self._declared_) for _, last in [self._recent_bars_(mandate.Ticker, self._finest_(mandate, timeframes), moment, 1)] if last.height]
        start = epoch_to_datetime(min(opened)) if opened else moment
        # One product and timeframe is read at a time, since the ticks of a long history are large, and once for all the markets that hear it
        histories = dict.fromkeys((ticker, timeframe.UID) for _, _, ticker, timeframe, *_ in listeners)
        for ticker, uid in histories:
            alike, security = [each for each in listeners if (each[2], each[3].UID) == (ticker, uid)], self._reading_[ticker]
            timeframe, widest, marks = alike[0][3], max(each[4] for each in alike), [each[5] for each in alike if each[5]]
            # A market that was empty when the run went down missed every bar that became known since
            emptied = self._latest_["CreatedAt"] if any(each[5] is None for each in alike) else None
            count = widest + 2
            while True:
                tape, bars = self._recent_bars_(ticker, timeframe, moment, count)
                since = max(int((~tape.settled(bars, timeframe, start)).sum()), *(int((bars["Timestamp"] > datetime_to_epoch(mark)).sum()) for mark in marks), sum(told > emptied for told in self._told_at_(tape, bars)) if emptied is not None else 0)
                # A bar more than asked for shows that none since the start is missing
                if widest + since < count or bars.height < count: break
                count = max(widest + since + 1, 2 * count)
            needed = widest + since
            frame, moments = tape.materialize(bars, timeframe), self._told_at_(tape, bars)
            if frame.height < needed: self._log_.warning(lambda ticker=ticker, uid=uid, frame=frame, needed=needed: f"Phase Warmup: Short · {ticker} · {frame.height} of {needed} {uid} Bars")
            for key, name, _, _, window, _, frames, stamps in alike:
                if key[0] == len(self.mandates): name = key[1]
                self._feeds_[key] = FeedAPI(self._db_, security, timeframe, not self._offered_(timeframe), self._pip_of_(security))
                self._feeds_[key].resume(tape, bars)
                frames[name], stamps[name] = frame.tail(window + since), moments[-(window + since):]
        self._log_.info(lambda: f"Phase Warmup: Loaded · {len(self._feeds_)} Markets · {len(histories)} Histories to {moment.isoformat(sep=' ', timespec='milliseconds')}")

    def _reread_(self, name: str) -> int:
        """Returns how many bars a restart gives back to every market of a mandate, whatever its indicators need: the last one it heard and those the portfolio reads.

        None on its first start, which waits for them as a backtest does.

        Args:
            name: The mandate.
        """
        return max(1, self.portfolio.Window) if self._saved_ is not None and name in self._by_name_(self._saved_) else 0

    def _mark_of_(self, bars: Union[dict, None], name: str) -> Union[datetime, Missing, None]:
        """Returns when the last bar opened that the snapshot saw of a market.

        Args:
            bars: What it saw of the markets of one mandate or product, by name; `None` when it had neither.
            name: The market.

        Returns:
            The moment; `None` for a market that was still empty, and `MISSING` for one the snapshot does not know, which has missed nothing.
        """
        return self._moment_(bars[name]) if bars and name in bars else MISSING

    @staticmethod
    def _told_at_(tape: TapeAPI, bars: pl.DataFrame) -> list[datetime]:
        """Returns when each bar became known; one the tape has no tick after counts from right after its last tick.

        Args:
            tape: The tape.
            bars: Its bars.
        """
        ticks = bars["Known"].to_numpy()
        known = np.append(tape.Stamps, tape.Stamps[-1:] + 1)[np.minimum(ticks, tape.Stamps.size)]
        return [epoch_to_datetime(int(stamp)) for stamp in known]

    def _seen_by_portfolio_(self, ticker: str, name: str) -> Union[datetime, Missing, None]:
        """Returns when the last bar opened that the snapshot saw of one of the portfolio's own markets, as `_mark_of_`.

        Args:
            ticker: The product.
            name: The market.
        """
        return self._mark_of_(((self._saved_ or {}).get("PortfolioBars") or {}).get(ticker), name)

    def _warm_portfolio_(self) -> None:
        """Starts the portfolio's own markets from their history, up to the last bar the snapshot saw when the run restarts."""
        warmups = {ticker: {} for ticker in self.portfolio.Products}
        for place, (ticker, name, timeframe) in enumerate(self._briefed_()):
            product, frame, mark = self.portfolio.Products[ticker], self._overview_.Frames[place], self._seen_by_portfolio_(ticker, name)
            product.Security = self._reading_[ticker]
            if mark is not MISSING: frame = self._part_(frame, mark, self._overview_.Moments[place], product.Security, timeframe, len(self.mandates), place, product.Markets[name])
            warmups[ticker][name] = frame
        for ticker, product in self.portfolio.Products.items(): self._warm_(product.Markets, product.Indicators, warmups[ticker])

    def _briefed_(self) -> list[tuple]:
        """Lists the portfolio's own markets as `(ticker, market name, timeframe)`, in the order the cBot is told of them."""
        return [(ticker, name, timeframe) for ticker, product in self.portfolio.Products.items() for name, timeframe in product.Timeframes.items()]

    def _brief_(self, engine: DispatcherAPI) -> list[ActionAPI]:
        """Tells the portfolio of the bars of its own markets that came with the running batch, before anything is reviewed.

        Every book is worth what it is at that instant before the machine hears the first of them.

        Args:
            engine: The dispatcher engine.

        Returns:
            What the portfolio asks for on them.
        """
        if not self._briefing_: return []
        for index, tick in self._quotes_.items(): self.mandates[index].Book.update_data(tick)
        markets, told = self._briefed_(), sorted(self._briefing_, key=lambda each: each[0])
        self._briefing_ = []
        return self._inform_(engine, [(*markets[place][:2], bar) for place, bar in told])

    def _load_deployment_(self) -> None:
        """Loads the deployment's task, limits and last snapshot, and prunes its old snapshots."""
        self._task_, self._settings_ = DeploymentAPI.load(self._db_, self._deployment_)
        SnapshotAPI(db=self._db_, migrate=True)
        self._latest_ = self._db_.first(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, condition='"Task" = :task:', order='"Sequence" DESC', parameters={"task": self._deployment_})
        self._sequence_ = self._latest_["Sequence"] if self._latest_ is not None else 0
        self._saved_ = json.loads(self._latest_["State"]) if self._latest_ is not None else None
        # Old snapshots are pruned at load, always keeping the latest one
        if self._latest_ is not None: self._db_.remove(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, condition='"Task" = :task: AND "Sequence" < :sequence: AND "CreatedAt" < :horizon:', parameters={"task": self._deployment_, "sequence": self._sequence_, "horizon": utc_now() - timedelta(days=PruneAPI.DAYS)})
        self._limits_ = {**self._limits_, **LimitAPI.collect(self._settings_)}
        self._notification_ = NotificationAPI(database=self._database_)
        self._pause_(DeploymentAPI.suspended(self._settings_), self._settings_.paused)

    def _behind_(self, stop: datetime, timeframe: TimeframeAPI) -> int:
        """Counts the bars of a timeframe since the last snapshot, plus a margin of two, so the history read covers the time the run was down.

        Args:
            stop: The moment the warmup ends.
            timeframe: The timeframe.

        Returns:
            The bars, 0 when there is no snapshot.
        """
        if self._latest_ is None or not timeframe.Seconds: return 0
        return max(0, int((stop - self._latest_["CreatedAt"]).total_seconds() // timeframe.Seconds)) + 2

    def _rate_(self, tick: TickAPI) -> TickAPI:
        """Fills in the conversion rates a tick lacks.

        Args:
            tick: The tick, with its security.

        Returns:
            The same tick, with its rates from the pair itself when the account asset is one of its assets, or the last live rates of the product otherwise, which one that is only read has not.
        """
        ticker, asset = tick.Security.Ticker, getattr(self.account, "Asset", None)
        live = self._live_rates_.get(ticker.UID)
        if tick.AskQuoteConversion is not None or tick.Ask is None or tick.Bid is None: return tick
        ask, bid = tick.Ask.Price, tick.Bid.Price
        if ticker.BaseAsset == asset: rates = (1.0, 1.0, 1.0 / bid, 1.0 / ask)
        elif ticker.QuoteAsset == asset: rates = (ask, bid, 1.0, 1.0)
        elif live is not None: rates = live
        else: return tick
        tick.AskBaseConversion, tick.BidBaseConversion, tick.AskQuoteConversion, tick.BidQuoteConversion = rates
        return tick

    @staticmethod
    def _rates_of_(tick: TickAPI) -> tuple:
        """Returns the ask and bid rates of the base currency, then those of the quote currency, that a tick carries.

        Args:
            tick: The tick.
        """
        return tuple(getattr(value, "Price", value) for value in (tick.AskBaseConversion, tick.BidBaseConversion, tick.AskQuoteConversion, tick.BidQuoteConversion))

    def _rated_(self, bar: BarAPI) -> BarAPI:
        """Fills in the conversion rates of every tick of a bar.

        Args:
            bar: The bar.
        """
        for point in (bar.GapPoint, bar.OpenPoint, bar.HighPoint, bar.LowPoint, bar.ClosePoint):
            for tick in {id(each): each for each in (point.AskTick, point.MidTick, point.BidTick) if each is not None}.values(): self._rate_(tick)
        return bar

    def _absence_(self, security: Union[SecurityAPI, None]) -> Union[TapeAPI, None]:
        """Returns the ticks of a security while the run was down, read once; `None` when the security is not in the database.

        Args:
            security: The security.
        """
        if security is None or security.UID is None: return None
        if security.UID not in self._tapes_: self._tapes_[security.UID] = TapeAPI.read(self._db_, security.UID, self._latest_["CreatedAt"], self._horizon_, workers=1)
        return self._tapes_[security.UID]

    def _closes_at_(self, security: Union[SecurityAPI, None], moment: datetime) -> datetime:
        """Returns when the platform reported the close of a bar, which is at the security's first tick from its end on.

        Args:
            security: The security.
            moment: The end of the bar.

        Returns:
            The moment of that tick, or the end of the bar when no tick came yet.
        """
        tape = self._absence_(security)
        if tape is None: return moment
        first = int(np.searchsorted(tape.Stamps, datetime_to_epoch(moment)))
        return epoch_to_datetime(int(tape.Stamps[first])) if first < tape.Stamps.size else moment

    @staticmethod
    def _target_price_(record: dict) -> Union[float, None]:
        """Returns the price of a price-target record, `None` when the target is off.

        Args:
            record: The record of the action that set it.
        """
        return record["Ask"] if "Ask" in record else record["Bid"]

    def _crossed_(self, start: datetime, stop: datetime) -> list[dict]:
        """Finds the next armed price targets that the ticks of a span reached.

        A target already told is not told again until the strategy moves it, for what it answers while down is refused and every later tick would ask again. A
        mandate that has just joined was not there to wait for one.

        Args:
            start: The start of the span.
            stop: Its end, left out.

        Returns:
            One event per target reached at the first moment any was; empty when none was.
        """
        events, low, high = [], datetime_to_epoch(start), datetime_to_epoch(stop)
        if low >= high: return events
        for mandate in self.mandates:
            if mandate.Name in self._joined_: continue
            armed = {name: record for name, record in (self._targets_.get(mandate.Name) or {}).items() if self._target_price_(record) not in (None, self._fired_.get((mandate.Name, name)))}
            tape = self._absence_(mandate.Security) if armed else None
            if tape is None: continue
            first, last = np.searchsorted(tape.Stamps, (low, high))
            for name, record in armed.items():
                price, side = self._target_price_(record), tape.Asks[first:last] if name.startswith("Ask") else tape.Bids[first:last]
                hits = np.flatnonzero(side >= price) if "Above" in name else np.flatnonzero(side <= price)
                if not hits.size: continue
                index = first + hits[0]
                moment = epoch_to_datetime(int(tape.Stamps[index]))
                if events and moment > events[0]["Time"]: continue
                if events and moment < events[0]["Time"]: events = []
                tick = self._rate_(TickAPI(Security=mandate.Security, Timestamp=moment, Ask=float(tape.Asks[index]), Bid=float(tape.Bids[index])))
                events.append({"Time": moment, "Mandate": mandate.Name, "Update": name, "Position": None, "Trade": None, "Order": None, "Action": None, "Tick": tick})
        return events

    def _part_(self, frame: pl.DataFrame, mark: Union[datetime, None], moments: list, security: SecurityAPI, timeframe: TimeframeAPI, index: int, name: Union[str, int], market: MarketAPI) -> pl.DataFrame:
        """Parts the history of a market at the last bar the snapshot saw: that one is the market's last again, and those after it are lined up to be replayed.

        Args:
            frame: The history.
            mark: When that bar opened; `None` for a market that was still empty, which is so again and is told all that became known since.
            moments: When each bar became known; empty when the platform's own bars warmed the run up, which became known at the first tick after them.
            security: The product.
            timeframe: The timeframe.
            index: The mandate's position; the one after the last for the portfolio.
            name: The market's name, or its place among the portfolio's own.
            market: The market.

        Returns:
            The history up to that bar.
        """
        opens = frame[str(BarAPI.ID.Timestamp)].to_list()
        known = moments or [opened + timedelta(seconds=timeframe.Seconds) for opened in opens]
        count = sum(opened <= mark for opened in opens) if mark is not None else sum(moment <= self._latest_["CreatedAt"] for moment in known)
        for place, row in enumerate(frame.slice(count).iter_rows(named=True), start=count):
            self._missed_.append((known[place], security, index, name, self._rated_(BarAPI.row(row, security, timeframe))))
        # The stream that preceded the execution left a newer bar on the market; the replay starts from the one the snapshot saw
        if mark is None: market.Bar = None
        elif count: market.Bar = self._rated_(BarAPI.row(frame.row(count - 1, named=True), security, timeframe))
        return frame.head(count if mark is not None else 0)

    def _split_(self, index: int, warmups: dict) -> dict:
        """Splits a mandate's warmup frames at the last bar the snapshot saw of each market; one it does not know keeps its whole history.

        Args:
            index: The mandate's position.
            warmups: The frames by market name.

        Returns:
            The frames kept for the warmup.
        """
        mandate, kept = self.mandates[index], dict(warmups)
        marks, moments = self._by_name_(self._saved_).get(mandate.Name, {}).get("Bars", {}), self._warmups_[index].Moments
        for name, frame in warmups.items():
            if frame is None or not frame.height: continue
            security, main = self._reading_[mandate.Reads[name]] if name in mandate.Reads else mandate.Security, name == self._markets_[0].Name
            if (mark := self._mark_of_(marks, name)) is MISSING:
                # What the broker did meanwhile is told with a bar, and this market has only the last of its history
                if main: self._last_bar_[index] = self._rated_(BarAPI.row(frame.row(-1, named=True), security, self._timeframes_[name]))
                continue
            kept[name] = self._part_(frame, mark, moments.get(name, []), security, self._timeframes_[name], index, name, mandate.Markets[name])
            if kept[name].height and main: self._last_bar_[index] = mandate.Markets[name].Bar
        return kept

    def _trade_of_(self, mandate: MandateAPI, record: dict) -> TradeAPI:
        """Builds a trade from its stored record.

        Args:
            mandate: The trade's mandate.
            record: The record.
        """
        return TradeAPI(
            UID=record["UID"],
            Position=record["Position"],
            Account=self.account,
            Security=mandate.Security,
            Type=PositionType[record["Type"]],
            Direction=Direction[record["Direction"]],
            EntryTimestamp=self._moment_(record["EntryTimestamp"]),
            ExitTimestamp=self._moment_(record["ExitTimestamp"]),
            EntryPrice=record["EntryPrice"],
            ExitPrice=record["ExitPrice"],
            Volume=record["Volume"],
            Quantity=record["Quantity"],
            GrossPnL=record["GrossPnL"],
            CommissionPnL=record["CommissionPnL"],
            SwapPnL=record["SwapPnL"],
            NetPnL=record["NetPnL"],
            Label=record["Label"],
            Comment=record["Comment"]
        )

    def _queue_(self, update_id: UpdateID, mandate: int, args: tuple, detached: bool, front: bool = False) -> None:
        """Queues an update, followed by `Complete`, for the run to replay.

        Args:
            update_id: The update.
            mandate: The mandate's position.
            args: The update's arguments.
            detached: Whether the actions the strategy answers with are kept instead of sent.
            front: Whether to put it ahead of the queue.
        """
        uids, entries = [(update_id, detached), (UpdateID.Complete, detached)], ([mandate] if self._several_ else []) + list(args)
        if front:
            self._uids_.extendleft(reversed(uids))
            self._args_.extendleft(reversed(entries))
            return
        self._uids_.extend(uids)
        self._args_.extend(entries)

    def _replayed_(self, event: dict) -> None:
        """Queues an event of the reconciliation as a detached update.

        Args:
            event: The event, from the broker's records or a crossed target.
        """
        mandate = next(mandate for mandate in self.mandates if mandate.Name == event["Mandate"])
        update, bar = UpdateID[event["Update"]], self._last_bar_.get(mandate.Index)
        if update is UpdateID.Denied: args = (ActionID[event["Action"]], "Recovery")
        elif event.get("Tick") is not None: args = (event["Tick"],)
        elif event["Order"] is not None: args = (bar, self._order_of_(mandate, event["Order"]))
        else:
            # The broker's record holds the swap of every night up to now, while the replay charges each as it comes to it, so the position keeps what it has paid by then
            record, held = event["Position"], mandate.Book.position(event["Position"]["UID"])
            paid = held.SwapPnL.PnL * min(record["Volume"] / held.Volume, 1.0) if held is not None and held.SwapPnL is not None and held.Direction.name == record["Direction"] else 0.0
            position = self._position_of_(mandate, {**record, "SwapPnL": paid})
            args = (position, self._trade_of_(mandate, event["Trade"]), bar) if event["Trade"] is not None else (bar, position)
        self._queue_(update, mandate.Index, args, True)

    def _replay_bars_(self, bars: list) -> None:
        """Queues the bars of one mandate that closed together while the run was down, with a final `Complete`.

        Args:
            bars: The bars, as `(time, mandate, market name, bar)`; none for an instant at which only the portfolio's own closed.
        """
        for _, index, name, bar in bars:
            self._uids_.append((UpdateID.BarClosed, True))
            if self._several_: self._args_.append(index)
            self._args_.extend((name, bar))
            if name == self._declared_[index][0][0].Name: self._last_bar_[index] = bar
        self._uids_.append((UpdateID.Complete, True))

    def _replay_next_(self) -> bool:
        """Queues what a recovery has to replay next: the price targets reached before the next broker event or bar, else that event or bar.

        The targets are looked for one step at a time because the strategy moves them as it replays.

        Returns:
            `False` when nothing is left.
        """
        if not self._restored_: return False
        moment = self._backlog_[0][0] if self._backlog_ else self._horizon_
        if crossed := self._crossed_(self._reached_, moment):
            self._reached_ = crossed[0]["Time"] + timedelta(milliseconds=1)
            self._crossings_ += len(crossed)
            for event in crossed:
                self._fired_[(event["Mandate"], event["Update"])] = self._target_price_(self._targets_[event["Mandate"]][event["Update"]])
                self._replayed_(event)
            return True
        if not self._backlog_: return False
        moment, item = self._backlog_.popleft()
        self._reached_ = max(self._reached_, moment)
        self._overnight_(moment)
        if told := self._briefs_.pop(moment, None):
            # The portfolio hears its bars in the first cycle of their instant, with every book worth what it was then
            self._briefing_, self._quotes_ = told, self._quoted_(moment)
        if isinstance(item, list): self._replay_bars_(item)
        else: self._replayed_(item)
        return True

    def _overnight_(self, moment: datetime) -> None:
        """Charges what is held the swap of every roll up to a moment, by the contract's terms, as a backtest does.

        The platform sends a position again only when it changes, and none while the run is down; the swap it then brings takes the place of this one.

        Args:
            moment: The moment.
        """
        since, self._rolled_ = self._rolled_, moment if self._rolled_ is None else max(self._rolled_, moment)
        if since is None: return
        for mandate in self.mandates:
            book = mandate.Book
            if not (book.BuyPositions or book.SellPositions) or (contract := mandate.Security.Contract) is None: continue
            for roll, days in contract.rolls(since, self._rolled_ + timedelta(microseconds=1)):
                tick = (self._quoted_(roll) if self._restored_ else self._quotes_).get(mandate.Index)
                rate = getattr(tick.BidQuoteConversion, "Price", tick.BidQuoteConversion) if tick is not None else None
                for position in (*book.BuyPositions, *book.SellPositions) if rate is not None else ():
                    entry = position.EntryTimestamp.DateTime
                    if entry >= roll or len(contract.rolls(entry, roll)) < int(contract.SwapSkip or 0): continue
                    book.charge(position, swap=quantize(contract.swap(position.Direction is Direction.Buy, position.Volume, tick.Bid.Price, days) * rate, self.account.AssetDigits))

    def _quoted_(self, moment: datetime) -> dict[int, TickAPI]:
        """Returns the quote in force at a moment the run was down for each mandate that holds a position; one whose product had none since is left as it is.

        Args:
            moment: The moment.
        """
        quotes = {}
        for mandate in self.mandates:
            tape = self._absence_(mandate.Security) if mandate.Book.BuyPositions or mandate.Book.SellPositions else None
            place = int(np.searchsorted(tape.Stamps, datetime_to_epoch(moment), side="right")) - 1 if tape is not None else -1
            if place >= 0: quotes[mandate.Index] = self._rate_(TickAPI(Security=mandate.Security, Timestamp=epoch_to_datetime(int(tape.Stamps[place])), Ask=float(tape.Asks[place]), Bid=float(tape.Bids[place])))
        return quotes

    def _match_(self, outbox: list[dict]) -> None:
        """Checks that the run may go on from its snapshot (`DeploymentAPI.misfits`), or halts the deployment, and takes out of it the mandates that have left the file since.

        Args:
            outbox: The actions sent with the snapshot.
        """
        saved, present = self._by_name_(self._saved_), {mandate.Name: mandate.Ticker for mandate in self.mandates}
        # A snapshot from before the layouts were told apart still fits the very same run
        layouts = MISSING if self._latest_["Layout"] == self.layout() else self.layouts()
        if reasons := DeploymentAPI.misfits(self._saved_, outbox, present, layouts): self._halt_(" · ".join(reasons))
        self._joined_, left = tuple(name for name in present if name not in saved), [name for name in saved if name not in present]
        for names, change in ((self._joined_, "Joined"), (left, "Left")):
            if not names: continue
            self._log_.info(lambda names=names, change=change: f"Mandate Operation: {change} ({' · '.join(names)})")
            self._notify_(Severity.Info, f"{change} · {' · '.join(names)}")
        self._saved_ = {**self._saved_, "Mandates": [record for record in self._saved_["Mandates"] if record["Mandate"] in present], "Targets": {name: armed for name, armed in (self._saved_.get("Targets") or {}).items() if name in present}}

    def _begin_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Has what a mandate that has just joined asks at its start wait for the end of the replay, like anything wanted while the run was down.

        Args:
            actions: The actions of the cycle in which the run recovers.

        Returns:
            Those that may go now: nothing that trades, since the other strategies were not yet where they left off.
        """
        asked = [action for action in actions if (self._trading_(action) or action.ActionID.name.endswith("Target")) and self._sender_(action).Name in self._joined_] if self._joined_ else []
        for action in asked: self._intercept_(action)
        return [action for action in actions if not self._trading_(action) and not any(action is each for each in asked)]

    def _recover_(self) -> None:
        """Brings a restarted run back to where it was.

        It checks the run against the snapshot, restores its state, reads the broker's records since the snapshot, reconciles them and lines up, in time order,
        the broker's events and the missed bars, which replay detached together with the price targets crossed between them. A run that does not fit its
        snapshot or an inconsistency halts the deployment.
        """
        self._recovering_ = False
        outbox = json.loads(self._latest_["Actions"]) if self._latest_["Actions"] else []
        self._match_(outbox)
        self.restore(self._saved_)
        self._targets_ = self._saved_.get("Targets") or {}
        for mandate in self.mandates:
            # What the others lost before a mandate joined is not its own, so its losses count from what it begins with
            if mandate.Name in self._joined_: mandate.Limit.recall({**mandate.Limit.memory(), "Start": mandate.Book.Balance, "Total": None})
        if self._saved_.get("Limits"): self._limit_.recall(self._saved_["Limits"])
        created, broker = self._latest_["CreatedAt"], BrokerAPI(database=self._database_)
        with broker.client(self._settings_.account) as client: data = BrokerAPI.read(client, created - timedelta(days=1))
        symbols = {int(mandate.Security.Symbol): mandate.Ticker for mandate in self.mandates}
        lots = {mandate.Name: mandate.Security.Contract.LotSize for mandate in self.mandates}
        points = {mandate.Name: mandate.Security.Contract.PointSize for mandate in self.mandates}
        reconcile = ReconcileAPI(state=self._saved_, outbox=outbox, positions=data["Positions"], orders=data["Orders"], deals=data["Deals"], history=data["History"], symbols=symbols, lots=lots, points=points, label=self.label(), moment=utc_now())
        events = reconcile.events(created)
        if reconcile.Problems: self._halt_(" · ".join(reconcile.Problems))
        self._tapes_, self._fired_, self._crossings_, self._charged_swaps_ = {}, {}, 0, {row["PositionID"]: row.get("SwapPnL") for row in data["Positions"]}
        self._reached_, self._rolled_, self._horizon_ = created, created, utc_now() + timedelta(milliseconds=1)
        # A bar may have closed on another security in the very millisecond the run went down, so this tape starts there
        bars = [(self._closes_at_(security, moment), index, name, bar) for moment, security, index, name, bar in sorted(self._missed_, key=lambda item: (item[2], item[0]))]
        # The targets are looked for from the next millisecond on, since the strategy already answered the tick it went down on
        self._reached_ += timedelta(milliseconds=1)
        # The account's balance already includes the trades closed while down, which replay as updates, so they are taken out to avoid counting them twice
        if self.account is not None: self.account.Balance -= sum(event["Trade"]["NetPnL"] for event in events if event["Trade"] is not None)
        # Denials are replayed first; the rest is merged in time order and, at the same instant, the answers to what was being sent come before the bars and the bars before the other events
        queue = [(event["Time"], 0 if event["Deal"] < 0 else 2, event) for event in events if event["Update"] != "Denied"] + [(moment, 1, (moment, index, name, bar)) for moment, index, name, bar in bars if index < len(self.mandates)]
        self._briefs_ = {}
        for moment, index, place, bar in bars:
            if index == len(self.mandates): self._briefs_.setdefault(moment, []).append((place, bar))
        queue += [(moment, 1, MISSING) for moment in self._briefs_.keys() - {moment for moment, *_ in queue}]
        self._backlog_ = deque((created, event) for event in events if event["Update"] == "Denied")
        # The markets of one mandate that close together are handed over as one; each mandate is a group of its own, since its machines only see its own bars
        group = []
        for moment, kind, item in sorted(queue, key=lambda entry: (entry[0], entry[1])):
            if item is MISSING:
                group = []
                self._backlog_.append((moment, []))
                continue
            if kind == 1 and group and group[-1][:2] == item[:2]:
                group.append(item)
                continue
            group = [item] if kind == 1 else []
            self._backlog_.append((moment, group or item))
        self._restored_ = True
        self._log_.info(lambda: f"Recovery Operation: Restored · Down Since {created:%Y-%m-%d %H:%M:%S} · {len(events)} Broker Events · {len(bars)} Bars")
        self._notify_(Severity.Info, f"Recovering · down since {created:%Y-%m-%d %H:%M} UTC · {len(events)} broker events · {len(bars)} bars to replay")

    def _sender_(self, action: ActionAPI) -> MandateAPI:
        """Returns the mandate an action belongs to; the first one for an action that names none.

        Args:
            action: The action.
        """
        return self._mandate_at_(action) if action.Mandate or action.Security else self.mandates[0]

    def _intercept_(self, action: ActionAPI) -> None:
        """Keeps what the strategy wants while a replay is detached.

        Price targets are stored and trading actions are held back and denied as `Recovery`, so the strategy sees the refusal.

        Args:
            action: The action.
        """
        if action.ActionID in (ActionID.Complete, ActionID.Shutdown): return
        if action.ActionID.name.endswith("Target"):
            mandate, name = self._sender_(action).Name, action.ActionID.name
            record = self._targets_.setdefault(mandate, {})[name] = action.record()
            if self._target_price_(record) is None: self._fired_.pop((mandate, name), None)
            return
        if not self._trading_(action): return
        self._intercepted_.append(action)
        self._queue_(UpdateID.Denied, self._sender_(action).Index, (action.ActionID, "Recovery"), True, front=True)

    def _retarget_(self) -> list:
        """Rebuilds the price-target actions to arm again after a recovery."""
        return [ActionAPI.parse(record) for armed in self._targets_.values() for record in armed.values()]

    @staticmethod
    def _kind_(action: ActionAPI) -> tuple:
        """Returns what an action is about, so that a later one about the same replaces it.

        A security's market entries are all about the same whatever their direction: a strategy closes one before it opens the next, while sent together both would open.

        Args:
            action: The action.
        """
        name = "Entry" if action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition) else action.ActionID.name
        return name, getattr(action, "PositionID", None), getattr(action, "OrderID", None), action.Mandate, action.Security

    def _resume_(self) -> list:
        """Chooses which of the actions wanted while the run was down to send now.

        Only the latest of each kind is kept, in the order they were wanted. The catch-up policy decides: `Wait` sends the actions that still apply to an open
        position or order, `Act` sends the ones that open or increase too, and `Alert` sends none and warns. Price targets are always armed again.

        Returns:
            The actions.
        """
        policy, latest = CatchUp.parse(self._settings_.catch_up) or CatchUp.Wait, {}
        for action in self._intercepted_:
            kind = self._kind_(action)
            latest.pop(kind, None)
            latest[kind] = action
        actions, raising = [], self._raising_(latest.values())
        for action in latest.values():
            if any(action is each for each in raising):
                if policy is CatchUp.Act: actions.append(action)
                continue
            if policy is CatchUp.Alert: continue
            book = self._book_of_(action)
            if hasattr(action, "PositionID") and book.position(action.PositionID) is None: continue
            if hasattr(action, "OrderID") and book.order(action.OrderID) is None: continue
            actions.append(action)
        if policy is CatchUp.Alert and latest: self._notify_(Severity.Warning, f"{len(latest)} actions wanted while down were not sent (catch-up policy Alert)")
        return actions + self._retarget_()

    def _answer_(self, action: ActionAPI, reason: str) -> None:
        """Refuses an action that was already let through: queues a denial for its mandate and reports it.

        Args:
            action: The action.
            reason: Why.
        """
        self._queue_(UpdateID.Denied, self._sender_(action).Index, (action.ActionID, reason), False)
        self._warn_(action, reason)

    def _acting_(self) -> bool:
        """Tells whether what is let through will be sent: not while the run replays or recovers."""
        return super()._acting_() and not self._detached_ and not self._recovering_

    def _warn_(self, action: ActionAPI, reason: str) -> None:
        """Logs an order that a hard limit refused and notifies.

        Args:
            action: The action.
            reason: Why.
        """
        self._log_.warning(lambda: f"Deployment Limit: Refused ({action.ActionID.name}) · {reason}")
        self._notify_(Severity.Warning, f"Refused {action.ActionID.name} · {reason}")

    def _now_(self) -> datetime:
        """Returns the platform's time at the last batch, naive and in UTC; this computer's before the first."""
        return utc_now() if self._clock_ is None else self._clock_

    def _worth_(self, mandate: Union[MandateAPI, None] = None) -> float:
        """Returns the equity of the last batch, with the open results as the platform computes them, all at one moment.

        Args:
            mandate: The mandate whose own it is, as if it had the account alone; the account's when `None`.
        """
        if mandate is None: return (self.account.Balance or 0.0) + sum(self._results_.values())
        return mandate.Book.Balance + self._results_.get(mandate.Index, 0.0)

    def _blocked_(self, mandate: MandateAPI) -> Union[str, None]:
        """Tells why a mandate opens nothing at this moment: a person suspended it, which holds for the portfolio's orders too, or the snapshot cannot be saved; `None` when neither.

        Args:
            mandate: The mandate.
        """
        if mandate.Stopped: return f"Suspended · {mandate.Halt}"
        return "Snapshot Unsaved" if self._unsaved_ else None

    def _breached_(self, limit: LimitAPI, text: str) -> None:
        """Logs the loss limits that were just reached and notifies.

        Args:
            limit: The limits they belong to.
            text: Whose they are, which ones and at what equity.
        """
        super()._breached_(limit, text)
        self._notify_(Severity.Critical, f"Limit Reached · {text} · {'What Is Held Closes' if limit.Closing else 'Nothing New Opens'}")

    def _limited_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Passes the actions of a deployed run through what a person suspended, the snapshot's state and the hard limits.

        Nothing is checked while the run replays or recovers, since nothing is sent then.

        Args:
            actions: The actions.

        Returns:
            The actions that may go.
        """
        if self._task_ is None: return super()._limited_(actions)
        return self._enforce_(actions) if self._acting_() else actions

    def _judge_(self, engine: DispatcherAPI, actions: list[ActionAPI]) -> tuple[list[ActionAPI], list[ActionAPI]]:
        """Looks at what a person asks before it judges what was ordered, so a mandate just suspended opens nothing more.

        Args:
            engine: The dispatcher engine.
            actions: The actions the machines produced.
        """
        if self._task_ is not None and self._acting_(): self._refresh_()
        if self._limit_.News is not None and self._acting_(): self._look_again_()
        return super()._judge_(engine, actions)

    def _look_again_(self) -> None:
        """Reads the calendar again every fifteen minutes of the platform's time, since a release may move or be added; while it cannot be read, what was known stays."""
        now = self._now_()
        if self._looked_ is not None and now - self._looked_ < timedelta(minutes=15): return
        self._looked_ = now
        try: self._look_ahead_()
        except Exception as error: self._log_.warning(lambda error=error: f"Limit News: Not Refreshed · {error}")

    def _aiming_(self) -> bool:
        """Tells whether the run has anything for the cBot to look for between two events: a deployed one always, since a person may suspend a mandate whose orders wait."""
        return (self._limiting_ or self._task_ is not None) and self._acting_()

    def _look_(self, mandate: MandateAPI, now: datetime) -> Union[datetime, None]:
        """Returns when a mandate that holds something must be looked at again, since nothing else would look between two bars.

        With a news limit it is also when the calendar is next read, and while its orders wait the next minute, to read what a person asks.

        Args:
            mandate: The mandate.
            now: The moment, naive and in UTC.
        """
        moments = [super()._look_(mandate, now)]
        if self._limit_.News is not None and self._looked_ is not None: moments.append(self._looked_ + timedelta(minutes=15))
        # A whole minute, so the cBot is told anew once a minute at most
        if self._task_ is not None and (mandate.Book.BuyOrders or mandate.Book.SellOrders): moments.append(now.replace(second=0, microsecond=0) + timedelta(minutes=1))
        return min((moment for moment in moments if moment is not None), default=None)

    def _daily_bids_(self, ticker: str, edges: list[int]) -> Union[np.ndarray, None]:
        """Reads the last bid of each of some spans of a product; `None` while the database fails, which refuses what would open and ends nothing.

        Args:
            ticker: The product.
            edges: Where each span starts and, last, where the last one ends, in epoch milliseconds.
        """
        try: return super()._daily_bids_(ticker, edges)
        except Exception as error: self._log_.warning(lambda error=error: f"Limit VaR: Not Measured · {ticker} has no days · {error}")
        return None

    def _waited_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Returns what was wanted while the run was down and is still to be sent, once it is sent again.

        It gives way to what the strategy decided since, such as the same entry on the bar that closed at the restart.

        Args:
            actions: What is ordered now.
        """
        if not self._pending_ or not self._acting_(): return []
        decided = {self._kind_(action) for action in actions}
        waited, self._pending_ = [action for action in self._pending_ if self._kind_(action) not in decided], []
        return waited

    def _save_(self, actions: list) -> bool:
        """Saves the run's state and the actions about to be sent as a snapshot, before they are sent.

        The snapshot comes first so a restart knows what was sent. Open actions get a reference that identifies them to the
        reconciliation. Nothing is written when the state did not change and nothing is to be sent.

        Args:
            actions: The actions about to be sent.

        Returns:
            `False` when the snapshot could not be written, in which case new positions are stopped until it can.
        """
        if self._engine_.System.At.Name != "Execution": return True
        for action in actions:
            if action.ActionID.name.startswith("Open") and getattr(action, "Reference", MISSING) is None: action.Reference = uuid.uuid4().hex[:16]
            if action.ActionID.name.endswith("Target"): self._targets_.setdefault(self._sender_(action).Name, {})[action.ActionID.name] = action.record()
        # The layout is fixed once the machines exist, so it is computed once
        if self._layout_ is None: self._layout_, self._layouts_ = self.layout(), self.layouts()
        stopped = [mandate.Name for mandate in self.mandates if mandate.Stopped]
        # The snapshot is written before the actions go out, so a restart knows what was sent
        state = json.dumps({**self.capture(), "Targets": self._targets_, "Limits": self._limit_.memory(), "Layouts": self._layouts_, "Stopped": stopped}, default=self._jsonable_, separators=(",", ":"))
        outbox = [{**action.record(), "Mandate": self._sender_(action).Name} for action in actions if self._trading_(action)]
        # An unchanged state with nothing to send needs no new snapshot
        if state == self._written_ and not outbox: return True
        try:
            SnapshotAPI(Task=self._deployment_, Sequence=self._sequence_ + 1, Run=self._run_.name if self._run_ is not None else self._iid_, CreatedAt=utc_now(), Layout=self._layout_, State=state, Actions=json.dumps(outbox, default=self._jsonable_, separators=(",", ":")) if outbox else None, db=self._db_).save(by="Deployment")
        except Exception as error:
            if not self._unsaved_: self._notify_(Severity.Warning, f"Snapshot not saved · new positions stopped · {error}")
            self._log_.warning(lambda error=error: f"Snapshot Operation: Failed · {error}")
            self._unsaved_ = True
            return False
        self._sequence_ += 1
        self._written_ = state
        # New positions stay refused while the snapshot cannot be written, so none exists that a restart could not recover
        if self._unsaved_: self._notify_(Severity.Info, "Snapshot saved again · new positions allowed")
        self._unsaved_ = False
        return True

    def _process_actions_(self, actions: list[ActionAPI], terminated: bool = False) -> None:
        """Sends the strategy's actions, after what a deployed run owes them.

        While replaying, the actions of a detached update are kept. What a refusal decided here is answered with leaves together with the actions that
        were let through, since once they are sent only the cBot's next event can carry more. In execution a deployed run recovers once, and saves a
        snapshot before sending anything.

        Args:
            actions: The actions.
            terminated: Whether the strategy has terminated.
        """
        if self._detached_:
            for action in self._offset_(actions): self._intercept_(action)
            return
        self._outgoing_ += actions
        if self._uids_ and not terminated: return
        actions, self._outgoing_ = self._outgoing_, []
        if self._task_ is not None:
            if self._recovering_:
                self._recover_()
                actions = self._begin_(actions)
            elif self._engine_.System.At.Name == "Execution":
                if not self._announced_:
                    self._announced_ = True
                    self._notify_(Severity.Info, "Started")
                if not self._save_(actions):
                    raising = self._raising_(actions)
                    for action in raising: self._answer_(action, "Snapshot Unsaved")
                    # The refusals are told before anything the broker still has to answer
                    for action in reversed(raising) if self._decisions_ is not None else ():
                        self._note_([action])
                        self._decisions_.send(action, self._mandate_at_(action).Index, True)
                    actions = [action for action in actions if not any(action is each for each in raising)]
                    if raising and not terminated:
                        self._outgoing_ = actions
                        return
        super()._process_actions_(actions, terminated)

    def system_management(self) -> MachineAPI:
        """Builds the system machine: the handshake, the warmup, the execution and the report.

        Returns:
            The machine.
        """
        system_engine = MachineAPI(Name="System Management", Events=len(UpdateID))

        initialization = system_engine.state(name="Initialization")
        execution = system_engine.state(name="Execution")
        termination = system_engine.state(name="Termination", end=True)

        def init(update: InitUpdateAPI):
            """Answers the handshake with the run's label and mandates and the streams each strategy subscribes to."""
            self._transport_.watchdog(update.ProcessID)
            self._log_.debug(lambda: f"Handshake Operation: Exchanged PIDs (peer {update.ProcessID} · self {os.getpid()})")
            # The long read comes before the cBot opens the markets, since ticks that come while it waits are lost
            if self._taped_:
                try: self._load_feeds_()
                except Exception:
                    self._refuse_()
                    raise
            actions = [InitActionAPI(ProcessID=os.getpid(), Label=self.label(), Mandates=self._roster_(), Spread=self._limits_.get("Spread"), Age=self._limits_.get("Age"))]
            for mandate in self.mandates:
                subscribed = int(mandate.Strategy.Subscription)
                unsubscribed = int(Stream.All) & ~subscribed
                if subscribed: actions.append(SubscribeActionAPI(Streams=subscribed, Mandate=mandate.Name, Security=mandate.Ticker))
                if unsubscribed: actions.append(UnsubscribeActionAPI(Streams=unsubscribed, Mandate=mandate.Name, Security=mandate.Ticker))
            return actions

        def ready(update: SecurityUpdateAPI):
            """Asks to start executing once the last security is known, when the history was read from the stored ticks; otherwise the bars have to come first."""
            if not self._taped_: return
            if self._mandate_ in self._quotes_: self._live_rates_[self.security.Ticker.UID] = self._rates_of_(self._quotes_[self._mandate_])
            if self._mandate_ == len(self.mandates) - 1: return [ExecutionActionAPI()]

        def warmup(update: BarUpdateAPI):
            """Collects the bars that stream before execution and pairs them with the stored history.

            Bars of coarser markets are buffered and the stored history is read once per mandate. The run starts executing once every mandate has
            enough bars.
            """
            state, security = self._warmups_[self._mandate_], self.security
            timeframe = self._timeframes_.get(update.Market.Name)
            # Bars of coarser markets that stream during warmup are buffered and spliced onto the stored history afterwards
            if timeframe is not None and timeframe.UID != self._timeframe_.UID:
                state.Buffers.setdefault(update.Market.Name, []).append(update.Bar)
                return
            if not state.Frames and self._db_ is not None and security is not None and security.UID is not None:
                for name, timeframe in self._timeframes_.items():
                    if timeframe.UID == self._timeframe_.UID: continue
                    window = max(self._indicator_window_(timeframe.UID), self._reread_(self._names_[self._mandate_]))
                    state.Frames[name] = MarketAPI.pull_bars(self._db_, security.UID, timeframe.UID, stop=update.Bar.Timestamp.DateTime, limit=window + self._behind_(update.Bar.Timestamp.DateTime, timeframe)) if window > 0 else pl.DataFrame()
            if state.Window is None:
                state.Window = max(self._indicator_window_(), self._reread_(self._names_[self._mandate_]))
                state.Behind = self._behind_(update.Bar.Timestamp.DateTime, self._timeframe_)
                if state.Window > 0 and self._db_ is not None and security is not None and security.UID is not None:
                    state.Frame = MarketAPI.pull_bars(self._db_, security.UID, self._timeframe_.UID, stop=update.Bar.Timestamp.DateTime, limit=state.Window + state.Behind)
                    state.Stamps = state.Frame[str(BarAPI.ID.Timestamp)].to_list() if state.Frame.height else []
                self._log_.debug(lambda: f"Phase Warmup: Started · Window {state.Window} · Database {len(state.Stamps)} Bars{self._mandate_note_()}")
            state.Bars.append(update.Bar)
            if len(state.Bars) == 1:
                state.Database = state.Window if self._warmup_database_clean_(state) else 0
                if state.Stamps and not state.Database:
                    self._log_.debug(lambda: f"Phase Warmup: Database Evicted · {len(state.Stamps)} Bars Discontinuous{self._mandate_note_()}")
            if not state.Ready and state.Database + len(state.Bars) >= state.Window:
                state.Ready = True
                if all(each.Ready for each in self._warmups_): return [ExecutionActionAPI()]

        def execute(update: CompleteUpdateAPI):
            """Initializes every mandate's markets from the stored history and the bars streamed, then starts executing.

            The bars missed since a snapshot are split off to replay, and a restored run recovers on its first execution update.
            """
            self._log_.info(lambda: f"Phase Warmup: Completed · {self._metrics_['Ticks']} Ticks · {self._metrics_['Bars']} Bars")
            self._initial_account_ = update.Book.Account
            for index in reversed(range(max(len(self.mandates), 1))):
                self._enter_(index)
                state = self._warmups_[index]
                updates, stamps = len(state.Bars), [bar.Timestamp.DateTime for bar in state.Bars]
                # A run that starts from the stored ticks streams no bar before it executes, so its history tells where it starts
                if self._taped_: stamps = next(state.Frames[name] for name, each in self._timeframes_.items() if each is self._finest_(self.mandates[index], self._timeframes_))[str(BarAPI.ID.Timestamp)].to_list()
                first, last = (stamps[0], stamps[-1]) if stamps else (None, None)
                self._log_.debug(lambda state=state, updates=updates: f"Phase Warmup: Window {state.Window} · Database {state.Database} Bars · Updates {updates} Bars{self._mandate_note_()}")
                self._log_.debug(lambda first=first: f"Phase Warmup: First Bar {first}{self._mandate_note_()}")
                self._log_.debug(lambda last=last: f"Phase Warmup: Last Bar {last}{self._mandate_note_()}")
                warmups = {}
                if state.Bars:
                    stream = pl.DataFrame([b.dict(flatten=True) for b in state.Bars], strict=False)
                    combined = stream
                    if state.Database and state.Frame is not None and state.Frame.height:
                        combined = pl.concat([state.Frame, stream], how="diagonal_relaxed").select(stream.columns).tail(state.Window + 1 + state.Behind)
                    warmups.update({name: combined for name, timeframe in self._timeframes_.items() if timeframe.UID == self._timeframe_.UID})
                for name, frame in state.Frames.items():
                    streamed = state.Buffers.get(name, [])
                    stream = pl.DataFrame([b.dict(flatten=True) for b in streamed], strict=False) if streamed else None
                    warmups[name] = self._splice_(frame, stream)
                if state.Bars:
                    self._live_rates_[self.security.Ticker.UID] = self._rates_of_(state.Bars[-1].ClosePoint.BidTick)
                if self._saved_ is not None: warmups = self._split_(index, warmups)
                self._initialize_(warmups)
                state.Buffers.clear()
                state.Bars.clear()
            if self.portfolio is not None: self._warm_portfolio_()
            self._transition_(self._initialization_timer_, "Initialization", self._execution_timer_)
            if self._saved_ is not None: self._recovering_ = True

        def update(update: BarUpdateAPI):
            """Appends a closed bar to its market and tracks the range of bars executed, by the finest ones the mandate hears."""
            timeframe = self._timeframes_.get(update.Market.Name)
            if timeframe is None or timeframe.UID == self._finest_(self.mandates[self._mandate_], self._timeframes_).UID:
                if self._start_timestamp_ is None: self._start_timestamp_ = update.Bar.Timestamp.DateTime
                self._stop_timestamp_ = update.Bar.Timestamp.DateTime
            update.Market.update_data(update.Bar)

        def report(update: CompleteUpdateAPI):
            """Reports the run's results when the strategy shuts down."""
            self._transition_(self._execution_timer_, "Execution", self._finalization_timer_)
            self._log_.debug(lambda: f"Phase Execution: First Bar {self._start_timestamp_}")
            self._log_.debug(lambda: f"Phase Execution: Last Bar {self._stop_timestamp_}")
            if self._clock_ is not None: self._log_.debug(lambda: f"Phase Execution: Last Batch {self._clock_.isoformat(sep=' ', timespec='milliseconds')}")
            account = self._initial_account_ if self._initial_account_ is not None else update.Book.Account
            start = (self._start_timestamp_ if self._start_timestamp_ is not None else utc_now()).date()
            stop = (self._stop_timestamp_ if self._stop_timestamp_ is not None else utc_now()).date()
            self._report_(update.Book, account, start, stop)

        initialization.on(event=UpdateID.Init, action=init, reason="Handshake Initialized")
        initialization.on(event=UpdateID.Security, action=ready)
        initialization.on(event=UpdateID.BarClosed, action=warmup)
        initialization.on(event=UpdateID.Execution, action=execute, to=execution, reason="Market Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.BarClosed, action=update)
        execution.on(event=UpdateID.Shutdown, action=report, to=termination, reason="Safely Terminated")

        return system_engine

    @timer
    def run(self) -> None:
        """Runs the strategy until the cBot stops, ending quietly when the peer exits."""
        try:
            self.deploy()
        except PeerExit:
            self._log_.info(lambda: "Shutdown Operation: Peer Stopped · Draining and Terminating")