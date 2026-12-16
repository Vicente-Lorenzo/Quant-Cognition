"""Order execution through the Open API: market, range, limit, stop and stop-limit orders, order and position changes, and closing.

Every public call takes a scalar or a sequence for each argument (scalars are repeated to the longest sequence) and returns one row
per order with the server's answer: response type, execution type, order, position and deal ids, and an error code and description.
"""
import time
import threading

from typing import Union
from datetime import datetime
from collections.abc import Sequence

from Library.Database.Dataframe import pd, pl
from Library.Book.Order import TimeInForce
from Library.Spotware.Messages import PROTO_OA_EXECUTION_EVENT, ProtoOAExecutionEvent, ProtoOAOrderErrorEvent, ProtoOAOrderType, ProtoOATimeInForce, ProtoOATradeSide
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class ExecutionAPI(ServiceAPI):
    """The order calls of a session."""

    @staticmethod
    def _is_seq_(value) -> bool:
        """Tells whether a value is a sequence other than text.

        Args:
            value: The value.
        """
        return isinstance(value, Sequence) and not isinstance(value, (str, bytes))

    @staticmethod
    def _keep_(fields: dict, current, *names: str) -> dict:
        """Copies fields of the current state into a modification that does not set them, because an amendment replaces what it omits.

        Args:
            fields: The modification's fields, updated in place.
            current: The order or position as the server holds it.
            *names: The fields to keep.

        Returns:
            The fields.
        """
        for name in names:
            if name not in fields and current.HasField(name): fields[name] = getattr(current, name)
        return fields

    @classmethod
    def _broadcast_(cls, **kwargs) -> list[dict]:
        """Expands scalar and sequence arguments into one set of arguments per order.

        Args:
            **kwargs: The arguments; a sequence has one element per order.

        Returns:
            The argument sets.

        Raises:
            ValueError: If the sequences differ in length.
        """
        lengths = {len(v) for v in kwargs.values() if cls._is_seq_(v)}
        if not lengths: return [kwargs]
        if len(lengths) > 1: raise ValueError(f"Batch Operation: Failed · Mismatched lengths {sorted(lengths)}")
        n = lengths.pop()
        return [{k: (v[i] if cls._is_seq_(v) else v) for k, v in kwargs.items()} for i in range(n)]

    @staticmethod
    def _patience_() -> float:
        """Returns the seconds an order waits for a pending stop loss or take profit to leave the symbol."""
        return 3.5

    def _submit_(self, name: str, **fields):
        """
        Sends an order message, and sends it again when the server refuses it because a stop loss or take profit on the symbol
        is still being cancelled: each execution event may be that cancellation, so each one is worth another try.

        Args:
            name: The message name.
            **fields: The message fields.

        Returns:
            The server's answer; the refusal itself when the symbol does not settle in time.
        """
        settled, deadline = threading.Event(), time.monotonic() + self._patience_()
        def _hear_(message) -> None:
            """Marks the symbol as settled when any execution event arrives.

            Args:
                message: The message from the server.
            """
            if message.payloadType == PROTO_OA_EXECUTION_EVENT: settled.set()
        self._api_._subscribe_(_hear_)
        try:
            waiting = True
            while True:
                # Cleared before sending: an event that arrives while the refusal travels back still counts
                settled.clear()
                payload = self._api_._request_(name, **fields)
                if not waiting or not isinstance(payload, ProtoOAOrderErrorEvent) or payload.errorCode != "CONCURRENT_MODIFICATION": return payload
                self._log_.warning(lambda: f"Request Operation: Deferred ({name}) · CONCURRENT_MODIFICATION · Waiting for the Pending Order")
                # An event that never comes costs one last try, not the order
                waiting = settled.wait(max(deadline - time.monotonic(), 0))
        finally: self._api_._unsubscribe_(_hear_)

    def _execution_(self, payload) -> dict:
        """Reads the server's answer to an order request into a row.

        Args:
            payload: The answer: an execution event, an order error, or `None`.

        Returns:
            The row: `ResponseType`, `ExecutionType`, `OrderID`, `PositionID`, `DealID`, `ErrorCode` and `Description`.
        """
        row = {"ResponseType": type(payload).__name__ if payload is not None else "", "ExecutionType": None, "OrderID": None, "PositionID": None, "DealID": None, "ErrorCode": None, "Description": None}
        if isinstance(payload, ProtoOAExecutionEvent):
            row["ExecutionType"] = self._api_._named_(payload, "executionType")
            if payload.HasField("order"): row["OrderID"] = payload.order.orderId
            if payload.HasField("position"): row["PositionID"] = payload.position.positionId
            if payload.HasField("deal"):
                row["DealID"] = payload.deal.dealId
                row["OrderID"] = row["OrderID"] or payload.deal.orderId
                row["PositionID"] = row["PositionID"] or payload.deal.positionId
            row["ErrorCode"] = self._api_._optional_(payload, "errorCode")
        elif isinstance(payload, ProtoOAOrderErrorEvent):
            row["ErrorCode"] = payload.errorCode
            row["OrderID"] = self._api_._optional_(payload, "orderId") or None
            row["PositionID"] = self._api_._optional_(payload, "positionId") or None
            row["Description"] = self._api_._optional_(payload, "description")
        return row

    def _order_(self,
                order_type: Union[str, int],
                side: Union[str, int],
                symbol: int,
                volume: float,
                *,
                limit_price: Union[float, None] = None,
                stop_price: Union[float, None] = None,
                base_slippage_price: Union[float, None] = None,
                slippage_points: Union[int, None] = None,
                stop_loss: Union[float, None] = None,
                take_profit: Union[float, None] = None,
                relative_stop_loss: Union[float, None, Missing] = MISSING,
                relative_take_profit: Union[float, None, Missing] = MISSING,
                time_in_force: Union[str, int, TimeInForce, None] = None,
                expiration: Union[datetime, None] = None,
                label: Union[str, None] = None,
                comment: Union[str, None] = None,
                client_order_id: Union[str, None] = None,
                position_id: Union[int, None] = None,
                trailing: bool = False,
                guaranteed: bool = False) -> dict:
        """Places one order.

        Args:
            order_type: The order type, by name or number.
            side: `Buy` or `Sell`, by name or number.
            symbol: The broker's symbol number.
            volume: The volume in units.
            limit_price: The limit price.
            stop_price: The stop price.
            base_slippage_price: The base price of a range order.
            slippage_points: The slippage allowed, in points.
            stop_loss: The absolute stop loss.
            take_profit: The absolute take profit.
            relative_stop_loss: The stop loss as a distance from the entry; `MISSING` and `None` send none.
            relative_take_profit: The take profit as a distance from the entry; `MISSING` and `None` send none.
            time_in_force: How long the order lasts.
            expiration: When the order lapses.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            position_id: The position the order belongs to.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.

        Returns:
            The answer's row.
        """
        api = self._api_
        fields = {"symbolId": int(symbol), "orderType": api._code_(ProtoOAOrderType, order_type), "tradeSide": api._code_(ProtoOATradeSide, side), "volume": api._cents_(volume)}
        if limit_price is not None: fields["limitPrice"] = float(limit_price)
        if stop_price is not None: fields["stopPrice"] = float(stop_price)
        if base_slippage_price is not None: fields["baseSlippagePrice"] = float(base_slippage_price)
        if slippage_points is not None: fields["slippageInPoints"] = int(slippage_points)
        if stop_loss is not None: fields["stopLoss"] = float(stop_loss)
        if take_profit is not None: fields["takeProfit"] = float(take_profit)
        if relative_stop_loss is not None and relative_stop_loss is not MISSING: fields["relativeStopLoss"] = api._relative_(relative_stop_loss)
        if relative_take_profit is not None and relative_take_profit is not MISSING: fields["relativeTakeProfit"] = api._relative_(relative_take_profit)
        if time_in_force is not None: fields["timeInForce"] = api._code_(ProtoOATimeInForce, time_in_force)
        if expiration is not None: fields["expirationTimestamp"] = api._epoch_(expiration)
        if label is not None: fields["label"] = str(label)
        if comment is not None: fields["comment"] = str(comment)
        if client_order_id is not None: fields["clientOrderId"] = str(client_order_id)
        if position_id is not None: fields["positionId"] = int(position_id)
        if trailing: fields["trailingStopLoss"] = True
        if guaranteed: fields["guaranteedStopLoss"] = True
        return self._execution_(self._submit_("ProtoOANewOrderReq", **fields))

    def _modify_order_(self,
                       order: int,
                       volume: Union[float, None] = None,
                       limit_price: Union[float, None] = None,
                       stop_price: Union[float, None] = None,
                       stop_loss: Union[float, None] = None,
                       take_profit: Union[float, None] = None,
                       expiration: Union[datetime, None] = None,
                       slippage_points: Union[int, None] = None,
                       trailing: Union[bool, None] = None,
                       guaranteed: Union[bool, None] = None) -> dict:
        """Amends one pending order, keeping the fields it does not change.

        Args:
            order: The order's id.
            volume: The new volume in units.
            limit_price: The new limit price.
            stop_price: The new stop price.
            stop_loss: The new stop loss.
            take_profit: The new take profit.
            expiration: The new expiry.
            slippage_points: The new slippage allowed.
            trailing: The new trailing flag.
            guaranteed: The new guaranteed flag.

        Returns:
            The answer's row.
        """
        api = self._api_
        fields = {"orderId": int(order)}
        if volume is not None: fields["volume"] = api._cents_(volume)
        if limit_price is not None: fields["limitPrice"] = float(limit_price)
        if stop_price is not None: fields["stopPrice"] = float(stop_price)
        if stop_loss is not None: fields["stopLoss"] = float(stop_loss)
        if take_profit is not None: fields["takeProfit"] = float(take_profit)
        if expiration is not None: fields["expirationTimestamp"] = api._epoch_(expiration)
        if slippage_points is not None: fields["slippageInPoints"] = int(slippage_points)
        if trailing is not None: fields["trailingStopLoss"] = bool(trailing)
        if guaranteed is not None: fields["guaranteedStopLoss"] = bool(guaranteed)
        current = api._request_("ProtoOAOrderDetailsReq", orderId=int(order)).order
        self._keep_(fields, current, "limitPrice", "stopPrice", "slippageInPoints", "stopLoss", "takeProfit", "expirationTimestamp", "trailingStopLoss", "stopTriggerMethod")
        if "stopLoss" not in fields: self._keep_(fields, current, "relativeStopLoss")
        if "takeProfit" not in fields: self._keep_(fields, current, "relativeTakeProfit")
        return self._execution_(self._submit_("ProtoOAAmendOrderReq", **fields))

    def _modify_position_(self,
                          position: int,
                          stop_loss: Union[float, None] = None,
                          take_profit: Union[float, None] = None,
                          trailing: Union[bool, None] = None,
                          guaranteed: Union[bool, None] = None) -> dict:
        """Amends the stop loss and take profit of one position, keeping what it does not change.

        Args:
            position: The position's id.
            stop_loss: The new stop loss.
            take_profit: The new take profit.
            trailing: The new trailing flag.
            guaranteed: The new guaranteed flag.

        Returns:
            The answer's row.
        """
        fields = {"positionId": int(position)}
        if stop_loss is not None: fields["stopLoss"] = float(stop_loss)
        if take_profit is not None: fields["takeProfit"] = float(take_profit)
        if trailing is not None: fields["trailingStopLoss"] = bool(trailing)
        if guaranteed is not None: fields["guaranteedStopLoss"] = bool(guaranteed)
        current = next((item for item in self._api_._request_("ProtoOAReconcileReq").position if item.positionId == int(position)), None)
        if current is not None: self._keep_(fields, current, "stopLoss", "takeProfit", "guaranteedStopLoss", "trailingStopLoss", "stopLossTriggerMethod")
        return self._execution_(self._submit_("ProtoOAAmendPositionSLTPReq", **fields))

    def _close_order_(self, order: int) -> dict:
        """Cancels one order.

        Args:
            order: The order's id.

        Returns:
            The answer's row.
        """
        return self._execution_(self._submit_("ProtoOACancelOrderReq", orderId=int(order)))

    def _close_position_(self, position: int, volume: float) -> dict:
        """Closes a volume of one position.

        Args:
            position: The position's id.
            volume: The volume to close in units.

        Returns:
            The answer's row.
        """
        return self._execution_(self._submit_("ProtoOAClosePositionReq", positionId=int(position), volume=self._api_._cents_(volume)))

    def _resolve_orders_(self, order: Union[int, Sequence[int], None]) -> list[int]:
        """Lists the orders to cancel.

        Args:
            order: An id, ids, or `None` for every open order.

        Returns:
            The ids.
        """
        if order is None:
            orders = self._api_.book.orders(legacy=False)
            return [] if orders.is_empty() else orders["OrderID"].to_list()
        return [int(i) for i in order] if self._is_seq_(order) else [int(order)]

    def _resolve_positions_(self,
                            position: Union[int, Sequence[int], None],
                            volume: Union[float, Sequence[float], None]) -> list[tuple[int, float]]:
        """Lists the positions to close with the volume of each.

        Args:
            position: An id, ids, or `None` for every open position.
            volume: A volume for all, one per position, or `None` for each position's whole volume.

        Returns:
            The `(id, volume)` pairs.

        Raises:
            LookupError: If a position asked for with no volume is not open.
            ValueError: If the volumes and positions differ in number.
        """
        if position is None:
            positions = self._api_.book.positions(legacy=False)
            return [] if positions.is_empty() else list(zip(positions["PositionID"].to_list(), positions["Volume"].to_list()))
        ids = [int(i) for i in position] if self._is_seq_(position) else [int(position)]
        if volume is None:
            positions = self._api_.book.positions(legacy=False)
            volumes = {} if positions.is_empty() else dict(zip(positions["PositionID"].to_list(), positions["Volume"].to_list()))
            missing = [str(i) for i in ids if i not in volumes]
            if missing: raise LookupError(f"Close Position Operation: Failed · Position {' · '.join(missing)} is not open")
            return [(i, volumes[i]) for i in ids]
        if not self._is_seq_(volume): return [(i, volume) for i in ids]
        if len(volume) != len(ids): raise ValueError(f"Batch Operation: Failed · Mismatched lengths position ({len(ids)}) volume ({len(volume)})")
        return list(zip(ids, volume))

    def _place_(self, operation: str, order_type: str, batches: list[dict], legacy: Union[bool, Missing]) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places a batch of orders of one type.

        Args:
            operation: The name used in the log.
            order_type: The Open API order type.
            batches: The arguments of each order.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        timer, result = super()._fetch_(callback=lambda: self._api_.frame([self._order_(order_type, **batch) for batch in batches], legacy=legacy))
        self._log_.info(lambda: f"{operation} Operation: Placed {len(result)} orders ({timer.result()})")
        return result

    def market_order(self,
                     side: Union[str, int, Sequence[Union[str, int]]],
                     symbol: Union[int, Sequence[int]],
                     volume: Union[float, Sequence[float]],
                     relative_stop_loss: Union[float, Sequence[float], None, Missing] = MISSING,
                     relative_take_profit: Union[float, Sequence[float], None, Missing] = MISSING,
                     label: Union[str, Sequence[str], None] = None,
                     comment: Union[str, Sequence[str], None] = None,
                     client_order_id: Union[str, Sequence[str], None] = None,
                     trailing: Union[bool, Sequence[bool]] = False,
                     guaranteed: Union[bool, Sequence[bool]] = False,
                     legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market orders.

        Args:
            side: `Buy` or `Sell`.
            symbol: The broker's symbol number.
            volume: The volume in units.
            relative_stop_loss: The stop loss as a distance from the entry.
            relative_take_profit: The take profit as a distance from the entry.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(side=side, symbol=symbol, volume=volume, relative_stop_loss=relative_stop_loss, relative_take_profit=relative_take_profit, label=label, comment=comment, client_order_id=client_order_id, trailing=trailing, guaranteed=guaranteed)
        return self._place_("Market Order", "Market", batches, legacy)

    def range_order(self,
                    side: Union[str, int, Sequence[Union[str, int]]],
                    symbol: Union[int, Sequence[int]],
                    volume: Union[float, Sequence[float]],
                    base_price: Union[float, Sequence[float]],
                    slippage_points: Union[int, Sequence[int]],
                    relative_stop_loss: Union[float, Sequence[float], None, Missing] = MISSING,
                    relative_take_profit: Union[float, Sequence[float], None, Missing] = MISSING,
                    label: Union[str, Sequence[str], None] = None,
                    comment: Union[str, Sequence[str], None] = None,
                    client_order_id: Union[str, Sequence[str], None] = None,
                    trailing: Union[bool, Sequence[bool]] = False,
                    guaranteed: Union[bool, Sequence[bool]] = False,
                    legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market-range orders, which fill within a slippage of a base price.

        Args:
            side: `Buy` or `Sell`.
            symbol: The broker's symbol number.
            volume: The volume in units.
            base_price: The price the slippage is measured from.
            slippage_points: The slippage allowed, in points.
            relative_stop_loss: The stop loss as a distance from the entry.
            relative_take_profit: The take profit as a distance from the entry.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(side=side, symbol=symbol, volume=volume, base_slippage_price=base_price, slippage_points=slippage_points, relative_stop_loss=relative_stop_loss, relative_take_profit=relative_take_profit, label=label, comment=comment, client_order_id=client_order_id, trailing=trailing, guaranteed=guaranteed)
        return self._place_("Range Order", "MarketRange", batches, legacy)

    def limit_order(self,
                    side: Union[str, int, Sequence[Union[str, int]]],
                    symbol: Union[int, Sequence[int]],
                    volume: Union[float, Sequence[float]],
                    price: Union[float, Sequence[float]],
                    stop_loss: Union[float, Sequence[float], None] = None,
                    take_profit: Union[float, Sequence[float], None] = None,
                    time_in_force: Union[str, int, TimeInForce, Sequence[Union[str, int, TimeInForce]], None] = TimeInForce.GoodTillCancel,
                    expiration: Union[datetime, Sequence[datetime], None] = None,
                    label: Union[str, Sequence[str], None] = None,
                    comment: Union[str, Sequence[str], None] = None,
                    client_order_id: Union[str, Sequence[str], None] = None,
                    trailing: Union[bool, Sequence[bool]] = False,
                    guaranteed: Union[bool, Sequence[bool]] = False,
                    legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places limit orders.

        Args:
            side: `Buy` or `Sell`.
            symbol: The broker's symbol number.
            volume: The volume in units.
            price: The limit price.
            stop_loss: The absolute stop loss.
            take_profit: The absolute take profit.
            time_in_force: How long the order lasts.
            expiration: When the order lapses.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(side=side, symbol=symbol, volume=volume, limit_price=price, stop_loss=stop_loss, take_profit=take_profit, time_in_force=time_in_force, expiration=expiration, label=label, comment=comment, client_order_id=client_order_id, trailing=trailing, guaranteed=guaranteed)
        return self._place_("Limit Order", "Limit", batches, legacy)

    def stop_order(self,
                   side: Union[str, int, Sequence[Union[str, int]]],
                   symbol: Union[int, Sequence[int]],
                   volume: Union[float, Sequence[float]],
                   price: Union[float, Sequence[float]],
                   stop_loss: Union[float, Sequence[float], None] = None,
                   take_profit: Union[float, Sequence[float], None] = None,
                   time_in_force: Union[str, int, TimeInForce, Sequence[Union[str, int, TimeInForce]], None] = TimeInForce.GoodTillCancel,
                   expiration: Union[datetime, Sequence[datetime], None] = None,
                   label: Union[str, Sequence[str], None] = None,
                   comment: Union[str, Sequence[str], None] = None,
                   client_order_id: Union[str, Sequence[str], None] = None,
                   trailing: Union[bool, Sequence[bool]] = False,
                   guaranteed: Union[bool, Sequence[bool]] = False,
                   legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop orders.

        Args:
            side: `Buy` or `Sell`.
            symbol: The broker's symbol number.
            volume: The volume in units.
            price: The stop price.
            stop_loss: The absolute stop loss.
            take_profit: The absolute take profit.
            time_in_force: How long the order lasts.
            expiration: When the order lapses.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(side=side, symbol=symbol, volume=volume, stop_price=price, stop_loss=stop_loss, take_profit=take_profit, time_in_force=time_in_force, expiration=expiration, label=label, comment=comment, client_order_id=client_order_id, trailing=trailing, guaranteed=guaranteed)
        return self._place_("Stop Order", "Stop", batches, legacy)

    def stop_limit_order(self,
                         side: Union[str, int, Sequence[Union[str, int]]],
                         symbol: Union[int, Sequence[int]],
                         volume: Union[float, Sequence[float]],
                         price: Union[float, Sequence[float]],
                         slippage_points: Union[int, Sequence[int]],
                         stop_loss: Union[float, Sequence[float], None] = None,
                         take_profit: Union[float, Sequence[float], None] = None,
                         time_in_force: Union[str, int, TimeInForce, Sequence[Union[str, int, TimeInForce]], None] = TimeInForce.GoodTillCancel,
                         expiration: Union[datetime, Sequence[datetime], None] = None,
                         label: Union[str, Sequence[str], None] = None,
                         comment: Union[str, Sequence[str], None] = None,
                         client_order_id: Union[str, Sequence[str], None] = None,
                         trailing: Union[bool, Sequence[bool]] = False,
                         guaranteed: Union[bool, Sequence[bool]] = False,
                         legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop-limit orders.

        Args:
            side: `Buy` or `Sell`.
            symbol: The broker's symbol number.
            volume: The volume in units.
            price: The stop price.
            slippage_points: The slippage allowed, in points.
            stop_loss: The absolute stop loss.
            take_profit: The absolute take profit.
            time_in_force: How long the order lasts.
            expiration: When the order lapses.
            label: The order's label.
            comment: The order's comment.
            client_order_id: The caller's order id.
            trailing: Whether the stop loss trails.
            guaranteed: Whether the stop loss is guaranteed.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(side=side, symbol=symbol, volume=volume, stop_price=price, slippage_points=slippage_points, stop_loss=stop_loss, take_profit=take_profit, time_in_force=time_in_force, expiration=expiration, label=label, comment=comment, client_order_id=client_order_id, trailing=trailing, guaranteed=guaranteed)
        return self._place_("Stop Limit Order", "StopLimit", batches, legacy)

    def market_buy_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market buy orders; the arguments are those of `market_order` after the side."""
        return self.market_order("Buy", *args, **kwargs)

    def market_sell_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market sell orders; the arguments are those of `market_order` after the side."""
        return self.market_order("Sell", *args, **kwargs)

    def range_buy_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market-range buy orders; the arguments are those of `range_order` after the side."""
        return self.range_order("Buy", *args, **kwargs)

    def range_sell_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places market-range sell orders; the arguments are those of `range_order` after the side."""
        return self.range_order("Sell", *args, **kwargs)

    def limit_buy_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places limit buy orders; the arguments are those of `limit_order` after the side."""
        return self.limit_order("Buy", *args, **kwargs)

    def limit_sell_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places limit sell orders; the arguments are those of `limit_order` after the side."""
        return self.limit_order("Sell", *args, **kwargs)

    def stop_buy_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop buy orders; the arguments are those of `stop_order` after the side."""
        return self.stop_order("Buy", *args, **kwargs)

    def stop_sell_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop sell orders; the arguments are those of `stop_order` after the side."""
        return self.stop_order("Sell", *args, **kwargs)

    def stop_limit_buy_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop-limit buy orders; the arguments are those of `stop_limit_order` after the side."""
        return self.stop_limit_order("Buy", *args, **kwargs)

    def stop_limit_sell_order(self, *args, **kwargs) -> Union[pd.DataFrame, pl.DataFrame]:
        """Places stop-limit sell orders; the arguments are those of `stop_limit_order` after the side."""
        return self.stop_limit_order("Sell", *args, **kwargs)

    def modify_order(self,
                     order: Union[int, Sequence[int]],
                     volume: Union[float, Sequence[float], None] = None,
                     limit_price: Union[float, Sequence[float], None] = None,
                     stop_price: Union[float, Sequence[float], None] = None,
                     stop_loss: Union[float, Sequence[float], None] = None,
                     take_profit: Union[float, Sequence[float], None] = None,
                     expiration: Union[datetime, Sequence[datetime], None] = None,
                     slippage_points: Union[int, Sequence[int], None] = None,
                     trailing: Union[bool, Sequence[bool], None] = None,
                     guaranteed: Union[bool, Sequence[bool], None] = None,
                     legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Amends pending orders; only the fields given change.

        Args:
            order: The order's id.
            volume: The new volume in units.
            limit_price: The new limit price.
            stop_price: The new stop price.
            stop_loss: The new stop loss.
            take_profit: The new take profit.
            expiration: The new expiry.
            slippage_points: The new slippage allowed.
            trailing: The new trailing flag.
            guaranteed: The new guaranteed flag.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        batches = self._broadcast_(order=order, volume=volume, limit_price=limit_price, stop_price=stop_price, stop_loss=stop_loss, take_profit=take_profit, expiration=expiration, slippage_points=slippage_points, trailing=trailing, guaranteed=guaranteed)
        timer, result = super()._fetch_(callback=lambda: self._api_.frame([self._modify_order_(**batch) for batch in batches], legacy=legacy))
        self._log_.info(lambda: f"Modify Order Operation: Modified {len(result)} orders ({timer.result()})")
        return result

    def close_order(self,
                    order: Union[int, Sequence[int], None] = None,
                    legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Cancels orders.

        Args:
            order: The order's id, ids, or `None` for every open order.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per order.
        """
        timer, result = super()._fetch_(callback=lambda: self._api_.frame([self._close_order_(order=i) for i in self._resolve_orders_(order)], legacy=legacy))
        self._log_.info(lambda: f"Close Order Operation: Cancelled {len(result)} orders ({timer.result()})")
        return result

    def modify_position(self,
                        position: Union[int, Sequence[int]],
                        stop_loss: Union[float, Sequence[float], None] = None,
                        take_profit: Union[float, Sequence[float], None] = None,
                        trailing: Union[bool, Sequence[bool], None] = None,
                        guaranteed: Union[bool, Sequence[bool], None] = None,
                        legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Amends the protection of positions; only the fields given change.

        Args:
            position: The position's id.
            stop_loss: The new stop loss.
            take_profit: The new take profit.
            trailing: The new trailing flag.
            guaranteed: The new guaranteed flag.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per position.
        """
        batches = self._broadcast_(position=position, stop_loss=stop_loss, take_profit=take_profit, trailing=trailing, guaranteed=guaranteed)
        timer, result = super()._fetch_(callback=lambda: self._api_.frame([self._modify_position_(**batch) for batch in batches], legacy=legacy))
        self._log_.info(lambda: f"Modify Position Operation: Modified {len(result)} positions ({timer.result()})")
        return result

    def close_position(self,
                       position: Union[int, Sequence[int], None] = None,
                       volume: Union[float, Sequence[float], None] = None,
                       legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Closes positions, wholly or in part.

        Args:
            position: The position's id, ids, or `None` for every open position.
            volume: The volume to close; `None` closes each position's whole volume.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per position.

        Raises:
            LookupError: If a position asked for with no volume is not open.
        """
        timer, result = super()._fetch_(callback=lambda: self._api_.frame([self._close_position_(position=i, volume=v) for i, v in self._resolve_positions_(position, volume)], legacy=legacy))
        self._log_.info(lambda: f"Close Position Operation: Closed {len(result)} positions ({timer.result()})")
        return result