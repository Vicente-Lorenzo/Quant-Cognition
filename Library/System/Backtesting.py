from __future__ import annotations

import math
import threading
import contextlib

from pathlib import Path
from itertools import count
from collections import deque
from dataclasses import dataclass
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
from Library.Market.Point import PointAPI
from Library.Market.Price import Direction, PriceAPI
from Library.Market.Tape import ShareAPI, TapeAPI
from Library.Market.Tick import TickAPI
from Library.Book.Account import AccountAPI, AccountType, Environment, MarginMode, StopOutMode
from Library.Book.Order import OrderAPI, OrderStatus, OrderType, TimeInForce
from Library.Book.Position import PositionAPI, PositionType
from Library.Book.Trade import TradeAPI
from Library.Protocol.Action import ActionAPI, ActionID, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID, BarUpdateAPI, CompleteUpdateAPI, InitUpdateAPI
from Library.Universe.Contract import CommissionMode, CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime, parse_datetime
from Library.Utility.Math import EPSILON, equals, quantize, truncate
from Library.Utility.Memory import memory_to_string
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Profiler import Timer, timer
from Library.Utility.Typing import MISSING, Missing
from Library.System.Selection import ElectionMode, FitnessType, SelectionMode
from Library.System.System import SystemAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter
    from Library.Strategy.Strategy import StrategyAPI
    from Library.System.Lane import LaneAPI

@dataclass(frozen=True, slots=True)
class ContextAPI:

    Warmup: pl.DataFrame
    Rows: pl.DataFrame
    Bars: list[BarAPI]
    Positions: np.ndarray

@dataclass(frozen=True, slots=True)
class DatasetAPI:

    WarmupBars: Union[pl.DataFrame, None]
    ExecutionBars: list[BarAPI]
    Ticks: TapeAPI
    Conversions: tuple
    Points: Union[TapeAPI, None] = None
    ExecutionRows: Union[pl.DataFrame, None] = None
    IndicatorResults: Union[dict, None] = None
    Contexts: Union[dict, None] = None

class BacktestingAPI(SystemAPI):

    _PRELOAD_CACHE_: dict = {}
    _PRELOAD_LOCK_ = threading.Lock()
    _TAPE_CACHE_: dict = {}
    _TAPE_LOCK_ = threading.Lock()

    _db_: DatabaseAPI
    _feed_: Iterator
    _resolution_: TimeframeAPI
    _dataset_: DatasetAPI
    _advances_: dict
    _uid_queue_: deque
    _arg_queue_: deque
    _bar_: BarAPI
    _walked_: BarAPI
    _tick_: TickAPI

    def __init__(self,
                 strategy: type[StrategyAPI],
                 security: SecurityAPI,
                 timeframe: TimeframeAPI,
                 resolution: Union[str, TimeframeAPI, Missing, None],
                 parameters: Parameter,
                 start: Union[str, date, datetime],
                 stop: Union[str, date, datetime],
                 account: tuple[str, float, float],
                 spread: tuple[SpreadType, Union[float, Missing, None]],
                 commission: tuple[CommissionType, Union[float, Missing, None]],
                 swap: tuple[SwapType, Union[float, Missing, None], Union[float, Missing, None]],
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
                 revival: int = 0) -> None:
        super().__init__(strategy=strategy, security=security, timeframe=timeframe, parameters=parameters, risk_free=risk_free, benchmark=benchmark, report=report, export=export, plot=plot, run=run, description=description, revival=revival)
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
        self._spread_type_, spread_value, *spread_seed = spread
        self._commission_type_, commission_value = commission
        self._swap_type_, swap_long, swap_short = swap
        self._spread_value_: Union[float, None] = spread_value if spread_value is not MISSING else None
        self._commission_value_: Union[float, None] = commission_value if commission_value is not MISSING else None
        self._swap_long_: Union[float, None] = swap_long if swap_long is not MISSING else None
        self._swap_short_: Union[float, None] = swap_short if swap_short is not MISSING else None

        self._resolution_arg_: Union[str, TimeframeAPI, Missing, None] = resolution
        self._auto_: bool = False
        self._descended_: int = 0
        self._skipped_: int = 0
        self._arm_version_: int = 0
        self._spread_seed_: Union[int, None] = spread_seed[0] if spread_seed and isinstance(spread_seed[0], int) else None
        self._rng_: np.random.Generator = np.random.default_rng(self._spread_seed_)

        self._stack_: Union[contextlib.ExitStack, None] = None
        self._contract_: Any = None
        self._base_asset_: Union[str, None] = None
        self._quote_asset_: Union[str, None] = None
        self._needs_conversion_: bool = False
        self._digits_: int = 5

        self._window_: int = 0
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
        self._pids_: count = count(start=-1, step=-1)
        self._tids_: count = count(start=-1, step=-1)
        self._positions_: dict[int, PositionAPI] = {}
        self._orders_: dict[int, OrderAPI] = {}
        self._relative_: dict[int, set[str]] = {}
        self._trailing_: dict[int, float] = {}
        self._oids_: count = count(start=-1, step=-1)
        self._held_: float = 0.0
        self._priced_: dict[int, float] = {}
        self._ask_above_: Union[float, None] = None
        self._ask_below_: Union[float, None] = None
        self._bid_above_: Union[float, None] = None
        self._bid_below_: Union[float, None] = None

        self._preload_seconds_: float = 0.0

    def _connect_(self) -> None:
        if self._spawns_(): self._shelve_()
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
            if self._account_digits_ is MISSING: self._account_digits_ = self._stored_digits_()
            self.account = self._build_account_()
            self._annotate_(Currency=self.account.Asset, AccountType=self.account.AccountType.name, AssetDigits=self.account.AssetDigits, Leverage=self.account.Leverage, StopOut=self.account.MarginStopLevel, MarginMode=self.account.MarginMode.name, StopOutMode=self._stop_out_mode_.name, MarginCall=list(self._margin_calls_))
            self._pids_, self._tids_, self._oids_ = count(start=-1, step=-1), count(start=-1, step=-1), count(start=-1, step=-1)
            self._uid_queue_ = deque()
            self._arg_queue_ = deque()
            self._executors_ = []
            if self._several_: self._executors_ = [self._executor_(lane) for lane in self.lanes]
            else: self._preload_()
            for executor in self._executors_: executor._siblings_, executor._armed_ = self._executors_, self._executors_[0]._armed_
        except Exception:
            self._hangup_()
            raise
        if not self._several_: self._reset_()
        self._feed_ = self._merge_() if self._several_ else self._generate_()
        super()._connect_()

    def _ready_(self) -> None:
        self._contract_ = self._security_.Contract
        self._record_contract_()
        self._digits_ = int(self._contract_.Digits) if getattr(self._contract_, "Digits", None) else 5
        ticker = self._security_.Ticker
        self._base_asset_ = ticker.BaseAsset if ticker else None
        self._quote_asset_ = ticker.QuoteAsset if ticker else None
        self._needs_conversion_ = self._account_asset_ not in (self._base_asset_, self._quote_asset_)
        self._window_ = self._indicator_window_()
        self._rolls_ = self._schedule_()

    def _reset_(self) -> None:
        self._rng_ = np.random.default_rng(self._spread_seed_)
        self._advances_ = {}
        self._descended_, self._skipped_ = 0, 0
        self._positions_ = {}
        self._orders_ = {}
        self._relative_ = {}
        self._trailing_ = {}
        self._held_ = 0.0
        self._priced_ = {}
        self._armed_ = list(self._margin_calls_)
        self._lots_ = {}
        self._ask_above_ = None
        self._ask_below_ = None
        self._bid_above_ = None
        self._bid_below_ = None
        self._arm_version_ += 1
        self._roll_index_, self._mark_, self._segmented_, self._walking_ = 0, 0, False, False
        self._roll_rates_ = TapeAPI.rates(self._rolls_[0], self._dataset_.Conversions[1])[1] if self._dataset_.Conversions else np.ones(self._rolls_[0].size)

    def _executor_(self, lane: LaneAPI) -> BacktestingAPI:
        executor = object.__new__(BacktestingAPI)
        executor.__dict__.update(self.__dict__)
        executor._tag_, executor._lane_, executor._contract_snapshot_ = lane.Index, lane.Index, None
        executor._security_ = executor.security = lane.Security
        executor.strategy, executor.markets, executor.indicators, executor.market, executor.indicator, executor.book = lane.Strategy, lane.Markets, lane.Indicators, lane.Market, lane.Indicator, lane.Book
        executor._ready_()
        executor._preload_()
        executor._reset_()
        return executor

    def _hangup_(self) -> None:
        if self._stack_ is not None: self._stack_.__exit__(None, None, None)
        self._stack_ = None

    def _disconnect_(self) -> None:
        super()._disconnect_()
        self._hangup_()

    def _stored_digits_(self) -> int:
        rows = self._db_.records(schema=AccountAPI.Schema, table=AccountAPI.Table, columns=[str(AccountAPI.ID.AssetDigits)], condition='"Asset" = :asset: AND "AssetDigits" IS NOT NULL', order='"Timestamp" DESC', limit=1, parameters={"asset": self._account_asset_})
        if not rows: raise ValueError(f"Account Digits: Failed · No stored account in {self._account_asset_} · Pass --account-digits")
        return int(rows[0][str(AccountAPI.ID.AssetDigits)])

    def _build_account_(self) -> AccountAPI:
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

    def _row_to_bar_(self, row: dict) -> BarAPI:
        return BarAPI.row(row, self._security_, self._timeframe_)

    def _source_(self, asset: str, tape: TapeAPI) -> Union[tuple[TapeAPI, bool], None]:
        return TapeAPI.source(self._db_, self._security_, asset, self._account_asset_, tape, workers=self._readers_, shelf=self._shelf_, bridge=self._bridge_)

    def _minimum_asset_(self, contract: Any) -> Union[str, None]:
        if self._commission_type_ != CommissionType.Accurate or contract is None or not contract.MinCommission: return None
        ticker = self._security_.Ticker
        return None if contract.MinCommissionAsset in (self._account_asset_, ticker.BaseAsset, ticker.QuoteAsset) else contract.MinCommissionAsset

    def _contexts_(self) -> dict:
        return {name: timeframe for name, timeframe in self._timeframes_.items() if timeframe.UID != self._timeframe_.UID}

    def _coarsest_(self) -> TimeframeAPI:
        return max(self._timeframes_.values(), default=self._timeframe_)

    def _bounded_(self, db: PostgresDatabaseAPI, start: datetime, stop: datetime, timeframe: TimeframeAPI, shelf: Union[TapeAPI, Missing]) -> TapeAPI:
        first, last = TapeAPI.reach(start, stop, timeframe)
        tape = TapeAPI.read(db, self._security_.UID, first, last, self._readers_, shelf)
        return tape.cut(datetime_to_epoch(first), datetime_to_epoch(stop))

    def _share_(self, start: datetime, stop: datetime) -> ShareAPI:
        first, last = TapeAPI.reach(start, stop, self._coarsest_())
        ticker = self._security_.Ticker
        with PostgresDatabaseAPI(database="Quant") as db:
            securities = {self._security_.UID: first}
            for asset in (ticker.BaseAsset, ticker.QuoteAsset, self._minimum_asset_(self._security_.Contract)):
                if asset is None: continue
                try: legs = TapeAPI.route(db, self._security_, asset, self._account_asset_, self._bridge_)
                except ValueError: continue
                for leg in legs:
                    if leg[0] not in securities: securities[leg[0]] = first - timedelta(days=7)
            share = ShareAPI([TapeAPI.read(db, security, begin, last, workers=self._readers_, shared=True) for security, begin in securities.items()])
        self._log_.debug(lambda: f"Shared Tapes: Published · {len(securities)} Tapes · {memory_to_string(share.size())}")
        return share

    def _spawns_(self) -> bool:
        return False

    def _shelve_(self) -> ShareAPI:
        if self._shared_ is None:
            self._shared_ = self._share_(self._range_start_, self._range_stop_)
            self._shelf_ = {**self._shelf_, **self._shared_.tapes()}
        return self._shared_

    def _shared_bars_(self, share: ShareAPI, scopes: list) -> dict:
        shelf, spans = share.tapes().get(self._security_.UID, MISSING), {}
        with PostgresDatabaseAPI(database="Quant") as db:
            for start, stop in dict.fromkeys(scopes): spans[(start, stop)] = self._bounded_(db, start, stop, self._timeframe_, shelf).bars(self._timeframe_, workers=self._readers_).filter(pl.col("Timestamp") <= datetime_to_epoch(stop))
        self._log_.debug(lambda: f"Shared Bars: Published · {len(spans)} Scopes · {sum(frame.height for frame in spans.values())} Bars")
        return spans

    def _histories_(self, share: ShareAPI, starts: list, window: int) -> dict:
        if window <= 0: return {}
        shelf, histories = share.tapes().get(self._security_.UID, MISSING), {}
        with PostgresDatabaseAPI(database="Quant") as db:
            for start in dict.fromkeys(starts):
                prior_tape, prior = TapeAPI.before(db, self._security_.UID, self._timeframe_, start, window, workers=self._readers_, shelf=shelf)
                histories[start] = (prior_tape.materialize(prior, self._timeframe_), window)
        self._log_.debug(lambda: f"Shared Warmup: Published · {len(histories)} Starts · {window} Bars")
        return histories

    def _finer_(self) -> bool:
        return self._resolution_ < self._timeframe_ and not (self._resolution_.IsTick and (self._resolution_.Value or 1) == 1)

    def _walks_ticks_(self) -> bool:
        return self._auto_ or (self._resolution_.IsTick and (self._resolution_.Value or 1) == 1)

    @staticmethod
    def _reduce_(source: Union[tuple, None], stamps: np.ndarray) -> Union[tuple, None]:
        if source is None: return None
        asks, bids = TapeAPI.rates(stamps, source)
        return TapeAPI(Security=source[0].Security, Stamps=stamps, Asks=asks, Bids=bids, Volumes=np.zeros(stamps.size)), False

    def _load_context_(self, tape: TapeAPI, timeframe: TimeframeAPI, closes: np.ndarray, conversions: tuple, window: int) -> ContextAPI:
        bars = tape.bars(timeframe, workers=self._readers_).filter(pl.col("Timestamp") <= datetime_to_epoch(self._stop_))
        settled = bars["Close"].to_numpy() <= closes[0]
        early, later = bars.filter(settled), bars.filter(~settled)
        positions = np.searchsorted(closes[1:], later["Close"].to_numpy())
        later, positions = later.filter(positions < closes.size - 1), positions[positions < closes.size - 1]
        warmup = tape.materialize(early, timeframe)
        if warmup.height < window:
            begin = epoch_to_datetime(int(bars["Timestamp"][0])) if bars.height else self._start_
            prior_tape, prior = TapeAPI.before(self._db_, self._security_.UID, timeframe, begin, window - warmup.height, workers=self._readers_, shelf=self._shelf_.get(self._security_.UID, MISSING))
            warmup = pl.concat([prior_tape.materialize(prior, timeframe), warmup], how="vertical_relaxed")
        rows = tape.materialize(later, timeframe, *conversions[:2])
        return ContextAPI(Warmup=warmup.tail(window), Rows=rows, Bars=[BarAPI.row(row, self._security_, timeframe) for row in rows.to_dicts()], Positions=positions)

    def _load_tape_(self) -> tuple:
        contexts = self._contexts_()
        tape = self._bounded_(self._db_, self._start_, self._stop_, self._coarsest_() if contexts else self._timeframe_, self._shelf_.get(self._security_.UID, MISSING))
        bars = self._spans_.get((self._start_, self._stop_)) if not contexts and (self._start_, self._stop_) in self._spans_ else tape.bars(self._timeframe_, workers=self._readers_).filter(pl.col("Timestamp") <= datetime_to_epoch(self._stop_))
        minimum = self._minimum_asset_(self._contract_)
        conversions = (self._source_(self._base_asset_, tape), self._source_(self._quote_asset_, tape), self._source_(minimum, tape) if minimum else None) if tape.Stamps.size else (None, None, None)
        start = datetime_to_epoch(self._start_)
        early = tape.materialize(bars.filter(pl.col("Timestamp") < start), self._timeframe_)
        executed = bars.filter(pl.col("Timestamp") >= start)
        rows = tape.materialize(executed, self._timeframe_, *conversions[:2]) if executed.height else None
        if executed.height < 2: return early, (None, None), rows, [], TapeAPI.empty(tape.Security), None, [None], {}
        closes = executed["Close"].to_numpy()
        loaded = {name: self._load_context_(tape, timeframe, closes, conversions, self._indicator_window_(timeframe.UID)) for name, timeframe in contexts.items()}
        window = tape.slice(int(executed["Open"][1]), int(executed["Close"][-1]))
        points = self._points_(window, window.bars(self._resolution_, workers=self._readers_)) if self._finer_() else None
        walked = [self._row_to_bar_(row) for row in rows.slice(1).to_dicts()]
        if self._walks_ticks_(): return early, conversions, rows, walked, window, points, [None], loaded
        visited = executed.slice(1)
        stamps = points.Stamps if points is not None else tape.Stamps[np.concatenate((visited["Open"].to_numpy(), visited["HighAsk"].to_numpy(), visited["HighBid"].to_numpy(), visited["LowAsk"].to_numpy(), visited["LowBid"].to_numpy(), visited["Close"].to_numpy()))]
        stamps = np.unique(np.concatenate((stamps, self._rolls_[0])))
        return early, tuple(self._reduce_(source, stamps) for source in conversions), rows, walked, TapeAPI.empty(tape.Security), points, [None], loaded

    def _load_warmup_(self, early: pl.DataFrame, rows: Union[pl.DataFrame, None], history: list) -> pl.DataFrame:
        count = max(self._window_ - early.height, 0)
        if history[0] is None: history[0] = self._history_.get(self._start_)
        if history[0] is None or history[0][1] < count:
            reach = max(count, 2 * history[0][1] if history[0] is not None else 0)
            prior_tape, prior = TapeAPI.before(self._db_, self._security_.UID, self._timeframe_, self._start_, reach, workers=self._readers_, shelf=self._shelf_.get(self._security_.UID, MISSING))
            history[0] = (prior_tape.materialize(prior, self._timeframe_), reach)
        warmup = pl.concat([history[0][0].tail(count), early]).tail(self._window_)
        return warmup if rows is None else pl.concat([warmup, rows.head(1)], how="vertical_relaxed")

    def _scope_(self) -> tuple:
        contexts = tuple((name, timeframe.UID, self._indicator_window_(timeframe.UID)) for name, timeframe in self._contexts_().items())
        return self._security_.UID, self._start_, self._stop_, self._timeframe_.UID, self._resolution_.UID, self._account_asset_, self._bridge_ or None, contexts

    def extract(self) -> DatasetAPI:
        return self._dataset_

    def inject(self, dataset: DatasetAPI) -> None:
        self._injected_ = dataset

    @staticmethod
    def _memoize_(cache: dict, lock: threading.Lock, key: tuple, build) -> tuple[Any, bool]:
        with lock:
            reused = key in cache
            if not reused:
                cache.clear()
                cache[key] = build()
            return cache[key], reused

    def _tape_(self) -> tuple:
        return self._memoize_(self._TAPE_CACHE_, self._TAPE_LOCK_, self._scope_(), self._load_tape_)[0]

    def _build_dataset_(self) -> DatasetAPI:
        early, conversions, rows, executed, window, points, history, contexts = self._tape_()
        warmup = self._load_warmup_(early, rows, history)
        if not executed: return DatasetAPI(WarmupBars=warmup, ExecutionBars=[], Ticks=window, Conversions=conversions)
        return DatasetAPI(WarmupBars=warmup, ExecutionBars=executed, Ticks=window, Conversions=conversions, Points=points, ExecutionRows=rows.slice(1), Contexts=contexts or None)

    def _metric_(self, label: str, column: str = NET_TOTAL_AGGREGATED) -> float:
        statistics = self.statistics
        if statistics is not None and not statistics.is_empty() and STATISTICS_METRICS_LABEL in statistics.columns and column in statistics.columns:
            row = statistics.filter(pl.col(STATISTICS_METRICS_LABEL) == label)
            if row.height:
                value = row[column].item()
                if value is not None: return float(value)
        return self._account_return_()

    def _record_(self, **fields) -> None:
        self._journal_.append(fields)

    def _tracked_(self) -> list:
        return self.book.EquityCurve.Track if self.book is not None else []

    def _stitch_(self, fold: int, label: str, window: tuple, score, equity: Union[list, None] = None,
                 training: Union[float, None] = None, settings: Union[dict, None] = None) -> None:
        curve = self._tracked_() if equity is None else equity
        if not curve: return
        self._folded_.append({"Fold": fold, "Parameters": label, "Start": window[0], "Stop": window[1],
                              "Training": training, "Validation": score, "Score": score,
                              "Settings": settings or {}, "Equity": curve})

    def _analysis_(self) -> dict:
        _, sheets = analysis(self._journal_, self._folded_)
        return {sheet.name: pl.DataFrame([dict(zip([column.name for column in sheet.columns], row)) for row in sheet.rows], strict=False)
                for sheet in sheets if sheet.rows}

    def _workspace_(self, workspace):
        return searchspace(workspace=workspace, journal=self._journal_, folds=self._folded_, elected=self._tracked_())

    def _account_return_(self) -> float:
        balance = self.book.InitialBalance if self.book is not None else None
        return self.book.Equity / balance - 1.0 if balance else 0.0

    def _fitness_(self) -> float:
        if self._fitness_label_ == FitnessType.AccountReturn.value: return self._account_return_()
        return self._metric_(self._fitness_label_)

    def _walk_forward_(self, deliverables: tuple[bool, bool, bool], fitness: Union[str, FitnessType], selection: Union[str, SelectionMode], election: Union[str, ElectionMode], training: int, validation: int, testing: int, rolling: bool, continuous: bool, purge: Union[int, None], embargo: Union[int, None]) -> None:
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
        return SplitAPI.walk_forward_folds(self._range_start_, self._range_stop_, self._training_, self._validation_, self._testing_, self._rolling_, self._purge_, self._embargo_)

    def _replay_(self, start: datetime, stop: datetime) -> float:
        super()._disconnect_()
        self._start_, self._stop_ = start, stop
        with self.quieted():
            self._connect_()
            self.deploy()
        return self._fitness_()

    def _dispatch_(self, parameters: Parameter, start, stop) -> dict:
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
            "spread": (self._spread_type_, self._spread_value_, self._spread_seed_),
            "commission": (self._commission_type_, self._commission_value_),
            "swap": (self._swap_type_, self._swap_long_, self._swap_short_),
            "contract": self._security_.Contract.snapshot() if self._security_.Contract is not None else None,
            "risk_free": self._risk_free_,
        }

    @staticmethod
    def _resolve_(payload: dict) -> tuple:
        with PostgresDatabaseAPI(database="Quant") as db:
            security = SecurityAPI(Provider=payload["provider"], Ticker=payload["ticker"], db=db, autoload=True)
            if payload.get("contract") is not None: security.Contract.pin(payload["contract"])
            return security, TimeframeAPI(UID=payload["timeframe"], db=db, autoload=True)

    @classmethod
    def _worker_(cls, payload: dict, log: LoggingAPI) -> tuple:
        log.console.set_level(VerboseLevel.Warning)
        return cls._resolve_(payload)

    def _preload_(self) -> None:
        watch = Timer().start()
        if self._injected_ is not None:
            self._dataset_ = self._injected_
            outcome = "Injected"
        else:
            self._dataset_, reused = self._memoize_(self._PRELOAD_CACHE_, self._PRELOAD_LOCK_, (*self._scope_(), self._window_), self._build_dataset_)
            outcome = "Reused" if reused else "Completed"
        watch.stop()
        self._preload_seconds_ = watch.delta()
        bars, ticks = len(self._dataset_.ExecutionBars), self._dataset_.Ticks.Stamps.size
        self._log_.info(lambda: f"Phase Preload: {outcome} · {watch.result()} · {bars} Bars · {ticks} Ticks · Resolution {'Auto' if self._auto_ else self._resolution_.UID}")

    @staticmethod
    def _mid_rate_(tick: TickAPI) -> float:
        return (tick.Ask.Price + tick.Bid.Price) / 2.0

    @staticmethod
    def _stored_(price: Union[PriceAPI, None]) -> Union[float, None]:
        return price.Price if price else None

    def _conversions_(self, tick: TickAPI) -> tuple[float, float]:
        base = self._stored_(tick.BidBaseConversion)
        quote = self._stored_(tick.BidQuoteConversion)
        if base is None: base = tick.Bid.Price if self._account_asset_ == self._quote_asset_ else 1.0
        if quote is None: quote = 1.0 / tick.Ask.Price if self._account_asset_ == self._base_asset_ else 1.0
        return base, quote

    def _spread_value_amount_(self, raw_ask: float, raw_bid: float) -> float:
        match self._spread_type_:
            case SpreadType.Points: return (self._spread_value_ or 0.0) * self._contract_.PointSize
            case SpreadType.Percentage: return (self._spread_value_ or 0.0) / 100.0 * raw_bid
            case SpreadType.Random: return self._rng_.uniform(0.0, self._spread_value_ or 0.0) * self._contract_.PointSize
            case SpreadType.Markup: return raw_ask - raw_bid + (self._spread_value_ or 0.0) * self._contract_.PointSize
            case SpreadType.Off: return 0.0
            case _: return raw_ask - raw_bid

    def _round_(self, price: float) -> float:
        return round(price, self._digits_)

    def _span_pips_(self, pips: float) -> float:
        return round(pips, max(0, round(math.log10(self._contract_.PipSize * 10 ** self._digits_)))) * self._contract_.PipSize

    def _effective_ask_bid_(self, raw_ask: float, raw_bid: float) -> tuple[float, float]:
        if self._spread_type_ == SpreadType.Accurate: return self._round_(raw_ask), self._round_(raw_bid)
        return self._round_(raw_bid + self._spread_value_amount_(raw_ask, raw_bid)), self._round_(raw_bid)

    def _ask_bid_(self, tick: TickAPI) -> tuple[float, float]:
        return self._effective_ask_bid_(tick.Ask.Price, tick.Bid.Price)

    def _minimum_(self, tick: TickAPI, base_conversion: float, quote_conversion: float) -> float:
        amount, asset = self._contract_.MinCommission or 0.0, self._contract_.MinCommissionAsset
        if not amount or self._commission_type_ != CommissionType.Accurate: return 0.0
        if asset == self._account_asset_: return amount
        if asset == self._quote_asset_: return amount * quote_conversion
        if asset == self._base_asset_: return amount * base_conversion
        return amount * float(TapeAPI.rates(np.array([datetime_to_epoch(tick.Timestamp.DateTime)], dtype=np.int64), self._dataset_.Conversions[2])[1][0])

    def _commission_(self, volume: float, rate: float, base_conversion: float, quote_conversion: float, minimum: float = 0.0) -> float:
        match self._commission_type_:
            case CommissionType.Points:
                return volume * (-(self._commission_value_ or 0.0) * self._contract_.PointSize) * quote_conversion
            case CommissionType.Percentage:
                return -(self._commission_value_ or 0.0) / 100.0 * volume * rate * quote_conversion
            case CommissionType.Amount:
                return -(self._commission_value_ or 0.0)
            case CommissionType.Units:
                return -(self._commission_value_ or 0.0) * volume
            case CommissionType.Lots:
                return -(self._commission_value_ or 0.0) * self._quantity_(volume)
            case CommissionType.Accurate:
                commission, amount = self._contract_.Commission or 0.0, 0.0
                if commission:
                    match self._contract_.CommissionMode:
                        case CommissionMode.BaseAssetPerMillionVolume: amount = volume * (-commission / 1_000_000) * base_conversion
                        case CommissionMode.BaseAssetPerOneLot: amount = self._quantity_(volume) * -commission * base_conversion
                        case CommissionMode.PercentageOfVolume: amount = -commission / 100.0 * volume * rate * quote_conversion
                        case CommissionMode.QuoteAssetPerOneLot: amount = self._quantity_(volume) * -commission * quote_conversion
                return min(amount, -minimum)
            case CommissionType.Off:
                return 0.0
        return 0.0

    def _fee_(self, volume: float, tick: TickAPI) -> float:
        base_conversion, quote_conversion = self._conversions_(tick)
        return quantize(self._commission_(volume, self._mid_rate_(tick), base_conversion, quote_conversion, self._minimum_(tick, base_conversion, quote_conversion)), self._account_digits_)

    def _schedule_(self) -> tuple[np.ndarray, np.ndarray]:
        rolls = self._contract_.rolls(self._start_, self._stop_) if self._contract_ is not None else []
        return np.array([datetime_to_epoch(moment) for moment, _ in rolls], dtype=np.int64), np.array([days for _, days in rolls], dtype=np.int64)

    def _swap_amount_(self, long: bool, volume: float, price: float, days: int, quote_conversion: float) -> float:
        match self._swap_type_:
            case SwapType.Points: return volume * ((self._swap_long_ if long else self._swap_short_) or 0.0) * self._contract_.PointSize * days * quote_conversion
            case SwapType.Percentage: return volume * price * (((self._swap_long_ if long else self._swap_short_) or 0.0) / 100.0) * (days / 365.0) * quote_conversion
            case SwapType.Amount: return ((self._swap_long_ if long else self._swap_short_) or 0.0) * days
            case SwapType.Lots: return ((self._swap_long_ if long else self._swap_short_) or 0.0) * self._quantity_(volume) * days
            case SwapType.Accurate: return self._contract_.swap(long, volume, price, days) * quote_conversion
            case SwapType.Off: return 0.0
        return 0.0

    def _charge_(self) -> None:
        moment, count, quote = int(self._rolls_[0][self._roll_index_]), int(self._rolls_[1][self._roll_index_]), float(self._roll_rates_[self._roll_index_])
        self._roll_index_ += 1
        if not self._positions_: return
        price, skip, stamps = self._tick_.Bid.Price if self._tick_ is not None else 0.0, int(self._contract_.SwapSkip or 0), self._rolls_[0]
        for position in self._positions_.values():
            entry = datetime_to_epoch(position.EntryTimestamp.DateTime)
            if entry < moment and self._roll_index_ - 1 - int(np.searchsorted(stamps, entry, side="right")) >= skip:
                self.book.charge(position, swap=quantize(self._swap_amount_(position.Direction == Direction.Buy, position.Volume, price, count, quote if quote == quote else 1.0), self._account_digits_))

    def _accrue_(self, stamp: int) -> None:
        stamps = self._rolls_[0]
        while self._roll_index_ < stamps.size and stamps[self._roll_index_] <= stamp: self._charge_()

    def _roll_through_(self, bar: BarAPI, stamp: int) -> None:
        stamps = self._rolls_[0]
        while self._roll_index_ < stamps.size and stamps[self._roll_index_] <= stamp:
            moment = int(stamps[self._roll_index_])
            if self._positions_ and moment > self._mark_:
                segment = self._segment_(bar, self._mark_, moment - 1)
                if segment is not None: self.book.update_data(segment)
                self._mark_, self._segmented_ = moment, True
            self._charge_()

    def _next_pid_(self) -> int:
        next(self._tids_)
        return next(self._pids_)

    def _quantity_(self, volume: float) -> float:
        return volume / self._contract_.LotSize if self._contract_.LotSize else 0.0

    def _build_position_(self, direction: Direction, position_type: PositionType, volume: float, tick: TickAPI, sl_price: Union[float, None], tp_price: Union[float, None]) -> PositionAPI:
        ask, bid = self._ask_bid_(tick)
        entry_price = ask if direction == Direction.Buy else bid
        quote_conversion = self._conversions_(tick)[1]
        gross = (bid - ask) * volume * quote_conversion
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
            SpreadPnL=gross,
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
        return self._contract_.margin(volume, self._conversions_(tick)[0], self._account_leverage_)

    def _combined_(self, margins: list) -> float:
        buys = sum(margin for direction, margin in margins if direction == Direction.Buy)
        sells = sum(margin for direction, margin in margins if direction == Direction.Sell)
        match self.account.MarginMode:
            case MarginMode.Max: return max(buys, sells)
            case MarginMode.Net: return abs(buys - sells)
            case _: return buys + sells

    def _side_(self, direction: Direction, replaced: Union[PositionAPI, None] = None) -> list:
        return [(position.Direction, self._margin_(position.Volume, self._tick_) if position.Direction == direction else self._priced_.get(position.UID, 0.0)) for position in self._positions_.values() if position is not replaced]

    def _affords_(self, direction: Direction, margin: float, replaced: Union[PositionAPI, None] = None) -> bool:
        needed = self._combined_([*self._side_(direction, replaced), (direction, margin)]) - self._held_
        return needed <= self.ledger.Equity - (self.account.MarginUsed or 0.0) + EPSILON

    def _hold_(self, direction: Direction) -> None:
        for position in self._positions_.values():
            if position.Direction != direction: continue
            self._priced_[position.UID] = self._margin_(position.Volume, self._tick_)
            position.UsedMargin = truncate(self._priced_[position.UID], self._account_digits_)
        self._held_ = self._combined_([(position.Direction, self._priced_.get(position.UID, 0.0)) for position in self._positions_.values()])
        account = self.account
        account.MarginUsed = truncate(sum(executor._held_ for executor in self._siblings_ or [self]), self._account_digits_)
        equity = self.ledger.Equity
        account.MarginFree = equity - account.MarginUsed
        account.MarginLevel = equity / account.MarginUsed * 100.0 if account.MarginUsed > EPSILON else None

    @staticmethod
    def _pnl_at_(position: PositionAPI, tick: TickAPI, quote: float) -> float:
        entry = position._average_price_ or position.EntryPrice.Price
        move = tick.Bid.Price - entry if position.Direction == Direction.Buy else entry - tick.Ask.Price
        return move * position.Volume * quote + (position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + (position.SwapPnL.PnL if position.SwapPnL else 0.0)

    def _floating_(self, tick: TickAPI) -> float:
        quote = self._conversions_(tick)[1]
        return sum(self._pnl_at_(position, tick, quote) for position in self._positions_.values())

    def _settled_(self) -> float:
        others = sum(sibling._floating_(sibling._tick_) for sibling in self._siblings_ if sibling is not self and sibling._positions_)
        return self.ledger.Equity - self.ledger.UnrealizedPnL + others

    def _exposure_(self) -> Union[tuple[float, float, float, float], None]:
        if not self._positions_ or not (self._account_stop_out_ or self._armed_): return None
        used = self.account.MarginUsed or 0.0
        if used <= EPSILON: return None
        quote, longs, shorts, cost, fees = self._conversions_(self._tick_)[1], 0.0, 0.0, 0.0, 0.0
        for position in self._positions_.values():
            entry = position._average_price_ or position.EntryPrice.Price
            if position.Direction == Direction.Buy: longs, cost = longs + position.Volume, cost + position.Volume * entry
            else: shorts, cost = shorts + position.Volume, cost - position.Volume * entry
            fees += (position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + (position.SwapPnL.PnL if position.SwapPnL else 0.0)
        gross = quote * (longs * self._tick_.Bid.Price - shorts * self._tick_.Ask.Price - cost)
        floor = max(self._account_stop_out_, self._armed_[0] if self._armed_ else 0.0) / 100.0 * used + 0.05 * abs(gross) + 10.0 ** -self._account_digits_
        return self._settled_() + fees - quote * cost, quote * longs, quote * shorts, floor

    def _equity_at_(self, tick: TickAPI) -> float:
        return self._settled_() + self._floating_(tick)

    def _level_at_(self, tick: TickAPI) -> float:
        return self._equity_at_(tick) / self.account.MarginUsed * 100.0

    def _restores_(self, executor: BacktestingAPI, position: PositionAPI, volume: float, equity: float) -> bool:
        remaining = position.Volume - volume
        margins = [(held.Direction, executor._margin_(remaining if held is position else held.Volume, executor._tick_) if held.Direction == position.Direction else executor._priced_.get(held.UID, 0.0)) for held in executor._positions_.values() if held is not position or remaining > EPSILON]
        used = truncate(sum(other._held_ for other in self._siblings_ or [self] if other is not executor) + executor._combined_(margins), self._account_digits_)
        return used <= EPSILON or (equity + executor._fee_(volume, executor._tick_)) / used * 100.0 > self._account_stop_out_ + EPSILON

    def _smart_volume_(self, executor: BacktestingAPI, position: PositionAPI, equity: float) -> float:
        step = executor._contract_.VolumeStep or position.Volume
        low, high = 1, max(1, math.ceil(position.Volume / step - EPSILON))
        while low < high:
            middle = (low + high) // 2
            if self._restores_(executor, position, min(round(middle * step, 8), position.Volume), equity): high = middle
            else: low = middle + 1
        volume = min(round(low * step, 8), position.Volume)
        return position.Volume if position.Volume - volume < (executor._contract_.VolumeMin or 0.0) - EPSILON else volume

    def _stop_out_(self, position: PositionAPI, volume: float) -> None:
        buy = position.Direction == Direction.Buy
        if volume < position.Volume - EPSILON: self._emit_reduce_(position, volume, UpdateID.MarginCallDecreasedBuyPositionVolume if buy else UpdateID.MarginCallDecreasedSellPositionVolume)
        else: self._emit_close_(position, self._tick_, UpdateID.MarginCallBuyPosition if buy else UpdateID.MarginCallSellPosition)

    def _liquidate_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> Iterator:
        while (self.account.MarginUsed or 0.0) > EPSILON:
            tick = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
            equity = self._equity_at_(tick)
            level = equity / self.account.MarginUsed * 100.0
            if level > self._account_stop_out_ + EPSILON: return
            held = [(executor, position) for executor in self._siblings_ or [self] for position in executor._positions_.values()]
            if not held: return
            self._cut_(self._epoch_(timestamp))
            self._tick_ = tick
            match self._stop_out_mode_:
                case StopOutMode.All: chosen = held
                case StopOutMode.Loss: chosen = [min(held, key=lambda pair: pair[0]._pnl_at_(pair[1], pair[0]._tick_, pair[0]._conversions_(pair[0]._tick_)[1]))]
                case _: chosen = [max(held, key=lambda pair: pair[0]._priced_.get(pair[1].UID, 0.0))]
            for executor, position in chosen:
                if executor is not self:
                    executor._catch_up_(self._epoch_(timestamp))
                    self._resend_[executor._lane_] = self._epoch_(timestamp)
                volume = self._smart_volume_(executor, position, equity) if self._stop_out_mode_ is StopOutMode.Smart else position.Volume
                self._log_.debug(lambda level=level, position=position, volume=volume: f"Margin Operation: Stopped Out ({self._stop_out_mode_.name} · Position {position.UID} · Volume {volume:g} of {position.Volume:g} · Margin {position.UsedMargin}) · Level {level:.2f}%")
                executor._stop_out_(position, volume)
                yield
            if self._stop_out_mode_ is StopOutMode.All: return

    def _alarm_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> Iterator:
        if (self.account.MarginUsed or 0.0) <= EPSILON: return
        tick = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        level = self._level_at_(tick)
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
        disarmed = [threshold for threshold in self._margin_calls_ if threshold not in self._armed_]
        if not disarmed: return
        level = self._level_at_(self._tick_) if (self.account.MarginUsed or 0.0) > EPSILON else math.inf
        self._armed_.extend(threshold for threshold in disarmed if level > threshold + EPSILON)
        self._armed_.sort(reverse=True)

    def _deny_(self, action: ActionAPI, reason: str) -> None:
        self._log_.debug(lambda: f"Execution Operation: Denied ({action.ActionID.name} · {reason}) · Free {self.ledger.Equity - (self.account.MarginUsed or 0.0):.2f}")
        self._enqueue_(UpdateID.Denied, action.ActionID, reason)

    def _lots_of_(self, position: PositionAPI) -> list:
        lots = self._lots_.get(position.UID)
        if lots is None: lots = self._lots_[position.UID] = [[position.EntryTimestamp.DateTime, position.EntryPrice.Price, position.Volume, position.CommissionPnL.PnL if position.CommissionPnL else 0.0, position.SpreadPnL.PnL if position.SpreadPnL else 0.0]]
        return lots

    def _consume_(self, position: PositionAPI, volume: float) -> tuple[datetime, float, float, float]:
        lots, left, portions, commission, spread = self._lots_of_(position), volume, [], 0.0, 0.0
        while left > EPSILON and lots:
            stamp, price, size, fee, paid = lots[0]
            taken = min(size, left)
            portions.append((stamp, price, taken))
            share = quantize(fee * (taken / size), self._account_digits_) if taken < size - EPSILON else fee
            commission, spread, left = commission + share, spread + paid * (taken / size), left - taken
            if taken < size - EPSILON: lots[0] = [stamp, price, size - taken, quantize(fee - share, self._account_digits_), paid * ((size - taken) / size)]
            else: lots.pop(0)
        entry = portions[0][1] if len(portions) == 1 else sum(price * taken for _, price, taken in portions) / sum(taken for _, _, taken in portions)
        return portions[0][0], entry, commission, spread

    def _build_trade_(self, position: PositionAPI, volume: float, tick: TickAPI, exit_price: float) -> TradeAPI:
        direction = position.Direction
        quote_conversion = self._conversions_(tick)[1]
        opened, entry, commission, spread = self._consume_(position, volume)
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
            GrossPnL=gross,
            SpreadPnL=spread,
            CommissionPnL=commission,
            SwapPnL=swap,
            NetPnL=gross + commission + swap,
            Label=self.__class__.__name__,
            Comment=position.Type.name
        )

    def _exit_price_(self, position: PositionAPI, tick: TickAPI) -> float:
        ask, bid = self._ask_bid_(tick)
        return bid if position.Direction == Direction.Buy else ask

    def _closing_(self) -> dict:
        closing = {}
        for name, context in (self._dataset_.Contexts or {}).items():
            for index, position in enumerate(context.Positions.tolist()): closing.setdefault(position, []).append((name, context.Bars[index]))
        return closing

    def _enqueue_closes_(self, closes: list) -> None:
        for name, bar in closes:
            self._uid_queue_.append(UpdateID.BarClosed)
            if self._tag_ is not None: self._arg_queue_.append(self._tag_)
            self._arg_queue_.append(name)
            self._arg_queue_.append(bar)
        self._uid_queue_.append(UpdateID.Complete)

    def _enqueue_(self, update_id: UpdateID, *args: Any) -> None:
        self._uid_queue_.append(update_id)
        if self._tag_ is not None: self._arg_queue_.append(self._tag_)
        for arg in args: self._arg_queue_.append(arg)
        self._uid_queue_.append(UpdateID.Complete)

    def _net_position_(self) -> Union[PositionAPI, None]:
        return next(iter(self._positions_.values()), None)

    def _emit_increase_(self, action: ActionAPI, position: PositionAPI, direction: Direction, volume: float, sl_price: Union[float, None], tp_price: Union[float, None]) -> None:
        margin = self._margin_(position.Volume + volume, self._tick_)
        if not self._affords_(direction, margin, position): self._deny_(action, "NoMoney"); return
        if sl_price is not None: position.StopLossPrice = sl_price
        if tp_price is not None: position.TakeProfitPrice = tp_price
        ask, bid = self._ask_bid_(self._tick_)
        fill = ask if direction == Direction.Buy else bid
        quote_conversion = self._conversions_(self._tick_)[1]
        fee, paid = self._fee_(volume, self._tick_), (bid - ask) * volume * quote_conversion
        self._lots_of_(position).append([self._tick_.Timestamp.DateTime, fill, volume, fee, paid])
        total = position.Volume + volume
        position._average_price_ = ((position._average_price_ or position.EntryPrice.Price) * position.Volume + fill * volume) / total
        position.EntryPrice.Price = quantize(position._average_price_, self._digits_)
        position.Volume = total
        position.Quantity = self._quantity_(total)
        position.CommissionPnL = quantize((position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + fee, self._account_digits_)
        position.SpreadPnL = (position.SpreadPnL.PnL if position.SpreadPnL else 0.0) + paid
        self._hold_(direction)
        self._arm_version_ += 1
        update_id = UpdateID.IncreasedBuyPositionVolume if direction == Direction.Buy else UpdateID.IncreasedSellPositionVolume
        self._enqueue_(update_id, self._bar_, position)

    def _emit_reduce_(self, position: PositionAPI, volume: float, update_id: Union[UpdateID, Missing] = MISSING) -> None:
        remaining = position.Volume - volume
        trade = self._build_trade_(position, volume, self._tick_, self._exit_price_(position, self._tick_))
        lots = self._lots_of_(position)
        position._average_price_ = None if len(lots) == 1 else sum(lot[1] * lot[2] for lot in lots) / sum(lot[2] for lot in lots)
        position.EntryPrice.Price = lots[0][1] if len(lots) == 1 else quantize(position._average_price_, self._digits_)
        position.Volume = remaining
        position.Quantity = self._quantity_(remaining)
        position.CommissionPnL = quantize(sum(lot[3] for lot in lots), self._account_digits_)
        position.SpreadPnL = sum(lot[4] for lot in lots)
        position.SwapPnL = (position.SwapPnL.PnL if position.SwapPnL else 0.0) * (remaining / (remaining + volume))
        net = self._pnl_at_(position, self._tick_, self._conversions_(self._tick_)[1])
        position.GrossPnL = net - position.CommissionPnL.PnL - position.SwapPnL.PnL
        position.NetPnL = net
        self._hold_(position.Direction)
        self._arm_version_ += 1
        update_id = update_id or (UpdateID.DecreasedBuyPositionVolume if position.Direction == Direction.Buy else UpdateID.DecreasedSellPositionVolume)
        self._enqueue_(update_id, position, trade, self._bar_)

    def _emit_net_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction, volume: float, sl_price, tp_price) -> None:
        position = self._net_position_()
        if position is None:
            self._emit_plain_open_(action, direction, volume, sl_price, tp_price); return
        if position.Direction == direction:
            self._emit_increase_(action, position, direction, volume, sl_price, tp_price); return
        if volume < position.Volume - EPSILON:
            self._emit_reduce_(position, volume); return
        closed = UpdateID.ClosedBuyPosition if position.Direction == Direction.Buy else UpdateID.ClosedSellPosition
        remainder = volume - position.Volume
        self._emit_close_(position, self._tick_, closed)
        if remainder > EPSILON:
            self._emit_plain_open_(action, direction, remainder, sl_price, tp_price)

    def _emit_plain_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction, volume: float, sl_price, tp_price) -> None:
        margin = self._margin_(volume, self._tick_)
        if not self._affords_(direction, margin): self._deny_(action, "NoMoney"); return
        position = self._build_position_(direction, action.PositionType, volume, self._tick_, sl_price, tp_price)
        self._positions_[position.UID] = position
        if getattr(action, "Trailing", False) and position.StopLossPrice is not None:
            ask, bid = self._ask_bid_(self._tick_)
            self._trailing_[position.UID] = self._round_(abs((bid if direction == Direction.Buy else ask) - position.StopLossPrice.Price))
        self._hold_(direction)
        self._arm_version_ += 1
        update_id = UpdateID.OpenedBuyPosition if direction == Direction.Buy else UpdateID.OpenedSellPosition
        self._enqueue_(update_id, self._bar_, position)

    def _emit_open_(self, action: Union[OpenBuyPositionActionAPI, OpenSellPositionActionAPI], direction: Direction) -> None:
        volume = action.Volume
        if not self._valid_volume_(volume): self._deny_(action, "BadVolume"); return
        ask, bid = self._ask_bid_(self._tick_)
        entry = ask if direction == Direction.Buy else bid
        sign = 1.0 if direction == Direction.Buy else -1.0
        sl_price = self._round_(entry - sign * self._span_pips_(action.StopLoss)) if action.StopLoss else None
        tp_price = self._round_(entry + sign * self._span_pips_(action.TakeProfit)) if action.TakeProfit else None
        if self._netting_: self._emit_net_open_(action, direction, volume, sl_price, tp_price)
        else: self._emit_plain_open_(action, direction, volume, sl_price, tp_price)

    def _emit_close_(self, position: PositionAPI, tick: TickAPI, update_id: UpdateID) -> None:
        trade = self._build_trade_(position, position.Volume, tick, self._exit_price_(position, tick))
        del self._positions_[position.UID]
        self._lots_.pop(position.UID, None)
        self._trailing_.pop(position.UID, None)
        self._priced_.pop(position.UID, None)
        self._hold_(position.Direction)
        self._arm_version_ += 1
        self._enqueue_(update_id, position, trade, self._bar_)

    def _emit_target_volume_(self, action: ActionAPI, direction: Direction, intent: int) -> None:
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
        position = self._positions_.get(position_id)
        if position is None: self._log_.error(lambda: f"Action Modify {label}: Failed · Due to Position not found"); return
        setattr(position, field, level)
        if field == "StopLossPrice" and position_id in self._trailing_:
            ask, bid = self._ask_bid_(self._tick_)
            if level is None: self._trailing_.pop(position_id)
            else: self._trailing_[position_id] = self._round_(abs((bid if position.Direction == Direction.Buy else ask) - level))
        self._arm_version_ += 1
        self._enqueue_(update_id, self._bar_, position)

    def _trail_(self, ask: float, bid: float) -> Iterator:
        for uid, distance in list(self._trailing_.items()):
            position = self._positions_.get(uid)
            if position is None or position.StopLossPrice is None: continue
            buy = position.Direction == Direction.Buy
            level = self._round_(bid - distance if buy else ask + distance)
            if (level <= position.StopLossPrice.Price + EPSILON) if buy else (level >= position.StopLossPrice.Price - EPSILON): continue
            position.StopLossPrice = level
            self._arm_version_ += 1
            self._enqueue_(UpdateID.ModifiedBuyPositionStopLoss if buy else UpdateID.ModifiedSellPositionStopLoss, self._bar_, position)
            yield

    @staticmethod
    def _order_kind_(action_id: ActionID) -> tuple[Direction, OrderType]:
        name = action_id.name
        kind = OrderType.StopLimit if "StopLimit" in name else OrderType.Limit if "Limit" in name else OrderType.Stop
        return (Direction.Buy if "Buy" in name else Direction.Sell), kind

    @staticmethod
    def _order_update_(verb: str, order: OrderAPI, field: str = "") -> UpdateID:
        return UpdateID[f"{verb}{order.Direction.name}{order.OrderType.name}Order{field}"]

    def _valid_volume_(self, volume: float) -> bool:
        steps = volume / self._contract_.VolumeStep
        return self._contract_.VolumeMin <= volume <= self._contract_.VolumeMax and equals(steps, round(steps))

    def _level_(self, price: Union[float, None]) -> Union[float, None]:
        return None if price is None else self._round_(price)

    @staticmethod
    def _target_(order: OrderAPI) -> float:
        return order.LimitPrice.Price if order.OrderType == OrderType.Limit else order.StopPrice.Price

    def _shift_(self, order: OrderAPI, price: float) -> None:
        delta = price - self._target_(order)
        if order.OrderType == OrderType.StopLimit: order.LimitPrice = self._level_(order.LimitPrice.Price + delta)
        if order.StopLossPrice is not None: order.StopLossPrice = self._level_(order.StopLossPrice.Price + delta)
        if order.TakeProfitPrice is not None: order.TakeProfitPrice = self._level_(order.TakeProfitPrice.Price + delta)
        self._relative_[order.UID] = {"StopLoss", "TakeProfit"}

    def _affordable_(self, direction: Direction, volume: float) -> bool:
        position = self._net_position_() if self._netting_ else None
        if position is None: return self._affords_(direction, self._margin_(volume, self._tick_))
        if position.Direction == direction: return self._affords_(direction, self._margin_(position.Volume + volume, self._tick_), position)
        remainder = volume - position.Volume
        return remainder <= EPSILON or self._affords_(direction, self._margin_(remainder, self._tick_), position)

    def _emit_order_(self, action: ActionAPI) -> None:
        if not self._valid_volume_(action.Volume): self._deny_(action, "BadVolume"); return
        direction, kind = self._order_kind_(action.ActionID)
        stamp = self._tick_.Timestamp.DateTime
        expiry = getattr(action, "Expiry", None)
        order = OrderAPI(UID=next(self._oids_), Account=self.account, Security=self._security_, Direction=direction, OrderType=kind, OrderStatus=OrderStatus.Accepted, TimeInForce=TimeInForce.GoodTillDate if expiry else TimeInForce.GoodTillCancel, ExpirationTimestamp=expiry, Volume=action.Volume, ExecutedVolume=0.0,
                         LimitPrice=self._level_(getattr(action, "LimitPrice", None)), StopPrice=self._level_(getattr(action, "StopPrice", None)), StopLossPrice=self._level_(action.StopLoss), TakeProfitPrice=self._level_(action.TakeProfit),
                         EntryTimestamp=stamp, LastUpdateTimestamp=stamp, Label=self.__class__.__name__)
        self._orders_[order.UID] = order
        self._arm_version_ += 1
        self._enqueue_(self._order_update_("Opened", order), self._bar_, order)

    def _emit_amend_(self, action: ActionAPI, field: str) -> None:
        order = self._orders_.get(action.OrderID)
        if order is None: self._log_.error(lambda: f"Action Modify Order {field}: Failed · Due to Order not found"); return
        match field:
            case "Volume":
                if not self._valid_volume_(action.Volume): self._deny_(action, "BadVolume"); return
                order.Volume = action.Volume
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
        order = self._orders_.pop(action.OrderID, None)
        if order is None: self._log_.error(lambda: "Action Cancel Order: Failed · Due to Order not found"); return
        self._relative_.pop(order.UID, None)
        order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Cancelled, self._tick_.Timestamp.DateTime
        self._arm_version_ += 1
        self._enqueue_(self._order_update_("Closed", order), self._bar_, order)

    def _expiry_(self) -> Union[int, None]:
        return min((datetime_to_epoch(order.ExpirationTimestamp.DateTime) for order in self._orders_.values() if order.ExpirationTimestamp is not None), default=None)

    def _expire_(self, order: OrderAPI, timestamp: Union[int, datetime]) -> None:
        del self._orders_[order.UID]
        self._relative_.pop(order.UID, None)
        self._arm_version_ += 1
        order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Expired, self._datetime_(timestamp)
        self._enqueue_(self._order_update_("Expired", order), self._bar_, order)

    @staticmethod
    def _triggered_(order: OrderAPI, ask: float, bid: float) -> bool:
        buy = order.Direction == Direction.Buy
        if order.OrderType == OrderType.Limit: return ask <= order.LimitPrice.Price if buy else bid >= order.LimitPrice.Price
        return ask >= order.StopPrice.Price if buy else bid <= order.StopPrice.Price

    def _fill_order_(self, order: OrderAPI, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float, ask: float, bid: float) -> None:
        buy = order.Direction == Direction.Buy
        self._tick_ = self._synth_tick_(timestamp, ask, bid, raw_ask, raw_bid)
        del self._orders_[order.UID]
        relative = self._relative_.pop(order.UID, set())
        self._arm_version_ += 1
        stamp, fill = self._tick_.Timestamp.DateTime, ask if buy else bid
        if order.OrderType == OrderType.StopLimit and (ask > order.LimitPrice.Price if buy else bid < order.LimitPrice.Price):
            order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Cancelled, stamp
            self._enqueue_(self._order_update_("Closed", order), self._bar_, order)
            return
        if not self._affordable_(order.Direction, order.Volume):
            self._log_.debug(lambda: f"Margin Operation: Refused (Order {order.UID} · NoMoney) · Free {self.ledger.Equity - (self.account.MarginUsed or 0.0):.2f}")
            order.OrderStatus, order.LastUpdateTimestamp = OrderStatus.Rejected, stamp
            self._enqueue_(self._order_update_("Closed", order), self._bar_, order)
            return
        order.OrderStatus, order.ExecutedVolume, order.ExecutionPrice, order.LastUpdateTimestamp = OrderStatus.Filled, order.Volume, fill, stamp
        self._enqueue_(self._order_update_("Filled", order), self._bar_, order)
        opening = (OpenBuyPositionActionAPI if buy else OpenSellPositionActionAPI)(PositionType=PositionType.Normal, Volume=order.Volume, StopLoss=None, TakeProfit=None)
        stop, target, shift = self._stored_(order.StopLossPrice), self._stored_(order.TakeProfitPrice), fill - self._target_(order)
        if stop is not None and "StopLoss" in relative: stop = self._level_(stop + shift)
        if target is not None and "TakeProfit" in relative: target = self._level_(target + shift)
        if self._netting_: self._emit_net_open_(opening, order.Direction, order.Volume, stop, target)
        else: self._emit_plain_open_(opening, order.Direction, order.Volume, stop, target)

    def send_action(self, action: ActionAPI) -> None:
        if self._executors_ and action.ActionID not in (ActionID.Complete, ActionID.Init, ActionID.Execution, ActionID.Shutdown):
            executor = self._executors_[self._lane_at_(action.Security).Index]
            if executor._lane_ != self._running_:
                now = datetime_to_epoch(self._executors_[self._running_]._tick_.Timestamp.DateTime)
                executor._catch_up_(now)
                self._resend_[executor._lane_] = now
            executor.send_action(action)
            return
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
            case ActionID.OpenBuyLimitOrder | ActionID.OpenSellLimitOrder | ActionID.OpenBuyStopOrder | ActionID.OpenSellStopOrder | ActionID.OpenBuyStopLimitOrder | ActionID.OpenSellStopLimitOrder: self._touch_(); self._emit_order_(action)
            case ActionID.ModifyBuyLimitOrderVolume | ActionID.ModifySellLimitOrderVolume | ActionID.ModifyBuyStopOrderVolume | ActionID.ModifySellStopOrderVolume | ActionID.ModifyBuyStopLimitOrderVolume | ActionID.ModifySellStopLimitOrderVolume: self._emit_amend_(action, "Volume")
            case ActionID.ModifyBuyStopOrderStopPrice | ActionID.ModifySellStopOrderStopPrice | ActionID.ModifyBuyStopLimitOrderStopPrice | ActionID.ModifySellStopLimitOrderStopPrice: self._emit_amend_(action, "StopPrice")
            case ActionID.ModifyBuyLimitOrderLimitPrice | ActionID.ModifySellLimitOrderLimitPrice | ActionID.ModifyBuyStopLimitOrderLimitPrice | ActionID.ModifySellStopLimitOrderLimitPrice: self._emit_amend_(action, "LimitPrice")
            case ActionID.ModifyBuyLimitOrderStopLoss | ActionID.ModifySellLimitOrderStopLoss | ActionID.ModifyBuyStopOrderStopLoss | ActionID.ModifySellStopOrderStopLoss | ActionID.ModifyBuyStopLimitOrderStopLoss | ActionID.ModifySellStopLimitOrderStopLoss: self._emit_amend_(action, "StopLoss")
            case ActionID.ModifyBuyLimitOrderTakeProfit | ActionID.ModifySellLimitOrderTakeProfit | ActionID.ModifyBuyStopOrderTakeProfit | ActionID.ModifySellStopOrderTakeProfit | ActionID.ModifyBuyStopLimitOrderTakeProfit | ActionID.ModifySellStopLimitOrderTakeProfit: self._emit_amend_(action, "TakeProfit")
            case ActionID.CloseBuyLimitOrder | ActionID.CloseSellLimitOrder | ActionID.CloseBuyStopOrder | ActionID.CloseSellStopOrder | ActionID.CloseBuyStopLimitOrder | ActionID.CloseSellStopLimitOrder: self._emit_cancel_(action)
            case ActionID.ModifyBuyLimitOrderExpiry | ActionID.ModifySellLimitOrderExpiry | ActionID.ModifyBuyStopOrderExpiry | ActionID.ModifySellStopOrderExpiry | ActionID.ModifyBuyStopLimitOrderExpiry | ActionID.ModifySellStopLimitOrderExpiry: self._emit_amend_(action, "Expiry")

    @staticmethod
    def _intrabar_(bar: BarAPI) -> list[TickAPI]:
        ticks = {tick.Timestamp.DateTime: tick for tick in (bar.OpenPoint.BidTick, bar.HighPoint.AskTick, bar.HighPoint.BidTick, bar.LowPoint.AskTick, bar.LowPoint.BidTick, bar.ClosePoint.BidTick)}
        return [ticks[stamp] for stamp in sorted(ticks)]

    @staticmethod
    def _stop_level_(position: PositionAPI, ask: float, bid: float) -> tuple[Union[float, None], Union[UpdateID, None]]:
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
        if update_id in (UpdateID.StopLossBuyPosition, UpdateID.StopLossSellPosition) or self._walks_ticks_():
            fill_ask, fill_bid = ask, bid
        elif position.Direction == Direction.Buy:
            fill_ask, fill_bid = level + spread, level
        else:
            fill_ask, fill_bid = level, level - spread
        fill = self._synth_tick_(timestamp, fill_ask, fill_bid, raw_ask, raw_bid)
        self._tick_ = fill
        self._emit_close_(position, fill, update_id)

    @staticmethod
    def _epoch_(timestamp: Union[int, datetime]) -> int:
        return timestamp if isinstance(timestamp, int) else datetime_to_epoch(timestamp)

    @staticmethod
    def _datetime_(timestamp: Union[int, datetime]) -> datetime:
        return epoch_to_datetime(timestamp) if isinstance(timestamp, int) else timestamp

    def _conversion_at_(self, timestamp: Union[int, datetime]) -> tuple:
        stamps, (base, quote) = np.array([self._epoch_(timestamp)], dtype=np.int64), self._dataset_.Conversions[:2]
        return tuple(None if math.isnan(rate[0]) else float(rate[0]) for rate in (*TapeAPI.rates(stamps, base), *TapeAPI.rates(stamps, quote)))

    def _rates_(self, stamps: np.ndarray, asks: np.ndarray, bids: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        ones = np.ones(stamps.size)
        if self._needs_conversion_: return (*TapeAPI.rates(stamps, self._dataset_.Conversions[0]), *TapeAPI.rates(stamps, self._dataset_.Conversions[1]))
        if self._account_asset_ == self._quote_asset_: return asks, bids, ones, ones
        if self._account_asset_ == self._base_asset_: return ones, ones, 1.0 / bids, 1.0 / asks
        return ones, ones, ones, ones

    def _tick_conversions_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float) -> tuple:
        if self._needs_conversion_: return self._conversion_at_(timestamp)
        if self._account_asset_ == self._quote_asset_: return raw_ask, raw_bid, 1.0, 1.0
        if self._account_asset_ == self._base_asset_: return 1.0, 1.0, 1.0 / raw_bid, 1.0 / raw_ask
        return 1.0, 1.0, 1.0, 1.0

    def _synth_tick_(self, timestamp: Union[int, datetime], ask: float, bid: float, raw_ask: float, raw_bid: float) -> TickAPI:
        ask_base, bid_base, ask_quote, bid_quote = self._tick_conversions_(timestamp, raw_ask, raw_bid)
        return TickAPI(Security=self._security_, Timestamp=self._datetime_(timestamp), Ask=ask, Bid=bid, AskBaseConversion=ask_base, BidBaseConversion=bid_base, AskQuoteConversion=ask_quote, BidQuoteConversion=bid_quote, Volume=1.0)

    def _span_(self, bar: BarAPI) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self._walks_ticks_() or self._finer_():
            source = self._dataset_.Ticks if self._walks_ticks_() else self._dataset_.Points
            start, stop = self._bounds_(source.Stamps, bar.OpenPoint.BidTick.Timestamp.DateTime, bar.ClosePoint.BidTick.Timestamp.DateTime)
            return source.Stamps[start:stop], source.Asks[start:stop], source.Bids[start:stop]
        ticks = self._intrabar_(bar)
        return np.array([datetime_to_epoch(tick.Timestamp.DateTime) for tick in ticks], dtype=np.int64), np.array([tick.Ask.Price for tick in ticks]), np.array([tick.Bid.Price for tick in ticks])

    def _segment_(self, bar: BarAPI, first: int, last: int) -> Union[BarAPI, None]:
        stamps, asks, bids = self._span_(bar)
        low, high = int(np.searchsorted(stamps, first, side="left")), int(np.searchsorted(stamps, last, side="right"))
        if high <= low: return None
        extremes = (bar.HighPoint.AskTick, bar.HighPoint.BidTick, bar.LowPoint.AskTick, bar.LowPoint.BidTick)
        covered = all(first <= datetime_to_epoch(tick.Timestamp.DateTime) <= last for tick in extremes)
        if self._positions_ and not covered:
            longs, shorts = any(position.Direction == Direction.Buy for position in self._positions_.values()), any(position.Direction == Direction.Sell for position in self._positions_.values())
            ask_high, ask_low = (low + int(np.argmax(asks[low:high])), low + int(np.argmin(asks[low:high]))) if shorts else (low, low)
            bid_high, bid_low = (low + int(np.argmax(bids[low:high])), low + int(np.argmin(bids[low:high]))) if longs else (low, low)
            points = (low, ask_high, bid_high, ask_low, bid_low, high - 1)
        else: points = (low, low, low, low, low, high - 1)
        index = np.unique(points)
        rates = [[None if rate != rate else float(rate) for rate in column] for column in self._rates_(stamps[index], asks[index], bids[index])]
        ticks = {int(at): TickAPI(Security=self._security_, Timestamp=epoch_to_datetime(int(stamps[at])), Ask=float(asks[at]), Bid=float(bids[at]), AskBaseConversion=rates[0][k], BidBaseConversion=rates[1][k], AskQuoteConversion=rates[2][k], BidQuoteConversion=rates[3][k], Volume=1.0) for k, at in enumerate(index)}
        opened, high_ask, high_bid, low_ask, low_bid, closed = (ticks[point] for point in points)
        if self._positions_ and covered: high_ask, high_bid, low_ask, low_bid = extremes
        return BarAPI(Security=self._security_, Timeframe=self._timeframe_, Timestamp=bar.Timestamp.DateTime, GapPoint=bar.GapPoint, OpenPoint=PointAPI(AskTick=opened, MidTick=opened, BidTick=opened),
                      HighPoint=PointAPI(AskTick=high_ask, BidTick=high_bid), LowPoint=PointAPI(AskTick=low_ask, BidTick=low_bid), ClosePoint=PointAPI(AskTick=closed, MidTick=closed, BidTick=closed), Volume=float(high - low))

    def _cut_(self, stamp: int) -> None:
        self._roll_through_(self._walked_, stamp)
        if self._segmented_ and self._mark_ == stamp: return
        segment = self._segment_(self._walked_, self._mark_, stamp)
        if segment is not None:
            self.book.update_data(segment)
            self._bar_ = segment
        self._mark_, self._segmented_ = stamp, True

    def _touch_(self) -> None:
        stamp = datetime_to_epoch(self._tick_.Timestamp.DateTime)
        if self._walking_: self._cut_(stamp)
        else: self._accrue_(stamp)

    def _walk_(self, timestamp: Union[int, datetime], raw_ask: float, raw_bid: float) -> Iterator:
        ask, bid = self._effective_ask_bid_(raw_ask, raw_bid)
        spread = (raw_ask - raw_bid) if self._spread_type_ == SpreadType.Accurate else self._spread_value_amount_(raw_ask, raw_bid)
        stamp = self._epoch_(timestamp)
        if self._trailing_: yield from self._trail_(ask, bid)
        for position in list(self._positions_.values()):
            if position.UID not in self._positions_: continue
            level, update_id = self._stop_level_(position, ask, bid)
            if level is not None:
                self._cut_(stamp)
                self._fill_stop_(position, timestamp, level, raw_ask, raw_bid, ask, bid, spread, update_id)
                yield
        for order in list(self._orders_.values()):
            if order.UID not in self._orders_: continue
            if order.ExpirationTimestamp is not None and stamp >= datetime_to_epoch(order.ExpirationTimestamp.DateTime):
                self._cut_(stamp)
                self._expire_(order, timestamp)
                yield
                continue
            if not self._triggered_(order, ask, bid): continue
            self._cut_(stamp)
            self._fill_order_(order, timestamp, raw_ask, raw_bid, ask, bid)
            yield
        if self._positions_ and self._armed_: yield from self._alarm_(timestamp, raw_ask, raw_bid, ask, bid)
        if self._positions_ and self._account_stop_out_: yield from self._liquidate_(timestamp, raw_ask, raw_bid, ask, bid)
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

    @classmethod
    def _bounds_(cls, array: np.ndarray, open_ts: Union[int, datetime], close_ts: Union[int, datetime]) -> tuple[int, int]:
        if array.size == 0: return 0, 0
        return int(np.searchsorted(array, cls._epoch_(open_ts), side="left")), int(np.searchsorted(array, cls._epoch_(close_ts), side="right"))

    def _effective_bounds_(self, raw_ask: Union[float, np.ndarray], raw_bid: Union[float, np.ndarray]) -> tuple:
        match self._spread_type_:
            case SpreadType.Points:
                ask = raw_bid + (self._spread_value_ or 0.0) * self._contract_.PointSize
                return raw_bid, ask, ask
            case SpreadType.Percentage:
                ask = raw_bid + (self._spread_value_ or 0.0) / 100.0 * raw_bid
                return raw_bid, ask, ask
            case SpreadType.Random:
                return raw_bid, raw_bid, raw_bid + (self._spread_value_ or 0.0) * self._contract_.PointSize
            case SpreadType.Markup:
                ask = raw_ask + (self._spread_value_ or 0.0) * self._contract_.PointSize
                return raw_bid, ask, ask
            case SpreadType.Off:
                return raw_bid, raw_bid, raw_bid
            case _:
                return raw_bid, raw_ask, raw_ask

    def _reachable_(self, bid_low: Union[float, np.ndarray], bid_high: Union[float, np.ndarray], ask_low: Union[float, np.ndarray], ask_high: Union[float, np.ndarray]) -> Union[bool, np.ndarray]:
        pad, reach = 10.0 ** -self._digits_, False
        if self._ask_above_ is not None: reach = reach | (ask_high >= self._ask_above_ - pad)
        if self._ask_below_ is not None: reach = reach | (ask_low <= self._ask_below_ + pad)
        if self._bid_above_ is not None: reach = reach | (bid_high >= self._bid_above_ - pad)
        if self._bid_below_ is not None: reach = reach | (bid_low <= self._bid_below_ + pad)
        for order in self._orders_.values():
            buy, limit = order.Direction == Direction.Buy, order.OrderType == OrderType.Limit
            level = order.LimitPrice.Price if limit else order.StopPrice.Price
            if limit: reach = reach | ((ask_low <= level + pad) if buy else (bid_high >= level - pad))
            else: reach = reach | ((ask_high >= level - pad) if buy else (bid_low <= level + pad))
        for uid, distance in self._trailing_.items():
            position = self._positions_.get(uid)
            if position is None or position.StopLossPrice is None: continue
            if position.Direction == Direction.Buy: reach = reach | (bid_high >= position.StopLossPrice.Price + distance + pad / 2)
            else: reach = reach | (ask_low <= position.StopLossPrice.Price - distance - pad / 2)
        exposure = self._exposure_()
        if exposure is not None:
            base, longs, shorts, floor = exposure
            reach = reach | (base + longs * bid_low - shorts * ask_high <= floor)
        for position in self._positions_.values():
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
        bid_low, ask_low, _ = self._effective_bounds_(bar.LowPoint.AskTick.Ask.Price, bar.LowPoint.BidTick.Bid.Price)
        bid_high, _, ask_high = self._effective_bounds_(bar.HighPoint.AskTick.Ask.Price, bar.HighPoint.BidTick.Bid.Price)
        expiry = self._expiry_()
        return bool(self._reachable_(bid_low, bid_high, ask_low, ask_high)) or (expiry is not None and expiry <= datetime_to_epoch(bar.ClosePoint.BidTick.Timestamp.DateTime))

    def _stream_(self, ticks: TapeAPI, bar: BarAPI, paced: bool = False, since: Union[int, None] = None) -> Iterator[Union[int, tuple[int, float, float]]]:
        start, stop = self._bounds_(ticks.Stamps, bar.OpenPoint.BidTick.Timestamp.DateTime, bar.ClosePoint.BidTick.Timestamp.DateTime)
        if since is not None: start = max(start, int(np.searchsorted(ticks.Stamps, since, side="right")))
        if stop <= start: return
        times, asks, bids = ticks.Stamps[start:stop], ticks.Asks[start:stop], ticks.Bids[start:stop]
        bid, ask_low, ask_high = self._effective_bounds_(asks, bids)
        size, cursor, version, candidates, pointer = stop - start, 0, None, None, 0
        while cursor < size:
            if version != self._arm_version_:
                version = self._arm_version_
                candidates, expiry = np.flatnonzero(self._reachable_(bid, bid, ask_low, ask_high)), self._expiry_()
                if expiry is not None: candidates = np.union1d(candidates, np.flatnonzero(times >= expiry)[:1])
                pointer = int(np.searchsorted(candidates, cursor, side="left"))
            if pointer >= candidates.size: return
            index = int(candidates[pointer])
            if paced:
                received = yield int(times[index])
                if received is not None:
                    cursor, version = max(cursor, int(np.searchsorted(times, received, side="right"))), None
                    continue
                if version != self._arm_version_: continue
            pointer += 1
            yield int(times[index]), float(asks[index]), float(bids[index])
            cursor = index + 1

    @staticmethod
    def _points_(tape: TapeAPI, bars: pl.DataFrame) -> TapeAPI:
        rows = np.sort(np.column_stack((bars["Open"].to_numpy(), bars["HighAsk"].to_numpy(), bars["HighBid"].to_numpy(), bars["LowAsk"].to_numpy(), bars["LowBid"].to_numpy(), bars["Close"].to_numpy())), axis=1)
        distinct = np.ones(rows.shape, dtype=bool)
        distinct[:, 1:] = rows[:, 1:] != rows[:, :-1]
        index = rows[distinct]
        return TapeAPI(Security=tape.Security, Stamps=tape.Stamps[index], Asks=tape.Asks[index], Bids=tape.Bids[index], Volumes=tape.Volumes[index])

    def _intrabar_source_(self, bar: BarAPI, paced: bool = False, since: Union[int, None] = None) -> Iterator[Union[int, tuple[Union[int, datetime], float, float]]]:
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
            for t in self._intrabar_(bar):
                stamp = datetime_to_epoch(t.Timestamp.DateTime)
                while paced and (since is None or stamp > since):
                    received = yield stamp
                    if received is None: break
                    since = received
                if since is not None and stamp <= since: continue
                yield t.Timestamp.DateTime, t.Ask.Price, t.Bid.Price

    @staticmethod
    def _advance_(source: Iterator, received: Union[int, None] = None) -> Union[int, tuple, None]:
        try: return source.send(received) if received is not None else next(source)
        except StopIteration: return None

    def _paced_walk_(self, bar: BarAPI, since: Union[int, None] = None) -> Iterator:
        source = self._intrabar_source_(bar, True, since)
        item = self._advance_(source)
        while item is not None:
            if type(item) is int: item = self._advance_(source, (yield item))
            else:
                for _ in self._walk_(*item): yield
                item = self._advance_(source)

    def _rewalk_(self, since: int, close: int) -> Iterator:
        self._walking_ = True
        yield from self._paced_walk_(self._walked_, since)
        self._walking_ = False
        return (yield close)

    def _catch_up_(self, stamp: int) -> None:
        stamps, asks, bids = self._span_(self._walked_)
        index = int(np.searchsorted(stamps, stamp, side="left")) - 1
        if index < 0 or stamp <= datetime_to_epoch(self._tick_.Timestamp.DateTime): return
        raw_ask, raw_bid = float(asks[index]), float(bids[index])
        ask, bid = self._effective_ask_bid_(raw_ask, raw_bid)
        self._tick_ = self._synth_tick_(stamp, ask, bid, raw_ask, raw_bid)
        self._cut_(stamp)

    def _generate_(self) -> Iterator:
        self._enqueue_(UpdateID.Account, self.account)
        yield
        self._enqueue_(UpdateID.Security, self.security)
        yield
        self._enqueue_(UpdateID.Execution)
        yield
        tracker = ProgressAPI(len(self._dataset_.ExecutionBars), label=self._identity_(), unit="bars")
        yield from self._traverse_(tracker, False)
        tracker.close()

    def _traverse_(self, tracker: ProgressAPI, paced: bool) -> Iterator[Union[int, None]]:
        bars = self._dataset_.ExecutionBars
        total = len(bars)
        clock, closing = [name for name, timeframe in self._timeframes_.items() if timeframe.UID == self._timeframe_.UID], self._closing_()
        if total: self._walked_, self._mark_ = bars[0], datetime_to_epoch(bars[0].OpenPoint.BidTick.Timestamp.DateTime)
        for index, bar in enumerate(bars):
            tick = bars[index + 1].OpenPoint.BidTick if index + 1 < total else bar.ClosePoint.BidTick
            if paced:
                announced = datetime_to_epoch(tick.Timestamp.DateTime)
                received = yield announced
                while received is not None: received = yield from self._rewalk_(received, announced)
            tracker.advance()
            close = datetime_to_epoch(bar.ClosePoint.BidTick.Timestamp.DateTime)
            self._roll_through_(bar, close)
            if self._segmented_:
                segment = self._segment_(bar, self._mark_, close) if self._positions_ else None
                if segment is not None: self.book.update_data(segment)
                self._segmented_ = False
            self._bar_ = bar
            self._tick_ = tick
            if self._margin_calls_: self._rearm_()
            self._enqueue_closes_([(name, bar) for name in clock] + closing.get(index, []) if index + 1 < total else [])
            yield
            if index + 1 >= total: continue
            nbar = bars[index + 1]
            self._walked_ = nbar
            self._mark_, self._walking_ = datetime_to_epoch(nbar.OpenPoint.BidTick.Timestamp.DateTime), True
            if paced: yield from self._paced_walk_(nbar)
            else:
                for timestamp, raw_ask, raw_bid in self._intrabar_source_(nbar):
                    for _ in self._walk_(timestamp, raw_ask, raw_bid): yield
            self._walking_ = False

    def _merge_(self) -> Iterator:
        self._enqueue_(UpdateID.Account, self.account)
        yield
        for executor in self._executors_:
            executor._enqueue_(UpdateID.Security, executor.security)
            yield
        self._enqueue_(UpdateID.Execution)
        yield
        tracker = ProgressAPI(sum(len(executor._dataset_.ExecutionBars) for executor in self._executors_), label=self._identity_(), unit="bars")
        feeds = [executor._traverse_(tracker, True) for executor in self._executors_]
        times = [next(feed, None) for feed in feeds]
        while True:
            lane = min((index for index, time in enumerate(times) if time is not None), key=times.__getitem__, default=None)
            if lane is None: break
            times[lane], self._running_ = None, lane
            for value in feeds[lane]:
                if value is None:
                    yield
                    for other, stamp in list(self._resend_.items()): times[other] = self._advance_(feeds[other], stamp)
                    self._resend_.clear()
                else:
                    times[lane] = value
                    break
        tracker.close()

    def _settle_(self) -> None:
        if self._executors_:
            for executor in self._executors_: executor._settle_()
            self.ledger.settle()
            return
        if self._dataset_.ExecutionBars: self.book.update_data(self._dataset_.ExecutionBars[-1])
        self._accrue_(datetime_to_epoch(self._stop_))
        if not self._positions_ or self._tick_ is None: return
        for position in self._positions_.values(): self.book.charge(position, commission=self._fee_(position.Volume, self._tick_))
        self.book.settle()

    def receive_update_id(self) -> UpdateID:
        if not self._uid_queue_:
            try: next(self._feed_)
            except StopIteration: return UpdateID.Shutdown
        return self._uid_queue_.popleft() if self._uid_queue_ else UpdateID.Shutdown

    def _receive_update_lane_(self) -> int:
        return self._arg_queue_.popleft()

    def _receive_update_market_bar_(self) -> tuple[str, BarAPI]:
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def _receive_update_init_(self, offset: int = 1) -> InitUpdateAPI:
        return InitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ProcessID=0)

    def receive_update_account(self, offset: int = 1) -> AccountAPI:
        return self._arg_queue_.popleft()

    def receive_update_security(self, offset: int = 1) -> SecurityAPI:
        return self._arg_queue_.popleft()

    def receive_update_tick(self, offset: int = 1) -> TickAPI:
        return self._arg_queue_.popleft()

    def receive_update_bar(self, offset: int = 1) -> BarAPI:
        return self._arg_queue_.popleft()

    def receive_update_order(self, offset: int = 1) -> Any:
        return self._arg_queue_.popleft()

    def receive_update_position(self, offset: int = 1) -> PositionAPI:
        return self._arg_queue_.popleft()

    def receive_update_trade(self, offset: int = 1) -> TradeAPI:
        return self._arg_queue_.popleft()

    def receive_update_position_trade(self, offset: int = 1) -> tuple[PositionAPI, TradeAPI]:
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def receive_update_denied(self, offset: int = 1) -> tuple[ActionID, str]:
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def receive_update_exception(self, offset: int = 1) -> str:
        return ""

    def receive_update_margin_call(self, offset: int = 1) -> tuple[float, float]:
        return self._arg_queue_.popleft(), self._arg_queue_.popleft()

    def system_management(self) -> MachineAPI:
        system_engine = MachineAPI(Name="System Management", Events=len(UpdateID))

        initialization = system_engine.state(name="Initialization")
        execution = system_engine.state(name="Execution")
        termination = system_engine.state(name="Termination", end=True)

        def execute(update: CompleteUpdateAPI):
            for executor in reversed(self._executors_ or [self]):
                self._enter_(executor._lane_)
                warmup = executor._dataset_.WarmupBars
                self._log_.debug(lambda warmup=warmup: f"Phase Warmup: Completed · {warmup.height if warmup is not None else 0} Bars{self._lane_note_()}")
                contexts = {name: context.Warmup for name, context in (executor._dataset_.Contexts or {}).items()}
                self._initialize_({**{name: warmup for name, timeframe in self._timeframes_.items() if timeframe.UID == self._timeframe_.UID}, **contexts})
            self._transition_(self._initialization_timer_, "Initialization", self._execution_timer_)

        def advance(update: BarUpdateAPI):
            executor = self._executors_[self._lane_] if self._executors_ else self
            if executor._dataset_.IndicatorResults is None:
                name = update.Market.Name
                context = executor._dataset_.Contexts.get(name) if executor._dataset_.Contexts else None
                rows = context.Rows if context is not None else executor._dataset_.ExecutionRows
                index = executor._advances_.get(name, 0)
                if rows is not None:
                    update.Market.update_data(rows.slice(index, 1))
                else:
                    update.Market.update_data(update.Bar)
                executor._advances_[name] = index + 1

        def report(update: CompleteUpdateAPI):
            self._settle_()
            self._transition_(self._execution_timer_, "Execution", self._finalization_timer_)
            if self._auto_: self._log_.debug(lambda: f"Phase Resolution: Completed · Auto · {sum(executor._descended_ for executor in self._executors_ or [self])} Descended · {sum(executor._skipped_ for executor in self._executors_ or [self])} Skipped")
            self._report_(self.ledger if self._executors_ else update.Book, self.account, self._start_.date(), self._stop_.date())

        initialization.on(event=UpdateID.Execution, action=execute, to=execution, reason="Market Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.BarClosed, action=advance)
        execution.on(event=UpdateID.Shutdown, action=report, to=termination, reason="Safely Terminated")

        return system_engine

    @timer
    def run(self) -> None:
        self.deploy()

__all__ = ["DatasetAPI", "BacktestingAPI"]