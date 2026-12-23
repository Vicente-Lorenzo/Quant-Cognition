"""Trades: `TradeAPI`, a closed position with its exit timestamp and balance."""
from datetime import datetime
from typing import Union, ClassVar
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey, DatabaseAPI
from Library.Database.Dataclass import overridefield, coerce
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI, PositionType, PositionStatus
from Library.Book.Order import OrderAPI
from Library.Book.Account import AccountAPI
from Library.Book.PnL import PnLAPI
from Library.Universe.Security import SecurityAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Market.Price import PriceAPI, Direction
from Library.Utility.Typing import MISSING

@dataclass
class TradeAPI(PositionAPI):
    """
    A position that has closed.

    It always has the status `Closed` and adds the position it came from, the exit timestamp and the balance after the
    exit; `Duration` is the time it was open.

    Attributes:
        Position: The position the trade closed.
        ExitTimestamp: When it closed.
        ExitBalance: The balance after the close.
    """

    Schema: ClassVar[str] = BookAPI.Schema
    Table: ClassVar[str] = "Trade"

    UID: Union[int, None] = None
    Position: InitVar[Union[int, PositionAPI, None]] = field(default=MISSING)
    ExitTimestamp: InitVar[Union[datetime, TimestampAPI, None]] = field(default=MISSING)
    ExitBalance: InitVar[Union[float, None]] = field(default=MISSING)

    _position_: Union[PositionAPI, None] = field(default=None, init=False, repr=False)
    _exit_timestamp_: Union[TimestampAPI, None] = field(default=None, init=False, repr=False)
    _exit_balance_: Union[float, None] = field(default=None, init=False, repr=False)

    @property
    def Structure(self) -> dict:
        """Returns the table columns and their types."""
        cols = {
            self.ID.UID: PrimaryKey(pl.Int64),
            self.ID.Account: ForeignKey(pl.Int64, reference=AccountAPI.reference()),
            self.ID.Order: ForeignKey(pl.Int64, reference=OrderAPI.reference()),
            self.ID.Position: pl.Int64(),
            self.ID.Security: ForeignKey(pl.Int64, reference=SecurityAPI.reference()),
            self.ID.Type: pl.String(),
            self.ID.Status: pl.String(),
            self.ID.Direction: pl.String(),
            self.ID.Volume: pl.Float64(),
            self.ID.Quantity: pl.Float64(),
            self.ID.EntryTimestamp: pl.Datetime(),
            self.ID.EntryPrice: pl.Float64(),
            self.ID.EntryBalance: pl.Float64(),
            self.ID.StopLossPrice: pl.Float64(),
            self.ID.TakeProfitPrice: pl.Float64(),
            self.ID.StopLossPnL: pl.Float64(),
            self.ID.TakeProfitPnL: pl.Float64(),
            self.ID.MaxEquityDrawdownPrice: pl.Float64(),
            self.ID.MaxEquityRunupPrice: pl.Float64(),
            self.ID.MaxEquityDrawdownPnL: pl.Float64(),
            self.ID.MaxEquityRunupPnL: pl.Float64(),
            self.ID.ExitTimestamp: pl.Datetime(),
            self.ID.ExitPrice: pl.Float64(),
            self.ID.ExitBalance: pl.Float64(),
            self.ID.GrossPnL: pl.Float64(),
            self.ID.SpreadPnL: pl.Float64(),
            self.ID.CommissionPnL: pl.Float64(),
            self.ID.SwapPnL: pl.Float64(),
            self.ID.NetPnL: pl.Float64(),
            self.ID.UsedMargin: pl.Float64(),
            self.ID.MidBalance: pl.Float64(),
            self.ID.Label: pl.String(),
            self.ID.Comment: pl.String(),
        }
        return cols | {k: v for k, v in super().Structure.items() if k not in cols}

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool,
                      account: Union[int, AccountAPI, None],
                      order: Union[int, OrderAPI, None],
                      security: Union[int, SecurityAPI, None],
                      type: Union[PositionType, str, None],
                      status: Union[PositionStatus, str, None],
                      direction: Union[Direction, str, None],
                      entry_timestamp: Union[datetime, TimestampAPI, None],
                      entry_price: Union[float, PriceAPI, None],
                      entry_balance: Union[float, None],
                      stop_loss_price: Union[float, PriceAPI, None],
                      take_profit_price: Union[float, PriceAPI, None],
                      stop_loss_pnl: Union[float, PnLAPI, None],
                      take_profit_pnl: Union[float, PnLAPI, None],
                      max_equity_drawdown_price: Union[float, PriceAPI, None],
                      max_equity_runup_price: Union[float, PriceAPI, None],
                      max_equity_drawdown_pnl: Union[float, PnLAPI, None],
                      max_equity_runup_pnl: Union[float, PnLAPI, None],
                      exit_price: Union[float, PriceAPI, None],
                      gross_pnl: Union[float, PnLAPI, None],
                      spread_pnl: Union[float, PnLAPI, None],
                      slippage_pnl: Union[float, PnLAPI, None],
                      commission_pnl: Union[float, PnLAPI, None],
                      swap_pnl: Union[float, PnLAPI, None],
                      net_pnl: Union[float, PnLAPI, None],
                      position: Union[int, PositionAPI, None],
                      exit_timestamp: Union[datetime, TimestampAPI, None],
                      exit_balance: Union[float, None]) -> None:
        """
        Args:
            db: The database, or None to stay in memory.
            migrate: Whether to create or alter the table.
            autoload: Whether to load the row at construction.
            autooverload: Whether to overwrite the fields with the loaded row.
            autosave: Whether to save the row at construction.
            account: The account, as a UID or the record.
            order: The order, as a UID or the record.
            security: The security, as a UID or the record.
            type: The type, as a name or a member.
            status: The status, as a name or a member.
            direction: The direction, as a name or a member.
            entry_timestamp: The entry timestamp, as a datetime or a timestamp.
            entry_price: The entry price, as a number or a price.
            entry_balance: The entry balance.
            stop_loss_price: The stop loss price, as a number or a price.
            take_profit_price: The take profit price, as a number or a price.
            stop_loss_pnl: The stop loss P&L, as a number or a P&L.
            take_profit_pnl: The take profit P&L, as a number or a P&L.
            max_equity_drawdown_price: The max equity drawdown price, as a number or a price.
            max_equity_runup_price: The max equity runup price, as a number or a price.
            max_equity_drawdown_pnl: The max equity drawdown P&L, as a number or a P&L.
            max_equity_runup_pnl: The max equity runup P&L, as a number or a P&L.
            exit_price: The exit price, as a number or a price.
            gross_pnl: The gross P&L, as a number or a P&L.
            spread_pnl: The spread P&L, as a number or a P&L.
            slippage_pnl: The slippage P&L, as a number or a P&L.
            commission_pnl: The commission P&L, as a number or a P&L.
            swap_pnl: The swap P&L, as a number or a P&L.
            net_pnl: The net P&L, as a number or a P&L.
            position: The position, as a UID or the record.
            exit_timestamp: The exit timestamp, as a datetime or a timestamp.
            exit_balance: The exit balance.
        """
        position = coerce(position)
        exit_timestamp = coerce(exit_timestamp)
        exit_balance = coerce(exit_balance)
        self._position_ = self._relate_(position, PositionAPI, db=db, autoload=True)
        self._exit_timestamp_ = TimestampAPI.assign(None, exit_timestamp)
        self._exit_balance_ = exit_balance if exit_balance is not MISSING else None
        super().__post_init__(db=db,
                              migrate=migrate,
                              autoload=autoload,
                              autooverload=autooverload,
                              autosave=autosave,
                              account=account,
                              order=order,
                              security=security,
                              type=type,
                              status=PositionStatus.Closed,
                              direction=direction,
                              entry_timestamp=entry_timestamp,
                              entry_price=entry_price,
                              entry_balance=entry_balance,
                              stop_loss_price=stop_loss_price,
                              take_profit_price=take_profit_price,
                              stop_loss_pnl=stop_loss_pnl,
                              take_profit_pnl=take_profit_pnl,
                              max_equity_drawdown_price=max_equity_drawdown_price,
                              max_equity_runup_price=max_equity_runup_price,
                              max_equity_drawdown_pnl=max_equity_drawdown_pnl,
                              max_equity_runup_pnl=max_equity_runup_pnl,
                              exit_price=exit_price,
                              gross_pnl=gross_pnl,
                              spread_pnl=spread_pnl,
                              slippage_pnl=slippage_pnl,
                              commission_pnl=commission_pnl,
                              swap_pnl=swap_pnl,
                              net_pnl=net_pnl)

    @property
    @overridefield
    def Position(self) -> Union[PositionAPI, None]:
        """Returns the position."""
        return self._position_
    @Position.setter
    def Position(self, val: Union[int, PositionAPI, None]) -> None:
        """Sets the position from a UID or the record."""
        if val is not None: self._position_ = self._relate_(val, PositionAPI, db=self._db_, autoload=True)

    @property
    @overridefield
    def ExitTimestamp(self) -> Union[TimestampAPI, None]:
        """Returns the exit timestamp."""
        return self._exit_timestamp_
    @ExitTimestamp.setter
    def ExitTimestamp(self, val: Union[datetime, TimestampAPI, None]) -> None:
        """Sets the exit timestamp from a datetime or a timestamp."""
        self._exit_timestamp_ = TimestampAPI.assign(self._exit_timestamp_, val)

    @property
    @overridefield
    def ExitBalance(self) -> Union[float, None]:
        """Returns the exit balance."""
        return self._exit_balance_
    @ExitBalance.setter
    def ExitBalance(self, val: Union[float, None]) -> None:
        """Sets the exit balance."""
        self._exit_balance_ = val

    @property
    def ExitReturn(self) -> Union[PnLAPI, None]:
        """Returns the balance change from entry to exit as a P&L against the entry balance, None when either balance is unknown."""
        if self._exit_balance_ is None or self._entry_balance_ is None: return None
        return PnLAPI(PnL=self._exit_balance_ - self._entry_balance_, Reference=self._entry_balance_)

    @property
    def Duration(self) -> Union[float, None]:
        """Returns the seconds between the entry and the exit, None when either is unknown."""
        if self._entry_timestamp_ is None or self._exit_timestamp_ is None: return None
        return (self._exit_timestamp_.DateTime - self._entry_timestamp_.DateTime).total_seconds()

    @property
    def DurationDays(self) -> Union[float, None]:
        """Returns the duration in days."""
        seconds = self.Duration
        return seconds / 86400.0 if seconds is not None else None

    @property
    def IsClosed(self) -> bool:
        """Tells whether the trade is closed."""
        return self._exit_timestamp_ is not None