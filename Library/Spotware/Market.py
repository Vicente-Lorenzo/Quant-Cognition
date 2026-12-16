"""Historical market data of the Open API: trendbars, ticks of one price side and a snapshot of the order book depth."""
from typing import Union
from datetime import datetime
from itertools import accumulate

from Library.Database.Dataframe import pd, pl
from Library.Market.Bar import BarAPI
from Library.Market.Tick import TickAPI
from Library.Spotware.Messages import PROTO_OA_DEPTH_EVENT, ProtoOAQuoteType, ProtoOATrendbarPeriod
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class MarketAPI(ServiceAPI):
    """The historical market data calls of a session."""

    def _period_(self, timeframe: Union[str, int]) -> int:
        """Converts a timeframe to the Open API's trendbar period number.

        Args:
            timeframe: A timeframe name, in any spelling `TimeframeAPI` normalizes, or the period's number.

        Raises:
            ValueError: If no period matches.
        """
        return self._api_._code_(ProtoOATrendbarPeriod, TimeframeAPI.normalize(timeframe) if isinstance(timeframe, str) else timeframe)

    def _trendbar_(self, bar, symbol: int, timeframe: str) -> dict:
        """Turns a trendbar into a row.

        The server sends the low and the other prices as deltas above it, in relative prices (1/100 000), and the minute of the open.

        Args:
            bar: The trendbar.
            symbol: The broker's symbol number.
            timeframe: The period's name.

        Returns:
            The row: `Symbol`, `Timeframe`, `Timestamp`, `Open`, `High`, `Low`, `Close` and `Volume`.
        """
        price = self._api_._price_
        return {
            "Symbol": symbol,
            "Timeframe": timeframe,
            str(TickAPI.ID.Timestamp): self._api_._stamp_(bar.utcTimestampInMinutes * 60000),
            "Open": price(bar.low + bar.deltaOpen),
            "High": price(bar.low + bar.deltaHigh),
            "Low": price(bar.low),
            "Close": price(bar.low + bar.deltaClose),
            str(BarAPI.ID.Volume): int(bar.volume)
        }

    def _quote_(self, symbol: int, quote) -> dict:
        """Turns a depth quote into a row.

        Args:
            symbol: The broker's symbol number.
            quote: The depth quote.

        Returns:
            The row: `Symbol`, `Quote` (its id), `Size` and the `Bid` and `Ask` it carries, `None` for a side it lacks.
        """
        return {
            "Symbol": symbol,
            "Quote": int(quote.id),
            "Size": self._api_._units_(quote.size),
            str(TickAPI.ID.Bid): self._api_._optional_(quote, "bid", self._api_._price_),
            str(TickAPI.ID.Ask): self._api_._optional_(quote, "ask", self._api_._price_)
        }

    def ticks(self,
              symbol: int,
              start: datetime,
              stop: Union[datetime, None] = None,
              quote: Union[str, int] = "Bid",
              legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the ticks of one price side over a period.

        The server returns the newest ticks first and delta-encoded; the request is repeated for the earlier part until the window is covered.

        Args:
            symbol: The broker's symbol number.
            start: The first moment.
            stop: The last moment; `None` is now.
            quote: The price side, `Bid` or `Ask`.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            The ticks in time order: `Symbol`, `Timestamp` and the side's price column.
        """
        sid, side = int(symbol), self._api_._code_(ProtoOAQuoteType, quote)
        stamp = str(TickAPI.ID.Timestamp)
        column = str(TickAPI.ID.Ask) if side == ProtoOAQuoteType.Value("ASK") else str(TickAPI.ID.Bid)
        def _fetch_():
            """Requests the window page by page and decodes it into a frame."""
            lower, upper = self._api_._epoch_(start), self._api_._epoch_(stop or utc_now())
            stamps, prices = [], []
            while True:
                response = self._api_._request_("ProtoOAGetTickDataReq", symbolId=sid, type=side, fromTimestamp=lower, toTimestamp=upper)
                if not response.tickData: break
                batch = len(stamps)
                stamps.extend(accumulate(entry.timestamp for entry in response.tickData))
                prices.extend(accumulate(entry.tick for entry in response.tickData))
                if not response.hasMore: break
                earliest = min(stamps[batch:])
                if earliest <= lower: break
                upper = earliest
            frame = pl.DataFrame({stamp: stamps, column: prices}, schema={stamp: pl.Int64, column: pl.Int64})
            frame = frame.select(pl.lit(sid, dtype=pl.Int64).alias("Symbol"), pl.from_epoch(pl.col(stamp), time_unit="ms"), self._api_._prices_(pl.col(column))).reverse().sort(stamp, maintain_order=True)
            return frame.to_pandas() if self._api_.legacy(legacy) else frame
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Ticks Operation: Fetched {len(result)} ticks ({timer.result()})")
        return result

    def bars(self,
             symbol: int,
             start: datetime,
             stop: Union[datetime, None] = None,
             timeframe: Union[str, int] = "M1",
             count: Union[int, None] = None,
             legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the bars of a timeframe over a period.

        Args:
            symbol: The broker's symbol number.
            start: The first moment.
            stop: The last moment; `None` is now.
            timeframe: The bar period.
            count: The most bars to return, or `None` for the server's own limit.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per bar, as `_trendbar_` describes.
        """
        period = self._period_(timeframe)
        label = ProtoOATrendbarPeriod.Name(period)
        def _fetch_():
            """Requests the trendbars and shapes them into a frame."""
            fields = {"symbolId": int(symbol), "period": period, "fromTimestamp": self._api_._epoch_(start), "toTimestamp": self._api_._epoch_(stop or utc_now())}
            if count is not None: fields["count"] = int(count)
            response = self._api_._request_("ProtoOAGetTrendbarsReq", **fields)
            return self._api_.frame([self._trendbar_(bar, int(symbol), label) for bar in response.trendbar], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Bars Operation: Fetched {len(result)} bars ({timer.result()})")
        return result

    def depth(self,
              symbol: int,
              timeout: float = 5.0,
              legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Takes a snapshot of the order book depth of a symbol.

        Args:
            symbol: The broker's symbol number.
            timeout: The seconds to wait for the first depth event.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            The quotes, best bid first (quotes without a bid last), as `_quote_` describes; empty if no event came.
        """
        sid = int(symbol)
        bid, ask = str(TickAPI.ID.Bid), str(TickAPI.ID.Ask)
        def _fetch_():
            """Subscribes until the first depth event and sorts the book it built."""
            book: dict[int, dict] = {}
            def _decode_(payload) -> list:
                """Merges a depth event into the book.

                Args:
                    payload: The depth event.

                Returns:
                    The book when it holds quotes, so that the first non-empty event ends the stream; none for another symbol.
                """
                if payload.symbolId != sid: return []
                book.update({int(quote.id): self._quote_(sid, quote) for quote in payload.newQuotes})
                for quote in payload.deletedQuotes: book.pop(int(quote), None)
                return [book] if book else []
            subscribe = [self._api_._message_("ProtoOASubscribeDepthQuotesReq", symbolId=[sid])]
            unsubscribe = [self._api_._message_("ProtoOAUnsubscribeDepthQuotesReq", symbolId=[sid])]
            self._api_._listen_(subscribe, unsubscribe, PROTO_OA_DEPTH_EVENT, _decode_, lambda update: None, limit=1, timeout=timeout)
            rows = sorted(book.values(), key=lambda row: (row[bid] is None, -(row[bid] or 0), row[ask] or 0))
            return self._api_.frame(rows, legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Depth Operation: Fetched {len(result)} depth quotes ({timer.result()})")
        return result