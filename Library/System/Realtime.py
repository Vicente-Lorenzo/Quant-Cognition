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
from Library.Protocol.Action import ActionAPI, ActionID, Stream, InitActionAPI, ExecutionActionAPI, ShutdownActionAPI, SubscribeActionAPI, UnsubscribeActionAPI
from Library.Protocol.Binary import BinaryAPI
from Library.Protocol.Transport import TransportAPI, PeerExit
from Library.Protocol.Update import UpdateID, CompleteUpdateAPI, InitUpdateAPI, BarUpdateAPI
from Library.Recovery import BrokerAPI, CatchUp, ReconcileAPI, SnapshotAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Guard import GuardAPI
from Library.System.Lane import LaneAPI
from Library.System.System import SystemAPI, SystemType
from Library.Universe.Contract import ContractAPI, CommissionMode, SwapMode, TradingMode
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import epoch_to_datetime, timestamp_to_datetime, utc_now, Weekday
from Library.Utility.File import PruneAPI
from Library.Utility.Profiler import timer
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter
    from Library.Strategy.Strategy import StrategyAPI
    from Library.Universe.Timeframe import TimeframeAPI

@dataclass(slots=True)
class WarmupAPI:

    Bars: list = field(default_factory=list)
    Window: Union[int, None] = None
    Frame: Union[pl.DataFrame, None] = None
    Database: int = 0
    Stamps: list = field(default_factory=list)
    Ready: bool = False
    Frames: dict = field(default_factory=dict)
    Buffers: dict = field(default_factory=dict)
    Behind: int = 0

class RealtimeAPI(SystemAPI):

    _MARKET_CLOSURE_ = timedelta(days=4)
    _CONNECTOR_ = "Connector"

    _DIRECTION_ = {0: Direction.Buy, 1: Direction.Sell}
    _ORDER_TYPE_ = {0: OrderType.Limit, 1: OrderType.Stop, 2: OrderType.StopLimit}
    _WEEKDAY_ = {0: Weekday.Sunday, 1: Weekday.Monday, 2: Weekday.Tuesday, 3: Weekday.Wednesday, 4: Weekday.Thursday, 5: Weekday.Friday, 6: Weekday.Saturday}
    _TRADING_MODE_ = {0: TradingMode.Enabled, 1: TradingMode.CloseOnlyMode, 2: TradingMode.DisabledWithPendingsExecution, 3: TradingMode.DisabledWithoutPendingsExecution}

    _binary_init_ = BinaryAPI('i')
    _binary_denied_ = BinaryAPI('B', 's')
    _binary_exception_ = BinaryAPI('s')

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
                 deployment: Union[str, None] = None) -> None:
        super().__init__(strategy=strategy, security=security, timeframe=timeframe, parameters=parameters, risk_free=risk_free, benchmark=benchmark, report=report, export=export, plot=plot, run=run, description=description)

        self._system_: SystemType = system
        self._iid_: str = iid
        self._timeout_: float = timeout
        self._deployment_: Union[str, None] = deployment
        self._symbols_: tuple = tuple(symbols) if symbols else tuple(security.Ticker.UID for security in self._securities_)
        self._database_: str = database

        self._db_: Union[DatabaseAPI, None] = None
        self._stack_: Union[contextlib.ExitStack, None] = None
        self._transport_: Union[TransportAPI, None] = None
        self._last_update_data_: bytes = b""
        self._exc_info_: tuple = (None, None, None)

        self._warmups_: list[WarmupAPI] = [WarmupAPI() for _ in self._securities_]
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
        self._paused_: bool = False
        self._announced_: bool = False
        self._checked_: float = 0.0
        self._guard_: Union[GuardAPI, None] = None
        self._notification_: Union[NotificationAPI, None] = None
        self._unsaved_: bool = False
        self._uids_: deque = deque()
        self._args_: deque = deque()
        self._replaying_: bool = False
        self._detached_: bool = False
        self._recovering_: bool = False
        self._restored_: bool = False
        self._missed_: list = []
        self._last_bar_: dict = {}
        self._intercepted_: list = []
        self._pending_: list = []
        self._targets_: dict = {}
        self._rates_: dict = {}

    def _connect_(self) -> None:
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
        except Exception:
            if self._transport_ is not None: self._refuse_()
            self._stack_.__exit__(None, None, None)
            raise
        super()._connect_()

    @classmethod
    def _decline_(cls, transport: TransportAPI, log) -> None:
        try:
            while (update_id := UpdateID((data := transport.receive(timeout=10.0))[0])) != UpdateID.Complete:
                if update_id == UpdateID.Init: transport.watchdog(cls._binary_init_.unpack(data, 2)[0])
            transport.send(cls._framed_(ShutdownActionAPI(), 0))
            log.debug("Refusal Operation: Delivered (Shutdown)")
        except (Exception, SystemExit) as error:
            log.debug(lambda error=error: f"Refusal Operation: Undelivered · {error}")

    @classmethod
    def refuse(cls, iid: str, log) -> None:
        transport = TransportAPI(iid=iid, create=False)
        try:
            if transport.bound(): cls._decline_(transport, log)
        finally: transport.close()

    def _refuse_(self) -> None:
        self._decline_(self._transport_, self._log_)

    def __exit__(self, exc_type, exc_value, exc_traceback):
        self._exc_info_ = (exc_type, exc_value, exc_traceback)
        return super().__exit__(exc_type, exc_value, exc_traceback)

    def _disconnect_(self) -> None:
        super()._disconnect_()
        if self._stack_: self._stack_.__exit__(*self._exc_info_)
        self._log_.debug(lambda: f"Disconnect Operation: Closed (iid {self._iid_})")

    def _summary_(self) -> None:
        m = self._metrics_
        exec_delta = self._execution_timer_.delta() if self._execution_timer_._stop_ else 0.0
        bars_per_sec = (m["Bars"] / exec_delta) if exec_delta > 0 else 0.0
        ticks_per_sec = (m["Ticks"] / exec_delta) if exec_delta > 0 else 0.0
        self._log_.info(lambda: f"Phase Execution: {ticks_per_sec:.1f} Ticks/s · {bars_per_sec:.1f} Bars/s")
        self._log_.info(lambda: "Summary: " + " · ".join(f"{k} {v}" for k, v in m.items()))

    def label(self) -> str:
        if self._deployment_: return self._deployment_
        return self._run_.name if self._run_ is not None else self._iid_

    @staticmethod
    def _framed_(action: ActionAPI, lane: int) -> bytes:
        payload = action.serialize()
        return payload[:1] + bytes((lane,)) + payload[1:]

    def send_action(self, action: ActionAPI) -> None:
        if self._detached_:
            self._intercept_(action)
            return
        self._transport_.send(self._framed_(action, self._lane_at_(action.Security).Index if self._several_ and action.Security is not None else 0))
        self._metrics_["Actions"] += 1

    def _receive_(self) -> bytes:
        return self._transport_.receive()

    def receive_update_id(self) -> UpdateID:
        if self._uids_:
            update_id, self._detached_ = self._uids_.popleft()
            self._replaying_ = True
            return update_id
        if self._restored_:
            self._restored_ = False
            self._pending_ = self._resume_() + self._pending_
            self._announced_ = True
            self._log_.info(lambda: f"Recovery Operation: Completed · {len(self._intercepted_)} Actions Wanted While Down · {len(self._pending_)} To Send")
            self._notify_(Severity.Info, f"Recovered · {len(self._intercepted_)} actions wanted while down · {len(self._pending_)} sent now")
        self._replaying_, self._detached_ = False, False
        self._last_update_data_ = self._receive_()
        return UpdateID(self._last_update_data_[0])

    def _receive_update_lane_(self) -> int:
        if self._replaying_: return self._args_.popleft()
        return self._last_update_data_[1]

    def _receive_update_init_(self, offset: int = 2) -> InitUpdateAPI:
        pid = self._binary_init_.unpack(self._last_update_data_, offset)[0]
        return InitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ProcessID=pid)

    def receive_update_account(self, offset: int = 2) -> AccountAPI:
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
        (symbol, base_asset, quote_asset, description, digits, point_size, pip_size, lot_size, volume_min, volume_max, volume_step,
         commission_mode, commission, swap_mode, swap_long, swap_short, swap_extra_day, trading_mode, leverage
        ) = self._binary_security_.unpack(self._last_update_data_, offset)
        security = self.lanes[self._lane_].Security if self.lanes else self._security_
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
        _, ask, bid, _, _, _, rate, _ = self._binary_tick_.unpack(self._last_update_data_, 2 + 8 + 8 * self._binary_tick_._size_)
        return (bid - ask) * volume * (rate if rate == rate else 1.0)

    @staticmethod
    def _portion_(value, volume: float, total: float) -> Union[float, None]:
        return value.PnL * volume / total if value is not None and total else None

    def _position_spread_(self, uid: int, volume: float) -> Union[float, None]:
        held = self.book.position(uid) if self.book is not None else None
        if UpdateID(self._last_update_data_[0]) in (UpdateID.OpenedBuyPosition, UpdateID.OpenedSellPosition): return self._spread_(volume)
        if held is None: return None
        if volume > held.Volume: return (held.SpreadPnL.PnL if held.SpreadPnL else 0.0) + self._spread_(volume - held.Volume)
        return self._portion_(held.SpreadPnL, volume, held.Volume)

    def _trade_spread_(self, position: int, volume: float) -> Union[float, None]:
        held = self.book.position(position) if self.book is not None else None
        return self._portion_(held.SpreadPnL, volume, held.Volume) if held is not None else None

    def receive_update_position(self, offset: int = _bar_payload_) -> PositionAPI:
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
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        pos = self.receive_update_position(offset)
        trade_offset = offset + 102 + 2 + (len(pos.Label.encode('utf-8')) if pos.Label else 0)
        trade = self.receive_update_trade(trade_offset)
        return pos, trade

    def receive_update_trade(self, offset: int = 2) -> TradeAPI:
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
        if self._replaying_: return self._args_.popleft()
        self._metrics_["Ticks"] += 1
        return self._deserialize_tick_(self._last_update_data_, offset)

    def _deserialize_tick_(self, data: bytes, offset: int) -> TickAPI:
        ts, ask, bid, ask_base, bid_base, ask_quote, bid_quote, volume = self._binary_tick_.unpack(data, offset)
        timestamp = timestamp_to_datetime(ts, milliseconds=True)
        return TickAPI(
            Security=self.security,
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
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        market = self._markets_[self._last_update_data_[2]]
        return market.Name, self.receive_update_bar(offset=3, timeframe=self._timeframes_[market.Name])

    def receive_update_bar(self, offset: int = 2, timeframe: Union[TimeframeAPI, Missing] = MISSING) -> BarAPI:
        if self._replaying_: return self._args_.popleft()
        data = self._last_update_data_
        bar_ts = BinaryAPI.INT64.unpack_from(data, offset)[0]
        tick_size = self._binary_tick_._size_
        off = offset + 8
        gap = self._deserialize_tick_(data, off); off += tick_size
        opn = self._deserialize_tick_(data, off); off += tick_size
        high_ask = self._deserialize_tick_(data, off); off += tick_size
        high_bid = self._deserialize_tick_(data, off); off += tick_size
        high_mid = self._deserialize_tick_(data, off); off += tick_size
        low_ask = self._deserialize_tick_(data, off); off += tick_size
        low_bid = self._deserialize_tick_(data, off); off += tick_size
        low_mid = self._deserialize_tick_(data, off); off += tick_size
        close = self._deserialize_tick_(data, off); off += tick_size
        volume = BinaryAPI.FLOAT64.unpack_from(data, off)[0]
        self._metrics_["Ticks"] += 9
        self._metrics_["Bars"] += 1
        return BarAPI(
            Security=self.security,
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
        if self._replaying_: return self._args_.popleft(), self._args_.popleft()
        action_id, reason = self._binary_denied_.unpack(self._last_update_data_, offset)
        return ActionID(action_id), reason or ""

    def receive_update_exception(self, offset: int = 2) -> str:
        (reason,) = self._binary_exception_.unpack(self._last_update_data_, offset)
        return reason or ""

    def receive_update_margin_call(self, offset: int = 2) -> tuple[float, float]:
        return self._binary_margin_call_.unpack(self._last_update_data_, offset)

    @staticmethod
    def _splice_(frame: pl.DataFrame, stream: Union[pl.DataFrame, None]) -> pl.DataFrame:
        if stream is None: return frame
        if not frame.height: return stream
        column = str(BarAPI.ID.Timestamp)
        return pl.concat([frame.filter(pl.col(column) < stream[column].min()), stream], how="diagonal_relaxed").select(stream.columns)

    def _warmup_horizon_(self) -> timedelta:
        step = self._timeframe_.Seconds or 0.0
        return timedelta(seconds=step) + self._MARKET_CLOSURE_

    def _warmup_database_clean_(self, state: WarmupAPI) -> bool:
        database = state.Stamps
        if state.Window is None or not state.Bars: return False
        if len(database) < state.Window:
            self._log_.debug(lambda: f"Phase Warmup: Database Insufficient · {len(database)} of {state.Window} Bars{self._lane_note_()}")
            return False
        horizon = self._warmup_horizon_()
        sequence = [*database, state.Bars[0].Timestamp.DateTime]
        for earlier, later in zip(sequence, sequence[1:]):
            if not earlier < later <= earlier + horizon:
                self._log_.debug(lambda: f"Phase Warmup: Database Discontinuous · After {earlier} Got {later} · Beyond {horizon}{self._lane_note_()}")
                return False
        return True

    def _notify_(self, severity: Severity, text: str) -> None:
        if self._task_ is not None: self._notification_.notify("Operations", severity, f"{self._task_['Name']} · {text}", source=self._deployment_)

    def _halt_(self, reason: str) -> None:
        self._notify_(Severity.Critical, f"Halted · {reason}")
        try: ManagerAPI(database=self._database_).halt(self._deployment_, reason)
        except Exception as error: self._log_.error(lambda error=error: f"Recovery Halt: Failed · {error}")
        raise RuntimeError(f"Recovery Operation: Halted · {reason}")

    def _refresh_(self) -> None:
        now = time.monotonic()
        if now - self._checked_ < 10.0: return
        self._checked_ = now
        try: self._paused_ = DeploymentAPI.load(self._db_, self._deployment_)[1].paused
        except (Exception, SystemExit) as error: self._log_.warning(lambda error=error: f"Deployment Refresh: Failed · {error}")

    def _load_deployment_(self) -> None:
        self._task_, self._settings_ = DeploymentAPI.load(self._db_, self._deployment_)
        SnapshotAPI(db=self._db_, migrate=True)
        self._latest_ = self._db_.first(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, condition='"Task" = :task:', order='"Sequence" DESC', parameters={"task": self._deployment_})
        self._sequence_ = self._latest_["Sequence"] if self._latest_ is not None else 0
        self._saved_ = json.loads(self._latest_["State"]) if self._latest_ is not None else None
        if self._latest_ is not None: self._db_.remove(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, condition='"Task" = :task: AND "Sequence" < :sequence: AND "CreatedAt" < :horizon:', parameters={"task": self._deployment_, "sequence": self._sequence_, "horizon": utc_now() - timedelta(days=PruneAPI.DAYS)})
        self._guard_ = GuardAPI(DeploymentAPI.limits(self._settings_))
        self._notification_ = NotificationAPI(database=self._database_)
        self._paused_ = self._settings_.paused

    def _behind_(self, stop: datetime, timeframe: TimeframeAPI) -> int:
        if self._latest_ is None or not timeframe.Seconds: return 0
        return max(0, int((stop - self._latest_["CreatedAt"]).total_seconds() // timeframe.Seconds)) + 2

    def _rate_(self, index: int, tick: TickAPI) -> TickAPI:
        ticker, asset, live = self.lanes[index].Security.Ticker, getattr(self.account, "Asset", None), self._rates_.get(index)
        if tick.AskQuoteConversion is not None or tick.Ask is None or tick.Bid is None: return tick
        ask, bid = tick.Ask.Price, tick.Bid.Price
        if ticker.BaseAsset == asset: rates = (1.0, 1.0, 1.0 / bid, 1.0 / ask)
        elif ticker.QuoteAsset == asset: rates = (ask, bid, 1.0, 1.0)
        elif live is not None: rates = live
        else: return tick
        tick.AskBaseConversion, tick.BidBaseConversion, tick.AskQuoteConversion, tick.BidQuoteConversion = rates
        return tick

    def _rated_(self, index: int, bar: BarAPI) -> BarAPI:
        for point in (bar.GapPoint, bar.OpenPoint, bar.HighPoint, bar.LowPoint, bar.ClosePoint):
            for tick in {id(each): each for each in (point.AskTick, point.MidTick, point.BidTick) if each is not None}.values(): self._rate_(index, tick)
        return bar

    def _crossed_(self, start: datetime, stop: datetime) -> list[dict]:
        events = []
        for lane in self.lanes:
            armed = {name: record for name, record in (self._targets_.get(lane.Ticker) or {}).items() if record.get("Ask" if name.startswith("Ask") else "Bid") is not None}
            if not armed or lane.Security is None or lane.Security.UID is None: continue
            tape = TapeAPI.read(self._db_, lane.Security.UID, start, stop, workers=1)
            if not tape.Stamps.size: continue
            for name, record in armed.items():
                price, side = (record["Ask"], tape.Asks) if name.startswith("Ask") else (record["Bid"], tape.Bids)
                hits = np.flatnonzero(side >= price) if "Above" in name else np.flatnonzero(side <= price)
                if not hits.size: continue
                moment = epoch_to_datetime(int(tape.Stamps[hits[0]]))
                tick = self._rate_(lane.Index, TickAPI(Security=lane.Security, Timestamp=moment, Ask=float(tape.Asks[hits[0]]), Bid=float(tape.Bids[hits[0]])))
                events.append({"Time": moment, "Ticker": lane.Ticker, "Update": name, "Position": None, "Trade": None, "Order": None, "Action": None, "Tick": tick})
        return events

    def _split_(self, index: int, warmups: dict) -> dict:
        lane, marks = self.lanes[index], self._saved_["Lanes"][index]["Bars"]
        column, kept = str(BarAPI.ID.Timestamp), {}
        for name, frame in warmups.items():
            mark = self._moment_(marks.get(name))
            if mark is None or frame is None or not frame.height:
                kept[name] = frame
                continue
            kept[name] = frame.filter(pl.col(column) <= mark)
            timeframe = self._timeframes_[name]
            for row in frame.filter(pl.col(column) > mark).iter_rows(named=True):
                bar = self._rated_(index, BarAPI.row(row, lane.Security, timeframe))
                self._missed_.append((row[column] + timedelta(seconds=timeframe.Seconds or 0), index, name, bar))
            if name == self._markets_[0].Name and kept[name].height: self._last_bar_[index] = BarAPI.row(kept[name].row(-1, named=True), lane.Security, timeframe)
        return kept

    def _trade_of_(self, lane: LaneAPI, record: dict) -> TradeAPI:
        return TradeAPI(
            UID=record["UID"],
            Position=record["Position"],
            Account=self.account,
            Security=lane.Security,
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

    def _queue_(self, update_id: UpdateID, lane: int, args: tuple, detached: bool, front: bool = False) -> None:
        uids, entries = [(update_id, detached), (UpdateID.Complete, detached)], ([lane] if self._several_ else []) + list(args)
        if front:
            self._uids_.extendleft(reversed(uids))
            self._args_.extendleft(reversed(entries))
            return
        self._uids_.extend(uids)
        self._args_.extend(entries)

    def _replayed_(self, event: dict) -> None:
        lane = self._lane_at_(event["Ticker"]) if self._several_ else self.lanes[0]
        update, bar = UpdateID[event["Update"]], self._last_bar_.get(lane.Index)
        if update is UpdateID.Denied: args = (ActionID[event["Action"]], "Recovery")
        elif event.get("Tick") is not None: args = (event["Tick"],)
        elif event["Order"] is not None: args = (bar, self._order_of_(lane, event["Order"]))
        elif event["Trade"] is not None: args = (self._position_of_(lane, event["Position"]), self._trade_of_(lane, event["Trade"]), bar)
        else: args = (bar, self._position_of_(lane, event["Position"]))
        self._queue_(update, lane.Index, args, True)

    def _replay_bars_(self, bars: list) -> None:
        for _, index, name, bar in bars:
            self._uids_.append((UpdateID.BarClosed, True))
            if self._several_: self._args_.append(index)
            self._args_.extend((name, bar))
            if name == self._markets_[0].Name: self._last_bar_[index] = bar
        self._uids_.append((UpdateID.Complete, True))

    def _recover_(self) -> None:
        self._recovering_ = False
        layout = self.layout()
        if self._latest_["Layout"] != layout: self._halt_(f"Layout {self._latest_['Layout']} saved · {layout} now")
        self.restore(self._saved_)
        self._targets_ = self._saved_.get("Targets") or {}
        if self._saved_.get("Guard"): self._guard_.recall(self._saved_["Guard"])
        created, broker = self._latest_["CreatedAt"], BrokerAPI(database=self._database_)
        with broker.client(self._settings_.account) as client: data = BrokerAPI.read(client, created - timedelta(days=1))
        symbols = {int(lane.Security.Symbol): lane.Ticker for lane in self.lanes}
        lots = {lane.Ticker: lane.Security.Contract.LotSize for lane in self.lanes}
        outbox = json.loads(self._latest_["Actions"]) if self._latest_["Actions"] else []
        reconcile = ReconcileAPI(state=self._saved_, outbox=outbox, positions=data["Positions"], orders=data["Orders"], deals=data["Deals"], history=data["History"], symbols=symbols, lots=lots, label=self.label(), moment=utc_now())
        events = reconcile.events(created)
        if reconcile.Problems: self._halt_(" · ".join(reconcile.Problems))
        crossed = self._crossed_(created, utc_now())
        bars = sorted(self._missed_, key=lambda item: (item[0], item[1]))
        if self.account is not None: self.account.Balance -= sum(event["Trade"]["NetPnL"] for event in events if event["Trade"] is not None)
        denials = [event for event in events if event["Update"] == "Denied"]
        for event in denials: self._replayed_(event)
        queue = [(event["Time"], 1, event) for event in events + crossed if event["Update"] != "Denied"] + [(moment, 0, (moment, index, name, bar)) for moment, index, name, bar in bars]
        group = []
        for moment, kind, item in sorted(queue, key=lambda entry: (entry[0], entry[1])):
            if kind == 0 and group and group[-1][0] != moment:
                self._replay_bars_(group)
                group = []
            if kind == 0:
                group.append(item)
                continue
            if group:
                self._replay_bars_(group)
                group = []
            self._replayed_(item)
        if group: self._replay_bars_(group)
        self._restored_ = True
        self._log_.info(lambda: f"Recovery Operation: Restored · Down Since {created:%Y-%m-%d %H:%M:%S} · {len(events)} Broker Events · {len(crossed)} Targets Crossed · {len(bars)} Bars")
        self._notify_(Severity.Info, f"Recovering · down since {created:%Y-%m-%d %H:%M} UTC · {len(events)} broker events · {len(bars)} bars to replay")

    def _intercept_(self, action: ActionAPI) -> None:
        if action.ActionID in (ActionID.Complete, ActionID.Shutdown): return
        if action.ActionID.name.endswith("Target"):
            self._targets_.setdefault(action.Security or self.lanes[0].Ticker, {})[action.ActionID.name] = action.record()
            return
        if not self._trading_(action): return
        self._intercepted_.append(action)
        lane = self._lane_at_(action.Security) if self._several_ and action.Security is not None else self.lanes[0]
        self._queue_(UpdateID.Denied, lane.Index, (action.ActionID, "Recovery"), True, front=True)

    def _retarget_(self) -> list:
        return [ActionAPI.parse(record) for armed in self._targets_.values() for record in armed.values()]

    def _resume_(self) -> list:
        policy, latest = CatchUp.parse(self._settings_.catch_up) or CatchUp.Wait, {}
        for action in self._intercepted_:
            latest[(action.ActionID.name, getattr(action, "PositionID", None), getattr(action, "OrderID", None), action.Security)] = action
        actions = []
        for action in latest.values():
            if GuardAPI.adds(action):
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
        lane = self._lane_at_(action.Security) if self._several_ and action.Security is not None else self.lanes[0]
        self._queue_(UpdateID.Denied, lane.Index, (action.ActionID, reason), False)
        self._log_.warning(lambda: f"Deployment Guard: Refused ({action.ActionID.name}) · {reason}")
        self._notify_(Severity.Warning, f"Refused {action.ActionID.name} · {reason}")

    def _guarded_(self, actions: list) -> list:
        self._refresh_()
        book = self.ledger if self._several_ else self.book
        kept, positions = [], len(book.BuyPositions) + len(book.SellPositions)
        balance = self.account.Balance if self.account is not None else 0.0
        equity = book.Equity if book is not None else balance
        for action in actions:
            reason = None
            if GuardAPI.adds(action):
                if self._paused_: reason = "Paused"
                elif self._unsaved_: reason = "Snapshot Unsaved"
                else: reason = self._guard_.refuse(action, positions, balance, equity, utc_now())
            if reason is None: kept.append(action)
            else: self._answer_(action, reason)
        return kept

    def _save_(self, actions: list) -> bool:
        if self._engine_.System.At.Name != "Execution": return True
        for action in actions:
            if action.ActionID.name.startswith("Open") and getattr(action, "Reference", MISSING) is None: action.Reference = uuid.uuid4().hex[:16]
            if action.ActionID.name.endswith("Target"): self._targets_.setdefault(action.Security or self.lanes[0].Ticker, {})[action.ActionID.name] = action.record()
        state = json.dumps({**self.capture(), "Targets": self._targets_, "Guard": self._guard_.memory()}, default=self._jsonable_, separators=(",", ":"))
        outbox = [action.record() for action in actions if self._trading_(action)]
        if state == self._written_ and not outbox: return True
        try:
            if self._layout_ is None: self._layout_ = self.layout()
            SnapshotAPI(Task=self._deployment_, Sequence=self._sequence_ + 1, Run=self._run_.name if self._run_ is not None else self._iid_, CreatedAt=utc_now(), Layout=self._layout_, State=state, Actions=json.dumps(outbox, default=self._jsonable_, separators=(",", ":")) if outbox else None, db=self._db_).save(by="Deployment")
        except Exception as error:
            if not self._unsaved_: self._notify_(Severity.Warning, f"Snapshot not saved · new positions stopped · {error}")
            self._log_.warning(lambda error=error: f"Snapshot Operation: Failed · {error}")
            self._unsaved_ = True
            return False
        self._sequence_ += 1
        self._written_ = state
        if self._unsaved_: self._notify_(Severity.Info, "Snapshot saved again · new positions allowed")
        self._unsaved_ = False
        return True

    def _process_actions_(self, actions: list[ActionAPI], terminated: bool = False) -> None:
        if self._replaying_:
            if not self._detached_: self._pending_ += [action for action in actions if action.ActionID not in (ActionID.Complete, ActionID.Shutdown)]
            else:
                for action in self._offset_(actions): self._intercept_(action)
            return
        if self._task_ is not None:
            if self._recovering_:
                actions = [action for action in actions if not self._trading_(action)]
                self._recover_()
            elif self._engine_.System.At.Name == "Execution":
                if not self._announced_:
                    self._announced_ = True
                    self._notify_(Severity.Info, "Started")
                actions = self._guarded_(self._pending_ + actions)
                self._pending_ = []
                if not self._save_(actions):
                    for action in [action for action in actions if GuardAPI.adds(action)]: self._answer_(action, "Snapshot Unsaved")
                    actions = [action for action in actions if not GuardAPI.adds(action)]
        super()._process_actions_(actions, terminated)

    def system_management(self) -> MachineAPI:
        system_engine = MachineAPI(Name="System Management", Events=len(UpdateID))

        initialization = system_engine.state(name="Initialization")
        execution = system_engine.state(name="Execution")
        termination = system_engine.state(name="Termination", end=True)

        def init(update: InitUpdateAPI):
            self._transport_.watchdog(update.ProcessID)
            self._log_.debug(lambda: f"Handshake Operation: Exchanged PIDs (peer {update.ProcessID} · self {os.getpid()})")
            subscribed = int(self.strategy.Subscription)
            unsubscribed = int(Stream.All) & ~subscribed
            actions = [InitActionAPI(ProcessID=os.getpid(), Label=self.label(), Markets="|".join(str(market.Timeframes[0]) for market in self._markets_), Tickers="|".join(self._symbols_))]
            if subscribed: actions.append(SubscribeActionAPI(Streams=subscribed))
            if unsubscribed: actions.append(UnsubscribeActionAPI(Streams=unsubscribed))
            return actions

        def warmup(update: BarUpdateAPI):
            state, security = self._warmups_[self._lane_], self.security
            timeframe = self._timeframes_.get(update.Market.Name)
            if timeframe is not None and timeframe.UID != self._timeframe_.UID:
                state.Buffers.setdefault(update.Market.Name, []).append(update.Bar)
                return
            if not state.Frames and self._db_ is not None and security is not None and security.UID is not None:
                for name, timeframe in self._timeframes_.items():
                    if timeframe.UID == self._timeframe_.UID: continue
                    window = self._indicator_window_(timeframe.UID)
                    state.Frames[name] = MarketAPI.pull_bars(self._db_, security.UID, timeframe.UID, stop=update.Bar.Timestamp.DateTime, limit=window + self._behind_(update.Bar.Timestamp.DateTime, timeframe)) if window > 0 else pl.DataFrame()
            if state.Window is None:
                state.Window = self._indicator_window_()
                state.Behind = self._behind_(update.Bar.Timestamp.DateTime, self._timeframe_)
                if state.Window > 0 and self._db_ is not None and security is not None and security.UID is not None:
                    state.Frame = MarketAPI.pull_bars(self._db_, security.UID, self._timeframe_.UID, stop=update.Bar.Timestamp.DateTime, limit=state.Window + state.Behind)
                    state.Stamps = state.Frame[str(BarAPI.ID.Timestamp)].to_list() if state.Frame.height else []
                self._log_.debug(lambda: f"Phase Warmup: Started · Window {state.Window} · Database {len(state.Stamps)} Bars{self._lane_note_()}")
            state.Bars.append(update.Bar)
            if len(state.Bars) == 1:
                state.Database = state.Window if self._warmup_database_clean_(state) else 0
                if state.Stamps and not state.Database:
                    self._log_.debug(lambda: f"Phase Warmup: Database Evicted · {len(state.Stamps)} Bars Discontinuous{self._lane_note_()}")
            if not state.Ready and state.Database + len(state.Bars) >= state.Window:
                state.Ready = True
                if all(each.Ready for each in self._warmups_): return [ExecutionActionAPI()]

        def execute(update: CompleteUpdateAPI):
            self._log_.info(lambda: f"Phase Warmup: Completed · {self._metrics_['Ticks']} Ticks · {self._metrics_['Bars']} Bars")
            self._initial_account_ = update.Book.Account
            for index in reversed(range(max(len(self.lanes), 1))):
                self._enter_(index)
                state = self._warmups_[index]
                updates = len(state.Bars)
                first = state.Bars[0].Timestamp.DateTime if state.Bars else None
                last = state.Bars[-1].Timestamp.DateTime if state.Bars else None
                self._log_.debug(lambda state=state, updates=updates: f"Phase Warmup: Window {state.Window} · Database {state.Database} Bars · Updates {updates} Bars{self._lane_note_()}")
                self._log_.debug(lambda first=first: f"Phase Warmup: First Bar {first}{self._lane_note_()}")
                self._log_.debug(lambda last=last: f"Phase Warmup: Last Bar {last}{self._lane_note_()}")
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
                    close = state.Bars[-1].ClosePoint.BidTick
                    self._rates_[index] = tuple(getattr(value, "Price", value) for value in (close.AskBaseConversion, close.BidBaseConversion, close.AskQuoteConversion, close.BidQuoteConversion))
                if self._saved_ is not None: warmups = self._split_(index, warmups)
                self._initialize_(warmups)
                state.Buffers.clear()
                state.Bars.clear()
            self._transition_(self._initialization_timer_, "Initialization", self._execution_timer_)
            if self._saved_ is not None: self._recovering_ = True

        def update(update: BarUpdateAPI):
            timeframe = self._timeframes_.get(update.Market.Name)
            if timeframe is None or timeframe.UID == self._timeframe_.UID:
                if self._start_timestamp_ is None: self._start_timestamp_ = update.Bar.Timestamp.DateTime
                self._stop_timestamp_ = update.Bar.Timestamp.DateTime
            update.Market.update_data(update.Bar)

        def report(update: CompleteUpdateAPI):
            self._transition_(self._execution_timer_, "Execution", self._finalization_timer_)
            self._log_.debug(lambda: f"Phase Execution: First Bar {self._start_timestamp_}")
            self._log_.debug(lambda: f"Phase Execution: Last Bar {self._stop_timestamp_}")
            account = self._initial_account_ if self._initial_account_ is not None else update.Book.Account
            start = (self._start_timestamp_ if self._start_timestamp_ is not None else utc_now()).date()
            stop = (self._stop_timestamp_ if self._stop_timestamp_ is not None else utc_now()).date()
            self._report_(update.Book, account, start, stop)

        initialization.on(event=UpdateID.Init, action=init, reason="Handshake Initialized")
        initialization.on(event=UpdateID.BarClosed, action=warmup)
        initialization.on(event=UpdateID.Execution, action=execute, to=execution, reason="Market Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.BarClosed, action=update)
        execution.on(event=UpdateID.Shutdown, action=report, to=termination, reason="Safely Terminated")

        return system_engine

    @timer
    def run(self) -> None:
        try:
            self.deploy()
        except PeerExit:
            self._log_.info(lambda: "Shutdown Operation: Peer Stopped · Draining and Terminating")