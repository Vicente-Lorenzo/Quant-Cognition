"""The account side of the Open API: account info, positions, orders, deals, closed trades, unrealized profit and cash flow.

Each call returns a frame in the framework's column names; money amounts are divided by the message's money digits and volumes by 100.
"""
from typing import Union
from datetime import datetime

from Library.Database.Dataframe import pd, pl
from Library.Spotware.Messages import ProtoOATradeSide
from Library.Utility.Datetime import utc_now
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class BookAPI(ServiceAPI):
    """The account and trading-history calls of a session."""

    def _order_(self, order) -> dict:
        """Turns an order into a row.

        Args:
            order: The order message.

        Returns:
            The row: identifiers, side, volume, type, status, prices, protection, slippage, trigger method, timestamps and label.
        """
        api, trade = self._api_, order.tradeData
        return {
            "OrderID": order.orderId,
            "PositionID": api._optional_(order, "positionId"),
            "Symbol": trade.symbolId,
            "Direction": api._named_(trade, "tradeSide"),
            "Volume": api._units_(trade.volume),
            "OrderType": api._named_(order, "orderType"),
            "OrderStatus": api._named_(order, "orderStatus"),
            "TimeInForce": api._named_(order, "timeInForce"),
            "ExecutionPrice": api._optional_(order, "executionPrice"),
            "ExecutedVolume": api._optional_(order, "executedVolume", api._units_),
            "LimitPrice": api._optional_(order, "limitPrice"),
            "StopPrice": api._optional_(order, "stopPrice"),
            "StopLossPrice": api._optional_(order, "stopLoss"),
            "TakeProfitPrice": api._optional_(order, "takeProfit"),
            "RelativeStopLoss": api._optional_(order, "relativeStopLoss", api._price_),
            "RelativeTakeProfit": api._optional_(order, "relativeTakeProfit", api._price_),
            "BaseSlippagePrice": api._optional_(order, "baseSlippagePrice"),
            "SlippageInPoints": api._optional_(order, "slippageInPoints"),
            "ClosingOrder": order.closingOrder,
            "ClientOrderID": order.clientOrderId,
            "IsStopOut": order.isStopOut,
            "TrailingStopLoss": order.trailingStopLoss,
            "StopTriggerMethod": api._named_(order, "stopTriggerMethod"),
            "EntryTimestamp": api._stamp_(trade.openTimestamp),
            "ExpirationTimestamp": api._stamp_(order.expirationTimestamp),
            "LastUpdateTimestamp": api._stamp_(order.utcLastUpdateTimestamp),
            "Label": trade.label,
            "Comment": trade.comment
        }

    def _position_(self, position) -> dict:
        """Turns a position into a row.

        Args:
            position: The position message.

        Returns:
            The row: identifier, side, volume, entry, protection, swap, commission and used margin (money in units), label and comment.
        """
        api, trade, money = self._api_, position.tradeData, self._api_._money_(position)
        return {
            "PositionID": position.positionId,
            "Symbol": trade.symbolId,
            "Direction": api._named_(trade, "tradeSide"),
            "Volume": api._units_(trade.volume),
            "EntryTimestamp": api._stamp_(trade.openTimestamp),
            "EntryPrice": api._optional_(position, "price"),
            "StopLossPrice": api._optional_(position, "stopLoss"),
            "TakeProfitPrice": api._optional_(position, "takeProfit"),
            "SwapPnL": position.swap / money,
            "CommissionPnL": position.commission / money,
            "UsedMargin": position.usedMargin / money,
            "Label": trade.label,
            "Comment": trade.comment
        }

    def _trade_(self, deal) -> dict:
        """Turns a closing deal into a closed-trade row.

        Args:
            deal: A deal that closes a position.

        Returns:
            The row; the direction is the position's (the opposite of the closing deal's side) and the net profit is gross plus commission plus swap.
        """
        api, close, money = self._api_, deal.closePositionDetail, self._api_._money_(deal)
        gross, commission, swap = close.grossProfit / money, close.commission / money, close.swap / money
        return {
            "TradeID": deal.dealId,
            "PositionID": deal.positionId,
            "Symbol": deal.symbolId,
            "Direction": api._label_(ProtoOATradeSide.DESCRIPTOR, ProtoOATradeSide.SELL if deal.tradeSide == ProtoOATradeSide.BUY else ProtoOATradeSide.BUY),
            "Volume": api._units_(close.closedVolume if close.HasField("closedVolume") else deal.filledVolume),
            "EntryPrice": close.entryPrice,
            "ExitPrice": api._optional_(deal, "executionPrice"),
            "ExitTimestamp": api._stamp_(deal.executionTimestamp),
            "GrossPnL": gross,
            "CommissionPnL": commission,
            "SwapPnL": swap,
            "NetPnL": (close.grossProfit + close.commission + close.swap) / money,
            "ExitBalance": close.balance / money
        }

    def _deal_(self, deal) -> dict:
        """Turns a deal into a row, with the closing details when it closes a position.

        Args:
            deal: The deal message.

        Returns:
            The row; the closing columns are `None` for a deal that does not close.
        """
        api, money = self._api_, self._api_._money_(deal)
        closing = deal.HasField("closePositionDetail")
        close = deal.closePositionDetail if closing else None
        return {
            "DealID": deal.dealId,
            "OrderID": deal.orderId,
            "PositionID": deal.positionId,
            "Symbol": deal.symbolId,
            "Direction": api._named_(deal, "tradeSide"),
            "Volume": api._units_(deal.filledVolume),
            "Status": api._named_(deal, "dealStatus"),
            "ExecutionPrice": api._optional_(deal, "executionPrice"),
            "ExecutionTimestamp": api._stamp_(deal.executionTimestamp),
            "CreateTimestamp": api._stamp_(deal.createTimestamp),
            "Commission": deal.commission / money,
            "Closing": closing,
            "EntryPrice": close.entryPrice if closing else None,
            "ClosedVolume": api._units_(close.closedVolume) if closing and close.HasField("closedVolume") else None,
            "GrossPnL": close.grossProfit / money if closing else None,
            "SwapPnL": close.swap / money if closing else None,
            "ClosingCommission": close.commission / money if closing else None,
            "Balance": close.balance / money if closing else None
        }

    def _paged_(self, request: str, field: str, key: str, start: datetime, stop: Union[datetime, None], **fields) -> list:
        """Collects every item of a time-windowed list, following the server's paging.

        Each page that has more moves the upper bound back to its oldest update; items are kept once by key.

        Args:
            request: The request class.
            field: The reply field that holds the items.
            key: The item field that identifies it.
            start: The first moment.
            stop: The last moment; `None` is now.
            **fields: Further request fields.

        Returns:
            The items.
        """
        api = self._api_
        lower, upper, found = api._epoch_(start), api._epoch_(stop or utc_now()), {}
        while True:
            response = api._request_(request, fromTimestamp=lower, toTimestamp=upper, **fields)
            items, known = getattr(response, field), len(found)
            for item in items: found.setdefault(getattr(item, key), item)
            if not response.hasMore or not items: return list(found.values())
            upper = min(min(item.utcLastUpdateTimestamp for item in items), upper) - (0 if len(found) > known else 1)
            if upper < lower: return list(found.values())

    def _cashflow_(self, entry) -> dict:
        """Turns a balance history entry into a row.

        Args:
            entry: The deposit or withdrawal message.

        Returns:
            The row: id, operation, balance, delta, optional equity and version, timestamp, note and money digits.
        """
        api, money = self._api_, self._api_._money_(entry)
        return {
            "BalanceHistoryId": entry.balanceHistoryId,
            "OperationType": api._named_(entry, "operationType"),
            "Balance": entry.balance / money,
            "Delta": entry.delta / money,
            "Equity": api._optional_(entry, "equity", lambda equity: equity / money),
            "BalanceVersion": api._optional_(entry, "balanceVersion"),
            "ChangeBalanceTimestamp": api._stamp_(entry.changeBalanceTimestamp),
            "ExternalNote": api._optional_(entry, "externalNote"),
            "MoneyDigits": api._digits_(entry)
        }

    def account(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the trading account's details.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row: account id and type, margin mode, balance, leverage, broker, deposit asset, login, registration and money digits.
        """
        def _fetch_():
            """Requests the trader and shapes it into a one-row frame."""
            api = self._api_
            trader = api._request_("ProtoOATraderReq").trader
            row = {
                "AccountID": trader.ctidTraderAccountId,
                "AccountType": api._named_(trader, "accountType"),
                "MarginMode": api._named_(trader, "totalMarginCalculationType"),
                "Balance": trader.balance / api._money_(trader),
                "Leverage": api._units_(trader.leverageInCents),
                "BrokerName": api._optional_(trader, "brokerName"),
                "DepositAssetID": trader.depositAssetId,
                "TraderLogin": api._optional_(trader, "traderLogin"),
                "Registration": api._stamp_(trader.registrationTimestamp) if trader.HasField("registrationTimestamp") else None,
                "MoneyDigits": api._digits_(trader)
            }
            return api.frame([row], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Account Operation: Fetched account info ({timer.result()}) · {result['AccountType'][0]} · {result['MarginMode'][0]} Margin")
        return result

    def accounts(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the accounts the access token reaches.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per account: `AccountID`, `IsLive` and `TraderLogin`.
        """
        def _fetch_():
            """Requests the account list of the access token and shapes it into a frame."""
            api = self._api_
            response = api._request_("ProtoOAGetAccountListByAccessTokenReq", accessToken=api._access_token_)
            rows = [{"AccountID": account.ctidTraderAccountId, "IsLive": account.isLive, "TraderLogin": api._optional_(account, "traderLogin")} for account in response.ctidTraderAccount]
            return api.frame(rows, legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Accounts Operation: Fetched {len(result)} accounts ({timer.result()})")
        return result

    def order(self,
              id: int,
              legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches one order.

        Args:
            id: The order's id.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            A one-row frame, empty when the order is not found.
        """
        def _fetch_():
            """Requests the order's details and shapes them into a frame."""
            response = self._api_._request_("ProtoOAOrderDetailsReq", orderId=int(id))
            rows = [self._order_(response.order)] if response.HasField("order") else []
            return self._api_.frame(rows, legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Order Operation: Fetched order {id} ({timer.result()})")
        return result

    def orders(self,
               start: Union[datetime, None] = None,
               stop: Union[datetime, None] = None,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches orders: the open ones, or those updated in a period.

        Args:
            start: The first moment of a period; `None` fetches the open orders.
            stop: The last moment of the period; `None` is now.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        def _fetch_():
            """Requests the open orders, or the period's orders page by page."""
            api = self._api_
            if start is None: return api.frame([self._order_(order) for order in api._request_("ProtoOAReconcileReq").order], legacy=legacy)
            return api.frame([self._order_(order) for order in self._paged_("ProtoOAOrderListReq", "order", "orderId", start, stop)], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Orders Operation: Fetched {len(result)} orders ({timer.result()})")
        return result

    def position(self,
                 id: int,
                 legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches one open position.

        Args:
            id: The position's id.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            A one-row frame, empty when the position is not open.
        """
        def _fetch_():
            """Requests the open positions and keeps the one asked for."""
            response = self._api_._request_("ProtoOAReconcileReq")
            return self._api_.frame([self._position_(position) for position in response.position if position.positionId == int(id)], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Position Operation: Fetched position {id} ({timer.result()})")
        return result

    def positions(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the open positions.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per position.
        """
        def _fetch_():
            """Requests the open positions and shapes them into a frame."""
            response = self._api_._request_("ProtoOAReconcileReq")
            return self._api_.frame([self._position_(position) for position in response.position], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Positions Operation: Fetched {len(result)} positions ({timer.result()})")
        return result

    def trade(self,
              id: int,
              start: datetime,
              stop: Union[datetime, None] = None,
              legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches one closed trade.

        Args:
            id: The id of the deal that closed the position.
            start: The first moment of the search.
            stop: The last moment; `None` is now.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            A one-row frame, empty when no such closing deal is in the period.
        """
        def _fetch_():
            """Requests the period's deals and keeps the closing deal asked for."""
            deals = self._paged_("ProtoOADealListReq", "deal", "dealId", start, stop)
            return self._api_.frame([self._trade_(deal) for deal in deals if deal.dealId == int(id) and deal.HasField("closePositionDetail")], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Trade Operation: Fetched trade {id} ({timer.result()})")
        return result

    def trades(self,
               start: datetime,
               stop: Union[datetime, None] = None,
               rows: int = 1000,
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the closed trades of a period.

        Args:
            start: The first moment.
            stop: The last moment; `None` is now.
            rows: The most deals a page holds.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per deal that closed a position.
        """
        def _fetch_():
            """Requests the period's deals and keeps the closing ones."""
            deals = self._paged_("ProtoOADealListReq", "deal", "dealId", start, stop, maxRows=int(rows))
            return self._api_.frame([self._trade_(deal) for deal in deals if deal.HasField("closePositionDetail")], legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Trades Operation: Fetched {len(result)} trades ({timer.result()})")
        return result

    def deals(self,
              start: datetime,
              stop: Union[datetime, None] = None,
              rows: int = 1000,
              legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches every deal of a period.

        Args:
            start: The first moment.
            stop: The last moment; `None` is now.
            rows: The most deals a page holds.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per deal, in execution order.
        """
        def _fetch_():
            """Requests the period's deals and sorts them by execution."""
            deals = self._paged_("ProtoOADealListReq", "deal", "dealId", start, stop, maxRows=int(rows))
            return self._api_.frame(sorted((self._deal_(deal) for deal in deals), key=lambda row: (row["ExecutionTimestamp"] or row["CreateTimestamp"], row["DealID"])), legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Deals Operation: Fetched {len(result)} deals ({timer.result()})")
        return result

    def pnl(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the unrealized profit of the open positions.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per position: `PositionID`, `GrossPnL` and `NetPnL`.
        """
        def _fetch_():
            """Requests the unrealized profit and shapes it into a frame."""
            response = self._api_._request_("ProtoOAGetPositionUnrealizedPnLReq")
            money = self._api_._money_(response)
            rows = [{"PositionID": position.positionId, "GrossPnL": position.grossUnrealizedPnL / money, "NetPnL": position.netUnrealizedPnL / money} for position in response.positionUnrealizedPnL]
            return self._api_.frame(rows, legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"PnL Operation: Fetched {len(result)} unrealized PnL rows ({timer.result()})")
        return result

    def cashflow(self,
                 start: datetime,
                 stop: Union[datetime, None] = None,
                 legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the deposits and withdrawals of a period.

        Args:
            start: The first moment.
            stop: The last moment; `None` is now.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per balance history entry.
        """
        def _fetch_():
            """Requests the period one week at a time, as the server allows, keeping each entry once."""
            api = self._api_
            lower, upper = api._epoch_(start), api._epoch_(stop or utc_now())
            entries = {}
            for window in range(lower, upper, 604800000):
                response = api._request_("ProtoOACashFlowHistoryListReq", fromTimestamp=window, toTimestamp=min(window + 604800000, upper))
                entries.update({entry.balanceHistoryId: self._cashflow_(entry) for entry in response.depositWithdraw})
            return api.frame(list(entries.values()), legacy=legacy)
        timer, result = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"CashFlow Operation: Fetched {len(result)} cash flow entries ({timer.result()})")
        return result