"""The offline engine: `BacktestingAPI` replays a strategy over stored ticks and computes its own fills, fees, swaps, margin and stop-outs, and `DatasetAPI` holds the data of one run, all read from one tape.

`Optimization` and `Learning` build on it by running many backtests over walk-forward folds.
"""
from __future__ import annotations

import math
import threading
import contextlib

from copy import copy
from pathlib import Path
from itertools import count, groupby
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Union, Iterator, TYPE_CHECKING

from Library.Database.Database import DatabaseAPI
from Library.Database.Dataframe import np, pl
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Engine import MachineAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Model.Split import SplitAPI
from Library.Statistic.Composition import analysis, searchspace
from Library.Statistic.Label import (
    NET_TOTAL_AGGREGATED,
    STATISTICS_METRICS_LABEL
)
from Library.Market.Bar import BarAPI
from Library.Market.Bars import BarsAPI
from Library.Market.Clock import ClockAPI
from Library.Market.Cursor import CursorAPI
from Library.Market.Point import PointAPI
from Library.Market.Price import Direction, PriceAPI
from Library.Market.Tape import ShareAPI, TapeAPI
from Library.Market.Tick import TickAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Book.Account import AccountAPI, AccountType, Environment, MarginMode, StopOutMode
from Library.Book.Order import OrderAPI, OrderStatus, OrderType, TimeInForce
from Library.Book.PnL import PnLAPI
from Library.Book.Position import PositionAPI, PositionType
from Library.Book.Trade import TradeAPI
from Library.Protocol.Action import ActionAPI, ActionID, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID, BarUpdateAPI, CompleteUpdateAPI, InitUpdateAPI
from Library.Universe.Contract import CommissionType, SlippageType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime, parse_datetime
from Library.Utility.Math import EPSILON, equals, quantize, truncate
from Library.Utility.Memory import memory_to_string
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Profiler import Timer, timer
from Library.Utility.Typing import MISSING, Missing
from Library.System.Cost import CommissionAPI, SlippageAPI, SpreadAPI, SwapAPI
from Library.System.Selection import ElectionMode, FitnessType, SelectionMode
from Library.System.System import SystemAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter
    from Library.Strategy.Strategy import StrategyAPI
    from Library.System.Mandate import MandateAPI
    from Library.System.Dispatcher import DispatcherAPI

@dataclass(frozen=True, slots=True)
class DatasetAPI:
    """Everything one run reads from the database: the bars, the tape and the rates that convert P&L.

    `WarmupBars` and `MarketBars` hold, by timeframe, the bars known when the walk starts and those that follow; those of a product that is
    only read go by its ticker and the timeframe. `Clock` tells when each is known, and `ExecutionBars` are the steps walked between its moments: the run's own bars unless another market adds a moment.
    `Ticks` is the tape walked, `Conversions` the base, quote and minimum-commission rate sources, `Points` the points of a finer
    resolution, and `IndicatorResults` the values of the indicators by timeframe and settings, filled as runs ask for them.
    """

    WarmupBars: dict
    MarketBars: dict
    ExecutionBars: BarsAPI
    Clock: ClockAPI
    Ticks: TapeAPI
    Conversions: tuple
    Points: Union[TapeAPI, None] = None
    IndicatorResults: dict = field(default_factory=dict)

class BacktestingAPI(SystemAPI):
    """The offline engine, a sibling of `RealtimeAPI` under `SystemAPI` with no reference between them.

    It walks each executed bar through the tick filter (`--resolution`), fills orders at the prices cTrader would, charges
    commission and swap, tracks margin and stops positions out. Several securities run as one executor each on a merged clock.
    The dataset is memoized per run key and the tape per key without the warmup window, so the runs of an optimization
    share their reads.
    """

    _PRELOAD_CACHE_: dict = {}
    _PRELOAD_LOCK_ = threading.Lock()
    _TAPE_CACHE_: dict = {}
    _TAPE_LOCK_ = threading.Lock()
    _WATCH_CACHE_: dict = {}
    _WATCH_LOCK_ = threading.Lock()
    _BIDS_CACHE_: dict = {}
    _BIDS_LOCK_ = threading.Lock()

    _db_: DatabaseAPI
    _feed_: Iterator
    _resolution_: TimeframeAPI
    _dataset_: DatasetAPI
    _uid_queue_: deque
    _arg_queue_: deque
    _bar_: BarAPI
    _walked_: BarAPI
    _quote_: Union[TickAPI, tuple[BarAPI, str], None]

    def __init__(self,
                 strategy: Union[type[StrategyAPI], list],
                 security: Union[SecurityAPI, list],
                 timeframe: Union[TimeframeAPI, list],
                 resolution: Union[str, TimeframeAPI, Missing, None],
                 parameters: Parameter,
                 start: Union[str, date, datetime],
                 stop: Union[str, date, datetime],
                 account: tuple[str, float, float],
                 spread: Union[tuple[SpreadType, Union[float, Missing, None]], SpreadAPI],
                 commission: Union[tuple[CommissionType, Union[float, Missing, None]], CommissionAPI],
                 swap: Union[tuple[SwapType, Union[float, Missing, None], Union[float, Missing, None]], SwapAPI],
                 slippage: Union[tuple[SlippageType, Union[float, Missing, None]], SlippageAPI, Missing] = MISSING,
                 delay: int = 0,
                 risk_free: float = 0.0,
                 benchmark: Union[str, list, None] = None,
                 report: bool = True,
                 export: bool = True,
                 plot: bool = False,
                 run: Union[str, Path, None] = None,
                 description: Union[str, None] = None,
                 dataset: Union[DatasetAPI, None] = None,
                 readers: int = 32,
                 shelf: Union[dict, Missing] = MISSING,
                 history: Union[dict, Missing] = MISSING,
                 spans: Union[dict, Missing] = MISSING,
                 revival: int = 0,
                 limits: Union[dict, None] = None,
                 names: Union[list, Missing] = MISSING,
                 portfolio: Union[Parameter, None, Missing] = MISSING,
                 mandate_limits: Union[dict, list, Missing] = MISSING,
                 weights: Union[float, list, Missing] = MISSING) -> None:
        """Reads the run's settings and starts empty.

        Args:
            strategy: The strategy class, or one for each mandate.
            security: The traded security, or the list of them for a run of several mandates.
            timeframe: The timeframe, or one for each mandate; the run steps on the finest.
            resolution: The source of the walk: a timeframe, its UID, `Auto` (the default when missing) or a tick resolution.
            parameters: The resolved parameters.
            start: The first day.
            stop: The last day, taken to its end.
            account: The asset, the starting balance and the leverage, then optionally the bridge asset, the account type, its digits, the stop-out level, the margin mode, the stop-out mode and the margin-call levels.
            spread: The spread type, its value and optionally a seed for the `Random` type, or a model of its own.
            commission: The commission type and its value, or a model.
            swap: The swap type and the long and short values, or a model.
            slippage: The slippage type, its value and optionally a seed for the `Random` type, or a model; none when missing.
            delay: The milliseconds between sending what trades and its taking effect, and between the tick that reaches a stop, a target or a waiting order and its fill. What is sent meanwhile waits for it, as one connection serves them all.
            risk_free: The annual risk-free rate the ratios use.
            benchmark: The benchmark securities of the report.
            report: Whether to print the report.
            export: Whether to export the tables.
            plot: Whether to plot the run.
            run: The run folder.
            description: The run's description.
            dataset: A dataset to use in place of reading one.
            readers: The most connections and threads the tape's reads use.
            shelf: The shared tapes by security, as the parent of a worker published them.
            history: The shared warmup history by start, as the parent published it.
            spans: The shared execution bars by `(start, stop)`, as the parent published them.
            revival: Crashes the strategy every this many cycles and restores it from its saved state; 0 disables it.
            limits: The hard limits given beside the parameters, which win over those of the `LimitManagement` section.
            names: The name of each mandate, by which several may trade one security; without them each is named after its security.
            portfolio: The section that names the run's portfolio and its settings; the first mandate's `PortfolioManagement` when missing.
            mandate_limits: The hard limits of each mandate over its own book, checked after those of the account; none when missing.
            weights: The weight each mandate starts with; one when missing.
        """
        super().__init__(strategy=strategy, security=security, timeframe=timeframe, parameters=parameters, risk_free=risk_free, benchmark=benchmark, report=report, export=export, plot=plot, run=run, description=description, revival=revival, limits=limits, names=names, portfolio=portfolio, mandate_limits=mandate_limits, weights=weights)
        self._injected_: Union[DatasetAPI, None] = dataset
        self._readers_: int = max(1, readers)
        self._shelf_: dict = shelf if shelf is not MISSING else {}
        self._history_: dict = history if history is not MISSING else {}
        self._spans_: dict = spans if spans is not MISSING else {}
        self._shared_: Union[ShareAPI, None] = None
        self._folded_: list = []
        self._journal_: list = []

        self._start_: datetime = parse_datetime(start, end_of_day=False)
        self._stop_: datetime = parse_datetime(stop, end_of_day=True)

        self._account_asset_, self._account_balance_, self._account_leverage_, *rest = account
        self._bridge_: Union[str, Missing] = rest[0] if rest and rest[0] else MISSING
        self._account_type_: Union[AccountType, Missing] = AccountType.parse(rest[1]) if len(rest) > 1 and rest[1] else MISSING
        self._account_digits_: Union[int, Missing] = rest[2] if len(rest) > 2 and rest[2] is not None and rest[2] is not MISSING else MISSING
        self._account_stop_out_: float = rest[3] if len(rest) > 3 and rest[3] is not None and rest[3] is not MISSING else 50.0
        self._account_margin_: MarginMode = MarginMode.parse(rest[4]) if len(rest) > 4 and rest[4] else MarginMode.Max
        self._stop_out_mode_: StopOutMode = StopOutMode.parse(rest[5]) if len(rest) > 5 and rest[5] else StopOutMode.Fair
        self._margin_calls_: tuple = tuple(sorted((float(level) for level in rest[6]), reverse=True)) if len(rest) > 6 and rest[6] else ()
        self._armed_: list = list(self._margin_calls_)
        self._spread_cost_: SpreadAPI = spread if isinstance(spread, SpreadAPI) else SpreadAPI(*spread)
        self._commission_cost_: CommissionAPI = commission if isinstance(commission, CommissionAPI) else CommissionAPI(*commission)
        self._swap_cost_: SwapAPI = swap if isinstance(swap, SwapAPI) else SwapAPI(*swap)
        self._slippage_cost_: SlippageAPI = slippage if isinstance(slippage, SlippageAPI) else SlippageAPI(*(slippage or ()))
        self._delay_: int = delay
        self._modeled_: bool = not self._slippage_cost_.Off or delay > 0
        self._busy_: list[int] = [0]
        self._entered_: list[int] = [0]
        self._asked_: Union[TickAPI, None] = None
        self._former_: dict = {}

        self._resolution_arg_: Union[str, TimeframeAPI, Missing, None] = resolution
        self._auto_: bool = False
        self._descended_: int = 0
        self._skipped_: int = 0
        self._ticking_: bool = False
        self._openings_: deque = deque()
        self._built_: tuple = (None, None)
        self._arm_version_: int = 0

        self._stack_: Union[contextlib.ExitStack, None] = None
        self._contract_: Any = None
        self._base_asset_: Union[str, None] = None
        self._quote_asset_: Union[str, None] = None
        self._needs_conversion_: bool = False
        self._digits_: int = 5

        self._windows_: dict[str, int] = {}
        self._behind_: list = []
        self._rolls_: tuple = (np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64))
        self._roll_index_: int = 0
        self._roll_rates_: np.ndarray = np.empty(0)
        self._mark_: int = 0
        self._segmented_: bool = False
        self._walking_: bool = False

        self._tag_: Union[int, None] = None
        self._executors_: list[BacktestingAPI] = []
        self._running_: int = 0
        self._resend_: dict[int, int] = {}
        self._siblings_: list[BacktestingAPI] = []
        self._foreign_: list[BacktestingAPI] = []
        self._watchers_: list[BacktestingAPI] = []
        self._agenda_: deque = deque()
        self._summoned_: int = 0
        self._pids_: count = count(start=-1, step=-1)
        self._tids_: count = count(start=-1, step=-1)
        self._positions_: dict[int, PositionAPI] = {}
        self._orders_: dict[int, OrderAPI] = {}
        self._relative_: dict[int, set[str]] = {}
        self._trailing_: dict[int, float] = {}
        self._oids_: count = count(start=-1, step=-1)
        self._held_: float = 0.0
        self._sides_: dict[Direction, float] = {}
        self._stale_: bool = False
        self._passed_: int = 0
        self._place_: int = 0
        self._ends_: int = 0
        self._bound_: Union[tuple, None] = None
        self._priced_: dict[int, float] = {}
        self._ask_above_: Union[float, None] = None
        self._ask_below_: Union[float, None] = None
        self._bid_above_: Union[float, None] = None
        self._bid_below_: Union[float, None] = None
        self._equity_below_: dict[bool, tuple[float, Union[int, None]]] = {}
        self._quote_ = self._raw_ = None

        self._preload_seconds_: float = 0.0

    @property
    def _tick_(self) -> Union[TickAPI, None]:
        """The tick that prices an action taken now; after a bar's close it is built when first read, since most bars act on nothing."""
        if isinstance(self._quote_, tuple):
            bar, point = self._quote_
            # Unlike the walked ticks, a bar's own one still shows the tape's spread
            self._quote_ = self._raw_ = getattr(bar, point).BidTick
        return self._quote_
    @_tick_.setter
    def _tick_(self, tick: Union[TickAPI, None]) -> None:
        """Sets the tick.

        Args:
            tick: The tick, or `None` before the first.
        """
        self._quote_ = tick

    def _connect_(self) -> None:
        """Prepares the run: opens the database, builds the account, loads the data and creates the feed.

        The account type defaults to what the strategy's position mode needs, and the run is refused before any tape is read when
        the mode cannot run on it. A failure closes the database before it propagates.

        Raises:
            ValueError: If the resolution is coarser than the execution timeframe, cuts bricks or leaves out ticks a machine waits for, or the account digits are neither given nor stored.
        """
        # A run that fans out publishes its tapes first, so the parent holds no private copy and workers attach to the shared ones
        if self._spawns_():
            # The markets of the strategy and of the portfolio say which tapes those are
            self._assemble_()
            self._shelve_()
        if self._stack_ is None:
            self._stack_ = contextlib.ExitStack()
            self._stack_.__enter__()
            self._db_ = self._stack_.enter_context(PostgresDatabaseAPI(database="Quant"))
        try:
            self._assemble_()
            if self._account_type_ is MISSING: self._account_type_ = self._position_mode_().account()
            self._admit_(self._account_type_)
            self._netting_ = self._account_type_ == AccountType.Netted
            if not self._several_: self._ready_()
            if isinstance(self._resolution_arg_, TimeframeAPI): self._resolution_ = self._resolution_arg_
            else:
                uid = self._resolution_arg_ if isinstance(self._resolution_arg_, str) and self._resolution_arg_ else "Auto"
                self._auto_ = uid == "Auto"
                self._resolution_ = TimeframeAPI(UID="T1" if self._auto_ else uid, db=self._db_)
            if self._resolution_ > self._timeframe_:
                raise ValueError(f"Resolution {self._resolution_.UID}: Failed · Due to source coarser than execution timeframe {self._timeframe_.UID}")
            waiting = [] if self._walks_ticks_() else [machine for mandate in self.mandates for machine in self._waiting_(UpdateID.Tick, mandate.Strategy)]
            if waiting: raise ValueError(f"Resolution {self._resolution_.UID}: Refused · {self._listed_(machine.Name for machine in waiting)} waits for every tick · Use Auto or T1")
            if self._delay_ < 0: raise ValueError(f"Delay {self._delay_} Milliseconds: Refused · Nothing arrives before it is sent")
            if self._delay_ and not self._walks_ticks_(): raise ValueError(f"Delay {self._delay_} Milliseconds: Refused · Resolution {self._resolution_.UID} skips ticks · Use Auto or T1")
            if self._finer_() and self._resolution_.IsRenko: raise ValueError(f"Resolution {self._resolution_.UID}: Failed · Due to brick prices being levels nothing traded at")
            if self._account_digits_ is MISSING: self._account_digits_ = self._stored_digits_()
            self.account = self._build_account_()
            self._annotate_(Currency=self.account.Asset, AccountType=self.account.AccountType.name, AssetDigits=self.account.AssetDigits, Leverage=self.account.Leverage, StopOut=self.account.MarginStopLevel, MarginMode=self.account.MarginMode.name, StopOutMode=self._stop_out_mode_.name, MarginCall=list(self._margin_calls_))
            self._pids_, self._tids_, self._oids_ = count(start=-1, step=-1), count(start=-1, step=-1), count(start=-1, step=-1)
            self._uid_queue_ = deque()
            self._arg_queue_ = deque()
            self._executors_, self._watchers_, tapes = [], self._build_watchers_(self._db_), {}
            if self._several_:
                self._executors_ = [self._executor_(mandate) for mandate in self.mandates]
                tapes = self._gather_()
                for executor in self._executors_:
                    executor._shelf_ = tapes
                    executor._preload_()
                    # What a mandate walks is in its dataset, so the rest of the tapes can go
                    executor._shelf_ = {}
                    executor._reset_()
            else: self._preload_()
            self._agenda_, self._summoned_ = self._oversee_(tapes), 0
            # Mandates share one list of armed margin-call levels, so a level fired by one mandate is not fired again by another
            for executor in self._executors_: executor._siblings_, executor._armed_, executor._busy_, executor._entered_ = self._executors_, self._executors_[0]._armed_, self._executors_[0]._busy_, self._executors_[0]._entered_
        except Exception:
            self._hangup_()
            raise
        if not self._several_: self._reset_()
        self._feed_ = self._merge_() if self._several_ or self._dataset_.Clock.Read or self._agenda_ else self._generate_()
        super()._connect_()

    def _ready_(self) -> None:
        """Reads the traded security's contract and derives what a run needs from it.

        That is the digits, the base and quote assets, whether P&L needs a conversion, the indicators' warmup window and the swap
        roll schedule.
        """
        self._contract_ = self._security_.Contract
        self._record_contract_()
        self._digits_ = int(self._contract_.Digits) if getattr(self._contract_, "Digits", None) else 5
        ticker = self._security_.Ticker
        self._base_asset_ = ticker.BaseAsset if ticker else None
        self._quote_asset_ = ticker.QuoteAsset if ticker else None
        self._needs_conversion_ = self._account_asset_ not in (self._base_asset_, self._quote_asset_)
        self._foreign_ = self._loaders_(self._db_)
        for engine in (self, *self._foreign_): engine._windows_ = {timeframe: engine._indicator_window_(timeframe) for timeframe in engine._clocks_()}
        self._rolls_ = self._schedule_()

    def _reset_(self) -> None:
        """Returns the run's state to its beginning, so the same engine can replay a window again.

        Clears the positions, orders, margin, armed levels and the walk's cursors, and lists what the machines wait for besides closed bars.
        """
        self._quote_ = None
        self._descended_, self._skipped_ = 0, 0
        self._earned_ = 0.0
        self._ticking_, self._openings_ = bool(self._waiting_(UpdateID.Tick)), self._listed_openings_()
        self._built_ = None, None
        self._positions_ = {}
        self._orders_ = {}
        self._relative_ = {}
        self._trailing_ = {}
        self._held_ = 0.0
        self._sides_ = {}
        self._priced_ = {}
        self._armed_ = list(self._margin_calls_)
        self._lots_ = {}
        self._former_, self._busy_, self._entered_, self._asked_ = {}, [0], [0], None
        self._ask_above_ = None
        self._ask_below_ = None
        self._bid_above_ = None
        self._bid_below_ = None
        self._equity_below_ = {}
        self._arm_version_ += 1
        self._roll_index_, self._mark_, self._segmented_, self._walking_ = 0, 0, False, False
        self._roll_rates_ = TapeAPI.rates(self._rolls_[0], self._dataset_.Conversions[1])[1] if self._dataset_.Conversions else np.ones(self._rolls_[0].size)

    def _executor_(self, mandate: MandateAPI) -> BacktestingAPI:
        """Builds the executor of one mandate of a run of several securities.

        The executor is a shallow copy of the system that shares its account, queues and counters and carries its own security,
        strategy, book and data.

        Args:
            mandate: The mandate.

        Returns:
            The executor, which still has to load its data.
        """
        executor = object.__new__(BacktestingAPI)
        # A shallow copy shares the account, the queues and the counters, so every mandate draws from one clock and one set of identifiers
        executor.__dict__.update(self.__dict__)
        executor._tag_, executor._mandate_, executor._contract_snapshot_ = mandate.Index, mandate.Index, None
        executor._security_ = executor.security = mandate.Security
        executor.strategy, executor.markets, executor.indicators, executor.market, executor.indicator, executor.book = mandate.Strategy, mandate.Markets, mandate.Indicators, mandate.Market, mandate.Indicator, mandate.Book
        executor._markets_, executor._timeframes_, executor._settling_, executor._deciding_ = self._declared_[mandate.Index]
        executor._ready_()
        return executor

    def _loaders_(self, db: PostgresDatabaseAPI) -> list[BacktestingAPI]:
        """Builds an engine for each product the mandate only reads, which does no more than load it: a copy that has that product for its own.

        Args:
            db: The database.

        Raises:
            ValueError: If the provider has no such product.
        """
        reads = self._reads_(self._markets_)
        return [self._loader_(db, ticker, [market for market in self._markets_ if reads.get(market.Name) == ticker], self._timeframes_) for ticker in dict.fromkeys(reads.values())]

    def _loader_(self, db: PostgresDatabaseAPI, ticker: str, markets: list, timeframes: dict) -> BacktestingAPI:
        """Builds an engine that does no more than load the bars of a product: a copy that has that product for its own.

        Args:
            db: The database.
            ticker: The product.
            markets: The markets read of it.
            timeframes: The timeframe of each market by name, those of other products included.

        Raises:
            ValueError: If the provider has no such product.
        """
        security = next((each for each in self._securities_ if self._ticker_(each) == ticker), None)
        if security is None:
            try: security = SecurityAPI(Provider=self._security_.Provider, Ticker=ticker, db=db, autoload=True)
            except ValueError: security = None
            if security is None or security.UID is None: raise ValueError(f"Market {markets[0].Name}: Refused · {ticker} is not a product of {self._security_.Provider.Name}")
        engine = object.__new__(BacktestingAPI)
        engine.__dict__.update(self.__dict__)
        engine._security_, engine._contract_, engine._foreign_ = security, security.Contract, []
        engine._base_asset_, engine._quote_asset_ = security.Ticker.BaseAsset, security.Ticker.QuoteAsset
        engine._markets_ = tuple(replace(market, Securities=()) for market in markets)
        engine._timeframes_ = {market.Name: timeframes[market.Name] for market in markets}
        # The timeframe of the run and that of the mandate say how the traded product is walked, and this one is not
        engine._timeframe_ = min(engine._timeframes_.values())
        engine._mandate_timeframes_ = (engine._timeframe_,) * len(self._mandate_timeframes_)
        # The bars and the warmup that workers share are those of the product they trade
        engine._spans_, engine._history_ = {}, {}
        return engine

    def _build_watchers_(self, db: PostgresDatabaseAPI) -> list[BacktestingAPI]:
        """Builds an engine for each product the portfolio reads on markets of its own, which does no more than load it.

        Args:
            db: The database.

        Raises:
            ValueError: If the provider has no such product.
        """
        watchers = []
        for ticker, product in self.portfolio.Products.items():
            engine = self._loader_(db, ticker, [self.portfolio.Markets[name] for name in product.Markets], product.Timeframes)
            product.Security, engine.markets, engine.indicators = engine._security_, product.Markets, product.Indicators
            engine._windows_ = {timeframe: engine._indicator_window_(timeframe) for timeframe in engine._clocks_()}
            watchers.append(engine)
        return watchers

    def _observe_(self) -> list[tuple]:
        """Loads the bars of the markets of a watcher.

        Returns:
            Each market's name, its warmup, the bars that close during the run, when each becomes known and the indicator values computed so far.
        """
        tape = self._bounded_(self._db_, self._start_, self._stop_, self._shelf_.get(self._security_.UID, MISSING))
        if not tape.Stamps.size: self._log_.warning(lambda: f"Phase Preload: Short · {self._ticker_(self._security_)} has no Ticks to read · Portfolio")
        frames, sources, histories, observed = self._frames_(tape), self._sources_(tape), {}, []
        for name, timeframe in self._timeframes_.items():
            table, moments = BarsAPI.cut(tape, frames[timeframe.UID], self._security_, timeframe, *sources[:2]), ClockAPI.completed(tape, frames[timeframe.UID])
            known = int(np.searchsorted(moments, datetime_to_epoch(self._start_), side="right"))
            observed.append((name, self._load_warmup_(timeframe, table.slice(0, known), histories), table.slice(known), moments[known:], {}))
        return observed

    def _oversee_(self, tapes: dict) -> deque:
        """Loads the markets of the portfolio's own and lists the bars it will be told of.

        Args:
            tapes: The tapes read for the mandates, which a product of the run is cut from.

        Returns:
            The `(moment, product's place, market's place, row, ticker, market name, bars)` of each, in the order they become known.
        """
        if not self._watchers_: return deque()
        for watcher in self._watchers_: watcher._shelf_ = {**self._shelf_, **tapes}
        key = self._start_, self._stop_, self._account_asset_, self._bridge_, tuple((watcher._security_.UID, tuple((name, timeframe.UID) for name, timeframe in watcher._timeframes_.items()), tuple(watcher._windows_.items())) for watcher in self._watchers_)
        observed, _ = self._memoize_(self._WATCH_CACHE_, self._WATCH_LOCK_, key, lambda: [watcher._observe_() for watcher in self._watchers_])
        events = []
        for place, (watcher, markets) in enumerate(zip(self._watchers_, observed)):
            # The tapes are only needed while loading
            watcher._shelf_ = {}
            for order, (name, warmup, bars, moments, results) in enumerate(markets):
                watcher._reveal_(name, warmup, bars, results)
                events.extend((moment, place, order, row, self._ticker_(watcher._security_), name, bars) for row, moment in enumerate(moments.tolist()) if moment < ClockAPI.never())
        return deque(sorted(events, key=lambda event: event[:4]))

    def _gather_(self) -> dict[int, TapeAPI]:
        """Reads every tape the mandates need in one go, each once over the widest window any of them asks for, warmup included.

        Only a run that walks ticks does, since it keeps them anyway; a coarser one reads one security after the other and holds one at a time.

        Returns:
            The tapes by security; none when each mandate reads its own.
        """
        if not self._walks_ticks_(): return {}
        firsts = {}
        for executor in (*(engine for executor in self._executors_ for engine in (executor, *executor._foreign_)), *self._watchers_):
            wanted = executor._needs_(self._db_, self._start_)
            for name, timeframe in executor._clocks_().items():
                if executor._windows_[name] <= 0: continue
                stop, reach = TapeAPI.behind(timeframe, self._start_, executor._windows_[name])
                wanted[executor._security_.UID] = min(wanted[executor._security_.UID], TapeAPI.floor(stop - reach, timeframe))
            for security, first in wanted.items(): firsts[security] = min(firsts.get(security, first), first)
        return TapeAPI.gather(self._db_, {security: (first, self._stop_) for security, first in firsts.items()}, self._readers_)

    def _hangup_(self) -> None:
        """Closes the database connection, leaving the engine able to connect again."""
        if self._stack_ is not None: self._stack_.__exit__(None, None, None)
        self._stack_ = None

    def _disconnect_(self) -> None:
        """Disconnects the system and closes the database connection."""
        super()._disconnect_()
        self._hangup_()

    def _stored_digits_(self) -> int:
        """Reads the digits of the latest stored account in the account asset.

        Returns:
            The digits.

        Raises:
            ValueError: If no account is stored in that asset.
        """
        rows = self._db_.records(schema=AccountAPI.Schema, table=AccountAPI.Table, columns=[str(AccountAPI.ID.AssetDigits)], condition='"Asset" = :asset: AND "AssetDigits" IS NOT NULL', order='"Timestamp" DESC', limit=1, parameters={"asset": self._account_asset_})
        if not rows: raise ValueError(f"Account Digits: Failed · No stored account in {self._account_asset_} · Pass --account-digits")
        return int(rows[0][str(AccountAPI.ID.AssetDigits)])

    def _build_account_(self) -> AccountAPI:
        """Builds the simulated account from the run's settings.

        Returns:
            A demo account with the starting balance and no margin used.
        """
        return AccountAPI(
            Timestamp=self._start_,
            Provider=self._security_.Provider if self._security_ else None,
            Environment=Environment.Demo,
            AccountType=self._account_type_,
            Asset=self._account_asset_,
            AssetDigits=self._account_digits_,
            Balance=self._account_balance_,
            Equity=self._account_balance_,
            Credit=0.0,
            Leverage=self._account_leverage_,
            MarginUsed=0.0,
            MarginFree=self._account_balance_,
            MarginLevel=None,
            MarginStopLevel=self._account_stop_out_,
            MarginMode=self._account_margin_,
            Number=0
        )

    def _source_(self, asset: str, tape: TapeAPI) -> Union[tuple[TapeAPI, bool], None]:
        """Finds the rates that convert an asset into the account's.

        Args:
            asset: The asset to convert.
            tape: The tape of the traded security.

        Returns:
            The tape of the conversion pair and whether it is inverted, or `None` when no conversion is needed.
        """
        return TapeAPI.source(self._db_, self._security_, asset, self._account_asset_, tape, workers=self._readers_, shelf=self._shelf_, bridge=self._bridge_)

    def _minimum_asset_(self, contract: Any) -> Union[str, None]:
        """Finds the asset a minimum commission is charged in when it differs from the others.

        Args:
            contract: The security's contract.

        Returns:
            The asset, or `None` when commission is not accurate, has no minimum or is charged in an asset the run already converts.
        """
        if not self._commission_cost_.Accurate or contract is None or not contract.MinCommission: return None
        ticker = self._security_.Ticker
        return None if contract.MinCommissionAsset in (self._account_asset_, ticker.BaseAsset, ticker.QuoteAsset) else contract.MinCommissionAsset

    def _own_(self) -> dict:
        """Lists the timeframes of the markets of the product the mandate trades, by market name."""
        reads = self._reads_(self._markets_)
        return {name: timeframe for name, timeframe in self._timeframes_.items() if name not in reads}

    def _clocks_(self) -> dict:
        """Lists the timeframes the mandate is walked on by UID: the run's first, then its own and those of the markets of the product it trades."""
        return {timeframe.UID: timeframe for timeframe in (self._timeframe_, self._mandate_timeframes_[self._mandate_], *self._own_().values())}

    def _key_(self, name: str) -> str:
        """Returns what the dataset knows the bars of a market by: the timeframe, after the ticker when the product is only read.

        Args:
            name: The market.
        """
        ticker, timeframe = self._reads_(self._markets_).get(name), self._timeframes_[name].UID
        return timeframe if ticker is None else f"{ticker} {timeframe}"

    def _quiet_(self) -> frozenset:
        """Finds the timeframes whose closed bars no machine waits for, which are read without making a moment of their own.

        The run's timeframe and the mandate's own always make their moments, and so does the first market's under a portfolio, which reviews by its bars.

        Returns:
            Their UIDs.
        """
        own = self._own_()
        others = {timeframe.UID for timeframe in own.values()} - {self._timeframe_.UID, self._mandate_timeframes_[self._mandate_].UID}
        if not others: return frozenset()
        names = self._awaited_(UpdateID.BarClosed) | self._awaited_(UpdateID.BarOpened)
        if self.portfolio is not None and self.portfolio.portfolio_management() is not None: names.add(self._markets_[0].Name)
        return frozenset(others - {timeframe.UID for name, timeframe in own.items() if name in names})

    def _waiting_(self, event: UpdateID, strategy: Union[StrategyAPI, Missing] = MISSING) -> list[MachineAPI]:
        """Lists the machines of a strategy and of the portfolio that wait for an event.

        Args:
            event: The event.
            strategy: The strategy; the current mandate's when missing.
        """
        strategy = self.strategy if strategy is MISSING else strategy
        # A portfolio with markets of its own hears no bar of the mandates'
        apart = self.portfolio is None or bool(self.portfolio.Products) and event in (UpdateID.BarClosed, UpdateID.BarOpened)
        machines = (strategy.signal_management(), strategy.risk_management(), self.portfolio.portfolio_management() if not apart else None)
        return [machine for machine in machines if machine is not None and machine.wiring(event)]

    def _awaited_(self, event: UpdateID) -> set[str]:
        """Lists the markets whose bars some machine waits for; a machine that names no market waits for them all.

        Args:
            event: `BarClosed` or `BarOpened`.
        """
        wired = [sources for machine in self._waiting_(event) for _, sources in machine.wiring(event)]
        return {name for name in self._timeframes_ if any(sources is None or name in sources for sources in wired)}

    def _pip_(self) -> Union[float, Missing]:
        """Returns the pip size of the security, which sizes a Renko box; `MISSING` without a contract."""
        contract = self._security_.Contract
        return contract.PipSize if contract is not None else MISSING

    def _bounded_(self, db: PostgresDatabaseAPI, start: datetime, stop: datetime, shelf: Union[TapeAPI, Missing]) -> TapeAPI:
        """Reads the tape of a window.

        Args:
            db: The database.
            start: The window's first moment.
            stop: The window's last moment.
            shelf: The shared tape to read from when it covers the window.

        Returns:
            The tape from the earliest moment a bar of the run's timeframes needs to the stop.
        """
        first = min(TapeAPI.origin(db, self._security_.UID, timeframe, start, workers=self._readers_, shelf=shelf, pip=self._pip_()) for timeframe in self._clocks_().values())
        return TapeAPI.read(db, self._security_.UID, first, stop, self._readers_, shelf)

    def _index_(self, tape: TapeAPI, timeframe: TimeframeAPI, stop: datetime) -> pl.DataFrame:
        """Builds the bars of a timeframe that open by a moment, as tick indexes of a tape.

        Args:
            tape: The tape.
            timeframe: The timeframe.
            stop: The moment.
        """
        return tape.bars(timeframe, workers=self._readers_, pip=self._pip_()).filter(pl.col("Timestamp") <= datetime_to_epoch(stop))

    def _needs_(self, db: PostgresDatabaseAPI, start: datetime) -> dict[int, datetime]:
        """Lists the tapes a window of this security needs, with the moment each must start at.

        Args:
            db: The database.
            start: The window's first moment.

        Returns:
            The traded security's, from the earliest moment a bar needs, and each conversion leg's, from a week before that.
        """
        ticker = self._security_.Ticker
        first = min(TapeAPI.origin(db, self._security_.UID, timeframe, start, workers=self._readers_, pip=self._pip_()) for timeframe in self._clocks_().values())
        needs = {self._security_.UID: first}
        for asset in (ticker.BaseAsset, ticker.QuoteAsset, self._minimum_asset_(self._security_.Contract)):
            if asset is None: continue
            try: legs = TapeAPI.route(db, self._security_, asset, self._account_asset_, self._bridge_)
            except ValueError: continue
            for leg in legs: needs.setdefault(leg[0], first - timedelta(days=7))
        return needs

    def _share_(self, start: datetime, stop: datetime) -> ShareAPI:
        """Reads the tapes of the whole run into shared memory.

        The traded tape and those only read, by the strategy or by the portfolio, cover the run and each conversion leg a week more, so a worker can cut any window of it.

        Args:
            start: The run's first moment.
            stop: The run's last moment.

        Returns:
            The block owner; its handles go to the workers.
        """
        with PostgresDatabaseAPI(database="Quant") as db:
            windows = {}
            for engine in (self, *self._loaders_(db), *(self._build_watchers_(db) if self.portfolio is not None else ())):
                for security, first in engine._needs_(db, start).items(): windows[security] = (min(windows.get(security, (first, stop))[0], first), stop)
            share = ShareAPI(list(TapeAPI.gather(db, windows, self._readers_, shared=True).values()))
        self._log_.debug(lambda: f"Shared Tapes: Published · {len(windows)} Tapes · {memory_to_string(share.size())}")
        return share

    def _spawns_(self) -> bool:
        """Tells whether the run fans out to worker processes, which makes it publish its tapes first.

        Returns:
            `False`; `OptimizationAPI` and `LearningAPI` override it.
        """
        return False

    def _shelve_(self) -> ShareAPI:
        """Publishes the shared tapes once and adds them to the run's own shelf.

        Returns:
            The block owner.
        """
        if self._shared_ is None:
            self._shared_ = self._share_(self._range_start_, self._range_stop_)
            self._shelf_ = {**self._shelf_, **self._shared_.tapes()}
        return self._shared_

    def _shared_bars_(self, share: ShareAPI, scopes: list) -> dict:
        """Builds the bars of each scope once, for the workers to share.

        Args:
            share: The published tapes.
            scopes: The `(start, stop)` windows the workers will run.

        Returns:
            The bars by the bounds of the tape they index and their timeframe.
        """
        shelf, spans = share.tapes().get(self._security_.UID, MISSING), {}
        with PostgresDatabaseAPI(database="Quant") as db:
            for start, stop in dict.fromkeys(scopes):
                tape = self._bounded_(db, start, stop, shelf)
                for name, timeframe in self._clocks_().items(): spans[(*tape.Bounds, name)] = self._index_(tape, timeframe, stop)
        self._log_.debug(lambda: f"Shared Bars: Published · {len(spans)} Scopes · {sum(frame.height for frame in spans.values())} Bars")
        return spans

    def _histories_(self, share: ShareAPI, starts: list, window: int) -> dict:
        """Reads the warmup history before each start once, for the workers to share.

        Args:
            share: The published tapes.
            starts: The windows' first moments.
            window: The most bars any candidate needs before its start.

        Returns:
            The history and its length by timeframe and start; empty when no warmup is needed.
        """
        if window <= 0: return {}
        shelf, histories = share.tapes().get(self._security_.UID, MISSING), {}
        with PostgresDatabaseAPI(database="Quant") as db:
            for start in dict.fromkeys(starts):
                for name, timeframe in self._clocks_().items(): histories[(name, start)] = (self._before_(db, timeframe, start, window, shelf), window)
        self._log_.debug(lambda: f"Shared Warmup: Published · {len(histories)} Starts · {window} Bars")
        return histories

    def _before_(self, db: PostgresDatabaseAPI, timeframe: TimeframeAPI, start: datetime, count: int, shelf: Union[TapeAPI, Missing]) -> pl.DataFrame:
        """Reads the last bars complete at a moment, as a market reads them.

        Args:
            db: The database.
            timeframe: The timeframe.
            start: The moment.
            count: The number of bars.
            shelf: A tape in memory to read from.
        """
        tape, bars = TapeAPI.before(db, self._security_.UID, timeframe, start, count, workers=self._readers_, shelf=shelf, pip=self._pip_())
        return tape.materialize(bars, timeframe)

    def _finer_(self) -> bool:
        """Tells whether the walk's resolution is finer than the execution timeframe and not the plain tick."""
        return self._resolution_ < self._timeframe_ and not (self._resolution_.IsTick and (self._resolution_.Value or 1) == 1)

    def _walks_ticks_(self) -> bool:
        """Tells whether the walk visits the tape's ticks: under `Auto` and at the tick resolution `T1`."""
        return self._auto_ or (self._resolution_.IsTick and (self._resolution_.Value or 1) == 1)

    @staticmethod
    def _reduce_(source: Union[tuple, None], stamps: np.ndarray) -> Union[tuple, None]:
        """Keeps a conversion source only at the instants a coarser walk can visit.

        Args:
            source: The conversion source, or `None`.
            stamps: The instants.

        Returns:
            The source resampled at the stamps, so the tick tape can be released.
        """
        if source is None: return None
        asks, bids = TapeAPI.rates(stamps, source)
        return TapeAPI(Security=source[0].Security, Stamps=stamps, Asks=asks, Bids=bids, Volumes=np.zeros(stamps.size)), False

    def _frames_(self, tape: TapeAPI) -> dict[str, pl.DataFrame]:
        """Builds the bars of every timeframe of a window, as tick indexes of its tape, but for those complete at the start, which come with the history.

        Args:
            tape: The tape, which reaches back to the earliest bar any timeframe needs.
        """
        frames = {}
        for name, timeframe in self._clocks_().items():
            shared = self._spans_.get((*tape.Bounds, name))
            frame = shared if shared is not None else self._index_(tape, timeframe, self._stop_)
            frames[name] = frame.filter(~tape.settled(frame, timeframe, self._start_))
        return frames

    def _sources_(self, tape: TapeAPI) -> tuple:
        """Finds the rates that convert the assets of a security into the account's: the base, the quote and that of a minimum commission.

        Args:
            tape: The security's tape.
        """
        if not tape.Stamps.size: return None, None, None
        minimum = self._minimum_asset_(self._contract_)
        return self._source_(self._base_asset_, tape), self._source_(self._quote_asset_, tape), self._source_(minimum, tape) if minimum else None

    def _load_foreign_(self, clock: ClockAPI, known: dict, bars: dict) -> None:
        """Reads the products the mandate only reads and adds their bars to those of its own.

        Args:
            clock: The clock, which learns when each bar became known.
            known: The bars known when the walk starts, filled in place.
            bars: Those that follow, filled in place.

        Raises:
            ValueError: If a machine waits for the opening of a brick, whose first tick its bars do not hold.
        """
        if not self._foreign_: return
        bricks = [name for engine in self._foreign_ for name, timeframe in engine._timeframes_.items() if timeframe.IsRenko and name in self._awaited_(UpdateID.BarOpened)]
        if bricks: raise ValueError(f"Market {bricks[0]}: Refused · The opening of a brick is told only of the security traded")
        awaited = {self._key_(name) for name in self._awaited_(UpdateID.BarClosed) | self._awaited_(UpdateID.BarOpened)}
        for engine in self._foreign_:
            tape = engine._bounded_(self._db_, self._start_, self._stop_, self._shelf_.get(engine._security_.UID, MISSING))
            if not tape.Stamps.size: self._log_.warning(lambda ticker=self._ticker_(engine._security_): f"Phase Preload: Short · {ticker} has no Ticks to read{self._mandate_note_()}")
            frames, sources = engine._frames_(tape), engine._sources_(tape)
            for name, timeframe in {self._key_(name): timeframe for name, timeframe in engine._timeframes_.items()}.items():
                table = BarsAPI.cut(tape, frames[timeframe.UID], engine._security_, timeframe, *sources[:2])
                clock.join(name, ClockAPI.completed(tape, frames[timeframe.UID]), name not in awaited)
                known[name], bars[name] = table.slice(0, clock.known(name)), table.slice(clock.known(name))

    def _load_tape_(self) -> tuple:
        """Reads the run's tape and builds everything the walk needs from it.

        Returns:
            The clock, the bars known when the walk starts and those that follow by timeframe, the steps to walk, the tape to walk, the conversion sources,
            the finer resolution's points and the warmup histories read so far. A run in which no bar is known in time gets no step and an empty tape.
        """
        clocks, start = self._clocks_(), datetime_to_epoch(self._start_)
        tape = self._bounded_(self._db_, self._start_, self._stop_, self._shelf_.get(self._security_.UID, MISSING))
        frames, conversions = self._frames_(tape), self._sources_(tape)
        # A mandate begins at its own first bar, as it does alone, however fine the bars are that the run steps on
        clock = ClockAPI(tape, frames, start, self._quiet_(), {self._mandate_timeframes_[self._mandate_].UID, *(timeframe.UID for timeframe in self._own_().values())})
        tables = {name: BarsAPI.cut(tape, frame, self._security_, clocks[name], *conversions[:2]) for name, frame in frames.items()}
        known = {name: table.slice(0, clock.known(name)) for name, table in tables.items()}
        bars = {name: table.slice(clock.known(name)) for name, table in tables.items()}
        self._load_foreign_(clock, known, bars)
        run, first = self._timeframe_.UID, clock.known(self._timeframe_.UID)
        if not clock.Moments.size: return clock, known, bars, bars[run], TapeAPI.empty(tape.Security), (None, None), None, {}
        # A brick's prices are the levels of its box, so a run on bricks walks steps cut from the ticks, never its own bars
        if not self._timeframe_.IsRenko and np.array_equal(tape.Stamps[frames[run]["Open"].to_numpy()[first:]], clock.Moments): walked, steps = frames[run].slice(first), bars[run]
        else:
            walked = clock.steps(tape)
            steps = BarsAPI.cut(tape, walked, self._security_, TimeframeAPI(UID="T1") if self._timeframe_.IsRenko else self._timeframe_, *conversions[:2])
        window = tape.slice(int(walked["Open"][0]), int(walked["Close"][-1]))
        points = self._points_(window, window.bars(self._resolution_, workers=self._readers_)) if self._finer_() else None
        if self._walks_ticks_(): return clock, known, bars, steps, window, conversions, points, {}
        stamps = points.Stamps if points is not None else tape.Stamps[np.concatenate([walked[name].to_numpy() for name in ("Open", "HighAsk", "HighBid", "LowAsk", "LowBid", "Close")])]
        # Swap rolls are kept as instants so the reduced conversion rates can still price them
        stamps = np.unique(np.concatenate((stamps, self._rolls_[0])))
        return clock, known, bars, steps, TapeAPI.empty(tape.Security), tuple(self._reduce_(source, stamps) for source in conversions), points, {}

    def _load_warmup_(self, timeframe: TimeframeAPI, known: BarsAPI, histories: dict) -> pl.DataFrame:
        """Builds the warmup rows of a timeframe.

        Reads the history before the start once and each window takes its own tail, reading further back only when a longer window needs it.

        Args:
            timeframe: The timeframe.
            known: The bars the tape holds that are known when the walk starts.
            histories: The history before the start and its length by timeframe, filled in place.

        Returns:
            The last `window` rows that open before the start, then those that open later, which the strategy also sees before the walk.
        """
        name = timeframe.UID
        window, early = self._windows_[name], int(np.searchsorted(known.Labels, datetime_to_epoch(self._start_)))
        count = max(window - early, 0)
        if name not in histories and (name, self._start_) in self._history_: histories[name] = self._history_[(name, self._start_)]
        # The history before the start is read once and reused; it is read again, twice as far back, only when a longer window needs it
        if name not in histories or histories[name][1] < count:
            # Doubling bounds the number of reads when windows grow one after another
            reach = max(count, 2 * histories[name][1] if name in histories else 0)
            histories[name] = (self._before_(self._db_, timeframe, self._start_, reach, self._shelf_.get(self._security_.UID, MISSING)), reach)
            found = histories[name][0].height
            if found < count: self._log_.warning(lambda: f"Phase Warmup: Short · {found} of {count} {name} Bars before the start{self._mandate_note_()}")
        warmup = histories[name][0].tail(count)
        if not len(known): return warmup
        rows = known.frame()
        return pl.concat([pl.concat([warmup, rows.head(early)], how="vertical_relaxed").tail(window), rows.slice(early)], how="vertical_relaxed")

    def _scope_(self) -> tuple:
        """Builds the key that identifies the data of a run.

        Returns:
            The security, the window, the timeframes and the quiet ones, what is only read and which of it a machine waits for, the resolution, the account asset and the bridge; everything the data depends on except the warmups.
        """
        reads = self._reads_(self._markets_)
        awaited = self._awaited_(UpdateID.BarClosed) | self._awaited_(UpdateID.BarOpened) if reads else set()
        foreign = tuple((self._key_(name), name in awaited) for name in reads)
        return self._security_.UID, self._start_, self._stop_, tuple(self._clocks_()), self._mandate_timeframes_[self._mandate_].UID, self._quiet_(), foreign, self._resolution_.UID, self._account_asset_, self._bridge_ or None

    def extract(self) -> DatasetAPI:
        """Returns the run's loaded dataset, to reuse it in another run."""
        return self._dataset_

    def inject(self, dataset: DatasetAPI) -> None:
        """Sets a dataset to use in place of reading one.

        Args:
            dataset: The dataset, loaded by a run of the same scope.
        """
        self._injected_ = dataset

    @staticmethod
    def _memoize_(cache: dict, lock: threading.Lock, key: tuple, build) -> tuple[Any, bool]:
        """Builds a value once per key, keeping only the latest key.

        Args:
            cache: The cache, shared by the class.
            lock: The lock guarding the cache.
            key: The value's key.
            build: Builds the value when the key is new.

        Returns:
            The value and whether it was already cached.
        """
        # The cache keeps one key only, so a sweep over many windows does not hold every dataset in memory
        with lock:
            reused = key in cache
            if not reused:
                cache.clear()
                cache[key] = build()
            return cache[key], reused

    def _daily_bids_(self, ticker: str, edges: list[int]) -> np.ndarray:
        """Reads the last bid of each of some spans of a product, once for all the runs of a process over the same ones, such as the candidates of a search.

        Args:
            ticker: The product.
            edges: Where each span starts and, last, where the last one ends, in epoch milliseconds.
        """
        found, _ = self._memoize_(self._BIDS_CACHE_, self._BIDS_LOCK_, (*self._scope_(), len(edges), edges[0], edges[-1]), dict)
        if ticker not in found: found[ticker] = super()._daily_bids_(ticker, edges)
        return found[ticker]

    def _tape_(self) -> tuple:
        """Returns the run's tape data, reading it once per scope."""
        return self._memoize_(self._TAPE_CACHE_, self._TAPE_LOCK_, self._scope_(), self._load_tape_)[0]

    def _build_dataset_(self) -> DatasetAPI:
        """Builds the dataset of the run from its tape data and its warmup."""
        # They were copied before the run's tapes were read, and take their bars, their warmup and their conversion pairs from those too
        for engine in self._foreign_: engine._shelf_ = self._shelf_
        clock, known, bars, steps, window, conversions, points, histories = self._tape_()
        warmups = {name: self._load_warmup_(timeframe, known[name], histories) for name, timeframe in self._clocks_().items()}
        for engine in self._foreign_:
            past = histories.setdefault(engine._security_.UID, {})
            warmups.update({self._key_(name): engine._load_warmup_(timeframe, known[self._key_(name)], past) for name, timeframe in engine._timeframes_.items()})
            engine._shelf_ = {}
        return DatasetAPI(WarmupBars=warmups, MarketBars=bars, ExecutionBars=steps, Clock=clock, Ticks=window, Conversions=conversions, Points=points)

    def _metric_(self, label: str, column: str = NET_TOTAL_AGGREGATED) -> float:
        """Reads a statistic of the run.

        Args:
            label: The statistic's label.
            column: The statistics column to read.

        Returns:
            The statistic, or the account's return when the table has no value for it.
        """
        statistics = self.statistics
        if statistics is not None and not statistics.is_empty() and STATISTICS_METRICS_LABEL in statistics.columns and column in statistics.columns:
            row = statistics.filter(pl.col(STATISTICS_METRICS_LABEL) == label)
            if row.height:
                value = row[column].item()
                if value is not None: return float(value)
        return self._account_return_()

    def _record_(self, **fields) -> None:
        """Adds a row to the journal of the optimization's trials.

        Args:
            **fields: The row's columns.
        """
        self._journal_.append(fields)

    def _tracked_(self) -> list:
        """Returns the book's equity curve, empty without a book."""
        return self.book.EquityCurve.Track if self.book is not None else []

    def _stitch_(self, fold: int, label: str, window: tuple, score, equity: Union[list, None] = None,
                 training: Union[float, None] = None, settings: Union[dict, None] = None) -> None:
        """Records the out-of-sample window of a fold, for the walk-forward equity.

        Args:
            fold: The fold's number.
            label: The elected parameters' label.
            window: The window's `(start, stop)`.
            score: The window's fitness.
            equity: The equity curve; the book's when missing.
            training: The fitness on the fold's training window.
            settings: The elected parameters.
        """
        curve = self._tracked_() if equity is None else equity
        if not curve: return
        self._folded_.append({"Fold": fold, "Parameters": label, "Start": window[0], "Stop": window[1],
                              "Training": training, "Validation": score, "Score": score,
                              "Settings": settings or {}, "Equity": curve})

    def _analysis_(self) -> dict:
        """Builds the walk-forward analysis tables from the journal and the stitched folds.

        Returns:
            The non-empty sheets by name.
        """
        _, sheets = analysis(self._journal_, self._folded_)
        return {sheet.name: pl.DataFrame([dict(zip([column.name for column in sheet.columns], row)) for row in sheet.rows], strict=False)
                for sheet in sheets if sheet.rows}

    def _workspace_(self, workspace):
        """Builds the search-space workspace of the run.

        Args:
            workspace: The workspace to fill.

        Returns:
            The workspace holding the journal, the folds and the elected run's curve.
        """
        return searchspace(workspace=workspace, journal=self._journal_, folds=self._folded_, elected=self._tracked_())

    def _account_return_(self) -> float:
        """Returns the account's return over the run: final equity over the initial balance, less one; 0 without a balance."""
        balance = self.book.InitialBalance if self.book is not None else None
        return self.book.Equity / balance - 1.0 if balance else 0.0

    def _fitness_(self) -> float:
        """Scores the run that just ended by the chosen fitness.

        Returns:
            The account's return for `AccountReturn`, otherwise the statistic of that label.
        """
        if self._fitness_label_ == FitnessType.AccountReturn.value: return self._account_return_()
        return self._metric_(self._fitness_label_)

    def _walk_forward_(self, deliverables: tuple[bool, bool, bool], fitness: Union[str, FitnessType], selection: Union[str, SelectionMode], election: Union[str, ElectionMode], training: int, validation: int, testing: int, rolling: bool, continuous: bool, purge: Union[int, None], embargo: Union[int, None]) -> None:
        """Stores the settings of a walk-forward run.

        Args:
            deliverables: Whether to report, export and plot, for the run that delivers.
            fitness: The fitness type or its name.
            selection: The selection mode or its name.
            election: The election mode or its name.
            training: The training window's length.
            validation: The validation window's length.
            testing: The held-out window's length.
            rolling: Whether the training window rolls instead of growing.
            continuous: Whether each fold starts from the previous winner.
            purge: Bars dropped before a window; `None` takes the default.
            embargo: Bars dropped after a window; `None` takes the default.

        Raises:
            ValueError: If the fitness is unknown.
        """
        self._deliverables_: tuple[bool, bool, bool] = deliverables
        try: fitness_type = FitnessType(fitness)
        except ValueError: raise ValueError(f"Unknown fitness metric: {fitness} · Expected one of {FitnessType.names()}")
        self._fitness_label_: str = fitness_type.value
        self._selection_: SelectionMode = SelectionMode.parse(selection)
        self._election_: ElectionMode = ElectionMode.parse(election)
        self._training_, self._validation_, self._testing_ = training, validation, testing
        self._rolling_, self._continuous_ = rolling, continuous
        self._purge_, self._embargo_ = purge, embargo
        self._range_start_, self._range_stop_ = self._start_, self._stop_

    def _folds_(self) -> tuple[list, Union[tuple, None]]:
        """Splits the run's range into walk-forward folds.

        Returns:
            The `(training, validation)` windows of each fold and the held-out window, `None` when there is none.
        """
        return SplitAPI.walk_forward_folds(self._range_start_, self._range_stop_, self._training_, self._validation_, self._testing_, self._rolling_, self._purge_, self._embargo_)

    def _replay_(self, start: datetime, stop: datetime) -> float:
        """Runs the strategy again over a window and scores it.

        The system is disconnected and connected again with the window's bounds, keeping the database connection and the loaded
        tape, with logging quieted.

        Args:
            start: The window's first moment.
            stop: The window's last moment.

        Returns:
            The run's fitness.
        """
        # Keeps the database connection and the loaded tape; only the system is reset, which makes a replay far cheaper than a reconnect
        super()._disconnect_()
        self._start_, self._stop_ = start, stop
        with self.quieted():
            self._connect_()
            self.deploy()
        return self._fitness_()

    def _dispatch_(self, parameters: Parameter, start, stop) -> dict:
        """Builds the payload a worker needs to rebuild this run.

        Args:
            parameters: The parameters to run with.
            start: The window's first moment.
            stop: The window's last moment.

        Returns:
            The strategy, the security and timeframe names, the parameters, the settings of the account, costs and contract, all picklable.
        """
        return {
            "strategy": self._strategy_,
            "provider": self._security_._provider_.UID,
            "ticker": self._security_._ticker_.UID,
            "timeframe": self._timeframe_.UID,
            "parameters": parameters.data,
            "start": start,
            "stop": stop,
            "account": (self._account_asset_, self._account_balance_, self._account_leverage_, self._bridge_ or None, self._account_type_.name if self._account_type_ is not MISSING else None, self._account_digits_ if self._account_digits_ is not MISSING else None,
                        self._account_stop_out_, self._account_margin_.name, self._stop_out_mode_.name, self._margin_calls_),
            "spread": self._spread_cost_,
            "commission": self._commission_cost_,
            "swap": self._swap_cost_,
            "slippage": self._slippage_cost_,
            "delay": self._delay_,
            "contract": self._security_.Contract.snapshot() if self._security_.Contract is not None else None,
            "risk_free": self._risk_free_,
        }

    @staticmethod
    def _resolve_(payload: dict) -> tuple:
        """Rebuilds the security and timeframe of a payload in a worker.

        Args:
            payload: The dictionary `_dispatch_` built.

        Returns:
            The security, with the parent's contract pinned, and the timeframe.
        """
        with PostgresDatabaseAPI(database="Quant") as db:
            security = SecurityAPI(Provider=payload["provider"], Ticker=payload["ticker"], db=db, autoload=True)
            if payload.get("contract") is not None: security.Contract.pin(payload["contract"])
            return security, TimeframeAPI(UID=payload["timeframe"], db=db, autoload=True)

    @classmethod
    def _worker_(cls, payload: dict, log: LoggingAPI) -> tuple:
        """Rebuilds the security of a worker, with only warnings logged.

        Args:
            payload: The dictionary `_dispatch_` built.
            log: The worker's logger.

        Returns:
            The security and the timeframe.
        """
        log.console.set_level(VerboseLevel.Warning)
        return cls._resolve_(payload)

    def _preload_(self) -> None:
        """Loads the run's dataset, from the cache when the scope was loaded before.

        An injected dataset is used as it is. The time taken is kept in `_preload_seconds_` and logged.
        """
        watch = Timer().start()
        if self._injected_ is not None:
            self._dataset_ = self._injected_
            outcome = "Injected"
        else:
            self._dataset_, reused = self._memoize_(self._PRELOAD_CACHE_, self._PRELOAD_LOCK_, (*self._scope_(), *(tuple(engine._windows_.items()) for engine in (self, *self._foreign_))), self._build_dataset_)
            outcome = "Reused" if reused else "Completed"
        watch.stop()
        self._preload_seconds_ = watch.delta()
        bars, ticks = len(self._dataset_.ExecutionBars), self._dataset_.Ticks.Stamps.size
        self._log_.info(lambda: f"Phase Preload: {outcome} · {watch.result()} · {bars} Bars · {ticks} Ticks · Resolution {'Auto' if self._auto_ else self._resolution_.UID}")

    @staticmethod
    def _mid_rate_(tick: TickAPI) -> float:
        """Returns the middle of a tick's ask and bid.

        Args:
            tick: The tick.
        """
        return (tick.Ask.Price + tick.Bid.Price) / 2.0

    @staticmethod
    def _stored_(price: Union[PriceAPI, None]) -> Union[float, None]:
        """Reads a price's value.

        Args:
            price: A price, or `None`.

        Returns:
            Its value, or `None` when absent.
        """
        return price.Price if price else None

    def _conversions_(self, tick: TickAPI) -> tuple[float, float]:
        """Returns the rates that convert the base and the quote asset into the account's at a tick.

        Args:
            tick: The tick.

        Returns:
            The base and quote conversions: the tick's stored rates, or, when none is stored, the price of the pair itself or 1 as the account's asset implies.
        """
        base = self._stored_(tick.BidBaseConversion)
        quote = self._stored_(tick.BidQuoteConversion)
        if base is None: base = tick.Bid.Price if self._account_asset_ == self._quote_asset_ else 1.0
        if quote is None: quote = 1.0 / tick.Ask.Price if self._account_asset_ == self._base_asset_ else 1.0
        return base, quote

    def _round_(self, price: float) -> float:
        """Rounds a price to the contract's digits.

        Args:
            price: The price.
        """
        return round(price, self._digits_)

    def _span_pips_(self, pips: float) -> float:
        """Converts a distance in pips to a price distance rounded to the digits the pip implies.

        Args:
            pips: The distance in pips.
        """
        return round(pips, max(0, round(math.log10(self._contract_.PipSize * 10 ** self._digits_)))) * self._contract_.PipSize

    def _effective_ask_bid_(self, raw_ask: float, raw_bid: float, timestamp: Union[int, datetime]) -> tuple[float, float]:
        """Applies the run's spread to a raw quote.

        Args:
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            timestamp: The quote's own time.

        Returns:
            The ask and bid; the bid stays and the ask moves unless the spread is `Accurate`.
        """
        if self._spread_cost_.Accurate: return self._round_(raw_ask), self._round_(raw_bid)
        return self._round_(raw_bid + self._spread_cost_.amount(self._contract_, raw_ask, raw_bid, self._epoch_(timestamp))), self._round_(raw_bid)

    def _ask_bid_(self, tick: TickAPI) -> tuple[float, float]:
        """Returns a tick's ask and bid with the run's spread, which a walked tick already carries.

        Args:
            tick: The tick.
        """
        return self._effective_ask_bid_(tick.Ask.Price, tick.Bid.Price, tick.Timestamp.DateTime) if tick is self._raw_ else (tick.Ask.Price, tick.Bid.Price)

    def _slipped_(self, direction: Direction, volume: float, ask: float, bid: float, timestamp: Union[int, datetime]) -> float:
        """Prices a deal at a quote: a buy pays the ask and a sell gets the bid, made worse by the run's slippage.

        Args:
            direction: The side of the deal; a position is closed by one of the other side.
            volume: The volume of the whole deal, whatever positions it ends up in.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            timestamp: The deal's time.
        """
        sign, price = (1.0, ask) if direction == Direction.Buy else (-1.0, bid)
        if self._slippage_cost_.Off: return price
        return self._round_(price + sign * self._slippage_cost_.amount(self._contract_, volume, price, self._epoch_(timestamp)))

    def _deal_(self, direction: Direction, volume: float, tick: TickAPI, asked: Union[float, Missing] = MISSING) -> tuple[float, float]:
        """Prices a deal and measures what it lost.

        Args:
            direction: The side of the deal.
            volume: The volume of the whole deal.
            tick: The tick it is made at.
            asked: The price it was wanted at; when missing, that of the quote the order was sent on.

        Returns:
            The price, and by how much it is worse than the one asked, negative when it is better.
        """
        ask, bid = self._ask_bid_(tick)
        price = self._slipped_(direction, volume, ask, bid, tick.Timestamp.DateTime)
        if self._asked_ is not None: ask, bid = self._ask_bid_(self._asked_)
        return price, price - (asked or ask) if direction == Direction.Buy else (asked or bid) - price

    def _closing_(self, position: PositionAPI, volume: float, tick: TickAPI, asked: Union[float, Missing] = MISSING) -> tuple[float, float]:
        """Prices the deal that closes a volume of a position, as `_deal_` does.

        Args:
            position: The position.
            volume: The volume closed.
            tick: The tick it is made at.
            asked: The price it was wanted at; that of the tick when missing.
        """
        return self._deal_(Direction.Sell if position.Direction == Direction.Buy else Direction.Buy, volume, tick, asked)

    def _holds_(self, direction: Direction, volume: float, level: float, ask: float, bid: float, timestamp: Union[int, datetime]) -> bool:
        """Tells whether a deal that may not be worse than a level still is not once the delay has passed and its slippage is taken.

        A walk of bars knows that the level was reached and not at which prices, so there it always is.

        Args:
            direction: The side of the deal.
            volume: The volume of the deal.
            level: The price of the target or of the limit order.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            timestamp: The tick's time.
        """
        if not self._modeled_ or not self._walks_ticks_(): return True
        if self._delay_:
            tick = self._delayed_(timestamp)
            ask, bid, timestamp = tick.Ask.Price, tick.Bid.Price, tick.Timestamp.DateTime
        price = self._slipped_(direction, volume, ask, bid, timestamp)
        return price <= level + EPSILON if direction == Direction.Buy else price >= level - EPSILON

    def _charged_(self, tick: TickAPI) -> TickAPI:
        """Returns a tick with the run's spread, to price what is held.

        Args:
            tick: The tick; a walked one already carries the spread.
        """
        if tick is not self._raw_ or self._spread_cost_.Accurate: return tick
        ask, bid = self._ask_bid_(tick)
        return self._synth_tick_(datetime_to_epoch(tick.Timestamp.DateTime), ask, bid, tick.Ask.Price, tick.Bid.Price)

    def _minimum_(self, tick: TickAPI, base_conversion: float, quote_conversion: float) -> float:
        """Computes the minimum commission of a deal in the account's asset.

        Args:
            tick: The tick of the deal.
            base_conversion: The base asset's rate.
            quote_conversion: The quote asset's rate.

        Returns:
            The minimum, 0 when commission is not accurate or the contract has none; a minimum charged in another asset is converted at the tick's time.
        """
        amount, asset = self._contract_.MinCommission or 0.0, self._contract_.MinCommissionAsset
        if not amount or not self._commission_cost_.Accurate: return 0.0
        if asset == self._account_asset_: return amount
        if asset == self._quote_asset_: return amount * quote_conversion
        if asset == self._base_asset_: return amount * base_conversion
        return amount * float(TapeAPI.rates(np.array([datetime_to_epoch(tick.Timestamp.DateTime)], dtype=np.int64), self._dataset_.Conversions[2])[1][0])

    def _fee_(self, volume: float, tick: TickAPI) -> float:
        """Computes the commission of a deal at a tick, quantized to the account's digits.

        Args:
            volume: The deal's volume in units.
            tick: The tick of the deal.
        """
        base_conversion, quote_conversion = self._conversions_(tick)
        return quantize(self._commission_cost_.amount(self._contract_, volume, self._mid_rate_(tick), base_conversion, quote_conversion, self._minimum_(tick, base_conversion, quote_conversion)), self._account_digits_)

    def _schedule_(self) -> tuple[np.ndarray, np.ndarray]:
        """Lists the swap rolls inside the run.

        Returns:
            The instants of the rolls and the days each one charges.
        """
        rolls = self._contract_.rolls(self._start_, self._stop_) if self._contract_ is not None else []
        return np.array([datetime_to_epoch(moment) for moment, _ in rolls], dtype=np.int64), np.array([days for _, days in rolls], dtype=np.int64)

    def _charge_(self) -> None:
        """Applies the next swap roll to the open positions.

        A position pays only if it opened before the roll and has seen more rolls than the contract skips.
        """
        index = self._roll_index_
        self._roll_index_ += 1
        for position, swap in self._owed_(index): self.book.charge(position, swap=swap)

    def _owed_(self, index: int) -> list[tuple[PositionAPI, float]]:
        """Lists what a swap roll charges each open position.

        Args:
            index: The roll's place in the schedule.
        """
        if not self._positions_: return []
        moment, count, quote = int(self._rolls_[0][index]), int(self._rolls_[1][index]), float(self._roll_rates_[index])
        price, skip, stamps, owed = self._tick_.Bid.Price if self._tick_ is not None else 0.0, int(self._contract_.SwapSkip or 0), self._rolls_[0], []
        for position in self._positions_.values():
            entry = datetime_to_epoch(position.EntryTimestamp.DateTime)
            if entry < moment and index - int(np.searchsorted(stamps, entry, side="right")) >= skip:
                owed.append((position, quantize(self._swap_cost_.amount(self._contract_, position.Direction == Direction.Buy, position.Volume, price, count, quote if quote == quote else 1.0), self._account_digits_)))
        return owed

    def _due_(self, stamp: int) -> float:
        """Sums the swap of the rolls that have passed by an instant and that the walk has not come to yet.

        Args:
            stamp: The instant.
        """
        stamps, index, due = self._rolls_[0], self._roll_index_, 0.0
        while index < stamps.size and stamps[index] <= stamp:
            due += sum(swap for _, swap in self._owed_(index))
            index += 1
        return due

    def _accrue_(self, stamp: int) -> None:
        """Applies every roll up to an instant.

        Args:
            stamp: The instant.
        """
        stamps = self._rolls_[0]
        while self._roll_index_ < stamps.size and stamps[self._roll_index_] <= stamp: self._charge_()

    def _roll_through_(self, bar: BarAPI, stamp: int) -> None:
        """Applies every roll up to an instant, closing the bar's segment at each one first.

        The book receives the segment of the bar before the roll, so the position's P&L is as the roll found it.

        Args:
            bar: The bar being walked.
            stamp: The instant.
        """
        stamps = self._rolls_[0]
        while self._roll_index_ < stamps.size and stamps[self._roll_index_] <= stamp:
            moment = int(stamps[self._roll_index_])
            if self._positions_ and moment > self._mark_:
                segment = self._segment_(bar, self._mark_, moment - 1)
                if segment is not None: self.book.update_data(segment, False)
                self._mark_, self._segmented_ = moment, True
            self._charge_()

    def _next_pid_(self) -> int:
        """Returns the next position identifier, advancing the trade counter with it."""
        next(self._tids_)
        return next(self._pids_)

    def _quantity_(self, volume: float) -> float:
        """Converts a volume in units to lots.

        Args:
            volume: The volume in units.
        """
        return self._contract_.lots(volume)

    def _build_position_(self, direction: Direction, position_type: PositionType, volume: float, tick: TickAPI, sl_price: Union[float, None], tp_price: Union[float, None], deal: Union[tuple[float, float], Missing] = MISSING) -> PositionAPI:
        """Builds a position as it opens, charged its spread and commission.

        Args:
            direction: The side.
            position_type: The kind of position.
            volume: The volume in units.
            tick: The tick it opens on.
            sl_price: The stop loss price, if any.
            tp_price: The take profit price, if any.
            deal: The price of the deal and what it lost, when the deal is larger than the position.

        Returns:
            The position, with the spread and the slippage as its first loss.
        """
        ask, bid = self._ask_bid_(tick)
        entry_price, lost = deal or self._deal_(direction, volume, tick)
        quote_conversion = self._conversions_(tick)[1]
        gross = (bid - entry_price if direction == Direction.Buy else entry_price - ask) * volume * quote_conversion
        commission = self._fee_(volume, tick)
        return PositionAPI(
            UID=self._next_pid_(),
            Account=self.account,
            Security=self._security_,
            Type=position_type,
            Direction=direction,
            EntryTimestamp=tick.Timestamp.DateTime,
            EntryPrice=entry_price,
            Volume=volume,
            Quantity=self._quantity_(volume),
            GrossPnL=gross,
            SpreadPnL=(bid - ask) * volume * quote_conversion,
            SlippagePnL=-lost * volume * quote_conversion if self._modeled_ else None,
            CommissionPnL=commission,
            SwapPnL=0.0,
            NetPnL=gross + commission,
            UsedMargin=0.0,
            StopLossPrice=sl_price,
            TakeProfitPrice=tp_price,
            Label=self.__class__.__name__,
            Comment=position_type.name
        )

    def _margin_(self, volume: float, tick: TickAPI) -> float:
        """Computes the margin a volume holds at a tick.

        Args:
            volume: The volume in units.
            tick: The tick whose base conversion prices it.

        Returns:
            The margin in the account's asset, by the contract's tiers and the account's leverage.
        """
        return self._contract_.margin(volume, self._conversions_(tick)[0], self._account_leverage_)

    def _partners_(self) -> list[BacktestingAPI]:
        """Lists the engines of the mandates that trade this one's security, itself included: the broker holds one margin for all their positions."""
        return [executor for executor in self._siblings_ or [self] if executor._security_.UID == self._security_.UID]

    def _used_(self, without: Union[BacktestingAPI, None] = None) -> float:
        """Sums the margin the account holds, that of each security once.

        Args:
            without: An engine whose security is left out.
        """
        held = {executor._security_.UID: executor._held_ for executor in self._siblings_ or [self]}
        if without is not None: del held[without._security_.UID]
        return sum(held.values())

    def _combined_(self, sides: dict[Direction, float]) -> float:
        """Combines the margins of a security's two sides by the account's margin mode.

        Args:
            sides: The margin of each side.

        Returns:
            The larger side for `Max`, the difference of the sides for `Net`, the sum otherwise.
        """
        buys, sells = sides.get(Direction.Buy, 0.0), sides.get(Direction.Sell, 0.0)
        match self.account.MarginMode:
            case MarginMode.Max: return max(buys, sells)
            case MarginMode.Net: return abs(buys - sells)
            case _: return buys + sells

    def _sized_(self, direction: Direction, change: float = 0.0) -> float:
        """Computes the margin of one side of the security at the current tick: the volume of all its positions, whichever mandate holds them, goes through the tiers together.

        Args:
            direction: The side.
            change: A volume to count beside what the side holds, negative for one it loses.
        """
        return self._margin_(sum(position.Volume for executor in self._partners_() for position in executor._positions_.values() if position.Direction == direction) + change, self._tick_)

    def _affords_(self, direction: Direction, volume: float, turning: bool = False) -> bool:
        """Tells whether the free margin covers a volume added to a side; the other side keeps the price it was last held at.

        Args:
            direction: The side.
            volume: The volume added.
            turning: Whether the other side closes first, as when a netted position is turned around.

        Returns:
            `True` when the extra margin the account would hold does not exceed its free equity.
        """
        needed = self._combined_({**({} if turning else self._sides_), direction: self._sized_(direction, volume)}) - self._held_
        return needed <= self._free_() + EPSILON

    def _free_(self) -> float:
        """Returns the account's free margin at the current tick, every security at its price of that instant."""
        if self._tick_ is None: return self._settled_() - (self.account.MarginUsed or 0.0)
        return self._equity_at_(self._tick_, datetime_to_epoch(self._tick_.Timestamp.DateTime)) - (self.account.MarginUsed or 0.0)

    def _hold_(self, direction: Direction, changed: Union[PositionAPI, None] = None) -> None:
        """Prices the margin of one side at the current tick, whichever mandate holds its positions, and updates the account.

        The other side keeps its price. A position shows, truncated, what it would hold alone at its own last change; the account holds
        the unrounded sum truncated once, summed over the securities, as cTrader does.

        Args:
            direction: The side whose volume changed.
            changed: The position whose volume did; `None` when it is closed.
        """
        partners = self._partners_()
        for executor in partners:
            for position in executor._positions_.values():
                if position.Direction == direction: executor._priced_[position.UID] = self._margin_(position.Volume, self._tick_)
        if changed is not None: changed.UsedMargin = truncate(self._priced_[changed.UID], self._account_digits_)
        if changed is not None and self._delay_: self._entered_[0] = max(self._entered_[0], datetime_to_epoch(self._tick_.Timestamp.DateTime))
        # What the equity allows the other mandates to skip was worked out with this side's old volume
        self._bound_ = None
        for sibling in self._siblings_:
            if sibling is not self and sibling._positions_: sibling._stale_ = True
        sides = {**self._sides_, direction: self._sized_(direction)}
        for executor in partners: executor._sides_, executor._held_ = sides, self._combined_(sides)
        account = self.account
        account.MarginUsed = truncate(self._used_(), self._account_digits_)
        equity = self.portfolio.Book.Equity
        account.MarginFree = equity - account.MarginUsed
        account.MarginLevel = equity / account.MarginUsed * 100.0 if account.MarginUsed > EPSILON else None

    @staticmethod
    def _pnl_at_(position: PositionAPI, tick: TickAPI, quote: float) -> float:
        """Computes a position's net P&L at a tick.

        Args:
            position: The position.
            tick: The tick; a buy closes at its bid and a sell at its ask.
            quote: The quote asset's conversion rate.

        Returns:
            The price move over the average entry, plus the commission and swap so far.
        """
        entry = position._average_price_ or position.EntryPrice.Price
        move = tick.Bid.Price - entry if position.Direction == Direction.Buy else entry - tick.Ask.Price
        return move * position.Volume * quote + (position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + (position.SwapPnL.PnL if position.SwapPnL else 0.0)

    def _floating_(self, tick: TickAPI) -> float:
        """Sums the net P&L of this security's open positions at a tick, with the swap due by then.

        Args:
            tick: The tick.
        """
        tick = self._charged_(tick)
        quote = self._conversions_(tick)[1]
        return sum(self._pnl_at_(position, tick, quote) for position in self._positions_.values()) + self._due_(datetime_to_epoch(tick.Timestamp.DateTime))

    def _booked_(self) -> float:
        """Returns the account's equity without any floating P&L, with the trades the book is still to be told of."""
        return self.portfolio.Book.Equity - self.portfolio.Book.UnrealizedPnL + sum(argument.NetPnL.PnL for argument in self._arg_queue_ if isinstance(argument, TradeAPI))

    def _settled_(self, stamp: Union[int, None] = None) -> float:
        """Returns the account's equity without this mandate's floating P&L.

        Args:
            stamp: The instant at which the other mandates are priced; without one each counts at the last tick it walked.
        """
        others = [sibling for sibling in self._siblings_ if sibling is not self and sibling._positions_]
        return self._booked_() + sum(sibling._floating_(sibling._tick_ if stamp is None else sibling._tick_at_(stamp)) for sibling in others)

    def _line_(self) -> tuple[float, float, float, float]:
        """Writes the net P&L of this mandate's positions as a line in its bid and ask, at the current conversion.

        Returns:
            `(constant, long units, short units, fees)`: the P&L is `constant + long * bid - short * ask`, and `fees` is its part that no price moves.
        """
        quote, longs, shorts, cost, fees = self._conversions_(self._tick_)[1], 0.0, 0.0, 0.0, 0.0
        for position in self._positions_.values():
            entry = position._average_price_ or position.EntryPrice.Price
            if position.Direction == Direction.Buy: longs, cost = longs + position.Volume, cost + position.Volume * entry
            else: shorts, cost = shorts + position.Volume, cost - position.Volume * entry
            fees += (position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + (position.SwapPnL.PnL if position.SwapPnL else 0.0)
        return fees - quote * cost, quote * longs, quote * shorts, fees

    def _lowest_(self, first: int, last: int) -> float:
        """Bounds from below the net P&L this mandate's positions have between two instants, for the tick filter of another mandate.

        Args:
            first: The first instant.
            last: The last instant.

        Returns:
            The P&L at the worst bid and the worst ask of the time, less a margin for the conversion's own move.
        """
        # Whole minutes, so the bound is worked out once for all the mandates that ask about the same bar
        key = (first // 60_000, last // 60_000 + 1, self._roll_index_)
        if self._bound_ is not None and self._bound_[0] == key: return self._bound_[1]
        first, last = key[0] * 60_000, key[1] * 60_000
        source = self._dataset_.Ticks if self._walks_ticks_() else self._dataset_.Points
        # The price in force at the first instant is the last one before it
        start = max(int(np.searchsorted(source.Stamps, first, side="right")) - 1, 0)
        stop = max(int(np.searchsorted(source.Stamps, last, side="right")), start + 1)
        bid, _, ask = self._spread_cost_.bounds(self._contract_, source.Asks[start:stop], source.Bids[start:stop])
        constant, longs, shorts, _ = self._line_()
        lowest = constant + min(self._due_(last), 0.0) + longs * float(np.min(bid)) - shorts * float(np.max(ask))
        self._bound_ = key, lowest - 0.1 * abs(lowest)
        return self._bound_[1]

    def _exposure_(self) -> Union[tuple[float, float, float, float], None]:
        """Bounds the account's equity linearly in the current bid and ask, for the tick filter.

        The other mandates count at the worst their prices make them within the walked bar, so no tick where the account reaches a level is missed.

        Returns:
            `(constant, long units, short units, floor)` so that equity is at least `constant + long * bid - short * ask`, and `floor` is
            the equity at which a stop-out, an armed margin call or a loss limit, the mandate's own included, can fire, widened by a tenth of the loss or gain that leads
            there, for a conversion that moves up to 9 % within the bar; `None` when nothing can.
        """
        level, own = (self._equity_below_[alone][0] if alone in self._equity_below_ and (self._positions_ or self._orders_) else -math.inf for alone in (False, True))
        used = (self.account.MarginUsed or 0.0) if self._positions_ and (self._account_stop_out_ or self._armed_) else 0.0
        if used <= EPSILON and level == own == -math.inf: return None
        (constant, longs, shorts, fees), bounds = self._line_(), []
        # A roll inside the bar charges its swap before the level is reached, so what it takes is counted from the start
        due = min(self._due_(self._ends_), 0.0)
        constant, fees = constant + due, fees + due
        if own > -math.inf: bounds.append((self.book.InitialBalance + self._earned_, own))
        if used > EPSILON or level > -math.inf:
            settled, others = self._booked_(), [sibling for sibling in self._siblings_ if sibling is not self and sibling._positions_]
            if others:
                marks = self._walked_.marks()
                settled += sum(sibling._lowest_(marks.Opened, marks.Closed) for sibling in others)
            floor = max(self._account_stop_out_, self._armed_[0] if self._armed_ else 0.0) / 100.0 * used if used > EPSILON else -math.inf
            bounds.append((settled, max(floor, level)))
        # The account's equity and the mandate's own move alike with these prices, so the one nearest to its floor stands for both
        settled, floor = min(((settled, floor + 0.1 * abs(settled + fees - floor)) for settled, floor in bounds), key=lambda bound: bound[0] - bound[1])
        return settled + constant, longs, shorts, floor + 10.0 ** -self._account_digits_

    def _alone_at_(self, tick: TickAPI) -> float:
        """Returns the equity the mandate would have at a tick had it the account alone.

        Args:
            tick: The tick.
        """
        return self.book.InitialBalance + self._earned_ + self._floating_(tick)

    def _equity_at_(self, tick: TickAPI, stamp: Union[int, None] = None) -> float:
        """Returns the account's equity at a tick.

        Args:
            tick: The tick.
            stamp: Its instant, at which the other mandates are priced too; without one each counts at the last tick it walked.
        """
        return self._settled_(stamp) + self._floating_(tick)

    def _level_at_(self, tick: TickAPI, stamp: Union[int, None] = None) -> float:
        """Returns the margin level, in percent, at a tick.

        Args:
            tick: The tick.
            stamp: Its instant, at which the other mandates are priced too; without one each counts at the last tick it walked.
        """
        return self._equity_at_(tick, stamp) / self.account.MarginUsed * 100.0

    def _restores_(self, executor: BacktestingAPI, position: PositionAPI, volume: float, equity: float) -> bool:
        """Tells whether closing a volume of a position lifts the margin level above the stop-out level.

        Args:
            executor: The position's mandate.
            position: The position.
            volume: The volume to close.
            equity: The equity before the close.
        """
        sides = {**executor._sides_, position.Direction: executor._sized_(position.Direction, -volume)}
        used = truncate(self._used_(without=executor) + executor._combined_(sides), self._account_digits_)
        return used <= EPSILON or (equity + executor._fee_(volume, executor._tick_)) / used * 100.0 > self._account_stop_out_ + EPSILON

    def _smart_volume_(self, executor: BacktestingAPI, position: PositionAPI, equity: float) -> float:
        """Finds the least volume of a position whose closing restores the margin level.

        Searches in steps of the contract's volume step; a remainder below the minimum volume closes the whole position.

        Args:
            executor: The position's mandate.
            position: The position.
            equity: The equity before the close.

        Returns:
            The volume to close.
        """
        step = executor._contract_.VolumeStep or position.Volume
        low, high = 1, max(1, math.ceil(position.Volume / step - EPSILON))
        # The least volume that restores the level is found by bisection over the steps, since closing more never lowers the level
        while low < high:
            middle = (low + high) // 2
            if self._restores_(executor, position, min(round(middle * step, 8), position.Volume), equity): high = middle
            else: low = middle + 1
        volume = min(round(low * step, 8), position.Volume)
        return position.Volume if position.Volume - volume < (executor._contract_.VolumeMin or 0.0) - EPSILON else volume

    def _stop_out_(self, position: PositionAPI, volume: float) -> None:
        """Closes or reduces a position as a margin call.

        Args:
            position: The position.
            volume: The volume to close; the whole of it closes the position.
        """
        buy = position.Direction == Direction.Buy
        if volume < position.Volume - EPSILON: self._emit_reduce_(position, volume, UpdateID.MarginCallDecreasedBuyPositionVolume if buy else UpdateID.MarginCallDecreasedSellPositionVolume)
        else: self._emit_close_(position, self._tick_, UpdateID.MarginCallBuyPosition if buy else UpdateID.MarginCallSellPosition)

    def _liquidate_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> Iterator:
        """Closes positions while the margin level is at or below the stop-out level.

        The stop-out mode chooses what closes: every position, the one with the largest loss, or the one holding the most margin
        (`Smart` also finds the least volume that lifts the level). Positions of other mandates are caught up to the same moment
        first.

        Args:
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.

        Yields:
            After each close, so the caller can process its updates before the next one.
        """
        while (self.account.MarginUsed or 0.0) > EPSILON:
            tick = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            equity = self._equity_at_(tick, self._epoch_(timestamp))
            level = equity / self.account.MarginUsed * 100.0
            if level > self._account_stop_out_ + EPSILON: return
            held = [(executor, position) for executor in self._siblings_ or [self] for position in executor._positions_.values()]
            if not held: return
            self._cut_(self._epoch_(timestamp))
            self._tick_ = tick
            match self._stop_out_mode_:
                case StopOutMode.All: chosen = held
                case StopOutMode.Loss:
                    # Every position at its product's price of this instant, whoever holds it
                    ticks = {executor._mandate_: tick if executor is self else executor._tick_at_(self._epoch_(timestamp)) for executor, _ in held}
                    chosen = [min(held, key=lambda pair: pair[0]._pnl_at_(pair[1], ticks[pair[0]._mandate_], pair[0]._conversions_(ticks[pair[0]._mandate_])[1]))]
                case _: chosen = [max(held, key=lambda pair: pair[0]._priced_.get(pair[1].UID, 0.0))]
            for executor, position in chosen:
                if executor is not self:
                    executor._catch_up_(self._epoch_(timestamp), self._security_)
                    self._resend_[executor._mandate_] = self._epoch_(timestamp)
                volume = self._smart_volume_(executor, position, equity) if self._stop_out_mode_ is StopOutMode.Smart else position.Volume
                self._log_.debug(lambda level=level, position=position, volume=volume: f"Margin Operation: Stopped Out ({self._stop_out_mode_.name} · Position {position.UID} · Volume {volume:g} of {position.Volume:g} · Margin {position.UsedMargin}) · Level {level:.2f}%")
                executor._stop_out_(position, volume)
                yield
            if self._stop_out_mode_ is StopOutMode.All: return

    def _worth_(self, mandate: Union[MandateAPI, None] = None) -> float:
        """Returns the equity at the moment of the running cycle, every security at its price of that instant.

        Args:
            mandate: The mandate whose own it is, as if it had the account alone; the account's when `None`.
        """
        running = self._executors_[self._running_] if self._executors_ else self
        tick = running._tick_
        if tick is None: return super()._worth_(mandate)
        stamp = datetime_to_epoch(tick.Timestamp.DateTime)
        if mandate is None: return running._equity_at_(tick, stamp)
        executor = self._executors_[mandate.Index] if self._executors_ else self
        return executor._alone_at_(tick if executor is running else executor._tick_at_(stamp)) if executor._positions_ else mandate.Book.InitialBalance + executor._earned_

    def _aim_(self, action: ActionAPI) -> None:
        """Arms the level of a loss limit; when it moves, every mandate it holds for looks again for the ticks that matter to it, from this moment on.

        It is kept as an equity, which a closed trade alone does not move.

        Args:
            action: The action.
        """
        mandate, running = self._mandate_at_(action) if action.Alone else None, self._executors_[self._running_] if self._executors_ else self
        level = action.Result + (self.account if mandate is None else mandate.Book).Balance
        until = None if action.Until is None else datetime_to_epoch(action.Until)
        for executor in self._executors_ or [self]:
            if mandate is not None and executor._mandate_ != mandate.Index: continue
            before, executor._equity_below_[action.Alone] = executor._equity_below_.get(action.Alone, (-math.inf, None)), (level, until)
            if until == before[1] and (level == before[0] or abs(level - before[0]) <= EPSILON): continue
            # The clock is already here, so a mandate that waits further on must not look for the new level in what has passed
            if executor is running: executor._arm_version_ += 1
            else: self._resend_.setdefault(executor._mandate_, datetime_to_epoch(self._now_()) - 1)

    def _process_actions_(self, actions: list[ActionAPI], terminated: bool = False) -> None:
        """Executes a cycle's actions.

        Args:
            actions: The actions.
            terminated: Whether the strategy has terminated.
        """
        # A market order executes here, so from now on the account's margin holds it
        for order in self._underway_:
            if order.Addition is not None and "Order" not in order.Action.ActionID.name: order.Addition = replace(order.Addition, Margin=0.0)
        super()._process_actions_(actions, terminated)

    def _breach_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float, alone: bool) -> Iterator:
        """Signals that the equity has fallen to the level of a loss limit, or that its day has ended; what to cancel and close is the run's to order.

        Args:
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            alone: Whether the level is that of this mandate's own equity, instead of the account's.

        Yields:
            After the signal.
        """
        (level, until), stamp = self._equity_below_[alone], self._epoch_(timestamp)
        tick = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        if (until is None or stamp < until) and (self._alone_at_(tick) if alone else self._equity_at_(tick, stamp)) > level + EPSILON: return
        self._cut_(stamp)
        self._tick_ = tick
        self._enqueue_(UpdateID.EquityBelowTarget)
        yield

    def _alarm_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> Iterator:
        """Raises a margin call for every armed level the margin level has fallen to.

        Each level fires once and is armed again by `_rearm_`.

        Args:
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.

        Yields:
            After each level raised.
        """
        if (self.account.MarginUsed or 0.0) <= EPSILON: return
        tick = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        level = self._level_at_(tick, self._epoch_(timestamp))
        crossed = [threshold for threshold in self._armed_ if level <= threshold + EPSILON]
        if not crossed: return
        self._cut_(self._epoch_(timestamp))
        self._tick_ = tick
        for threshold in crossed:
            self._armed_.remove(threshold)
            self._log_.debug(lambda level=level, threshold=threshold: f"Margin Operation: Called (Level {level:.2f}% · Threshold {threshold:g}%)")
            self._enqueue_(UpdateID.MarginCallTrigger, level, threshold)
            yield

    def _rearm_(self) -> None:
        """Arms again the margin-call levels the margin level has risen above."""
        disarmed = [threshold for threshold in self._margin_calls_ if threshold not in self._armed_]
        if not disarmed: return
        level = self._level_at_(self._tick_) if (self.account.MarginUsed or 0.0) > EPSILON else math.inf
        self._armed_.extend(threshold for threshold in disarmed if level > threshold + EPSILON)
        self._armed_.sort(reverse=True)

    def _deny_(self, action: ActionAPI, reason: str) -> None:
        """Refuses an action and tells the strategy.

        Args:
            action: The refused action.
            reason: Why, such as `NoMoney` or `BadVolume`.
        """
        self._log_.debug(lambda: f"Execution Operation: Denied ({action.ActionID.name} · {reason}) · Free {self._free_():.2f}")
        self._enqueue_(UpdateID.Denied, action.ActionID, reason)

    def _extent_(self) -> tuple[datetime, datetime]:
        """Returns the first and the last moment of the run."""
        return self._start_, self._stop_

    def _now_(self) -> datetime:
        """Returns the time the run has reached: that of its last tick or of the last bar only the portfolio reads, or its start before the first one."""
        tick = (self._executors_[self._running_] if self._executors_ else self)._tick_
        now = tick.Timestamp.DateTime if tick is not None else self._start_
        return max(now, epoch_to_datetime(self._summoned_)) if self._summoned_ else now

    def _raises_(self, action: ActionAPI) -> bool:
        """Tells whether an action raises what this mandate holds at this moment, whatever it held when the action was decided.

        Args:
            action: The action.
        """
        name = action.ActionID.name
        if name.endswith("OrderVolume"): held = self._orders_.get(action.OrderID)
        elif name.endswith("PositionVolume"): held = self._positions_.get(action.PositionID)
        elif name in ("OpenBuyPosition", "OpenSellPosition") and self._netting_:
            # Against the position a netted account holds, only what goes beyond it is new
            held = next((position for position in self._positions_.values() if position.Direction != action.Direction), None)
            return held is None or action.Volume > held.Volume + EPSILON
        else: return name.startswith("Open")
        return held is not None and action.Volume > held.Volume + EPSILON

    def _leaving_(self) -> tuple[float, float]:
        """Returns the spread in pips and the age in seconds of the quote an order leaves on."""
        stamp, (ask, bid) = datetime_to_epoch(self._tick_.Timestamp.DateTime), self._ask_bid_(self._tick_)
        # The quote of a product that is not the one ticking came some time before this instant
        stamps = self._dataset_.Ticks.Stamps if self._delay_ else self._span_(self._walked_)[0]
        place = int(np.searchsorted(stamps, stamp, side="right")) - 1
        return (ask - bid) / self._contract_.PipSize, (stamp - int(stamps[place])) / 1000.0 if place >= 0 else 0.0

    def _spread_of_(self, mandate: MandateAPI, quote: TickAPI) -> float:
        """Returns the spread the run charges on a quote, in price.

        Args:
            mandate: The mandate of the quote.
            quote: The quote; a tick the mandate was told of already carries the spread.
        """
        if quote is mandate.Tick: return super()._spread_of_(mandate, quote)
        return self._spread_cost_.amount((self._executors_[mandate.Index] if self._executors_ else self)._contract_, quote.Ask.Price, quote.Bid.Price, datetime_to_epoch(quote.Timestamp.DateTime))

    def _lots_of_(self, position: PositionAPI) -> list:
        """Returns a position's lots, the fills it is made of, creating the record from the position on first use.

        Args:
            position: The position.

        Returns:
            The lots, oldest first, each `[time, price, volume, commission, spread, slippage]`.
        """
        lots = self._lots_.get(position.UID)
        if lots is None: lots = self._lots_[position.UID] = [[position.EntryTimestamp.DateTime, position.EntryPrice.Price, position.Volume, position.CommissionPnL.PnL if position.CommissionPnL else 0.0, position.SpreadPnL.PnL if position.SpreadPnL else 0.0, position.SlippagePnL.PnL if position.SlippagePnL else 0.0]]
        return lots

    def _consume_(self, position: PositionAPI, volume: float) -> tuple[datetime, float, float, float, float]:
        """Takes a volume from the oldest lots of a position, first in first out.

        Args:
            position: The position.
            volume: The volume to take.

        Returns:
            The first lot's opening time, the average entry price of the lots taken, and their commission, spread and slippage.
        """
        lots, left, portions, commission, spread, slippage = self._lots_of_(position), volume, [], 0.0, 0.0, 0.0
        while left > EPSILON and lots:
            stamp, price, size, fee, paid, lost = lots[0]
            taken = min(size, left)
            portions.append((stamp, price, taken))
            share = quantize(fee * (taken / size), self._account_digits_) if taken < size - EPSILON else fee
            commission, spread, slippage, left = commission + share, spread + paid * (taken / size), slippage + lost * (taken / size), left - taken
            if taken < size - EPSILON: lots[0] = [stamp, price, size - taken, quantize(fee - share, self._account_digits_), paid * ((size - taken) / size), lost * ((size - taken) / size)]
            else: lots.pop(0)
        entry = portions[0][1] if len(portions) == 1 else sum(price * taken for _, price, taken in portions) / sum(taken for _, _, taken in portions)
        return portions[0][0], entry, commission, spread, slippage

    def _build_trade_(self, position: PositionAPI, volume: float, tick: TickAPI, deal: tuple[float, float]) -> TradeAPI:
        """Builds the trade a close or reduction makes.

        The entry is the average of the lots consumed; the commission adds the closing fee and the conversion fee of the contract. The margin is the share of the volume closed.

        Args:
            position: The position.
            volume: The volume closed.
            tick: The tick it closes on.
            deal: The closing price and what the deal lost.
        """
        direction, (exit_price, lost) = position.Direction, deal
        quote_conversion = self._conversions_(tick)[1]
        opened, entry, commission, spread, slippage = self._consume_(position, volume)
        delta = (exit_price - entry) if direction == Direction.Buy else (entry - exit_price)
        gross = quantize(delta * volume * quote_conversion, self._account_digits_)
        ratio = volume / position.Volume if position.Volume else 1.0
        conversion = self._contract_.ConversionFee if self._quote_asset_ != self._account_asset_ else None
        commission = quantize(commission + self._fee_(volume, tick) - (conversion / 100.0 * max(gross, 0.0) if conversion else 0.0), self._account_digits_)
        swap = (position.SwapPnL.PnL if position.SwapPnL else 0.0) * ratio
        return TradeAPI(
            UID=next(self._tids_),
            Position=position.UID,
            Account=self.account,
            Security=self._security_,
            Type=position.Type,
            Direction=direction,
            EntryTimestamp=opened,
            ExitTimestamp=tick.Timestamp.DateTime,
            EntryPrice=entry,
            ExitPrice=exit_price,
            Volume=volume,
            Quantity=self._quantity_(volume),
            UsedMargin=quantize((position.UsedMargin or 0.0) * ratio, self._account_digits_),
            GrossPnL=gross,
            SpreadPnL=spread,
            SlippagePnL=slippage - lost * volume * quote_conversion if self._modeled_ else None,
            CommissionPnL=commission,
            SwapPnL=swap,
            NetPnL=gross + commission + swap,
            Label=self.__class__.__name__,
            Comment=position.Type.name
        )

    def _unveil_(self, stamp: int) -> None:
        """Brings the markets that no machine waits for up to an instant, so whoever reads them there finds every bar known by then.

        Args:
            stamp: The instant.
        """
        for feed in self._behind_:
            names, bars, moments, revealed = feed
            count = int(np.searchsorted(moments, stamp, side="right"))
            if count == revealed: continue
            for name in names:
                self.markets[name].advance(count - revealed)
                self.markets[name].Bar = bars[count - 1]
            feed[3] = count

    def _listed_openings_(self) -> deque:
        """Lists the openings the run tells of, in time order: those of the markets some machine waits for, from the first bar told closed on.

        A bar of time or ticks opens at the tick that made the one before it known, a brick one tick later. One that opens and closes at
        the same tick is only told closed. Those of a product that is only read are told by `_overhear_`.

        Returns:
            Each opening's instant, its market's place in the run and its row in the market's bars.
        """
        names, clock, openings = self._awaited_(UpdateID.BarOpened), self._dataset_.Clock, []
        if clock.Moments.size < 2: return deque()
        reads = self._reads_(self._markets_)
        for place, (name, timeframe) in enumerate(self._timeframes_.items()):
            if name not in names or name in reads: continue
            stamps, known = self._dataset_.MarketBars[timeframe.UID].Stamps[1], clock.Known[timeframe.UID][clock.known(timeframe.UID):]
            openings.extend((int(stamps[row]), place, int(row)) for row in np.flatnonzero((stamps >= clock.Moments[1]) & (stamps < known)))
        return deque(sorted(openings))

    def _opened_by_(self, stamp: int, first: TickAPI) -> list:
        """Takes the bars that have opened by an instant and were not told yet.

        Args:
            stamp: The instant.
            first: The tick that opened them, as the tape holds it.

        Returns:
            Their `(market name, bar)` pairs; each bar holds its first tick alone.
        """
        opened, markets = [], list(self._timeframes_.items())
        while self._openings_ and self._openings_[0][0] <= stamp:
            _, place, row = self._openings_.popleft()
            name, timeframe = markets[place]
            opened.append((name, self._dataset_.MarketBars[timeframe.UID].opening(row, first)))
        # The next opening is an instant the walk must stop at, so it is looked for again
        if opened: self._arm_version_ += 1
        return opened

    def _enqueue_bars_(self, closes: list, opens: list) -> None:
        """Queues the bars that closed and those that opened at one instant, then `Complete`.

        Args:
            closes: The `(market name, bar)` pairs that closed.
            opens: Those that opened.
        """
        for update_id, bars in ((UpdateID.BarClosed, closes), (UpdateID.BarOpened, opens)):
            for name, bar in bars:
                self._uid_queue_.append(update_id)
                if self._tag_ is not None: self._arg_queue_.append(self._tag_)
                self._arg_queue_.append(name)
                self._arg_queue_.append(bar)
        self._uid_queue_.append(UpdateID.Complete)

    def _enqueue_(self, update_id: UpdateID, *args: Any) -> None:
        """Queues an update for the strategy, then `Complete`.

        Args:
            update_id: The update.
            *args: Its arguments; a mandate's tag goes first.
        """
        self._uid_queue_.append(update_id)
        if self._tag_ is not None: self._arg_queue_.append(self._tag_)
        for arg in args: self._arg_queue_.append(arg)
        self._uid_queue_.append(UpdateID.Complete)

    def _defer_(self, item: Union[OrderAPI, PositionAPI], former: Union[OrderAPI, PositionAPI, None] = None) -> None:
        """Keeps what a position or an order was until its change arrives, since the broker goes on with that.

        Args:
            item: The position or the order.
            former: A copy of it from before the change; `None` when it is new, so there is nothing to reach until it arrives.
        """
        if self._delay_: self._former_.setdefault((type(item), item.UID), []).append((datetime_to_epoch(self._tick_.Timestamp.DateTime), former, set(self._relative_.get(item.UID, ()))))

    def _in_force_(self, item: Union[OrderAPI, PositionAPI]) -> Union[OrderAPI, PositionAPI, None]:
        """Returns a position or an order as the broker has it at the walked tick, `None` before it arrives.

        Args:
            item: The position or the order.
        """
        changes = self._former_.get((type(item), item.UID))
        return changes[0][1] if changes else item

    def _revert_(self, item: Union[OrderAPI, PositionAPI]) -> None:
        """Takes back the changes on their way to a position or an order that was reached before they arrived; of a position only the levels, since its volumes are already booked.

        Args:
            item: The position or the order.
        """
        changes = self._former_.pop((type(item), item.UID), None)
        if not changes: return
        _, former, relative = changes[0]
        item.StopLossPrice, item.TakeProfitPrice = former.StopLossPrice, former.TakeProfitPrice
        if isinstance(item, PositionAPI): return
        item.Volume, item.StopPrice, item.LimitPrice = former.Volume, former.StopPrice, former.LimitPrice
        item.ExpirationTimestamp, item.TimeInForce = former.ExpirationTimestamp, former.TimeInForce
        self._relative_[item.UID] = relative

    @staticmethod
    def _frozen_(item: Union[OrderAPI, PositionAPI]) -> Union[OrderAPI, PositionAPI]:
        """Copies an order or a position as it stands; prices, results and times are changed in place, so the copy gets its own.

        Args:
            item: The order or the position.
        """
        frozen = copy(item)
        for name, value in vars(item).items():
            if isinstance(value, (PriceAPI, PnLAPI, TimestampAPI)): setattr(frozen, name, copy(value))
        return frozen

    def _freeze_(self, item: Union[OrderAPI, PositionAPI]) -> None:
        """Keeps an order or a position as it was before it changes: for the waiting updates, so each shows the state it tells of, and for the walk until the change arrives.

        Called only once the change is certain: its own update then carries the item itself, which is what the books end up holding.

        Args:
            item: The order or the position.
        """
        if self._delay_: self._defer_(item, self._frozen_(item))
        places = [place for place, argument in enumerate(self._arg_queue_) if argument is item]
        if not places: return
        frozen = self._frozen_(item)
        for place in places: self._arg_queue_[place] = frozen

    def _net_position_(self) -> Union[PositionAPI, None]:
        """Returns the single position of a netted account, or `None`."""
        return next(iter(self._positions_.values()), None)

    def _emit_increase_(self, action: ActionAPI, position: PositionAPI, direction: Direction, volume: float, sl_price: Union[float, None], tp_price: Union[float, None], deal: Union[tuple[float, float], Missing] = MISSING) -> None:
        """Adds volume to an open position of a netted account.

        The new volume must be affordable; otherwise the action is denied. The entry price becomes the volume-weighted average.

        Args:
            action: The open action.
            position: The position.
            direction: The side, equal to the position's.
            volume: The volume to add.
            sl_price: The stop loss price, if any.
            tp_price: The take profit price, if any.
            deal: The price of the deal and what it lost; priced at the current tick when missing.
        """
        if not self._affords_(direction, volume): self._deny_(action, "NoMoney"); return
        self._freeze_(position)
        if sl_price is not None: position.StopLossPrice = sl_price
        if tp_price is not None: position.TakeProfitPrice = tp_price
        ask, bid = self._ask_bid_(self._tick_)
        fill, lost = deal or self._deal_(direction, volume, self._tick_)
        quote_conversion = self._conversions_(self._tick_)[1]
        fee, paid, lost = self._fee_(volume, self._tick_), (bid - ask) * volume * quote_conversion, -lost * volume * quote_conversion
        self._lots_of_(position).append([self._tick_.Timestamp.DateTime, fill, volume, fee, paid, lost])
        total = position.Volume + volume
        position._average_price_ = ((position._average_price_ or position.EntryPrice.Price) * position.Volume + fill * volume) / total
        position.EntryPrice.Price = quantize(position._average_price_, self._digits_)
        position.Volume = total
        position.Quantity = self._quantity_(total)
        position.CommissionPnL = quantize((position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + fee, self._account_digits_)
        position.SpreadPnL = (position.SpreadPnL.PnL if position.SpreadPnL else 0.0) + paid
        if self._modeled_: position.SlippagePnL = (position.SlippagePnL.PnL if position.SlippagePnL else 0.0) + lost
        self._hold_(direction, position)
        self._arm_version_ += 1
        update_id = UpdateID.IncreasedBuyPositionVolume if direction == Direction.Buy else UpdateID.IncreasedSellPositionVolume
        self._enqueue_(update_id, self._bar_, position)

    def _emit_reduce_(self, position: PositionAPI, volume: float, update_id: Union[UpdateID, Missing] = MISSING, deal: Union[tuple[float, float], Missing] = MISSING) -> None:
        """Closes part of a position.

        Args:
            position: The position.
            volume: The volume to close.
            update_id: The update to send; the plain decrease when missing.
            deal: The price of the deal and what it lost; priced at the current tick when missing.
        """
        self._freeze_(position)
        remaining = position.Volume - volume
        trade = self._build_trade_(position, volume, self._tick_, deal or self._closing_(position, volume, self._tick_))
        self._earned_ += trade.NetPnL.PnL
        lots = self._lots_of_(position)
        position._average_price_ = None if len(lots) == 1 else sum(lot[1] * lot[2] for lot in lots) / sum(lot[2] for lot in lots)
        position.EntryPrice.Price = lots[0][1] if len(lots) == 1 else quantize(position._average_price_, self._digits_)
        position.Volume = remaining
        position.Quantity = self._quantity_(remaining)
        position.CommissionPnL = quantize(sum(lot[3] for lot in lots), self._account_digits_)
        position.SpreadPnL = sum(lot[4] for lot in lots)
        if self._modeled_: position.SlippagePnL = sum(lot[5] for lot in lots)
        position.SwapPnL = (position.SwapPnL.PnL if position.SwapPnL else 0.0) * (remaining / (remaining + volume))
        # The position is repriced at the tick, so its gross is what remains after its commission and swap
        net = self._pnl_at_(position, self._tick_, self._conversions_(self._tick_)[1])
        position.GrossPnL = net - position.CommissionPnL.PnL - position.SwapPnL.PnL
        position.NetPnL = net
        self._hold_(position.Direction, position)
        self._arm_version_ += 1
        update_id = update_id or (UpdateID.DecreasedBuyPositionVolume if position.Direction == Direction.Buy else UpdateID.DecreasedSellPositionVolume)
        self._enqueue_(update_id, position, trade, self._bar_)

    def _emit_net_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction, volume: float, sl_price, tp_price, deal: Union[tuple[float, float], Missing] = MISSING) -> None:
        """Opens on a netted account, where an open nets against the position.

        Same side increases it, a smaller opposite volume reduces it, and a larger one closes it and opens the remainder.

        Args:
            action: The open action.
            direction: The side.
            volume: The volume.
            sl_price: The stop loss price, if any.
            tp_price: The take profit price, if any.
            deal: The price of the deal and what it lost; priced at the current tick when missing. An open that closes one position and opens another is one deal, at one price.
        """
        position, deal = self._net_position_(), deal or self._deal_(direction, volume, self._tick_)
        if position is None:
            self._emit_plain_open_(action, direction, volume, sl_price, tp_price, deal); return
        if position.Direction == direction:
            self._emit_increase_(action, position, direction, volume, sl_price, tp_price, deal); return
        if volume < position.Volume - EPSILON:
            self._emit_reduce_(position, volume, deal=deal); return
        closed = UpdateID.ClosedBuyPosition if position.Direction == Direction.Buy else UpdateID.ClosedSellPosition
        remainder = volume - position.Volume
        self._emit_close_(position, self._tick_, closed, deal)
        if remainder > EPSILON:
            self._emit_plain_open_(action, direction, remainder, sl_price, tp_price, deal)

    def _emit_plain_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction, volume: float, sl_price, tp_price, deal: Union[tuple[float, float], Missing] = MISSING) -> None:
        """Opens a new position if the account affords it, denying the action otherwise.

        Args:
            action: The open action.
            direction: The side.
            volume: The volume.
            sl_price: The stop loss price, if any.
            tp_price: The take profit price, if any.
            deal: The price of the deal and what it lost; priced at the current tick when missing.
        """
        if not self._affords_(direction, volume): self._deny_(action, "NoMoney"); return
        position = self._build_position_(direction, action.PositionType, volume, self._tick_, sl_price, tp_price, deal)
        self._positions_[position.UID] = position
        if getattr(action, "Trailing", False) and position.StopLossPrice is not None:
            ask, bid = self._ask_bid_(self._tick_)
            self._trailing_[position.UID] = self._round_(abs((bid if direction == Direction.Buy else ask) - position.StopLossPrice.Price))
        self._hold_(direction, position)
        self._defer_(position)
        self._arm_version_ += 1
        update_id = UpdateID.OpenedBuyPosition if direction == Direction.Buy else UpdateID.OpenedSellPosition
        self._enqueue_(update_id, self._bar_, position)

    def _emit_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction) -> None:
        """Opens a position at the market.

        The stop loss and take profit given in pips become prices around the entry. A stop the price is already at or beyond, as when the
        spread is wider than its distance, is dropped and the position opens without it.

        Args:
            action: The open action.
            direction: The side.
        """
        volume = action.Volume
        if not self._valid_volume_(volume): self._deny_(action, "BadVolume"); return
        ask, bid = self._ask_bid_(self._tick_)
        deal = self._deal_(direction, volume, self._tick_)
        entry, sign = deal[0], 1.0 if direction == Direction.Buy else -1.0
        sl_price = self._round_(entry - sign * self._span_pips_(action.StopLoss)) if action.StopLoss else None
        tp_price = self._round_(entry + sign * self._span_pips_(action.TakeProfit)) if action.TakeProfit else None
        # The live server fills such an order and leaves its stop out without a word (measured on demo at the daily rollover)
        if sl_price is not None and sign * ((bid if direction == Direction.Buy else ask) - sl_price) <= 0.0:
            self._log_.debug(lambda: f"Execution Operation: Stop Dropped ({action.ActionID.name} · {action.StopLoss:g} Pips inside the Spread)")
            sl_price = None
        if self._netting_: self._emit_net_open_(action, direction, volume, sl_price, tp_price, deal)
        else: self._emit_plain_open_(action, direction, volume, sl_price, tp_price, deal)

    def _emit_close_(self, position: PositionAPI, tick: TickAPI, update_id: UpdateID, deal: Union[tuple[float, float], Missing] = MISSING) -> None:
        """Closes a position in full.

        Args:
            position: The position.
            tick: The tick it closes on.
            update_id: The update to send.
            deal: The price of the deal and what it lost; priced at the tick when missing.
        """
        trade = self._build_trade_(position, position.Volume, tick, deal or self._closing_(position, position.Volume, tick))
        self._earned_ += trade.NetPnL.PnL
        del self._positions_[position.UID]
        self._lots_.pop(position.UID, None)
        self._trailing_.pop(position.UID, None)
        self._priced_.pop(position.UID, None)
        self._hold_(position.Direction)
        self._arm_version_ += 1
        self._enqueue_(update_id, position, trade, self._bar_)

    def _emit_target_volume_(self, action: ActionAPI, direction: Direction, intent: int) -> None:
        """Moves a position's volume to the target an action names.

        Args:
            action: The action; its `Volume` is the target.
            direction: The position's side.
            intent: 1 for an increase, -1 for a decrease, 0 for a modification that may go either way; a target on the wrong side of the current volume is an error, and a zero target closes the position.
        """
        position = self._positions_.get(action.PositionID)
        if position is None: self._log_.error(lambda: "Action Modify Volume: Failed · Due to Position not found"); return
        if equals(action.Volume, 0.0):
            if intent > 0: self._log_.error(lambda: "Action Increase Volume: Failed · Due to target being zero"); return
            self._emit_close_(position, self._tick_, UpdateID.ClosedBuyPosition if direction == Direction.Buy else UpdateID.ClosedSellPosition); return
        if not self._valid_volume_(action.Volume): self._deny_(action, "BadVolume"); return
        delta = action.Volume - position.Volume
        if equals(delta, 0.0): return
        if intent > 0 and delta < 0.0: self._log_.error(lambda: f"Action Increase Volume: Failed · Due to target below current ({action.Volume} < {position.Volume})"); return
        if intent < 0 and delta > 0.0: self._log_.error(lambda: f"Action Decrease Volume: Failed · Due to target above current ({action.Volume} > {position.Volume})"); return
        if delta > 0.0: self._emit_increase_(action, position, direction, delta, None, None)
        else: self._emit_reduce_(position, -delta)

    def _emit_modify_(self, position_id: int, field: str, level: Union[float, None], update_id: UpdateID, label: str) -> None:
        """Changes a position's stop loss or take profit.

        A trailing stop that is moved by hand trails at its new distance from the price of that moment, and one that is removed stops trailing.

        Args:
            position_id: The position.
            field: The position's field to set.
            level: The new price, or `None` to remove it.
            update_id: The update to send.
            label: The level's name for the error message.
        """
        position = self._positions_.get(position_id)
        if position is None: self._log_.error(lambda: f"Action Modify {label}: Failed · Due to Position not found"); return
        self._freeze_(position)
        setattr(position, field, level)
        if field == "StopLossPrice" and position_id in self._trailing_:
            ask, bid = self._ask_bid_(self._tick_)
            if level is None: self._trailing_.pop(position_id)
            else: self._trailing_[position_id] = self._round_(abs((bid if position.Direction == Direction.Buy else ask) - level))
        self._arm_version_ += 1
        self._enqueue_(update_id, self._bar_, position)

    def _trail_(self, ask: float, bid: float) -> Iterator:
        """Moves the trailing stops that the price has improved; one whose position has not opened yet, or whose stop is being changed, waits for that to arrive.

        Args:
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.

        Yields:
            After each stop moved, so the caller can process its update.
        """
        for uid, distance in list(self._trailing_.items()):
            position = self._positions_.get(uid)
            if position is None or position.StopLossPrice is None: continue
            coming = [former for _, former, _ in self._former_.get((PositionAPI, uid), ())] if self._former_ else []
            if any(former is None or self._stored_(former.StopLossPrice) != position.StopLossPrice.Price for former in coming): continue
            buy = position.Direction == Direction.Buy
            level = self._round_(bid - distance if buy else ask + distance)
            if (level <= position.StopLossPrice.Price + EPSILON) if buy else (level >= position.StopLossPrice.Price - EPSILON): continue
            for held in (position, *coming): held.StopLossPrice = level
            self._arm_version_ += 1
            self._enqueue_(UpdateID.ModifiedBuyPositionStopLoss if buy else UpdateID.ModifiedSellPositionStopLoss, self._bar_, position)
            yield

    @staticmethod
    def _order_kind_(action_id: ActionID) -> tuple[Direction, OrderType]:
        """Reads the side and type of a pending order from its action.

        Args:
            action_id: An action that opens a pending order.
        """
        name = action_id.name
        kind = OrderType.StopLimit if "StopLimit" in name else OrderType.Limit if "Limit" in name else OrderType.Stop
        return (Direction.Buy if "Buy" in name else Direction.Sell), kind

    @staticmethod
    def _order_update_(verb: str, order: OrderAPI, field: str = "") -> UpdateID:
        """Names the update of an order.

        Args:
            verb: What happened, such as `Opened`, `Modified`, `Filled`, `Closed` or `Expired`.
            order: The order.
            field: The modified field, if any.
        """
        return UpdateID[f"{verb}{order.Direction.name}{order.OrderType.name}Order{field}"]

    def _valid_volume_(self, volume: float) -> bool:
        """Tells whether a volume lies within the contract's limits and on its step.

        Args:
            volume: The volume in units.
        """
        steps = volume / self._contract_.VolumeStep
        return self._contract_.VolumeMin <= volume <= self._contract_.VolumeMax and equals(steps, round(steps))

    def _level_(self, price: Union[float, None]) -> Union[float, None]:
        """Rounds a price level to the contract's digits.

        Args:
            price: The price, or `None`.
        """
        return None if price is None else self._round_(price)

    @staticmethod
    def _target_(order: OrderAPI) -> float:
        """Returns the price at which a pending order's trigger fires: the limit price of a limit and the stop price of the others.

        Args:
            order: The order.
        """
        return order.LimitPrice.Price if order.OrderType == OrderType.Limit else order.StopPrice.Price

    def _shift_(self, order: OrderAPI, price: float) -> None:
        """Moves a pending order's trigger price and its levels with it.

        The stop loss and take profit then follow the fill, as cAlgo's `ModifyTargetPrice` does.

        Args:
            order: The order.
            price: The new trigger price.
        """
        delta = price - self._target_(order)
        if order.OrderType == OrderType.StopLimit: order.LimitPrice = self._level_(order.LimitPrice.Price + delta)
        if order.StopLossPrice is not None: order.StopLossPrice = self._level_(order.StopLossPrice.Price + delta)
        if order.TakeProfitPrice is not None: order.TakeProfitPrice = self._level_(order.TakeProfitPrice.Price + delta)
        self._relative_[order.UID] = {"StopLoss", "TakeProfit"}

    def _affordable_(self, direction: Direction, volume: float) -> bool:
        """Tells whether the account affords filling a pending order, counting what it nets against on a netted account.

        Args:
            direction: The order's side.
            volume: The order's volume.
        """
        position = self._net_position_() if self._netting_ else None
        if position is None or position.Direction == direction: return self._affords_(direction, volume)
        remainder = volume - position.Volume
        return remainder <= EPSILON or self._affords_(direction, remainder, turning=True)

    def _emit_order_(self, action: ActionAPI) -> None:
        """Places a pending order.

        Args:
            action: The action that opens it.
        """
        if not self._valid_volume_(action.Volume): self._deny_(action, "BadVolume"); return
        direction, kind = self._order_kind_(action.ActionID)
        stamp = self._tick_.Timestamp.DateTime
        expiry = getattr(action, "Expiry", None)
        order = OrderAPI(UID=next(self._oids_), Account=self.account, Security=self._security_, Direction=direction, OrderType=kind, OrderStatus=OrderStatus.Accepted, TimeInForce=TimeInForce.GoodTillDate if expiry else TimeInForce.GoodTillCancel, ExpirationTimestamp=expiry, Volume=action.Volume, ExecutedVolume=0.0,
                         LimitPrice=self._level_(getattr(action, "LimitPrice", None)), StopPrice=self._level_(getattr(action, "StopPrice", None)), StopLossPrice=self._level_(action.StopLoss), TakeProfitPrice=self._level_(action.TakeProfit),
                         EntryTimestamp=stamp, LastUpdateTimestamp=stamp, Label=self.__class__.__name__)
        self._orders_[order.UID] = order
        self._defer_(order)
        self._arm_version_ += 1
        self._enqueue_(self._order_update_("Opened", order), self._bar_, order)

    def _emit_amend_(self, action: ActionAPI, field: str) -> None:
        """Changes one field of a pending order.

        Args:
            action: The action.
            field: The field: `Volume`, `StopPrice`, `LimitPrice`, `StopLoss`, `TakeProfit` or `Expiry`. Setting a level by hand makes it absolute again.
        """
        order = self._orders_.get(action.OrderID)
        if order is None: self._log_.error(lambda: f"Action Modify Order {field}: Failed · Due to Order not found"); return
        if field == "Volume" and not self._valid_volume_(action.Volume): self._deny_(action, "BadVolume"); return
        self._freeze_(order)
        match field:
            case "Volume": order.Volume = action.Volume
            case "StopPrice":
                self._shift_(order, self._level_(action.StopPrice))
                order.StopPrice = self._level_(action.StopPrice)
            case "LimitPrice":
                if order.OrderType == OrderType.Limit: self._shift_(order, self._level_(action.LimitPrice))
                order.LimitPrice = self._level_(action.LimitPrice)
            case "StopLoss":
                order.StopLossPrice = self._level_(action.StopLoss)
                self._relative_.get(order.UID, set()).discard("StopLoss")
            case "TakeProfit":
                order.TakeProfitPrice = self._level_(action.TakeProfit)
                self._relative_.get(order.UID, set()).discard("TakeProfit")
            case "Expiry":
                order.ExpirationTimestamp = action.Expiry
                order.TimeInForce = TimeInForce.GoodTillDate if action.Expiry else TimeInForce.GoodTillCancel
        order.LastUpdateTimestamp = self._tick_.Timestamp.DateTime
        self._arm_version_ += 1
        self._enqueue_(self._order_update_("Modified", order, field), self._bar_, order)

    def _emit_cancel_(self, action: ActionAPI) -> None:
        """Cancels a pending order.

        Args:
            action: The action naming the order.
        """
        order = self._orders_.get(action.OrderID)
        if order is None: self._log_.error(lambda: "Action Cancel Order: Failed · Due to Order not found"); return
        self._withdraw_(order)

    def _withdraw_(self, order: OrderAPI) -> None:
        """Takes a pending order back at the current tick.

        Args:
            order: The order.
        """
        del self._orders_[order.UID]
        self._relative_.pop(order.UID, None)
        self._freeze_(order)
        order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Cancelled, self._tick_.Timestamp.DateTime
        self._arm_version_ += 1
        self._enqueue_(self._order_update_("Closed", order), self._bar_, order)

    def _expiry_(self) -> Union[int, None]:
        """Returns the first instant that must be walked whatever the prices do: the earliest expiration among the pending orders or, with something held or waiting, the end of the day of a daily loss or the start of a news window; `None` without either."""
        instants = []
        for order in self._orders_.values():
            since = 0
            # A new time counts from the moment it arrives, and the former one until then
            for until, former, _ in self._former_.get((OrderAPI, order.UID), ()):
                if former is not None and former.ExpirationTimestamp is not None and datetime_to_epoch(former.ExpirationTimestamp.DateTime) < until: instants.append(datetime_to_epoch(former.ExpirationTimestamp.DateTime))
                since = until
            if order.ExpirationTimestamp is not None: instants.append(max(datetime_to_epoch(order.ExpirationTimestamp.DateTime), since))
        if self._positions_ or self._orders_: instants += [max(until, self._entered_[0]) for _, until in self._equity_below_.values() if until is not None]
        if self._openings_: instants.append(self._openings_[0][0])
        return min(instants, default=None)

    def _expire_(self, order: OrderAPI, timestamp: Union[int, datetime]) -> None:
        """Expires a pending order.

        Args:
            order: The order.
            timestamp: The moment it expires.
        """
        del self._orders_[order.UID]
        self._relative_.pop(order.UID, None)
        self._arm_version_ += 1
        order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Expired, self._datetime_(timestamp)
        self._enqueue_(self._order_update_("Expired", order), self._bar_, order)

    @staticmethod
    def _triggered_(order: OrderAPI, ask: float, bid: float) -> bool:
        """Tells whether the prices have reached a pending order's trigger.

        Args:
            order: The order.
            ask: The ask.
            bid: The bid.
        """
        buy = order.Direction == Direction.Buy
        if order.OrderType == OrderType.Limit: return ask <= order.LimitPrice.Price if buy else bid >= order.LimitPrice.Price
        return ask >= order.StopPrice.Price if buy else bid <= order.StopPrice.Price

    def _fill_order_(self, order: OrderAPI, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> None:
        """Fills a pending order at the tick that triggered it, or the run's delay after it, or closes it.

        A stop-limit whose price is already beyond its limit is canceled, and an order the account cannot afford is rejected with
        no fill, as cTrader removes it. A filled order opens its position, its levels staying relative to the fill when they moved with the order.

        Args:
            order: The order.
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
        """
        buy = order.Direction == Direction.Buy
        self._tick_ = self._delayed_(timestamp) if self._delay_ else self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        # A roll before the fill is charged on what is held until then
        if self._delay_: self._accrue_(datetime_to_epoch(self._tick_.Timestamp.DateTime))
        del self._orders_[order.UID]
        relative = self._relative_.pop(order.UID, set())
        self._arm_version_ += 1
        stamp, deal = self._tick_.Timestamp.DateTime, self._deal_(order.Direction, order.Volume, self._tick_, self._target_(order))
        # On bars, whose points are not every price, the slippage takes a limit order to its level at the most
        if order.OrderType == OrderType.Limit and (deal[0] > order.LimitPrice.Price if buy else deal[0] < order.LimitPrice.Price): deal = order.LimitPrice.Price, 0.0
        fill = deal[0]
        if order.OrderType == OrderType.StopLimit and (fill > order.LimitPrice.Price if buy else fill < order.LimitPrice.Price):
            order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Cancelled, stamp
            self._enqueue_(self._order_update_("Closed", order), self._bar_, order)
            return
        if not self._affordable_(order.Direction, order.Volume):
            self._log_.debug(lambda: f"Margin Operation: Refused (Order {order.UID} · NoMoney) · Free {self._free_():.2f}")
            order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Rejected, stamp
            self._enqueue_(self._order_update_("Closed", order), self._bar_, order)
            return
        order.OrderStatus, order.ExecutedVolume, order.ExecutionPrice, order.LastUpdateTimestamp = OrderStatus.Filled, order.Volume, fill, stamp
        self._enqueue_(self._order_update_("Filled", order), self._bar_, order)
        opening = (OpenBuyPositionActionAPI if buy else OpenSellPositionActionAPI)(PositionType=PositionType.Normal, Volume=order.Volume, StopLoss=None, TakeProfit=None)
        stop, target, shift = self._stored_(order.StopLossPrice), self._stored_(order.TakeProfitPrice), fill - self._target_(order)
        if stop is not None and "StopLoss" in relative: stop = self._level_(stop + shift)
        if target is not None and "TakeProfit" in relative: target = self._level_(target + shift)
        if self._netting_: self._emit_net_open_(opening, order.Direction, order.Volume, stop, target, deal)
        else: self._emit_plain_open_(opening, order.Direction, order.Volume, stop, target, deal)

    def _executor_of_(self, action: ActionAPI) -> BacktestingAPI:
        """Returns the engine that executes an action: this one, or that of the action's mandate in a run of several.

        The engine of a mandate other than the running one first catches up to the running one's moment.

        Args:
            action: The action.
        """
        if not self._executors_: return self
        executor = self._executors_[self._mandate_at_(action).Index]
        if executor._mandate_ != self._running_:
            now = datetime_to_epoch(self._now_())
            executor._catch_up_(now, self._executors_[self._running_]._security_)
            self._resend_[executor._mandate_] = now
        return executor

    def _begun_(self, mandate: MandateAPI) -> bool:
        """Tells whether a mandate has reached its first full bar, before which it has no price to act on.

        Args:
            mandate: The mandate.
        """
        return (self._executors_[mandate.Index] if self._executors_ else self)._tick_ is not None

    def send_action(self, action: ActionAPI) -> None:
        """Executes an action of the strategy; one of a run of several goes to its mandate's engine.

        Args:
            action: The action. One for a mandate that has not reached its first bar is denied, as it has no price yet.
        """
        if self._executors_ and action.ActionID not in (ActionID.Complete, ActionID.Init, ActionID.Execution, ActionID.Shutdown, ActionID.EquityBelowTarget):
            self._executor_of_(action).send_action(action)
            return
        if self._tick_ is None and self._trading_(action):
            self._deny_(action, "NotBegun")
            return
        # The price may have moved since the order was decided, as it may before one reaches the cBot
        if self._delay_ and self._trading_(action): self._postpone_(action)
        elif self._quotable_(action): self._perform_(action)

    def _quotable_(self, action: ActionAPI) -> bool:
        """Tells whether an order may leave on the current quote, and denies it when that quote is too wide or too old.

        Args:
            action: The action.
        """
        if not self._limit_.Quoting or not self._raises_(action) or (reason := self._limit_.quoted(*self._leaving_())) is None: return True
        self._deny_(action, reason)
        return False

    def _postpone_(self, action: ActionAPI) -> None:
        """Performs an action as it will take effect: it leaves once what was sent before is done, and arrives the run's delay later, at the quote in force by then.

        The strategy hears the answer at once, stamped with its moment, since live it is held while an order is under way and hears the ticks of that time after.

        Args:
            action: The action.
        """
        asked = self._tick_
        self._touch_()
        leaving = max(datetime_to_epoch(asked.Timestamp.DateTime), self._busy_[0])
        if leaving > datetime_to_epoch(asked.Timestamp.DateTime): self._tick_ = self._quote_by_(leaving)
        if self._quotable_(action):
            self._busy_[0] = leaving + self._delay_
            # A roll before the action arrives is charged on what is held until then
            self._accrue_(self._busy_[0])
            self._asked_, self._tick_ = asked, self._quote_by_(self._busy_[0])
            self._perform_(action)
        self._asked_, self._tick_ = None, asked

    def _perform_(self, action: ActionAPI) -> None:
        """Performs an action at the current tick.

        Args:
            action: The action.
        """
        match action.ActionID:
            case ActionID.Complete | ActionID.Init: pass
            case ActionID.Execution: self._enqueue_(UpdateID.Execution)
            case ActionID.OpenBuyPosition: self._touch_(); self._emit_open_(action, Direction.Buy)
            case ActionID.OpenSellPosition: self._touch_(); self._emit_open_(action, Direction.Sell)
            case ActionID.CloseBuyPosition | ActionID.CloseSellPosition:
                self._touch_()
                position = self._positions_.get(action.PositionID)
                if position is None: self._log_.error(lambda: "Action Close: Failed · Due to Position not found"); return
                self._emit_close_(position, self._tick_, UpdateID.ClosedBuyPosition if action.ActionID == ActionID.CloseBuyPosition else UpdateID.ClosedSellPosition)
            case ActionID.IncreaseBuyPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Buy, 1)
            case ActionID.IncreaseSellPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Sell, 1)
            case ActionID.DecreaseBuyPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Buy, -1)
            case ActionID.DecreaseSellPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Sell, -1)
            case ActionID.ModifyBuyPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Buy, 0)
            case ActionID.ModifySellPositionVolume: self._touch_(); self._emit_target_volume_(action, Direction.Sell, 0)
            case ActionID.ModifyBuyPositionStopLoss: self._emit_modify_(action.PositionID, str(PositionAPI.ID.StopLossPrice), None if action.StopLoss is None else self._round_(action.StopLoss), UpdateID.ModifiedBuyPositionStopLoss, "Stop-Loss")
            case ActionID.ModifySellPositionStopLoss: self._emit_modify_(action.PositionID, str(PositionAPI.ID.StopLossPrice), None if action.StopLoss is None else self._round_(action.StopLoss), UpdateID.ModifiedSellPositionStopLoss, "Stop-Loss")
            case ActionID.ModifyBuyPositionTakeProfit: self._emit_modify_(action.PositionID, str(PositionAPI.ID.TakeProfitPrice), None if action.TakeProfit is None else self._round_(action.TakeProfit), UpdateID.ModifiedBuyPositionTakeProfit, "Take-Profit")
            case ActionID.ModifySellPositionTakeProfit: self._emit_modify_(action.PositionID, str(PositionAPI.ID.TakeProfitPrice), None if action.TakeProfit is None else self._round_(action.TakeProfit), UpdateID.ModifiedSellPositionTakeProfit, "Take-Profit")
            case ActionID.AskAboveTarget: self._ask_above_ = action.Ask; self._arm_version_ += 1
            case ActionID.AskBelowTarget: self._ask_below_ = action.Ask; self._arm_version_ += 1
            case ActionID.BidAboveTarget: self._bid_above_ = action.Bid; self._arm_version_ += 1
            case ActionID.BidBelowTarget: self._bid_below_ = action.Bid; self._arm_version_ += 1
            case ActionID.EquityBelowTarget: self._aim_(action)
            case ActionID.OpenBuyLimitOrder | ActionID.OpenSellLimitOrder | ActionID.OpenBuyStopOrder | ActionID.OpenSellStopOrder | ActionID.OpenBuyStopLimitOrder | ActionID.OpenSellStopLimitOrder: self._touch_(); self._emit_order_(action)
            case ActionID.ModifyBuyLimitOrderVolume | ActionID.ModifySellLimitOrderVolume | ActionID.ModifyBuyStopOrderVolume | ActionID.ModifySellStopOrderVolume | ActionID.ModifyBuyStopLimitOrderVolume | ActionID.ModifySellStopLimitOrderVolume: self._emit_amend_(action, "Volume")
            case ActionID.ModifyBuyStopOrderStopPrice | ActionID.ModifySellStopOrderStopPrice | ActionID.ModifyBuyStopLimitOrderStopPrice | ActionID.ModifySellStopLimitOrderStopPrice: self._emit_amend_(action, "StopPrice")
            case ActionID.ModifyBuyLimitOrderLimitPrice | ActionID.ModifySellLimitOrderLimitPrice | ActionID.ModifyBuyStopLimitOrderLimitPrice | ActionID.ModifySellStopLimitOrderLimitPrice: self._emit_amend_(action, "LimitPrice")
            case ActionID.ModifyBuyLimitOrderStopLoss | ActionID.ModifySellLimitOrderStopLoss | ActionID.ModifyBuyStopOrderStopLoss | ActionID.ModifySellStopOrderStopLoss | ActionID.ModifyBuyStopLimitOrderStopLoss | ActionID.ModifySellStopLimitOrderStopLoss: self._emit_amend_(action, "StopLoss")
            case ActionID.ModifyBuyLimitOrderTakeProfit | ActionID.ModifySellLimitOrderTakeProfit | ActionID.ModifyBuyStopOrderTakeProfit | ActionID.ModifySellStopOrderTakeProfit | ActionID.ModifyBuyStopLimitOrderTakeProfit | ActionID.ModifySellStopLimitOrderTakeProfit: self._emit_amend_(action, "TakeProfit")
            case ActionID.CloseBuyLimitOrder | ActionID.CloseSellLimitOrder | ActionID.CloseBuyStopOrder | ActionID.CloseSellStopOrder | ActionID.CloseBuyStopLimitOrder | ActionID.CloseSellStopLimitOrder: self._emit_cancel_(action)
            case ActionID.ModifyBuyLimitOrderExpiry | ActionID.ModifySellLimitOrderExpiry | ActionID.ModifyBuyStopOrderExpiry | ActionID.ModifySellStopOrderExpiry | ActionID.ModifyBuyStopLimitOrderExpiry | ActionID.ModifySellStopLimitOrderExpiry: self._emit_amend_(action, "Expiry")

    @staticmethod
    def _stop_level_(position: PositionAPI, ask: float, bid: float) -> tuple[Union[float, None], Union[UpdateID, None]]:
        """Checks whether a position's stop loss or take profit is reached.

        Args:
            position: The position.
            ask: The ask.
            bid: The bid.

        Returns:
            The level and the update that closes the position, or `(None, None)`.
        """
        sl = position.StopLossPrice.Price if position.StopLossPrice else None
        tp = position.TakeProfitPrice.Price if position.TakeProfitPrice else None
        if position.Direction == Direction.Buy:
            if sl is not None and bid <= sl: return sl, UpdateID.StopLossBuyPosition
            if tp is not None and bid >= tp: return tp, UpdateID.TakeProfitBuyPosition
        else:
            if sl is not None and ask >= sl: return sl, UpdateID.StopLossSellPosition
            if tp is not None and ask <= tp: return tp, UpdateID.TakeProfitSellPosition
        return None, None

    def _fill_stop_(self, position: PositionAPI, timestamp: Union[int, datetime], level: float, raw_ask: float, raw_bid: float, ask: float, bid: float, spread: float, update_id: UpdateID) -> None:
        """Closes a position at its stop loss or take profit.

        A stop loss fills at the market price of the tick and a take profit at its level, unless the walk visits every tick, where
        it fills as the tick shows, or the quote the run's delay after it. Both lose what the price is worse than the level.

        Args:
            position: The position.
            timestamp: The tick's time.
            level: The stop or target price.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            spread: The spread to keep around a take profit's level.
            update_id: The update to send.
        """
        market = update_id in (UpdateID.StopLossBuyPosition, UpdateID.StopLossSellPosition) or self._walks_ticks_()
        if market:
            fill_ask, fill_bid = ask, bid
        elif position.Direction == Direction.Buy:
            fill_ask, fill_bid = level + spread, level
        else:
            fill_ask, fill_bid = level, level - spread
        fill = self._delayed_(timestamp) if self._delay_ else self._synth_tick_(timestamp, fill_ask, fill_bid, raw_ask, raw_bid)
        self._tick_ = fill
        # A roll before the fill is charged on what is held until then
        if self._delay_: self._accrue_(datetime_to_epoch(fill.Timestamp.DateTime))
        self._emit_close_(position, fill, update_id, self._closing_(position, position.Volume, fill, level) if market else (level, 0.0))

    @staticmethod
    def _epoch_(timestamp: Union[int, datetime]) -> int:
        """Converts a moment to epoch time.

        Args:
            timestamp: An epoch time or a datetime.
        """
        return timestamp if isinstance(timestamp, int) else datetime_to_epoch(timestamp)

    @staticmethod
    def _datetime_(timestamp: Union[int, datetime]) -> datetime:
        """Converts a moment to a datetime.

        Args:
            timestamp: An epoch time or a datetime.
        """
        return epoch_to_datetime(timestamp) if isinstance(timestamp, int) else timestamp

    def _conversion_at_(self, timestamp: Union[int, datetime]) -> tuple:
        """Looks up the conversion rates of the base and quote asset at a moment.

        Args:
            timestamp: The moment.

        Returns:
            The ask and bid of the base, then of the quote; `None` where the pair has no rate yet.
        """
        stamps, (base, quote) = np.array([self._epoch_(timestamp)], dtype=np.int64), self._dataset_.Conversions[:2]
        return tuple(None if math.isnan(rate[0]) else float(rate[0]) for rate in (*TapeAPI.rates(stamps, base), *TapeAPI.rates(stamps, quote)))

    def _rates_(self, stamps: np.ndarray, asks: np.ndarray, bids: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Computes the conversion rates of the base and quote asset for a set of ticks.

        Args:
            stamps: The ticks' times.
            asks: The ticks' asks.
            bids: The ticks' bids.

        Returns:
            The ask and bid of the base, then of the quote: from the conversion tapes when the account asset is neither, the pair itself when the account asset is one of them, and ones otherwise.
        """
        ones = np.ones(stamps.size)
        if self._needs_conversion_: return (*TapeAPI.rates(stamps, self._dataset_.Conversions[0]), *TapeAPI.rates(stamps, self._dataset_.Conversions[1]))
        if self._account_asset_ == self._quote_asset_: return asks, bids, ones, ones
        if self._account_asset_ == self._base_asset_: return ones, ones, 1.0 / bids, 1.0 / asks
        return ones, ones, ones, ones

    def _tick_conversions_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float) -> tuple:
        """Computes the conversion rates of a single tick, as `_rates_` does for many.

        Args:
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.
        """
        if self._needs_conversion_: return self._conversion_at_(timestamp)
        if self._account_asset_ == self._quote_asset_: return raw_ask, raw_bid, 1.0, 1.0
        if self._account_asset_ == self._base_asset_: return 1.0, 1.0, 1.0 / raw_bid, 1.0 / raw_ask
        return 1.0, 1.0, 1.0, 1.0

    def _synth_tick_(self, timestamp: Union[int, datetime], ask: float, bid: float, raw_ask: float, raw_bid: float) -> TickAPI:
        """Builds a tick from walked prices, once for all that ask for it at the same instant.

        Args:
            timestamp: The tick's time.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            raw_ask: The tape's ask, which prices the conversions.
            raw_bid: The tape's bid, which prices the conversions.
        """
        prices = (timestamp, ask, bid, raw_ask, raw_bid)
        if prices == self._built_[0]: return self._built_[1]
        ask_base, bid_base, ask_quote, bid_quote = self._tick_conversions_(timestamp, raw_ask, raw_bid)
        tick = TickAPI(Security=self._security_, Timestamp=self._datetime_(timestamp), Ask=ask, Bid=bid, AskBaseConversion=ask_base, BidBaseConversion=bid_base, AskQuoteConversion=ask_quote, BidQuoteConversion=bid_quote, Volume=1.0)
        self._built_ = prices, tick
        return tick

    def _span_(self, bar: BarAPI) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Returns the points a bar is walked over.

        Args:
            bar: The bar.

        Returns:
            The times, asks and bids: the tape's ticks, or the finer resolution's points, or the bar's six reference ticks.
        """
        if self._walks_ticks_() or self._finer_():
            source, marks = self._dataset_.Ticks if self._walks_ticks_() else self._dataset_.Points, bar.marks()
            start, stop = self._bounds_(source.Stamps, marks.Opened, marks.Closed)
            return source.Stamps[start:stop], source.Asks[start:stop], source.Bids[start:stop]
        stamps, asks, bids = zip(*bar.walk())
        return np.array(stamps, dtype=np.int64), np.array(asks), np.array(bids)

    def _segment_(self, bar: BarAPI, first: int, last: int) -> Union[BarAPI, None]:
        """Builds the bar of the part of a walked bar between two instants.

        The book reads the segment's extremes to mark the open positions, so only the extremes a position can reach are searched:
        the ask highs for shorts and the bid lows for longs.

        Args:
            bar: The walked bar.
            first: The first instant.
            last: The last instant.

        Returns:
            The segment, or `None` when no point of the bar lies between them.
        """
        stamps, asks, bids = self._span_(bar)
        low, high = int(np.searchsorted(stamps, first, side="left")), int(np.searchsorted(stamps, last, side="right"))
        if high <= low: return None
        extremes = (bar.HighPoint.AskTick, bar.HighPoint.BidTick, bar.LowPoint.AskTick, bar.LowPoint.BidTick) if self._positions_ else ()
        covered = all(first <= datetime_to_epoch(tick.Timestamp.DateTime) <= last for tick in extremes)
        if self._positions_ and not covered:
            longs, shorts = any(position.Direction == Direction.Buy for position in self._positions_.values()), any(position.Direction == Direction.Sell for position in self._positions_.values())
            # Only the extremes a position can reach are searched: ask highs for shorts and bid lows for longs
            ask_high, ask_low = (low + int(np.argmax(asks[low:high])), low + int(np.argmin(asks[low:high]))) if shorts else (low, low)
            bid_high, bid_low = (low + int(np.argmax(bids[low:high])), low + int(np.argmin(bids[low:high]))) if longs else (low, low)
            points = (low, ask_high, bid_high, ask_low, bid_low, high - 1)
        else: points = (low, low, low, low, low, high - 1)
        index = np.unique(points)
        rates = [[None if rate != rate else float(rate) for rate in column] for column in self._rates_(stamps[index], asks[index], bids[index])]
        ticks = {int(at): TickAPI(Security=self._security_, Timestamp=epoch_to_datetime(int(stamps[at])), Ask=float(asks[at]), Bid=float(bids[at]), AskBaseConversion=rates[0][k], BidBaseConversion=rates[1][k], AskQuoteConversion=rates[2][k], BidQuoteConversion=rates[3][k], Volume=1.0) for k, at in enumerate(index)}
        opened, high_ask, high_bid, low_ask, low_bid, closed = (ticks[point] for point in points)
        # The bar's own extremes lie inside the segment, so they stand in for the ones searched
        if self._positions_ and covered: high_ask, high_bid, low_ask, low_bid = extremes
        return BarAPI(Security=self._security_, Timeframe=bar.Timeframe, Timestamp=bar.Timestamp.DateTime, GapPoint=bar.GapPoint, OpenPoint=PointAPI(AskTick=opened, MidTick=opened, BidTick=opened),
                      HighPoint=PointAPI(AskTick=high_ask, BidTick=high_bid), LowPoint=PointAPI(AskTick=low_ask, BidTick=low_bid), ClosePoint=PointAPI(AskTick=closed, MidTick=closed, BidTick=closed), Volume=float(high - low))

    def _cut_(self, stamp: int) -> None:
        """Hands the book the walked bar's part since the last cut, and moves the cut to an instant.

        Args:
            stamp: The instant.
        """
        self._roll_through_(self._walked_, stamp)
        # The bar was already cut at this instant
        if self._segmented_ and self._mark_ == stamp: return
        segment = self._segment_(self._walked_, self._mark_, stamp)
        if segment is not None:
            self.book.update_data(segment, False)
            self._bar_ = segment
        self._mark_, self._segmented_ = stamp, True

    def _touch_(self) -> None:
        """Prepares the book for an action that changes a position.

        While walking a bar it cuts the bar here; otherwise it applies the swap rolls up to now. An action that takes effect later was prepared when it was sent.
        """
        if self._asked_ is not None: return
        stamp = datetime_to_epoch(self._tick_.Timestamp.DateTime)
        if self._walking_: self._cut_(stamp)
        else: self._accrue_(stamp)

    def _walk_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float) -> Iterator:
        """Processes one walked tick: tells of the bricks it opens, moves trailing stops, closes positions at their levels, expires and fills orders, stops out, checks the loss limits, sends the tick, fires price targets and raises margin calls.

        Each event cuts the walked bar at the tick first, so the book sees the bar up to it.

        Args:
            timestamp: The tick's time.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.

        Yields:
            After each update queued, so the caller can hand it to the strategy before the walk goes on.
        """
        ask, bid = self._effective_ask_bid_(raw_ask, raw_bid, timestamp)
        stamp = self._epoch_(timestamp)
        spread = self._spread_cost_.amount(self._contract_, raw_ask, raw_bid, stamp)
        if self._former_: self._former_ = {key: ahead for key, changes in self._former_.items() if (ahead := [change for change in changes if change[0] > stamp])}
        if self._openings_ and stamp >= self._openings_[0][0]:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_bars_([], self._opened_by_(stamp, self._synth_tick_(timestamp, raw_ask, raw_bid, raw_ask, raw_bid))); yield
        if self._trailing_:
            for _ in self._trail_(ask, bid):
                # What answers the moved stop is priced here
                self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
                yield
        for position in list(self._positions_.values()):
            held = self._in_force_(position) if self._former_ else position
            if position.UID not in self._positions_ or held is None: continue
            level, update_id = self._stop_level_(held, ask, bid)
            if level is not None:
                buy = position.Direction == Direction.Buy
                if update_id in (UpdateID.TakeProfitBuyPosition, UpdateID.TakeProfitSellPosition) and not self._holds_(Direction.Sell if buy else Direction.Buy, position.Volume, level, ask, bid, stamp): continue
                self._cut_(stamp)
                if held is not position: self._revert_(position)
                self._fill_stop_(position, timestamp, level, raw_ask, raw_bid, ask, bid, spread, update_id)
                yield from self._stay_(timestamp, ask, bid, raw_ask, raw_bid)
        for order in list(self._orders_.values()):
            held = self._in_force_(order) if self._former_ else order
            if order.UID not in self._orders_ or held is None: continue
            if held.ExpirationTimestamp is not None and stamp >= datetime_to_epoch(held.ExpirationTimestamp.DateTime):
                self._cut_(stamp)
                if held is not order: self._revert_(order)
                self._expire_(order, timestamp)
                self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
                yield
                continue
            if not self._triggered_(held, ask, bid): continue
            if held.OrderType == OrderType.Limit and not self._holds_(held.Direction, held.Volume, held.LimitPrice.Price, ask, bid, stamp): continue
            self._cut_(stamp)
            if held is not order: self._revert_(order)
            self._fill_order_(order, timestamp, raw_ask, raw_bid, ask, bid)
            yield from self._stay_(timestamp, ask, bid, raw_ask, raw_bid)
        # The account is judged by what it holds, so not while a volume it counts is still on its way; the next tick is then looked at again
        judged = self._entered_[0] <= stamp
        if not judged: self._arm_version_ += 1
        if judged and self._positions_ and self._account_stop_out_: yield from self._liquidate_(timestamp, raw_ask, raw_bid, ask, bid)
        if judged and False in self._equity_below_ and (self._positions_ or self._orders_): yield from self._breach_(timestamp, raw_ask, raw_bid, ask, bid, False)
        if judged and True in self._equity_below_ and (self._positions_ or self._orders_): yield from self._breach_(timestamp, raw_ask, raw_bid, ask, bid, True)
        if self._ticking_:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_(UpdateID.Tick, self._tick_); yield
        if self._ask_above_ is not None and ask >= self._ask_above_:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_(UpdateID.AskAboveTarget, self._tick_); yield
        if self._ask_below_ is not None and ask <= self._ask_below_:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_(UpdateID.AskBelowTarget, self._tick_); yield
        if self._bid_above_ is not None and bid >= self._bid_above_:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_(UpdateID.BidAboveTarget, self._tick_); yield
        if self._bid_below_ is not None and bid <= self._bid_below_:
            self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            self._enqueue_(UpdateID.BidBelowTarget, self._tick_); yield
        # Last, as the Connector does: the broker has stopped out before the strategy hears of the tick
        if judged and self._positions_ and self._armed_: yield from self._alarm_(timestamp, raw_ask, raw_bid, ask, bid)

    def _stay_(self, timestamp: Union[int, datetime], ask: float, bid: float, raw_ask: float, raw_bid: float) -> Iterator:
        """Tells of a deal the broker made by itself. With a delay the run stays at the walked tick, though the deal is later: what answers it leaves once it is done, and nothing else waits for it.

        Args:
            timestamp: The tick's time.
            ask: The ask with the spread applied.
            bid: The bid with the spread applied.
            raw_ask: The tape's ask.
            raw_bid: The tape's bid.

        Yields:
            Once, so the caller can hand the deal to the strategy.
        """
        if not self._delay_:
            yield
            return
        free, done = self._busy_[0], max(self._busy_[0], self._epoch_(timestamp) + self._delay_)
        self._busy_[0] = done
        self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        yield
        if self._busy_[0] == done: self._busy_[0] = free

    @classmethod
    def _bounds_(cls, array: np.ndarray, open_ts: Union[int, datetime], close_ts: Union[int, datetime]) -> tuple[int, int]:
        """Finds the slice of a sorted array that lies between two moments, both included.

        Args:
            array: The sorted epoch times.
            open_ts: The first moment.
            close_ts: The last moment.

        Returns:
            The start and stop indexes.
        """
        if array.size == 0: return 0, 0
        return int(np.searchsorted(array, cls._epoch_(open_ts), side="left")), int(np.searchsorted(array, cls._epoch_(close_ts), side="right"))

    def _reachable_(self, bid_low: Union[float, np.ndarray], bid_high: Union[float, np.ndarray], ask_low: Union[float, np.ndarray], ask_high: Union[float, np.ndarray]) -> Union[bool, np.ndarray]:
        """Tells which prices could reach something armed; all of them when a machine waits for every tick.

        The levels are the price targets, the pending orders, the trailing stops, the stop-out and margin-call floor and every
        position's stop loss and take profit, each with a margin of one point of the digits.

        Args:
            bid_low: The lowest bid, or an array of them.
            bid_high: The highest bid.
            ask_low: The lowest ask.
            ask_high: The highest ask.

        Returns:
            A boolean, or an array of them, true where an armed level can be reached.
        """
        if self._ticking_: return np.ones(np.shape(bid_low), dtype=bool)
        pad, reach = 10.0 ** -self._digits_, False
        orders, positions = list(self._orders_.values()), list(self._positions_.values())
        # What the broker has until a change arrives can be reached as well
        for (kind, _), changes in self._former_.items(): (positions if kind is PositionAPI else orders).extend(former for _, former, _ in changes if former is not None)
        # Each armed level is tested with a margin of one price digit, so rounding can only add ticks to walk, never drop one
        if self._ask_above_ is not None: reach = reach | (ask_high >= self._ask_above_ - pad)
        if self._ask_below_ is not None: reach = reach | (ask_low <= self._ask_below_ + pad)
        if self._bid_above_ is not None: reach = reach | (bid_high >= self._bid_above_ - pad)
        if self._bid_below_ is not None: reach = reach | (bid_low <= self._bid_below_ + pad)
        for order in orders:
            buy, limit = order.Direction == Direction.Buy, order.OrderType == OrderType.Limit
            level = order.LimitPrice.Price if limit else order.StopPrice.Price
            if limit: reach = reach | ((ask_low <= level + pad) if buy else (bid_high >= level - pad))
            else: reach = reach | ((ask_high >= level - pad) if buy else (bid_low <= level + pad))
        for uid, distance in self._trailing_.items():
            position = self._positions_.get(uid)
            if position is None or position.StopLossPrice is None: continue
            if position.Direction == Direction.Buy: reach = reach | (bid_high >= position.StopLossPrice.Price + distance + pad / 2)
            else: reach = reach | (ask_low <= position.StopLossPrice.Price - distance - pad / 2)
        # Equity is linear in bid and ask, so its lowest point over the range is checked against the stop-out floor without walking the ticks
        exposure = self._exposure_()
        if exposure is not None:
            base, longs, shorts, floor = exposure
            reach = reach | (base + longs * bid_low - shorts * ask_high <= floor)
        for position in positions:
            sl = self._stored_(position.StopLossPrice)
            tp = self._stored_(position.TakeProfitPrice)
            if position.Direction == Direction.Buy:
                if sl is not None: reach = reach | (bid_low <= sl + pad)
                if tp is not None: reach = reach | (bid_high >= tp - pad)
            else:
                if sl is not None: reach = reach | (ask_high >= sl - pad)
                if tp is not None: reach = reach | (ask_low <= tp + pad)
        return reach

    def _gate_(self, bar: BarAPI) -> bool:
        """Asks the tick filter's question of a whole bar through its extremes.

        Args:
            bar: The bar.

        Returns:
            `True` when the bar may reach an armed level or hold an expiry, so its ticks must be walked.
        """
        marks = bar.marks()
        bid_low, ask_low, _ = self._spread_cost_.bounds(self._contract_, marks.LowAsk, marks.LowBid)
        bid_high, _, ask_high = self._spread_cost_.bounds(self._contract_, marks.HighAsk, marks.HighBid)
        expiry = self._expiry_()
        return bool(self._reachable_(bid_low, bid_high, ask_low, ask_high)) or (expiry is not None and expiry <= marks.Closed)

    def _stream_(self, ticks: TapeAPI, bar: BarAPI, paced: bool = False, since: Union[int, None] = None) -> Iterator[Union[int, tuple[int, float, float]]]:
        """Yields the ticks of a bar that can reach something armed.

        The candidates are found again only when an action changes what is armed. When paced, each candidate's time is announced
        first, and the consumer may answer with a later time to skip to.

        Args:
            ticks: The tape or points to read.
            bar: The bar.
            paced: Whether to announce each candidate before yielding it.
            since: A time; only later ticks are yielded.

        Yields:
            The candidate's time when paced, then its `(time, ask, bid)`.
        """
        marks = bar.marks()
        first, stop = self._bounds_(ticks.Stamps, marks.Opened, marks.Closed)
        start = first + self._passed_
        if since is not None: start = max(start, int(np.searchsorted(ticks.Stamps, since, side="right")))
        if stop <= start: return
        times, asks, bids = ticks.Stamps[start:stop], ticks.Asks[start:stop], ticks.Bids[start:stop]
        bid, ask_low, ask_high = self._spread_cost_.bounds(self._contract_, asks, bids)
        size, cursor, version, candidates, pointer = stop - start, 0, None, None, 0
        while cursor < size:
            if version != self._arm_version_:
                version = self._arm_version_
                # Candidates depend only on what is armed, so they are found again only when an action changes it
                candidates, expiry = np.flatnonzero(self._reachable_(bid, bid, ask_low, ask_high)), self._expiry_()
                if expiry is not None: candidates = np.union1d(candidates, np.flatnonzero(times >= expiry)[:1])
                pointer = int(np.searchsorted(candidates, cursor, side="left"))
            if pointer >= candidates.size: return
            index = int(candidates[pointer])
            if paced:
                received = yield int(times[index])
                if received is not None:
                    # Ticks of the very instant that were not walked yet come after the action
                    cursor, version = max(cursor, int(np.searchsorted(times, received, side="left"))), None
                    continue
                if version != self._arm_version_: continue
            pointer, cursor, self._passed_ = pointer + 1, index + 1, start - first + index + 1
            yield int(times[index]), float(asks[index]), float(bids[index])

    @staticmethod
    def _points_(tape: TapeAPI, bars: pl.DataFrame) -> TapeAPI:
        """Reduces the bars of a finer resolution to their distinct points.

        Args:
            tape: The tape the bars were built from.
            bars: The bars, whose columns index the tape.

        Returns:
            The tape of the open, the highs, the lows and the close of each bar, each tick once, in time order.
        """
        # Sorting the six indexes of each bar puts its points in time order, and keeping the changed ones drops a tick that serves as several
        rows = np.sort(np.column_stack((bars["Open"].to_numpy(), bars["HighAsk"].to_numpy(), bars["HighBid"].to_numpy(), bars["LowAsk"].to_numpy(), bars["LowBid"].to_numpy(), bars["Close"].to_numpy())), axis=1)
        distinct = np.ones(rows.shape, dtype=bool)
        distinct[:, 1:] = rows[:, 1:] != rows[:, :-1]
        index = rows[distinct]
        return TapeAPI(Security=tape.Security, Stamps=tape.Stamps[index], Asks=tape.Asks[index], Bids=tape.Bids[index], Volumes=tape.Volumes[index])

    def _intrabar_source_(self, bar: BarAPI, paced: bool = False, since: Union[int, None] = None) -> Iterator[Union[int, tuple[int, float, float]]]:
        """Chooses the ticks of a bar the walk visits.

        `Auto` walks the tape's ticks only when the gate says the bar may reach a level; the tick resolution walks them all, a
        finer resolution walks its points, and the bar level walks the bar's six reference ticks. One already walked (`_passed_`) never comes again.

        Args:
            bar: The bar.
            paced: Whether to announce each tick before yielding it.
            since: A time; only later ticks are yielded.

        Yields:
            The ticks as `(time, ask, bid)`, each preceded by its time when paced.
        """
        # The gate asks the filter's question of the whole bar, so a bar nothing can reach is skipped without touching its ticks
        if self._auto_:
            if not self._gate_(bar):
                self._skipped_ += 1
                return
            self._descended_ += 1
            yield from self._stream_(self._dataset_.Ticks, bar, paced, since)
        elif self._walks_ticks_():
            yield from self._stream_(self._dataset_.Ticks, bar, paced, since)
        elif self._finer_():
            yield from self._stream_(self._dataset_.Points, bar, paced, since)
        else:
            for place, (stamp, ask, bid) in enumerate(bar.walk()):
                if place < self._passed_: continue
                while paced and (since is None or stamp > since):
                    received = yield stamp
                    if received is None: break
                    since = received
                if since is not None and stamp <= since: continue
                self._passed_ = place + 1
                yield stamp, ask, bid

    @staticmethod
    def _advance_(source: Iterator, received: Union[int, None] = None) -> Union[int, tuple, None]:
        """Takes the next item of a generator, optionally sending it a value.

        Args:
            source: The generator.
            received: The value to send, if any.

        Returns:
            The item, or `None` when the generator ended.
        """
        try: return source.send(received) if received is not None else next(source)
        except StopIteration: return None

    def _paced_walk_(self, bar: BarAPI, since: Union[int, None] = None) -> Iterator:
        """Walks a bar, announcing each tick's time first so the clock of the mandates can interleave.

        Args:
            bar: The bar.
            since: A time; only later ticks are walked.

        Yields:
            The time of each coming tick, and `None` after each update the walk queues.
        """
        source = self._intrabar_source_(bar, True, since)
        item = self._advance_(source)
        while item is not None:
            if type(item) is int: item = self._advance_(source, (yield item))
            else:
                for _ in self._walk_(*item):
                    self._unveil_(item[0])
                    yield
                item = self._advance_(source)

    def _rewalk_(self, since: int, close: int) -> Iterator:
        """Walks the current bar again from an instant, when another mandate's action may have changed what is armed.

        Args:
            since: The instant to walk from.
            close: The time to announce afterwards.

        Returns:
            What the clock sends back after the announcement.
        """
        self._walking_ = True
        yield from self._paced_walk_(self._walked_, since)
        self._walking_ = False
        return (yield close)

    def _tick_at_(self, stamp: int, heard: bool = True) -> TickAPI:
        """Returns the quote in force at an instant of the walked bar, or at the tick that ends it, stamped at that instant.

        Args:
            stamp: The instant.
            heard: Whether a quote of that very instant counts.

        Returns:
            The last quote by then, or the mandate's current tick when none came since; `None` for a mandate without a price yet.
        """
        bars = self._dataset_.ExecutionBars
        if not len(bars) or (self._tick_ is not None and stamp <= datetime_to_epoch(self._tick_.Timestamp.DateTime)): return self._tick_
        stamps, asks, bids = self._span_(self._walked_)
        index = int(np.searchsorted(stamps, stamp, side="right" if heard else "left")) - 1
        if index < 0: return self._tick_
        raw_ask, raw_bid, quoted = float(asks[index]), float(bids[index]), int(stamps[index])
        # The tick that ends the walked bar opens the next one, which this mandate may not have come to when another is heard first
        if heard and index == len(stamps) - 1 and self._place_ + 1 < len(bars):
            opening = bars[self._place_ + 1].OpenPoint.BidTick
            if datetime_to_epoch(opening.Timestamp.DateTime) <= stamp: raw_ask, raw_bid, quoted = opening.Ask.Price, opening.Bid.Price, datetime_to_epoch(opening.Timestamp.DateTime)
        ask, bid = self._effective_ask_bid_(raw_ask, raw_bid, quoted)
        return self._synth_tick_(stamp, ask, bid, raw_ask, raw_bid)

    def _quote_by_(self, stamp: int) -> TickAPI:
        """Returns the quote in force at an instant that the walk may not have come to, stamped at that instant.

        Args:
            stamp: The instant.
        """
        tape = self._dataset_.Ticks
        index = max(int(np.searchsorted(tape.Stamps, stamp, side="right")) - 1, 0)
        raw_ask, raw_bid = float(tape.Asks[index]), float(tape.Bids[index])
        ask, bid = self._effective_ask_bid_(raw_ask, raw_bid, int(tape.Stamps[index]))
        return self._synth_tick_(stamp, ask, bid, raw_ask, raw_bid)

    def _delayed_(self, timestamp: Union[int, datetime]) -> TickAPI:
        """Returns the quote in force once the run's delay has passed since a tick.

        Args:
            timestamp: The tick's time.
        """
        return self._quote_by_(self._epoch_(timestamp) + self._delay_)

    def _catch_up_(self, stamp: int, security: Union[SecurityAPI, Missing]) -> None:
        """Brings the mandate's tick and book to an instant that another mandate, or a product it only reads, has reached.

        Args:
            stamp: The instant.
            security: The security whose tick is being handled; `MISSING` for one that is only read. As in cTrader, an order for another one fills at the
                quote before that instant.
        """
        tick = self._tick_at_(stamp, security is not MISSING and security.UID == self._security_.UID)
        if tick is self._tick_: return
        self._tick_ = tick
        self._cut_(stamp)

    def _generate_(self) -> Iterator:
        """Generates the updates of a single-security run: the account, the security and the start of execution, then one for each bar."""
        self._enqueue_(UpdateID.Account, self.account)
        yield
        self._enqueue_(UpdateID.Security, self.security)
        yield
        self._enqueue_(UpdateID.Execution)
        yield
        tracker = ProgressAPI(len(self._dataset_.ExecutionBars), label=self._identity_(), unit="bars")
        yield from self._traverse_(tracker, False)
        tracker.close()

    def _start_bar_(self, bar: BarAPI, place: int) -> None:
        """Makes a bar the walked one, none of it handed to the book yet.

        Args:
            bar: The bar.
            place: Its place among the run's bars.
        """
        marks = bar.marks()
        self._walked_, self._place_, self._ends_, self._mark_, self._passed_ = bar, place, marks.Closed, marks.Opened, 0

    def _traverse_(self, tracker: ProgressAPI, paced: bool) -> Iterator[Union[int, None]]:
        """Walks the run step by step.

        At the end of each step it settles it into the book and queues the closes of every market whose bar became known, and the bars that
        opened at that tick; it then walks the next step's ticks, which can queue updates of their own.

        Args:
            tracker: The progress of the run.
            paced: Whether to announce the time of the next event before taking it, so several mandates can be merged on one clock.

        Yields:
            The time of the next event when paced, otherwise `None` after each update.
        """
        bars = self._dataset_.ExecutionBars
        total = len(bars)
        clock, names, heard = self._dataset_.Clock, {}, []
        for name in self._timeframes_: names.setdefault(self._key_(name), []).append(name)
        self._behind_ = [[names[uid], self._dataset_.MarketBars[uid], clock.Known[uid][clock.known(uid):], 0] for uid in names if uid in clock.Quiet]
        for uid in names:
            if uid not in clock.Quiet | clock.Read: heard.append((names[uid], self._dataset_.MarketBars[uid], (clock.Revealed[uid] - clock.known(uid)).tolist()))
        following = bars[0] if total else MISSING
        if total: self._start_bar_(following, 0)
        for index in range(total):
            bar, following = following, bars[index + 1] if index + 1 < total else MISSING
            close = bar.marks().Closed
            if paced:
                announced = close if following is MISSING else following.marks().Opened
                received = yield announced
                while received is not None: received = yield from self._rewalk_(received, announced)
            tracker.advance()
            self._roll_through_(bar, close)
            if self._segmented_:
                segment = self._segment_(bar, self._mark_, close) if self._positions_ else None
                if segment is not None: self.book.update_data(segment)
                self._segmented_ = False
            self._bar_ = bar
            # An action taken at the close is priced at the next bar's open
            self._quote_ = (bar, "ClosePoint") if following is MISSING else (following, "OpenPoint")
            if self._margin_calls_: self._rearm_()
            closes, opens = [], []
            if following is not MISSING:
                # The book is marked with real prices here, so the bars that follow only tell the strategy what closed
                self.book.update_data(bar)
                self._unveil_(following.marks().Opened)
                for markets, table, counts in heard:
                    for place in range(counts[index], counts[index + 1]):
                        closed = bar if table is bars else table[place]
                        closes.extend((name, closed) for name in markets)
                if self._openings_: opens = self._opened_by_(following.marks().Opened, following.OpenPoint.BidTick)
            # As the Connector sends them: what closes and opens at one tick shares a cycle when the run has several timeframes, and takes two when it has one
            self._enqueue_bars_(closes, opens if len(names) > 1 else [])
            yield
            if opens and len(names) == 1:
                self._enqueue_bars_([], opens)
                yield
            if following is MISSING: continue
            self._start_bar_(following, index + 1)
            self._walking_ = True
            if paced: yield from self._paced_walk_(following)
            else:
                for timestamp, raw_ask, raw_bid in self._intrabar_source_(following):
                    for _ in self._walk_(timestamp, raw_ask, raw_bid):
                        self._unveil_(timestamp)
                        yield
            self._walking_ = False

    def _overhear_(self) -> Iterator[Union[int, None]]:
        """Tells the mandate of the bars of the products it only reads, each at its own instant, which lies between two ticks of the traded one.

        What the mandate then asks for fills at its product's last quote before that instant, as in cTrader.

        Yields:
            The time of the next bar, then `None` once it is queued.
        """
        clock, opened, tables, events = self._dataset_.Clock, self._awaited_(UpdateID.BarOpened), {}, []
        for name in self._timeframes_:
            key = self._key_(name)
            if key not in clock.Read: continue
            table, moments = self._dataset_.MarketBars[key], clock.Known[key][clock.known(key):]
            tables[name] = table
            events.extend((int(moments[row]), 0, name, int(row)) for row in np.flatnonzero(moments < clock.never()))
            if name in opened: events.extend((int(stamp), 1, name, row) for row, stamp in enumerate(table.Stamps[1].tolist()) if clock.Moments[0] < stamp < moments[row])
        # What one instant completes comes before what it opens, and a product's bars in their own order
        for stamp, group in groupby(sorted(events, key=lambda event: event[:2]), key=lambda event: event[0]):
            yield stamp
            self._catch_up_(stamp, MISSING)
            self._resend_[self._mandate_] = stamp
            self._unveil_(stamp)
            bars = ([], [])
            for _, kind, name, row in group:
                table = tables[name]
                bars[kind].append((name, table.opening(row, table[row].OpenPoint.BidTick) if kind else table[row]))
            self._enqueue_bars_(*bars)
            yield

    def _summon_(self) -> Iterator[Union[int, None]]:
        """Gives the portfolio a cycle at each instant a bar of its own markets becomes known, unless one of a mandate already told it there.

        Yields:
            The time of the next bar, then `None` for its cycle.
        """
        while self._agenda_:
            stamp = self._agenda_[0][0]
            yield stamp
            if not self._agenda_ or self._agenda_[0][0] > stamp: continue
            self._summoned_ = stamp
            self._uid_queue_.append(UpdateID.Complete)
            yield

    def _brief_(self, engine: DispatcherAPI) -> list[ActionAPI]:
        """Tells the portfolio of the bars of its own markets that became known by the running cycle, before anything is reviewed.

        The bars of one instant are all in their markets, and every book is worth what it is at that instant, before the machine hears the first of them.

        Args:
            engine: The dispatcher engine.

        Returns:
            What the portfolio asks for on them.
        """
        if not self._agenda_: return []
        now, actions = datetime_to_epoch(self._now_()), []
        if self._agenda_[0][0] > now: return actions
        source = self.portfolio.Products[self._agenda_[0][4]].Security
        for executor in self._executors_ or [self]:
            # The mandate whose cycle this is stands at its own tick already
            if executor._mandate_ != self._running_ or self._summoned_ >= now:
                executor._catch_up_(now, source)
                self._resend_[executor._mandate_] = now
            executor._accrue_(now)
            # A walked bar ends with its last tick, while the platform values what is held at the one that ended it
            if executor._positions_: executor.book.update_data(executor._tick_)
        while self._agenda_ and self._agenda_[0][0] <= now:
            stamp, told = self._agenda_[0][0], []
            while self._agenda_ and self._agenda_[0][0] == stamp:
                *_, row, ticker, name, bars = self._agenda_.popleft()
                told.append((ticker, name, bars[row]))
            actions += self._inform_(engine, told)
        return actions

    def _refilter_(self) -> None:
        """Has the mandates that hold positions look again for the ticks that matter to them, after another one's volume changed.

        The running mandate does it as it goes on; the others announce their next event again from this moment, itself included.
        """
        for executor in self._executors_:
            if not executor._stale_: continue
            executor._stale_ = False
            if executor._mandate_ == self._running_: executor._arm_version_ += 1
            else: self._resend_.setdefault(executor._mandate_, datetime_to_epoch(self._now_()) - 1)

    def _merge_(self) -> Iterator:
        """Generates the updates of a run of several mandates, or of one that waits for the bars of a product it only reads, on one clock.

        Each mandate announces the time of its next event, the earliest goes first and ties go in run order, after the bars that are only
        read and before those of the portfolio's own markets. A mandate that another's action reached is asked to announce again.
        """
        executors = self._executors_ or [self]
        self._enqueue_(UpdateID.Account, self.account)
        yield
        for executor in executors:
            executor._enqueue_(UpdateID.Security, executor.security)
            yield
        self._enqueue_(UpdateID.Execution)
        yield
        tracker = ProgressAPI(sum(len(executor._dataset_.ExecutionBars) for executor in executors), label=self._identity_(), unit="bars")
        for executor in executors: executor._limit_ = self._limit_
        listening = [executor for executor in executors if executor._dataset_.Clock.Read and executor._dataset_.Clock.Moments.size]
        feeds = [*(executor._traverse_(tracker, True) for executor in executors), *(executor._overhear_() for executor in listening)]
        owners = [executor._mandate_ for executor in (*executors, *listening)]
        ranks = [*(1 for _ in executors), *(0 for _ in listening)]
        if self._agenda_: feeds.append(self._summon_()), owners.append(0), ranks.append(2)
        times = [next(feed, None) for feed in feeds]
        # Nothing is walked yet, so nobody has to look again at what the first cycles changed
        self._resend_.clear()
        while True:
            source = min((index for index, time in enumerate(times) if time is not None), key=lambda index: (times[index], ranks[index]), default=None)
            if source is None: break
            times[source], self._running_ = None, owners[source]
            for value in feeds[source]:
                if value is None:
                    yield
                    self._refilter_()
                for other, stamp in list(self._resend_.items()): times[other] = self._advance_(feeds[other], stamp)
                self._resend_.clear()
                if value is not None:
                    times[source] = value
                    break
        tracker.close()

    def _settle_(self) -> None:
        """Settles the run at its end as cTrader does: updates the book with the last bar, applies the remaining swaps and charges the closing commission of the open positions."""
        if self._executors_:
            for executor in self._executors_: executor._settle_()
            self.portfolio.Book.settle()
            return
        if self._dataset_.ExecutionBars: self.book.update_data(self._dataset_.ExecutionBars[-1])
        # Rolls up to the end of the run are charged before the closing commission, as cTrader settles the open positions
        self._accrue_(datetime_to_epoch(self._stop_))
        if not self._positions_ or self._tick_ is None: return
        for position in self._positions_.values(): self.book.charge(position, commission=self._fee_(position.Volume, self._tick_))
        self.book.settle()

    def receive_update_id(self) -> UpdateID:
        """Returns the identifier of the next update, advancing the feed when none is queued.

        Returns:
            The next update, or `Shutdown` when the feed is exhausted.
        """
        if not self._uid_queue_:
            try: next(self._feed_)
            except StopIteration: return UpdateID.Shutdown
        return self._uid_queue_.popleft() if self._uid_queue_ else UpdateID.Shutdown

    def _receive_update_mandate_(self) -> int:
        """Pops the mandate the next update belongs to."""
        return self._arg_queue_.popleft()

    def _receive_update_market_bar_(self) -> tuple[str, BarAPI]:
        """Pops the market name and the bar of a closed bar."""
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def _receive_update_init_(self, offset: int = 1) -> InitUpdateAPI:
        """Builds the update that starts the strategy.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return InitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ProcessID=0)

    def receive_update_account(self, offset: int = 1) -> AccountAPI:
        """Pops the account of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_security(self, offset: int = 1) -> SecurityAPI:
        """Pops the security of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_tick(self, offset: int = 1) -> TickAPI:
        """Pops the tick of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_bar(self, offset: int = 1) -> BarAPI:
        """Pops the bar of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_order(self, offset: int = 1) -> Any:
        """Pops the order of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_position(self, offset: int = 1) -> PositionAPI:
        """Pops the position of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_trade(self, offset: int = 1) -> TradeAPI:
        """Pops the trade of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft()

    def receive_update_position_trade(self, offset: int = 1) -> tuple[PositionAPI, TradeAPI]:
        """Pops the position and the trade of the next update.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def receive_update_denied(self, offset: int = 1) -> tuple[ActionID, str]:
        """Pops the action and the reason of a refusal.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def receive_update_exception(self, offset: int = 1) -> str:
        """Returns an empty message: the offline engine raises no exception updates.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return ""

    def receive_update_margin_call(self, offset: int = 1) -> tuple[float, float]:
        """Pops the margin level and the threshold of a margin call.

        Args:
            offset: Unused; the live engine reads its payload from it.
        """
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def _reveal_(self, name: str, warmup: pl.DataFrame, bars: BarsAPI, results: dict) -> None:
        """Starts a market on its whole run, revealed up to its warmup, with its indicators computed ahead.

        Args:
            name: The market.
            warmup: Its warmup bars.
            bars: The bars that close during the run; a column is built when the strategy or an indicator first reads it.
            results: The indicator values computed so far for this market, shared by the runs of one dataset.
        """
        size = warmup.height + len(bars)
        whole = CursorAPI(lambda column: pl.concat([warmup[column], bars.column(column)]), bars.columns, size, size)
        self.markets[name].init_data(whole.rewound(warmup.height))
        self.indicators[name].load(self.markets[name], whole, results)

    def system_management(self) -> MachineAPI:
        """Builds the system machine: it initializes the markets with their warmup, reveals each closed bar to its market and reports when the run ends.

        Returns:
            The machine.
        """
        system_engine = MachineAPI(Name="System Management", Events=len(UpdateID))

        initialization = system_engine.state(name="Initialization")
        execution = system_engine.state(name="Execution")
        termination = system_engine.state(name="Termination", end=True)

        def execute(update: CompleteUpdateAPI):
            """Initializes the markets of every mandate with their warmup bars when execution starts."""
            for executor in reversed(self._executors_ or [self]):
                self._enter_(executor._mandate_)
                dataset = executor._dataset_
                self._log_.debug(lambda dataset=dataset: f"Phase Warmup: Completed · {dataset.WarmupBars[self._timeframe_.UID].height} Bars{self._mandate_note_()}")
                for name in self._timeframes_:
                    key = executor._key_(name)
                    self._reveal_(name, dataset.WarmupBars[key], dataset.MarketBars[key], dataset.IndicatorResults.setdefault(key, {}))
            self._transition_(self._initialization_timer_, "Initialization", self._execution_timer_)

        def advance(update: BarUpdateAPI):
            """Gives the closed bar to its market, which already holds it and reveals its row."""
            update.Market.update_data(update.Bar)

        def report(update: CompleteUpdateAPI):
            """Settles the run and reports its results when the strategy shuts down."""
            self._settle_()
            self._transition_(self._execution_timer_, "Execution", self._finalization_timer_)
            if self._auto_: self._log_.debug(lambda: f"Phase Resolution: Completed · Auto · {sum(executor._descended_ for executor in self._executors_ or [self])} Descended · {sum(executor._skipped_ for executor in self._executors_ or [self])} Skipped")
            self._report_(self.portfolio.Book if self._executors_ else update.Book, self.account, self._start_.date(), self._stop_.date())
            # Written last, so it also tells that the run finished
            self._annotate_(Layouts=self.layouts())

        initialization.on(event=UpdateID.Execution, action=execute, to=execution, reason="Market Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.BarClosed, action=advance)
        execution.on(event=UpdateID.Shutdown, action=report, to=termination, reason="Safely Terminated")

        return system_engine

    @timer
    def run(self) -> None:
        """Runs the strategy over the whole window."""
        self.deploy()

__all__ = ["DatasetAPI", "BacktestingAPI"]