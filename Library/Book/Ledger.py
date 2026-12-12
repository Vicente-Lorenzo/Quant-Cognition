from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field

from Library.Database.Dataframe import pl
from Library.Book.Book import BookAPI
from Library.Book.Trade import TradeAPI

@dataclass(kw_only=True)
class LedgerAPI(BookAPI):

    _books_: list[BookAPI] = field(default_factory=list, init=False)
    _tickers_: list[str] = field(default_factory=list, init=False)

    def join(self, ticker: str, book: BookAPI) -> None:
        book._ledger_ = self
        self._books_.append(book)
        self._tickers_.append(ticker)

    def track(self) -> None:
        self._track_equity_(self.Equity)

    def mark(self, timestamp: datetime, total: tuple, buy: tuple, sell: tuple, firsts: tuple) -> None:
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
        self._trades_.append(trade)
        self._realize_(trade)
        equity = self.Equity
        self._track_equity_(equity)
        self._record_equity_(equity)

    def books(self) -> list[tuple[str, BookAPI]]:
        return list(zip(self._tickers_, self._books_))

    @staticmethod
    def _union_(frames: list[tuple[str, pl.DataFrame]]) -> pl.DataFrame:
        frames = [frame.with_columns(pl.lit(ticker).alias("Ticker")) for ticker, frame in frames if not frame.is_empty()]
        return pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()

    @property
    def BuyUnrealizedPnL(self) -> float:
        return sum(book.BuyUnrealizedPnL for book in self._books_)

    @property
    def SellUnrealizedPnL(self) -> float:
        return sum(book.SellUnrealizedPnL for book in self._books_)

    @property
    def UnrealizedPnL(self) -> float:
        return sum(book.UnrealizedPnL for book in self._books_)

    @property
    def StopOuts(self) -> int:
        return sum(book.StopOuts for book in self._books_)

    @property
    def Orders(self) -> pl.DataFrame:
        return self._union_([(ticker, book.Orders) for ticker, book in self.books()])

    @property
    def Positions(self) -> pl.DataFrame:
        return self._union_([(ticker, book.Positions) for ticker, book in self.books()])

    @property
    def Trades(self) -> pl.DataFrame:
        if not self._trades_: return pl.DataFrame()
        tickers = {id(trade): ticker for ticker, book in self.books() for trade in book.closed()}
        return self._frame_(self._trades_).with_columns(pl.Series("Ticker", [tickers.get(id(trade)) for trade in self._trades_], dtype=pl.String))

__all__ = ["LedgerAPI"]