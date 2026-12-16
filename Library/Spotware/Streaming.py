"""Live streams of the Open API: ticks, live bars and market depth, each blocking until a limit, a timeout or a disconnection."""
from typing import Callable, Union

from Library.Market.Tick import TickAPI
from Library.Spotware.Messages import PROTO_OA_DEPTH_EVENT, PROTO_OA_SPOT_EVENT, ProtoOATrendbarPeriod
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class StreamingAPI(ServiceAPI):
    """The streaming calls of a session."""

    def ticks(self,
              symbols: Union[int, list[int]],
              callback: Callable,
              frame: bool = False,
              limit: Union[int, Missing] = MISSING,
              timeout: Union[float, None] = None,
              opened: Union[Callable, Missing] = MISSING) -> int:
        """
        Streams the price changes of some symbols, blocking until the limit, the timeout or a disconnection.

        Args:
            symbols: The broker's symbol numbers.
            callback: Receives each tick as a row, on the connection's own thread.
            frame: Whether each tick comes as a frame instead.
            limit: The number of ticks after which to stop.
            timeout: The seconds after which to stop.
            opened: Called once the server has taken the subscription.

        Returns:
            The number of ticks delivered.
        """
        ids = list(dict.fromkeys(int(i) for i in self._api_.flatten(symbols)))
        wanted = frozenset(ids)
        stamp, ask, bid = str(TickAPI.ID.Timestamp), str(TickAPI.ID.Ask), str(TickAPI.ID.Bid)
        def _decode_(payload) -> list:
            """Reads one spot event.

            Args:
                payload: The spot event.

            Returns:
                The tick as a row or a frame, or nothing when the symbol was not asked for or the event has neither side.
            """
            if payload.symbolId not in wanted or not (payload.HasField("bid") or payload.HasField("ask")): return []
            row = {
                "Symbol": int(payload.symbolId),
                stamp: self._api_._optional_(payload, "timestamp", self._api_._stamp_),
                ask: self._api_._optional_(payload, "ask", self._api_._price_),
                bid: self._api_._optional_(payload, "bid", self._api_._price_)
            }
            return [self._api_.frame([row]) if frame else row]
        subscribe = [self._api_._message_("ProtoOASubscribeSpotsReq", symbolId=ids, subscribeToSpotTimestamp=True)]
        unsubscribe = [self._api_._message_("ProtoOAUnsubscribeSpotsReq", symbolId=ids)]
        return self._api_._listen_(subscribe, unsubscribe, PROTO_OA_SPOT_EVENT, _decode_, callback, limit=limit, timeout=timeout, opened=opened)

    def bars(self,
             symbol: int,
             timeframe: Union[str, int],
             callback: Callable,
             frame: bool = False,
             limit: Union[int, Missing] = MISSING,
             timeout: Union[float, None] = None) -> int:
        """Streams the live bars of a symbol, blocking until the limit, the timeout or a disconnection.

        Args:
            symbol: The broker's symbol number.
            timeframe: The bar period.
            callback: Receives each bar update as a row, on the connection's own thread.
            frame: Whether each update comes as a frame instead.
            limit: The number of updates after which to stop.
            timeout: The seconds after which to stop.

        Returns:
            The number of updates delivered.
        """
        sid = int(symbol)
        period = self._api_.market._period_(timeframe)
        label = ProtoOATrendbarPeriod.Name(period)
        def _decode_(payload) -> list:
            """Reads one spot event into the updates of the streamed period.

            Args:
                payload: The spot event.

            Returns:
                The bar updates as rows or frames; none for another symbol.
            """
            if payload.symbolId != sid: return []
            rows = [self._api_.market._trendbar_(bar, sid, label) for bar in payload.trendbar if bar.period == period]
            return [self._api_.frame([row]) for row in rows] if frame else rows
        subscribe = [self._api_._message_("ProtoOASubscribeSpotsReq", symbolId=[sid], subscribeToSpotTimestamp=True), self._api_._message_("ProtoOASubscribeLiveTrendbarReq", period=period, symbolId=sid)]
        unsubscribe = [self._api_._message_("ProtoOAUnsubscribeLiveTrendbarReq", period=period, symbolId=sid), self._api_._message_("ProtoOAUnsubscribeSpotsReq", symbolId=[sid])]
        return self._api_._listen_(subscribe, unsubscribe, PROTO_OA_SPOT_EVENT, _decode_, callback, limit=limit, timeout=timeout)

    def depth(self,
              symbols: Union[int, list[int]],
              callback: Callable,
              frame: bool = False,
              limit: Union[int, Missing] = MISSING,
              timeout: Union[float, None] = None) -> int:
        """Streams the order book quotes of some symbols, blocking until the limit, the timeout or a disconnection.

        Args:
            symbols: The broker's symbol numbers.
            callback: Receives each change as rows, on the connection's own thread.
            frame: Whether each change comes as a frame instead.
            limit: The number of changes after which to stop.
            timeout: The seconds after which to stop.

        Returns:
            The number of changes delivered.
        """
        ids = [int(i) for i in self._api_.flatten(symbols)]
        ask, bid = str(TickAPI.ID.Ask), str(TickAPI.ID.Bid)
        def _decode_(payload) -> list:
            """Reads one depth event into new and deleted quotes.

            Args:
                payload: The depth event.

            Returns:
                One batch of rows (as a frame when asked) with an `Action` of `New` or `Deleted`; none for another symbol or an empty event.
            """
            if payload.symbolId not in ids: return []
            sid = int(payload.symbolId)
            rows = [{**self._api_.market._quote_(sid, quote), "Action": "New"} for quote in payload.newQuotes]
            rows += [{"Symbol": sid, "Quote": int(quote), "Size": None, bid: None, ask: None, "Action": "Deleted"} for quote in payload.deletedQuotes]
            if not rows: return []
            return [self._api_.frame(rows) if frame else rows]
        subscribe = [self._api_._message_("ProtoOASubscribeDepthQuotesReq", symbolId=ids)]
        unsubscribe = [self._api_._message_("ProtoOAUnsubscribeDepthQuotesReq", symbolId=ids)]
        return self._api_._listen_(subscribe, unsubscribe, PROTO_OA_DEPTH_EVENT, _decode_, callback, limit=limit, timeout=timeout)