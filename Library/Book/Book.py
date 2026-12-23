"""
The account's book: `BookAPI` keeps the open orders, positions and closed trades of one run or one mirrored account, marks them to every tick and bar, and keeps the equity curves and margin extremes.

A book can join other books, one per mandate of a run, and is then their total: one account's figures over all of them.
"""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Query import QueryAPI
from Library.Market.Price import Direction, PriceAPI
from Library.Market.Tick import TickAPI
from Library.Book.PnL import PnLAPI
from Library.Statistic.Curve import CurveAPI
from Library.Statistic.Metric import (
    calculate_annualized_log_return,
    calculate_annualized_return,
    calculate_gross_pnl,
    calculate_log_percentage,
    calculate_log_return,
    calculate_net_pnl,
    calculate_percentage,
    calculate_pnl_difference,
    calculate_pnl_return
)
from Library.Utility.Math import EPSILON
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Database.Database import DatabaseAPI
    from Library.Book.Account import AccountAPI
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Book.Trade import TradeAPI
    from Library.Market.Bar import BarAPI
    from Library.Universe.Security import SecurityAPI

@dataclass(kw_only=True)
class BookAPI(DatapointAPI):
    """
    The orders, positions, trades, equity curves and margin statistics of one account.

    The book is driven by events: `open_order`, `open_position`, `close_position` and the like change its state, and
    `update_data` marks the open positions to a tick or a bar. Realized P&L is a running sum per side; unrealized P&L is
    read from the positions.

    A book that joins others is their total: its orders, positions and unrealized P&L are theirs together, and each joined
    book reports its ticks, bars and closes to it and leaves it the margin and the account-wide curves.
    """

    Schema: ClassVar[str] = "Book"
    Table: ClassVar[str] = "Book"

    _account_: Union[AccountAPI, None] = field(default=None, init=False)
    _security_: Union[SecurityAPI, None] = field(default=None, init=False)
    _orders_: dict[int, OrderAPI] = field(default_factory=dict, init=False)
    _history_: list[OrderAPI] = field(default_factory=list, init=False)
    _positions_: dict[int, PositionAPI] = field(default_factory=dict, init=False)
    _trades_: list[TradeAPI] = field(default_factory=list, init=False)

    _initial_balance_: Union[float, None] = field(default=None, init=False)
    _buy_realized_: float = field(default=0.0, init=False)
    _sell_realized_: float = field(default=0.0, init=False)
    _equity_peak_: Union[float, None] = field(default=None, init=False)
    _equity_trough_: Union[float, None] = field(default=None, init=False)
    _equity_stamp_: Union[datetime, None] = field(default=None, init=False)
    _margin_stamp_: Union[datetime, None] = field(default=None, init=False)
    _through_: Union[datetime, None] = field(default=None, init=False)
    _equity_curve_: CurveAPI = field(default_factory=CurveAPI, init=False)
    _buy_equity_curve_: CurveAPI = field(default_factory=CurveAPI, init=False)
    _sell_equity_curve_: CurveAPI = field(default_factory=CurveAPI, init=False)
    _last_conversion_: float = field(default=1.0, init=False)
    _books_: list[tuple[str, BookAPI]] = field(default_factory=list, init=False)
    _total_: Union[BookAPI, None] = field(default=None, init=False)
    _margin_track_: list[tuple] = field(default_factory=list, init=False)
    _used_margin_peak_: float = field(default=0.0, init=False)
    _free_margin_trough_: Union[float, None] = field(default=None, init=False)
    _margin_level_trough_: Union[float, None] = field(default=None, init=False)
    _stop_outs_: int = field(default=0, init=False)
    _margin_calls_: int = field(default=0, init=False)

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """
        Args:
            db: The database, or None to stay in memory.
            migrate: Whether to create or alter the table.
            autoload: Whether to load the row at construction.
            autooverload: Whether to overwrite the fields with the loaded row.
            autosave: Whether to save the row at construction.
        """
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    @staticmethod
    def pull_accounts(db: DatabaseAPI) -> pl.DataFrame:
        """
        Reads every account with its provider's columns, prefixed `Provider_`.

        Args:
            db: The database.
        """
        from Library.Book.Account import AccountAPI
        sql = f'''
        SELECT a.*,
               p."UID" AS "Provider_UID", p."Platform" AS "Provider_Platform", p."Name" AS "Provider_Name", p."Abbreviation" AS "Provider_Abbreviation"
        FROM "{AccountAPI.Schema}"."{AccountAPI.Table}" a
        LEFT JOIN "Universe"."Provider" p ON a."Provider" = p."UID"
        '''
        df = db.executeone(QueryAPI(sql), schema=AccountAPI.Schema, table=AccountAPI.Table).fetchall(legacy=False)
        return df

    @staticmethod
    def push_accounts(db: DatabaseAPI, data: Union[pl.DataFrame, list[dict], tuple, dict]) -> None:
        """
        Upserts accounts by UID.

        Args:
            db: The database.
            data: The rows.
        """
        from Library.Book.Account import AccountAPI
        db.upsert(schema=AccountAPI.Schema, table=AccountAPI.Table, data=data, key=["UID"])

    @staticmethod
    def push_orders(db: DatabaseAPI, data: Union[pl.DataFrame, list[dict], tuple, dict]) -> None:
        """
        Upserts orders by UID.

        Args:
            db: The database.
            data: The rows.
        """
        from Library.Book.Order import OrderAPI
        db.upsert(schema=OrderAPI.Schema, table=OrderAPI.Table, data=data, key=["UID"])

    @staticmethod
    def push_positions(db: DatabaseAPI, data: Union[pl.DataFrame, list[dict], tuple, dict]) -> None:
        """
        Upserts positions by UID.

        Args:
            db: The database.
            data: The rows.
        """
        from Library.Book.Position import PositionAPI
        db.upsert(schema=PositionAPI.Schema, table=PositionAPI.Table, data=data, key=["UID"])

    @staticmethod
    def push_trades(db: DatabaseAPI, data: Union[pl.DataFrame, list[dict], tuple, dict]) -> None:
        """
        Upserts trades by UID.

        Args:
            db: The database.
            data: The rows.
        """
        from Library.Book.Trade import TradeAPI
        db.upsert(schema=TradeAPI.Schema, table=TradeAPI.Table, data=data, key=["UID"])

    def init_data(self, account: AccountAPI, orders: list[OrderAPI] = MISSING, positions: list[PositionAPI] = MISSING, trades: list[TradeAPI] = MISSING) -> None:
        """
        Seeds the book from an account and what it already holds.

        The initial balance is the account balance less the P&L the given trades realized, so the equity curve starts from
        the balance before them.

        Args:
            account: The account.
            orders: The open orders.
            positions: The open positions.
            trades: The closed trades.
        """
        self._account_ = account
        if orders:
            for o in orders: self._orders_[o.UID] = o
        if positions:
            for p in positions: self._positions_[p.UID] = p
        if trades:
            self._trades_.extend(trades)
            for trade in trades: self._realize_(trade)
        balance = account.Balance if account and account.Balance is not None else 0.0
        self._initial_balance_ = balance - self._buy_realized_ - self._sell_realized_
        self._equity_peak_ = self.Equity
        self._equity_trough_ = self.Equity

    def _realize_(self, trade: TradeAPI) -> None:
        """
        Adds a trade's net P&L to the realized sum of its side.

        Args:
            trade: The closed trade.
        """
        net = trade.NetPnL.PnL if trade.NetPnL and trade.NetPnL.PnL is not None else 0.0
        if trade.IsLong: self._buy_realized_ += net
        elif trade.IsShort: self._sell_realized_ += net

    def _track_equity_(self, equity: float) -> None:
        """
        Moves the equity peak and trough.

        Args:
            equity: The current equity.
        """
        if self._equity_peak_ is None or equity > self._equity_peak_: self._equity_peak_ = equity
        if self._equity_trough_ is None or equity < self._equity_trough_: self._equity_trough_ = equity

    def _used_margin_(self) -> float:
        """Returns the margin the account uses, 0 when unknown."""
        return (self._account_.MarginUsed if self._account_ else None) or 0.0

    def _gauge_margin_(self, low: float) -> None:
        """
        Updates the margin extremes: the most margin used, the least free margin and the lowest margin level.

        Args:
            low: The lowest equity reached since the last call, which is the worst case for free margin and margin level.
        """
        used = self._used_margin_()
        if used > self._used_margin_peak_: self._used_margin_peak_ = used
        if self._free_margin_trough_ is None or low - used < self._free_margin_trough_: self._free_margin_trough_ = low - used
        if used > EPSILON and (self._margin_level_trough_ is None or low / used * 100.0 < self._margin_level_trough_): self._margin_level_trough_ = low / used * 100.0

    def _watch_margin_(self) -> None:
        """Gauges the margin at the current equity, or leaves it to the total the book is joined to."""
        if self._total_ is not None: self._total_._watch_margin_()
        else: self._gauge_margin_(self.Equity)

    def _record_margin_(self, stamp: datetime) -> None:
        """
        Records the margin used at a time, replacing the entry of the same time.

        Args:
            stamp: The time.
        """
        mark = (stamp, self._used_margin_())
        if self._margin_track_ and self._margin_track_[-1][0] == stamp: self._margin_track_[-1] = mark
        else: self._margin_track_.append(mark)

    def _added_(self, stamp: datetime = MISSING) -> tuple[float, float, float]:
        """
        Adds up the last point of every joined book's curves, so a total's curves are the sum of theirs whatever has happened since.

        Args:
            stamp: The time whose points are added instead of the last ones.

        Returns:
            The total's equity, long and short points; a book without any point yet counts as it stands.
        """
        origin = self._initial_balance_ or 0.0
        equity = longs = shorts = origin
        for _, book in self._books_:
            start = book._initial_balance_ or 0.0
            last = book._equity_curve_.Last
            if last is None:
                equity += book._buy_realized_ + book._sell_realized_ + book.BuyUnrealizedPnL + book.SellUnrealizedPnL
                longs += book._buy_realized_ + book.BuyUnrealizedPnL
                shorts += book._sell_realized_ + book.SellUnrealizedPnL
            elif stamp is MISSING:
                equity += last - start
                longs += book._buy_equity_curve_.Last - start
                shorts += book._sell_equity_curve_.Last - start
            elif (last := book._equity_curve_.at(stamp)) is not None:
                equity += last - start
                longs += book._buy_equity_curve_.at(stamp) - start
                shorts += book._sell_equity_curve_.at(stamp) - start
        return equity, longs, shorts

    def _add_up_(self, stamp: datetime) -> tuple[float, float, float]:
        """
        Records the sum of the joined books' curves at the time one of them has just recorded.

        A book may close a bar after another went on to the next, when its security ticks later or a portfolio held an order: the
        total's point of that bar is then corrected, and the later ones with it. A time the total never recorded, which Renko and
        tick bars of several securities bring, counts as the last one.

        Args:
            stamp: The time.

        Returns:
            The total's last equity, long and short points.
        """
        curves, last = (self._equity_curve_, self._buy_equity_curve_, self._sell_equity_curve_), self._equity_stamp_
        if last is not None and stamp < last:
            later = self._equity_curve_.since(stamp)
            if later[0] == stamp:
                for each in later:
                    points = self._added_(each)
                    for curve, value in zip(curves, points): curve.amend(each, value)
                return points
            stamp = last
        self._equity_stamp_, points = stamp, self._added_()
        for curve, value in zip(curves, points): curve.record(stamp, value)
        return points

    def _record_equity_(self, equity: float) -> None:
        """
        Records the equity and the two sides' equity at the current time on the curves, once a bar has set the time.

        Args:
            equity: The current equity.
        """
        if self._total_ is None: self._gauge_margin_(equity)
        if self._equity_stamp_ is None: return
        if self._books_:
            self._add_up_(self._equity_stamp_)
            self._record_margin_(self._equity_stamp_)
            return
        origin = self._initial_balance_ or 0.0
        self._equity_curve_.record(self._equity_stamp_, equity)
        self._buy_equity_curve_.record(self._equity_stamp_, origin + self._buy_realized_ + self.BuyUnrealizedPnL)
        self._sell_equity_curve_.record(self._equity_stamp_, origin + self._sell_realized_ + self.SellUnrealizedPnL)
        if self._total_ is None: self._record_margin_(self._equity_stamp_)
        else: self._total_._add_up_(self._equity_stamp_)

    def _add_tick_(self) -> None:
        """Tracks the total's equity peak and trough after a tick of a joined book."""
        self._track_equity_(self.Equity)

    def _add_bar_(self, timestamp: datetime, total: tuple, buy: tuple, sell: tuple, firsts: tuple, whole: bool = True) -> None:
        """
        Records the total's equity, curves and margin after a bar of a joined book.

        The points are those of the books' own curves, since a mandate heard earlier may have ordered at this bar's end already. The margin of a
        bar is the one the first book to close it finds, for the same reason; until then each part of the bar brings it up to date.

        Args:
            timestamp: The bar's time.
            total: The highest and lowest open P&L of the joined book over the bar, relative to its P&L at the close.
            buy: The same for its long positions.
            sell: The same for its short positions.
            firsts: Whether the high came before the low for the total, the long and the short curves.
            whole: Whether the bar has closed; a part of one still being walked has not.
        """
        equity = self.Equity
        self._track_equity_(equity)
        if (self._equity_stamp_ is None or timestamp >= self._equity_stamp_) and timestamp != self._margin_stamp_:
            self._record_margin_(timestamp)
            if whole: self._margin_stamp_ = timestamp
        close, buy_close, sell_close = self._add_up_(timestamp)
        self._observe_(self._equity_curve_, close + total[0], close + total[1], close, firsts[0])
        self._observe_(self._buy_equity_curve_, buy_close + buy[0], buy_close + buy[1], buy_close, firsts[1])
        self._observe_(self._sell_equity_curve_, sell_close + sell[0], sell_close + sell[1], sell_close, firsts[2])
        self._gauge_margin_(min(equity, equity + total[0], equity + total[1]))

    def _add_trade_(self, trade: TradeAPI) -> None:
        """
        Adds a joined book's closed trade to the total.

        Args:
            trade: The trade.
        """
        self._trades_.append(trade)
        self._realize_(trade)
        self.settle()

    @staticmethod
    def _observe_(curve: CurveAPI, high: float, low: float, close: float, high_first: bool) -> None:
        """
        Feeds a curve the extremes of a bar in the order they happened.

        Args:
            curve: The equity curve.
            high: The highest equity of the bar.
            low: The lowest equity of the bar.
            close: The equity at the close.
            high_first: Whether the high came first.
        """
        if high_first: curve.observe(high, low, close)
        else: curve.observe(low, high, close)

    def charge(self, position: PositionAPI, commission: float = 0.0, swap: float = 0.0) -> None:
        """
        Adds commission and swap to a position and recomputes its net P&L.

        Args:
            position: The position.
            commission: The commission to add.
            swap: The swap to add.
        """
        if commission: position.CommissionPnL = (position.CommissionPnL.PnL if position.CommissionPnL else 0.0) + commission
        if swap: position.SwapPnL = (position.SwapPnL.PnL if position.SwapPnL else 0.0) + swap
        position.NetPnL = calculate_net_pnl(position.GrossPnL.PnL if position.GrossPnL else 0.0, position.CommissionPnL.PnL if position.CommissionPnL else 0.0, position.SwapPnL.PnL if position.SwapPnL else 0.0)

    def settle(self) -> None:
        """Tracks and records the equity as it stands, for a change that is not a market update."""
        equity = self.Equity
        self._track_equity_(equity)
        self._record_equity_(equity)

    def update_data(self, data: Union[TickAPI, BarAPI], whole: bool = True) -> None:
        """
        Marks every open position to a tick or a bar.

        Gross and net P&L follow the close; each position's best and worst P&L and price while open follow the bar's
        extremes. A bar also records one point per curve; a tick only moves the equity peak and trough. A Renko bar marks
        nothing: it opens and closes on the levels of its box, prices that may never have traded.

        Args:
            data: The tick or the bar.
            whole: Whether the bar has closed; a part of one still being walked has not.
        """
        if isinstance(data, TickAPI):
            close = timestamp = data.Timestamp.DateTime
            # A tick older than the last bar's close was already marked by that bar
            if self._through_ is not None and close < self._through_: return
            bid, ask = data.Bid.Price, data.Ask.Price
            conversion = data.rate()
            high_bid = low_bid = bid
            high_ask = low_ask = ask
            high_bid_rate = low_bid_rate = high_ask_rate = low_ask_rate = conversion
        else:
            if data.Timeframe is not None and data.Timeframe.IsRenko: return
            marks = data.marks()
            close, timestamp = marks.Close, marks.Timestamp
            if self._through_ is not None and close <= self._through_: return
            bid, ask, conversion = marks.Bid, marks.Ask, marks.Rate
            high_bid, high_bid_rate, low_bid, low_bid_rate = marks.HighBid, marks.HighBidRate, marks.LowBid, marks.LowBidRate
            high_ask, high_ask_rate, low_ask, low_ask_rate = marks.HighAsk, marks.HighAskRate, marks.LowAsk, marks.LowAskRate
            self._through_ = close
        self._last_conversion_ = conversion
        high_pnl = low_pnl = 0.0
        longs = False
        buy_pnl = buy_high_pnl = buy_low_pnl = 0.0
        sell_pnl = sell_high_pnl = sell_low_pnl = 0.0
        balance = self._account_.Balance if self._account_ else None
        for pos in self._positions_.values():
            net, entry = pos.NetPnL, pos.EntryPrice
            if net is None or entry is None: continue
            is_long, is_short = pos.IsLong, pos.IsShort
            gross, commission, swapped, opened, volume = pos.GrossPnL, pos.CommissionPnL, pos.SwapPnL, pos.EntryTimestamp, pos.Volume
            # A long is valued at the bid and a short at the ask
            current_price = bid if is_long else ask
            # A long's best price is the bar's highest bid, a short's the lowest ask, and the other way round for the worst
            best_price, best_rate = (high_bid, high_bid_rate) if is_long else (low_ask, low_ask_rate)
            worst_price, worst_rate = (low_bid, low_bid_rate) if is_long else (high_ask, high_ask_rate)
            entry_price = pos._average_price_ or entry.Price
            comm = commission.PnL if commission else 0.0
            swap = swapped.PnL if swapped else 0.0
            pnl_diff = calculate_pnl_difference(current_price, entry_price, is_long)
            if gross: gross.PnL = calculate_gross_pnl(pnl_diff, volume, conversion)
            net.PnL = calculate_net_pnl(gross.PnL if gross else 0.0, comm, swap)
            if opened:
                duration_sec = (timestamp - opened.DateTime).total_seconds()
                net.Duration = duration_sec if duration_sec > 0 else None
            if balance: net.Reference = balance
            ref_balance, duration = net.Reference, net.Duration
            best_pnl = calculate_net_pnl(calculate_gross_pnl(calculate_pnl_difference(best_price, entry_price, is_long), volume, best_rate), comm, swap)
            worst_pnl = calculate_net_pnl(calculate_gross_pnl(calculate_pnl_difference(worst_price, entry_price, is_long), volume, worst_rate), comm, swap)
            if is_long:
                longs = True
                high_pnl += best_pnl
                low_pnl += worst_pnl
                buy_pnl += net.PnL
                buy_high_pnl += best_pnl
                buy_low_pnl += worst_pnl
            else:
                high_pnl += worst_pnl
                low_pnl += best_pnl
                if is_short:
                    sell_pnl += net.PnL
                    sell_high_pnl += worst_pnl
                    sell_low_pnl += best_pnl
            # The excursions keep the extreme price and P&L seen while the position was open
            drawdown_price, runup_price = pos._max_equity_drawdown_price_, pos._max_equity_runup_price_
            if drawdown_price is None:
                pos._max_equity_drawdown_price_ = PriceAPI(Price=worst_price, Reference=entry_price, Contract=pos.Security.Contract if pos.Security else None)
            elif (is_long and worst_price < drawdown_price.Price) or (is_short and worst_price > drawdown_price.Price):
                drawdown_price.Price = worst_price
            if runup_price is None:
                pos._max_equity_runup_price_ = PriceAPI(Price=best_price, Reference=entry_price, Contract=pos.Security.Contract if pos.Security else None)
            elif (is_long and best_price > runup_price.Price) or (is_short and best_price < runup_price.Price):
                runup_price.Price = best_price
            drawdown_pnl, runup_pnl = pos._max_equity_drawdown_pnl_, pos._max_equity_runup_pnl_
            if drawdown_pnl is None:
                pos._max_equity_drawdown_pnl_ = PnLAPI(PnL=worst_pnl, Reference=ref_balance, Duration=duration)
            elif worst_pnl < drawdown_pnl.PnL:
                drawdown_pnl.PnL = worst_pnl
                drawdown_pnl.Reference = ref_balance
                drawdown_pnl.Duration = duration
            if runup_pnl is None:
                pos._max_equity_runup_pnl_ = PnLAPI(PnL=best_pnl, Reference=ref_balance, Duration=duration)
            elif best_pnl > runup_pnl.PnL:
                runup_pnl.PnL = best_pnl
                runup_pnl.Reference = ref_balance
                runup_pnl.Duration = duration
        equity = self.Equity
        self._track_equity_(equity)
        # A tick only moves the peak and the trough: the curves take one point per bar
        if isinstance(data, TickAPI):
            if self._total_ is not None: self._total_._add_tick_()
            return
        self._equity_stamp_ = timestamp
        origin = self._initial_balance_ or 0.0
        buy_base, sell_base = origin + self._buy_realized_, origin + self._sell_realized_
        self._equity_curve_.record(timestamp, equity)
        self._buy_equity_curve_.record(timestamp, buy_base + buy_pnl)
        self._sell_equity_curve_.record(timestamp, sell_base + sell_pnl)
        base = (self._account_.Balance if (self._account_ and self._account_.Balance is not None) else 0.0) if self._total_ is None else origin + self._buy_realized_ + self._sell_realized_
        bid_first, ask_first = marks.BidFirst, marks.AskFirst
        self._observe_(self._equity_curve_, base + high_pnl, base + low_pnl, equity, bid_first if longs else ask_first)
        if self._total_ is None:
            self._record_margin_(timestamp)
            self._gauge_margin_(min(equity, base + high_pnl, base + low_pnl))
        self._observe_(self._buy_equity_curve_, buy_base + buy_high_pnl, buy_base + buy_low_pnl, buy_base + buy_pnl, bid_first)
        self._observe_(self._sell_equity_curve_, sell_base + sell_high_pnl, sell_base + sell_low_pnl, sell_base + sell_pnl, ask_first)
        if self._total_ is not None: self._total_._add_bar_(timestamp, (high_pnl - buy_pnl - sell_pnl, low_pnl - buy_pnl - sell_pnl), (buy_high_pnl - buy_pnl, buy_low_pnl - buy_pnl), (sell_high_pnl - sell_pnl, sell_low_pnl - sell_pnl), (bid_first if longs else ask_first, bid_first, ask_first), whole)

    def join(self, ticker: str, book: BookAPI) -> None:
        """
        Makes this book the total of another one too.

        Args:
            ticker: The security the joined book trades.
            book: The book to join.
        """
        book._total_ = self
        self._books_.append((ticker, book))

    def restore(self, positions: list[PositionAPI], orders: list[OrderAPI]) -> None:
        """
        Opens the given orders and positions again, for a book rebuilt from a mirror.

        Args:
            positions: The positions.
            orders: The orders.
        """
        for order in orders: self.open_order(order)
        for position in positions: self.open_position(None, position)

    def open_order(self, order: OrderAPI) -> None:
        """
        Adds an open order.

        Args:
            order: The order.
        """
        self._orders_[order.UID] = order

    def modify_order(self, order: OrderAPI) -> None:
        """
        Replaces an open order; unknown orders are ignored.

        Args:
            order: The order.
        """
        if order.UID in self._orders_:
            self._orders_[order.UID] = order

    def close_order(self, order: OrderAPI) -> None:
        """
        Moves an order from the open ones to the history.

        Args:
            order: The order.
        """
        self._orders_.pop(order.UID, None)
        self._history_.append(order)

    @staticmethod
    def _extend_price_(backing: Union[PriceAPI, None], price: float, rising: bool, falling: bool) -> None:
        """
        Moves a record of an extreme price outward when the price passes it.

        Args:
            backing: The record; nothing happens without one.
            price: The price.
            rising: Whether a higher price moves it.
            falling: Whether a lower price moves it.
        """
        if backing and ((falling and price < backing.Price) or (rising and price > backing.Price)): backing.Price = price

    @staticmethod
    def _extend_pnl_(backing: Union[PnLAPI, None], source: PnLAPI, pnl: float, rising: bool, falling: bool) -> None:
        """
        Moves a record of an extreme P&L outward when the P&L passes it, taking the reference and the duration of the source.

        Args:
            backing: The record; nothing happens without one.
            source: The P&L whose reference and duration are taken.
            pnl: The P&L.
            rising: Whether a higher P&L moves it.
            falling: Whether a lower P&L moves it.
        """
        if backing and ((falling and pnl < backing.PnL) or (rising and pnl > backing.PnL)):
            backing.PnL = pnl
            backing.Reference = source.Reference
            backing.Duration = source.Duration

    @staticmethod
    def _inherit_position_state_(src: PositionAPI, dst: PositionAPI) -> None:
        """
        Fills what the new record leaves unset from the one it replaces, so the broker's partial updates keep the history.

        Args:
            src: The record being replaced.
            dst: The position or trade taking its place.
        """
        from Library.Book.Trade import TradeAPI
        if dst._type_ is None: setattr(dst, 'Type', src.Type)
        if dst._direction_ is None: setattr(dst, 'Direction', src.Direction)
        if dst._security_ is None: setattr(dst, 'Security', src.Security)
        if dst._order_ is None: setattr(dst, 'Order', src.Order)
        if dst._entry_timestamp_ is None: setattr(dst, 'EntryTimestamp', src.EntryTimestamp)
        if dst._entry_price_ is None: setattr(dst, 'EntryPrice', src.EntryPrice)
        if isinstance(dst, TradeAPI):
            if dst._stop_loss_price_ is None: setattr(dst, 'StopLossPrice', src.StopLossPrice)
            if dst._take_profit_price_ is None: setattr(dst, 'TakeProfitPrice', src.TakeProfitPrice)
            if dst._stop_loss_pnl_ is None: setattr(dst, 'StopLossPnL', src.StopLossPnL)
            if dst._take_profit_pnl_ is None: setattr(dst, 'TakeProfitPnL', src.TakeProfitPnL)
        if dst._max_equity_drawdown_price_ is None: setattr(dst, 'MaxEquityDrawdownPrice', src.MaxEquityDrawdownPrice)
        if dst._max_equity_runup_price_ is None: setattr(dst, 'MaxEquityRunupPrice', src.MaxEquityRunupPrice)
        if dst._max_equity_drawdown_pnl_ is None: setattr(dst, 'MaxEquityDrawdownPnL', src.MaxEquityDrawdownPnL)
        if dst._max_equity_runup_pnl_ is None: setattr(dst, 'MaxEquityRunupPnL', src.MaxEquityRunupPnL)
        if dst._entry_balance_ is None: setattr(dst, 'EntryBalance', src.EntryBalance)
        if dst.Volume is None: dst.Volume = src.Volume
        if dst.Quantity is None: dst.Quantity = src.Quantity
        if dst.UsedMargin is None: dst.UsedMargin = src.UsedMargin
        if dst.MidBalance is None: dst.MidBalance = src.MidBalance
        if dst.Label is None: dst.Label = src.Label
        if dst.Comment is None: dst.Comment = src.Comment

    @staticmethod
    def _freeze_(trade: TradeAPI) -> None:
        """
        Gives a trade its own copies of the excursion records, so the position that goes on cannot change them.

        Args:
            trade: The trade.
        """
        for name in ("_max_equity_drawdown_price_", "_max_equity_runup_price_"):
            price = getattr(trade, name)
            if price is not None: setattr(trade, name, PriceAPI(Price=price.Price, Reference=price.Reference, Contract=price.Contract))
        for name in ("_max_equity_drawdown_pnl_", "_max_equity_runup_pnl_"):
            pnl = getattr(trade, name)
            if pnl is not None: setattr(trade, name, PnLAPI(PnL=pnl.PnL, Reference=pnl.Reference, Duration=pnl.Duration))

    def _compute_target_pnl_(self, pos: PositionAPI, target_price: Union[float, None]) -> Union[float, None]:
        """
        Computes the net P&L the position would have at a price.

        Args:
            pos: The position.
            target_price: The price; None gives None.

        Returns:
            The net P&L at the last conversion rate, or None when the price, the entry or the volume is unknown.
        """
        entry = pos._average_price_ or (pos.EntryPrice.Price if pos.EntryPrice else None)
        if target_price is None or entry is None or pos.Volume is None: return None
        comm = pos.CommissionPnL.PnL if pos.CommissionPnL else 0.0
        swap = pos.SwapPnL.PnL if pos.SwapPnL else 0.0
        diff = calculate_pnl_difference(target_price, entry, pos.IsLong)
        return calculate_net_pnl(calculate_gross_pnl(diff, pos.Volume, self._last_conversion_), comm, swap)

    def _refresh_target_pnls_(self, pos: PositionAPI) -> None:
        """
        Recomputes the P&L at the stop loss and the take profit of a position from their prices.

        Args:
            pos: The position.
        """
        sl_price = pos.StopLossPrice.Price if pos.StopLossPrice else None
        tp_price = pos.TakeProfitPrice.Price if pos.TakeProfitPrice else None
        sl_pnl = self._compute_target_pnl_(pos, sl_price)
        tp_pnl = self._compute_target_pnl_(pos, tp_price)
        if sl_pnl is not None:
            setattr(pos, 'StopLossPnL', sl_pnl)
        else:
            pos._stop_loss_pnl_ = None
        if tp_pnl is not None:
            setattr(pos, 'TakeProfitPnL', tp_pnl)
        else:
            pos._take_profit_pnl_ = None

    def open_position(self, order_uid: Union[int, None], position: PositionAPI) -> None:
        """
        Opens a position, or replaces the one of the same UID.

        The order that produced it leaves the open orders. A replacement keeps the history of the position it replaces; a
        new position starts from the current balance.

        Args:
            order_uid: The UID of the order that produced it, if any.
            position: The position.
        """
        if order_uid is not None and order_uid in self._orders_:
            del self._orders_[order_uid]
        existing = self._positions_.get(position.UID)
        self._positions_[position.UID] = position
        if existing is not None:
            self._inherit_position_state_(existing, position)
            self._refresh_target_pnls_(position)
            self._watch_margin_(); return
        base = self._account_.Balance if self._account_ else 0.0
        setattr(position, 'EntryBalance', base)
        position.MidBalance = base
        self._refresh_target_pnls_(position)
        self._watch_margin_()

    def modify_position(self, position: PositionAPI) -> None:
        """
        Replaces an open position, keeping the history of the one it replaces; unknown positions are ignored.

        Args:
            position: The position.
        """
        if position.UID in self._positions_:
            old_pos = self._positions_[position.UID]
            self._inherit_position_state_(old_pos, position)
            self._positions_[position.UID] = position
            self._refresh_target_pnls_(position)
            self._watch_margin_()

    def close_position(self, position_uid: int, position: Union[PositionAPI, None], trade: TradeAPI) -> None:
        """
        Closes a position, wholly or in part.

        The trade takes what the position held, its excursions are extended to the exit and frozen, the balance moves by
        the net P&L, and the trade is added to the book.

        Args:
            position_uid: The UID of the position.
            position: What stays open after a partial close; None when it is closed wholly.
            trade: The trade of the close.
        """
        if position_uid in self._positions_:
            old_pos = self._positions_[position_uid]
            self._inherit_position_state_(old_pos, trade)
            self._freeze_(trade)
            if trade._position_ is None: trade._position_ = old_pos
            setattr(trade, 'EntryBalance', old_pos.EntryBalance)
            # The exit price may lie beyond the extremes marked so far
            if trade.ExitPrice and trade.ExitPrice.Price is not None:
                self._extend_price_(trade._max_equity_drawdown_price_, trade.ExitPrice.Price, trade.IsShort, trade.IsLong)
                self._extend_price_(trade._max_equity_runup_price_, trade.ExitPrice.Price, trade.IsLong, trade.IsShort)
            net = trade.NetPnL.PnL if (trade.NetPnL and trade.NetPnL.PnL is not None) else 0.0
            if trade.NetPnL:
                self._extend_pnl_(trade._max_equity_drawdown_pnl_, trade.NetPnL, net, False, True)
                self._extend_pnl_(trade._max_equity_runup_pnl_, trade.NetPnL, net, True, False)
            base = old_pos.MidBalance if old_pos.MidBalance is not None else (old_pos.EntryBalance or 0.0)
            new_mid = base + net
            old_pos.MidBalance = new_mid
            trade.MidBalance = new_mid
            setattr(trade, 'ExitBalance', new_mid)
            if self._account_: self._account_.Balance += net
            self._realize_(trade)
            if position is not None:
                self._inherit_position_state_(old_pos, position)
                position.MidBalance = new_mid
                self._positions_[position_uid] = position
            else:
                del self._positions_[position_uid]
        self._trades_.append(trade)
        equity = self.Equity
        self._track_equity_(equity)
        self._record_equity_(equity)
        if self._total_ is not None: self._total_._add_trade_(trade)

    def margin_call(self) -> None:
        """Counts a margin call."""
        self._margin_calls_ += 1

    def stop_out(self, position_uid: int, position: Union[PositionAPI, None], trade: TradeAPI) -> None:
        """
        Counts a stop out and closes the position.

        Args:
            position_uid: The UID of the position.
            position: What stays open; None when it is closed wholly.
            trade: The trade of the close.
        """
        self._stop_outs_ += 1
        self.close_position(position_uid, position, trade)

    def calculate_statistics(self, start: datetime = MISSING, stop: datetime = MISSING) -> pl.DataFrame:
        """
        Builds the net report of the book.

        Args:
            start: The start of the period; the start of the equity curve when not given.
            stop: The end of the period; the end of the equity curve when not given.

        Returns:
            The report; empty without an account or a curve.
        """
        from Library.Book.Statistic import generate_net_report
        if not self._account_: return pl.DataFrame()
        start = start or self._equity_curve_.Start
        stop = stop or self._equity_curve_.Stop
        if not start or not stop: return pl.DataFrame()
        return generate_net_report(self.Positions, self.Trades, self._account_, start, stop, (self._buy_equity_curve_, self._sell_equity_curve_, self._equity_curve_))

    @property
    def Account(self) -> Union[AccountAPI, None]:
        """Returns the account."""
        return self._account_

    @Account.setter
    def Account(self, account: Union[AccountAPI, None]) -> None:
        """Sets the account; the first one set with a balance gives the initial balance."""
        self._account_ = account
        if self._initial_balance_ is None and account is not None and account.Balance is not None:
            self._initial_balance_ = account.Balance

    @property
    def Security(self) -> Union[SecurityAPI, None]:
        """Returns the security."""
        return self._security_

    @Security.setter
    def Security(self, security: Union[SecurityAPI, None]) -> None:
        """Sets the security."""
        self._security_ = security

    def order(self, uid: int) -> Union[OrderAPI, None]:
        """
        Finds an open order.

        Args:
            uid: The UID.
        """
        if self._books_: return next((order for _, book in self._books_ if (order := book.order(uid)) is not None), None)
        return self._orders_.get(uid)

    def position(self, uid: int) -> Union[PositionAPI, None]:
        """
        Finds an open position.

        Args:
            uid: The UID.
        """
        if self._books_: return next((position for _, book in self._books_ if (position := book.position(uid)) is not None), None)
        return self._positions_.get(uid)

    def trade(self, uid: int) -> Union[TradeAPI, None]:
        """
        Finds a closed trade.

        Args:
            uid: The UID.
        """
        return next((t for t in self._trades_ if t.UID == uid), None)

    def offsets(self, direction: Direction, volume: float, taken: dict) -> tuple[list[tuple[PositionAPI, float]], float]:
        """
        Plans which open positions an order of a direction would offset, oldest first.

        Args:
            direction: The direction of the order; it offsets the positions of the other side.
            volume: The volume of the order.
            taken: The volume already claimed by earlier plans, by position UID.

        Returns:
            The positions with the volume taken from each, and the volume left over.
        """
        plan, left = [], volume
        for position in sorted(self.SellPositions if direction == Direction.Buy else self.BuyPositions, key=lambda position: (position.EntryTimestamp.DateTime, position.UID)):
            free = position.Volume - taken.get(position.UID, 0.0)
            if left <= EPSILON: break
            if free <= EPSILON: continue
            plan.append((position, min(free, left)))
            left -= min(free, left)
        return plan, max(left, 0.0)

    @property
    def BuyOrders(self) -> list[OrderAPI]:
        """Returns the open buy orders."""
        if self._books_: return [order for _, book in self._books_ for order in book.BuyOrders]
        return [o for o in self._orders_.values() if o.IsBuy]

    @property
    def SellOrders(self) -> list[OrderAPI]:
        """Returns the open sell orders."""
        if self._books_: return [order for _, book in self._books_ for order in book.SellOrders]
        return [o for o in self._orders_.values() if o.IsSell]

    @property
    def BuyPositions(self) -> list[PositionAPI]:
        """Returns the open long positions."""
        if self._books_: return [position for _, book in self._books_ for position in book.BuyPositions]
        return [p for p in self._positions_.values() if p.IsLong]

    @property
    def SellPositions(self) -> list[PositionAPI]:
        """Returns the open short positions."""
        if self._books_: return [position for _, book in self._books_ for position in book.SellPositions]
        return [p for p in self._positions_.values() if p.IsShort]

    @property
    def BuyTrades(self) -> list[TradeAPI]:
        """Returns the closed long trades."""
        return [t for t in self._trades_ if t.IsLong]

    @property
    def SellTrades(self) -> list[TradeAPI]:
        """Returns the closed short trades."""
        return [t for t in self._trades_ if t.IsShort]

    @property
    def RiskFree(self) -> float:
        """Returns the risk-free rate of the equity curves."""
        return self._equity_curve_.RiskFree

    @RiskFree.setter
    def RiskFree(self, risk_free: float) -> None:
        """Sets the risk-free rate on the total, buy and sell equity curves."""
        self._equity_curve_.RiskFree = risk_free
        self._buy_equity_curve_.RiskFree = risk_free
        self._sell_equity_curve_.RiskFree = risk_free

    @property
    def BuyRealizedPnL(self) -> float:
        """Returns the P&L realized by long trades."""
        return self._buy_realized_

    @property
    def SellRealizedPnL(self) -> float:
        """Returns the P&L realized by short trades."""
        return self._sell_realized_

    @property
    def RealizedPnL(self) -> float:
        """Returns the P&L realized by all trades."""
        return self._buy_realized_ + self._sell_realized_

    @property
    def BuyUnrealizedPnL(self) -> float:
        """Returns the net P&L of the open long positions."""
        if self._books_: return sum(book.BuyUnrealizedPnL for _, book in self._books_)
        return sum((p.NetPnL.PnL or 0.0) for p in self._positions_.values() if p.NetPnL and p.IsLong)

    @property
    def SellUnrealizedPnL(self) -> float:
        """Returns the net P&L of the open short positions."""
        if self._books_: return sum(book.SellUnrealizedPnL for _, book in self._books_)
        return sum((p.NetPnL.PnL or 0.0) for p in self._positions_.values() if p.NetPnL and p.IsShort)

    @property
    def UnrealizedPnL(self) -> float:
        """Returns the net P&L of the open positions."""
        if self._books_: return sum(book.UnrealizedPnL for _, book in self._books_)
        return sum((p.NetPnL.PnL or 0.0) for p in self._positions_.values() if p.NetPnL)

    @property
    def BuyNetPnL(self) -> float:
        """Returns the realized plus unrealized P&L of the long side."""
        return self._buy_realized_ + self.BuyUnrealizedPnL

    @property
    def SellNetPnL(self) -> float:
        """Returns the realized plus unrealized P&L of the short side."""
        return self._sell_realized_ + self.SellUnrealizedPnL

    @property
    def NetPnL(self) -> float:
        """Returns the realized plus unrealized P&L."""
        return self.RealizedPnL + self.UnrealizedPnL

    @property
    def Equity(self) -> float:
        """Returns the equity: the balance plus the unrealized P&L; for a book joined to a total, its own initial balance plus its realized and unrealized P&L."""
        if self._total_ is not None: return (self._initial_balance_ or 0.0) + self._buy_realized_ + self._sell_realized_ + self.UnrealizedPnL
        balance = self._account_.Balance if self._account_ and self._account_.Balance is not None else 0.0
        return balance + self.UnrealizedPnL

    @property
    def InitialBalance(self) -> Union[float, None]:
        """Returns the balance before the trades the book holds."""
        return self._initial_balance_

    @property
    def Balance(self) -> float:
        """Returns what the account would hold had nothing traded on it but this book: the initial balance and the P&L its trades made."""
        return (self._initial_balance_ or 0.0) + self._buy_realized_ + self._sell_realized_

    @property
    def EquityPeak(self) -> Union[float, None]:
        """Returns the highest equity seen."""
        return self._equity_peak_

    @property
    def EquityTrough(self) -> Union[float, None]:
        """Returns the lowest equity seen."""
        return self._equity_trough_

    @property
    def EquityDrawdown(self) -> float:
        """Returns the equity as a fraction below its peak, 0 at the peak."""
        return self.Equity / self._equity_peak_ - 1.0 if self._equity_peak_ else 0.0

    @property
    def EquityRunup(self) -> float:
        """Returns the equity as a fraction above its trough."""
        return self.Equity / self._equity_trough_ - 1.0 if self._equity_trough_ else 0.0

    @property
    def BuyEquityCurve(self) -> CurveAPI:
        """Returns the equity curve of the long side."""
        return self._buy_equity_curve_

    @property
    def SellEquityCurve(self) -> CurveAPI:
        """Returns the equity curve of the short side."""
        return self._sell_equity_curve_

    @property
    def EquityCurve(self) -> CurveAPI:
        """Returns the equity curve."""
        return self._equity_curve_

    @property
    def MarginTrack(self) -> list:
        """Returns the margin used at each bar as (time, margin) pairs."""
        return self._margin_track_

    @property
    def UsedMarginPeak(self) -> float:
        """Returns the most margin used."""
        return self._used_margin_peak_

    @property
    def FreeMarginTrough(self) -> Union[float, None]:
        """Returns the least free margin, None before any is gauged."""
        return self._free_margin_trough_

    @property
    def MarginLevelTrough(self) -> Union[float, None]:
        """Returns the lowest margin level in percent, None before any is gauged."""
        return self._margin_level_trough_

    @property
    def StopOuts(self) -> int:
        """Returns the number of stop outs."""
        if self._books_: return sum(book.StopOuts for _, book in self._books_)
        return self._stop_outs_

    @property
    def MarginCalls(self) -> int:
        """Returns the number of margin calls."""
        return self._margin_calls_

    @property
    def Direction(self) -> Direction:
        """Returns the direction of the net P&L."""
        return Direction.calculate(self.NetPnL)

    @property
    def Return(self) -> Union[float, None]:
        """Returns the net P&L over the initial balance."""
        return calculate_pnl_return(self.NetPnL, self._initial_balance_)

    @property
    def LogReturn(self) -> Union[float, None]:
        """Returns the log return."""
        return calculate_log_return(self.Return)

    @property
    def Percentage(self) -> Union[float, None]:
        """Returns the return in percent."""
        return calculate_percentage(self.Return)

    @property
    def LogPercentage(self) -> Union[float, None]:
        """Returns the log return in percent."""
        return calculate_log_percentage(self.LogReturn)

    @property
    def AnnualizedReturn(self) -> Union[float, None]:
        """Returns the return annualized over the equity curve's duration."""
        ret = self.Return
        return calculate_annualized_return(ret, self._equity_curve_.Duration) if ret is not None else None

    @property
    def AnnualizedLogReturn(self) -> Union[float, None]:
        """Returns the log return annualized over the equity curve's duration."""
        log_ret = self.LogReturn
        return calculate_annualized_log_return(log_ret, self._equity_curve_.Duration) if log_ret is not None else None

    @property
    def AnnualizedPercentage(self) -> Union[float, None]:
        """Returns the annualized return in percent."""
        return calculate_percentage(self.AnnualizedReturn)

    @property
    def AnnualizedLogPercentage(self) -> Union[float, None]:
        """Returns the annualized log return in percent."""
        return calculate_log_percentage(self.AnnualizedLogReturn)

    def closed(self) -> list[TradeAPI]:
        """Returns the closed trades."""
        return list(self._trades_)

    def books(self) -> list[tuple[str, BookAPI]]:
        """Returns the joined books with their tickers, none for a book that is not a total."""
        return list(self._books_)

    @staticmethod
    def _union_(frames: list[tuple[str, pl.DataFrame]]) -> pl.DataFrame:
        """
        Stacks frames under a Ticker column.

        Args:
            frames: The frames by ticker; empty ones are skipped.
        """
        frames = [frame.with_columns(pl.lit(ticker).alias("Ticker")) for ticker, frame in frames if not frame.is_empty()]
        return pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()

    @staticmethod
    def _frame_(items) -> pl.DataFrame:
        """
        Builds a frame with one row per record.

        Args:
            items: The records; none gives an empty frame.
        """
        if not items: return pl.DataFrame()
        return pl.DataFrame([item.dict() for item in items], strict=False)

    @property
    def Orders(self) -> pl.DataFrame:
        """Returns the orders, closed ones first, then the open ones; a total adds a Ticker column."""
        if self._books_: return self._union_([(ticker, book.Orders) for ticker, book in self._books_])
        return self._frame_([*self._history_, *self._orders_.values()])

    @property
    def Positions(self) -> pl.DataFrame:
        """Returns the open positions; a total adds a Ticker column."""
        if self._books_: return self._union_([(ticker, book.Positions) for ticker, book in self._books_])
        return self._frame_(self._positions_.values())

    @property
    def Trades(self) -> pl.DataFrame:
        """Returns the closed trades in order; a total adds a Ticker column."""
        if not self._books_ or not self._trades_: return self._frame_(self._trades_)
        tickers = {id(trade): ticker for ticker, book in self._books_ for trade in book.closed()}
        return self._frame_(self._trades_).with_columns(pl.Series("Ticker", [tickers.get(id(trade)) for trade in self._trades_], dtype=pl.String))

    @property
    def Deals(self) -> pl.DataFrame:
        """Returns the trades aggregated into deals."""
        from Library.Book.Statistic import aggregate_trades
        if not self._trades_: return pl.DataFrame()
        return aggregate_trades(self.Trades)