"""The account's book over several securities: `LedgerAPI` joins one `BookAPI` per ticker and keeps the account-wide equity curves, margin and trades."""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field

from Library.Database.Dataframe import pl
from Library.Book.Book import BookAPI
from Library.Book.Trade import TradeAPI

@dataclass(kw_only=True)
class LedgerAPI(BookAPI):
    """
    A book that sums the books of the securities of one run.

    Each joined book reports its ticks, bars and closes to the ledger, which owns the account-wide equity curves, margin
    extremes and trade list; the unrealized figures are the sums of the joined books.
    """

    _books_: list[BookAPI] = field(default_factory=list, init=False)
    _tickers_: list[str] = field(default_factory=list, init=False)

    def join(self, ticker: str, book: BookAPI) -> None:
        """
        Joins a security's book to the ledger.

        Args:
            ticker: The security.
            book: Its book.
        """
        book._ledger_ = self
        self._books_.append(book)
        self._tickers_.append(ticker)

    def track(self) -> None:
        """Tracks the equity peak and trough after a tick."""
        self._track_equity_(self.Equity)

    def mark(self, timestamp: datetime, total: tuple, buy: tuple, sell: tuple, firsts: tuple) -> None:
        """
        Records a bar's account-wide equity, curves and margin from the joined books' figures.

        Args:
            timestamp: The bar's time.
            total: The best and worst open P&L of the bar of every book, relative to the P&L at the close.
            buy: The same for the long positions.
            sell: The same for the short positions.
            firsts: Whether the high came before the low for the total, the long and the short curves.
        """
        equity = self.Equity
        self._track_equity_(equity)
        self._equity_stamp_ = timestamp
        origin = self._initial_balance_ or 0.0
        buy_close, sell_close = origin + self._buy_realized_ + self.BuyUnrealizedPnL, origin + self._sell_realized_ + self.SellUnrealizedPnL
        self._equity_curve_.record(timestamp, equity)
        self._buy_equity_curve_.record(timestamp, buy_close)
        self._sell_equity_curve_.record(timestamp, sell_close)
        self._observe_(self._equity_curve_, equity + total[0], equity + total[1], equity, firsts[0])
        self._observe_(self._buy_equity_curve_, buy_close + buy[0], buy_close + buy[1], buy_close, firsts[1])
        self._observe_(self._sell_equity_curve_, sell_close + sell[0], sell_close + sell[1], sell_close, firsts[2])
        self._record_margin_(timestamp)
        self._gauge_margin_(min(equity, equity + total[0], equity + total[1]))

    def close(self, trade: TradeAPI) -> None:
        """
        Adds a joined book's closed trade to the ledger.

        Args:
            trade: The trade.
        """
        self._trades_.append(trade)
        self._realize_(trade)
        equity = self.Equity
        self._track_equity_(equity)
        self._record_equity_(equity)

    def books(self) -> list[tuple[str, BookAPI]]:
        """Returns the joined books with their tickers."""
        return list(zip(self._tickers_, self._books_))

    @staticmethod
    def _union_(frames: list[tuple[str, pl.DataFrame]]) -> pl.DataFrame:
        """
        Stacks frames under a Ticker column.

        Args:
            frames: The frames by ticker; empty ones are skipped.
        """
        frames = [frame.with_columns(pl.lit(ticker).alias("Ticker")) for ticker, frame in frames if not frame.is_empty()]
        return pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()

    @property
    def BuyUnrealizedPnL(self) -> float:
        """Returns the net P&L of the open long positions of every book."""
        return sum(book.BuyUnrealizedPnL for book in self._books_)

    @property
    def SellUnrealizedPnL(self) -> float:
        """Returns the net P&L of the open short positions of every book."""
        return sum(book.SellUnrealizedPnL for book in self._books_)

    @property
    def UnrealizedPnL(self) -> float:
        """Returns the net P&L of the open positions of every book."""
        return sum(book.UnrealizedPnL for book in self._books_)

    @property
    def StopOuts(self) -> int:
        """Returns the stop outs of every book."""
        return sum(book.StopOuts for book in self._books_)

    @property
    def Orders(self) -> pl.DataFrame:
        """Returns the orders of every book with a Ticker column."""
        return self._union_([(ticker, book.Orders) for ticker, book in self.books()])

    @property
    def Positions(self) -> pl.DataFrame:
        """Returns the open positions of every book with a Ticker column."""
        return self._union_([(ticker, book.Positions) for ticker, book in self.books()])

    @property
    def Trades(self) -> pl.DataFrame:
        """Returns the closed trades in order with a Ticker column."""
        if not self._trades_: return pl.DataFrame()
        tickers = {id(trade): ticker for ticker, book in self.books() for trade in book.closed()}
        return self._frame_(self._trades_).with_columns(pl.Series("Ticker", [tickers.get(id(trade)) for trade in self._trades_], dtype=pl.String))

__all__ = ["LedgerAPI"]