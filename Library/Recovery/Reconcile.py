"""Reconciliation of a strategy's snapshot with the broker.

`ReconcileAPI` compares what the strategy knew when it stopped with what the broker holds now and turns the difference into the updates live trading would have delivered.
"""
from datetime import datetime
from typing import Union

class ReconcileAPI:
    """Turns the difference between a snapshot and the broker's current picture into the missed events, lane by lane.

    Only the positions and orders carrying the deployment's label, on its symbols, are considered. Problems found while reconciling (an unexplained volume or a vanished order) are listed in `Problems`.

    Args:
        state: The snapshot's state, with its lanes.
        outbox: The actions the strategy was about to send.
        positions: The broker's open positions.
        orders: The broker's pending orders.
        deals: The broker's deals.
        history: The broker's order history.
        symbols: The tickers by broker symbol id.
        lots: The lot size by ticker.
        label: The deployment's label on positions and orders.
        moment: The time given to events that have no time of their own.
    """

    def __init__(self, *, state: dict, outbox: list[dict], positions: list[dict], orders: list[dict], deals: list[dict], history: list[dict], symbols: dict, lots: dict, label: str, moment: datetime) -> None:
        """Indexes the broker's rows by id, keeping the labeled ones on known symbols and the filled deals in execution order."""
        self._state_ = state
        self._outbox_ = outbox
        self._symbols_ = symbols
        self._lots_ = lots
        self._label_ = label
        self._moment_ = moment
        self._positions_ = {row["PositionID"]: row for row in positions if row["Label"] == label and row["Symbol"] in symbols}
        self._orders_ = {row["OrderID"]: row for row in orders if row["Label"] == label and row["Symbol"] in symbols}
        self._history_ = {row["OrderID"]: row for row in history}
        self._deals_ = sorted((row for row in deals if row["Status"] in ("Filled", "PartiallyFilled")), key=lambda row: (row["ExecutionTimestamp"], row["DealID"]))
        self.Problems: list[str] = []

    @staticmethod
    def _iso_(value: Union[datetime, str, None]) -> Union[str, None]:
        """Converts a datetime to ISO text, leaving other values as they are."""
        return value.isoformat() if isinstance(value, datetime) else value

    @staticmethod
    def _moment_of_(value: Union[datetime, str, None]) -> Union[datetime, None]:
        """Converts ISO text to a datetime, leaving other values as they are."""
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    @staticmethod
    def _same_(first: Union[float, None], second: Union[float, None]) -> bool:
        """Compares two optional prices within a relative tolerance of 1e-7; two missing ones are equal."""
        if first is None or second is None: return first is None and second is None
        return abs(first - second) <= 1e-7 * max(1.0, abs(first))

    @staticmethod
    def _reference_(comment: Union[str, None]) -> Union[str, None]:
        """Extracts the order reference, the last part of a `|`-separated comment."""
        if not comment: return None
        return comment.split("|")[-1]

    @staticmethod
    def _type_(comment: Union[str, None]) -> str:
        """Extracts the position type from a comment: Continuation or Normal."""
        head = (comment or "Normal").split("|")[0]
        return head if head in ("Normal", "Continuation") else "Normal"

    @staticmethod
    def _event_(moment: datetime, ticker: str, update: str, position: Union[dict, None] = None, trade: Union[dict, None] = None, order: Union[dict, None] = None, action: Union[str, None] = None) -> dict:
        """Builds an event record."""
        return {"Time": moment, "Ticker": ticker, "Update": update, "Position": position, "Trade": trade, "Order": order, "Action": action}

    def _ticker_(self, symbol: int) -> str:
        """Returns the ticker of a broker symbol id."""
        return self._symbols_[symbol]

    def _quantity_(self, ticker: str, volume: float) -> float:
        """Converts a volume to a quantity in lots, leaving it as it is for a ticker without a lot size."""
        lot = self._lots_.get(ticker)
        return volume / lot if lot else volume

    def _position_(self, ticker: str, row: dict, known: Union[dict, None]) -> dict:
        """Builds the strategy's record of a position from the broker's row, keeping what an earlier record already knew.

        Args:
            ticker: The position's ticker.
            row: The broker's row.
            known: The earlier record, or None for a new position.
        """
        record = dict(known) if known is not None else {"UID": row["PositionID"], "GrossPnL": 0.0, "SpreadPnL": None, "NetPnL": 0.0, "Label": self._label_}
        record.update({
            "UID": row["PositionID"],
            "Type": self._type_(row.get("Comment")),
            "Direction": row["Direction"],
            "EntryTimestamp": self._iso_(row["EntryTimestamp"]),
            "EntryPrice": row["EntryPrice"],
            "Volume": row["Volume"],
            "Quantity": self._quantity_(ticker, row["Volume"]),
            "CommissionPnL": row.get("CommissionPnL", record.get("CommissionPnL", 0.0)),
            "SwapPnL": row.get("SwapPnL", record.get("SwapPnL", 0.0)),
            "UsedMargin": row.get("UsedMargin", record.get("UsedMargin")),
            "StopLossPrice": row.get("StopLossPrice"),
            "TakeProfitPrice": row.get("TakeProfitPrice"),
            "Comment": row.get("Comment") or record.get("Comment")
        })
        return record

    def _order_(self, row: dict) -> dict:
        """Builds the strategy's record of an order from the broker's row; a limit order has no stop price."""
        return {
            "UID": row["OrderID"],
            "Direction": row["Direction"],
            "OrderType": row["OrderType"],
            "Volume": row["Volume"],
            "LimitPrice": row.get("LimitPrice"),
            "StopPrice": row.get("StopPrice") if row["OrderType"] != "Limit" else None,
            "StopLossPrice": row.get("StopLossPrice"),
            "TakeProfitPrice": row.get("TakeProfitPrice"),
            "ExpirationTimestamp": self._iso_(row.get("ExpirationTimestamp")),
            "Label": row.get("Label")
        }

    def _trade_(self, ticker: str, position: dict, deal: dict) -> dict:
        """Builds the strategy's record of a trade from the closing deal of a position.

        Args:
            ticker: The position's ticker.
            position: The position record before the deal.
            deal: The closing deal.
        """
        volume = deal["ClosedVolume"] if deal["ClosedVolume"] is not None else deal["Volume"]
        gross, commission, swap = deal["GrossPnL"] or 0.0, deal["ClosingCommission"] or 0.0, deal["SwapPnL"] or 0.0
        return {
            "UID": deal["DealID"],
            "Position": position["UID"],
            "Type": position["Type"],
            "Direction": position["Direction"],
            "EntryTimestamp": position["EntryTimestamp"],
            "ExitTimestamp": self._iso_(deal["ExecutionTimestamp"]),
            "EntryPrice": deal["EntryPrice"] if deal["EntryPrice"] is not None else position["EntryPrice"],
            "ExitPrice": deal["ExecutionPrice"],
            "Volume": volume,
            "Quantity": self._quantity_(ticker, volume),
            "GrossPnL": gross,
            "CommissionPnL": commission,
            "SwapPnL": swap,
            "NetPnL": gross + commission + swap,
            "Label": position.get("Label"),
            "Comment": position.get("Comment")
        }

    def _reason_(self, position: dict, deal: dict) -> str:
        """Tells why a deal closed a position.

        Returns:
            MarginCall for a stop-out, Closed for a close that was not a stop or target, otherwise StopLoss or TakeProfit by which level the execution price is nearer to.
        """
        order = self._history_.get(deal["OrderID"])
        if order is not None and order["IsStopOut"]: return "MarginCall"
        if order is None or order["OrderType"] != "StopLossTakeProfit": return "Closed"
        price = deal["ExecutionPrice"]
        stops = [value for value in (position.get("StopLossPrice"), order.get("StopLossPrice"), order.get("StopPrice")) if value is not None]
        targets = [value for value in (position.get("TakeProfitPrice"), order.get("TakeProfitPrice"), order.get("LimitPrice")) if value is not None]
        if not targets: return "StopLoss"
        if not stops: return "TakeProfit"
        return "StopLoss" if min(abs(price - value) for value in stops) <= min(abs(price - value) for value in targets) else "TakeProfit"

    def _closings_(self, uid: int, closed: float) -> list[dict]:
        """Finds the closing deals that explain a closed volume, taking the latest ones first.

        A mismatch between the deals' volume and the closed volume is added to `Problems`.

        Args:
            uid: The position id.
            closed: The volume closed while down.

        Returns:
            The deals, oldest first.
        """
        found, total = [], 0.0
        for deal in reversed([deal for deal in self._deals_ if deal["PositionID"] == uid and deal["Closing"]]):
            if total >= closed - 1e-9: break
            found.append(deal)
            total += deal["ClosedVolume"] if deal["ClosedVolume"] is not None else deal["Volume"]
        if abs(total - closed) > 1e-6: self.Problems.append(f"Position {uid}: {closed:g} closed while down, deals explain {total:g}")
        return list(reversed(found))

    def _closing_events_(self, ticker: str, position: dict, deals: list[dict]) -> list[dict]:
        """Turns the closing deals of a position into events: a decrease while some volume remains, and the closing event (named by its reason) when none does.

        Args:
            ticker: The position's ticker.
            position: The position record before the deals.
            deals: The closing deals, oldest first.
        """
        events, volume = [], position["Volume"]
        for deal in deals:
            closed = deal["ClosedVolume"] if deal["ClosedVolume"] is not None else deal["Volume"]
            volume = max(0.0, volume - closed)
            reason, moment = self._reason_(position, deal), deal["ExecutionTimestamp"]
            if volume > 1e-9:
                after = {**position, "Volume": volume, "Quantity": self._quantity_(ticker, volume)}
                update = f"MarginCallDecreased{position['Direction']}PositionVolume" if reason == "MarginCall" else f"Decreased{position['Direction']}PositionVolume"
                events.append(self._event_(moment, ticker, update, after, self._trade_(ticker, position, deal)))
                position = after
            else:
                events.append(self._event_(moment, ticker, f"{reason}{position['Direction']}Position", position, self._trade_(ticker, position, deal)))
        return events

    def _opening_(self, uid: int) -> Union[dict, None]:
        """Finds the first opening deal of a position."""
        return next((deal for deal in self._deals_ if deal["PositionID"] == uid and not deal["Closing"]), None)

    def _orphans_(self, ticker: str, known: dict, live: dict, created: datetime) -> dict:
        """Finds the positions opened and gone while down, which neither the snapshot nor the broker's open positions show.

        They are recovered from the order history: filled opening orders with the deployment's label on the ticker, whose first deal came after the snapshot.

        Args:
            ticker: The lane's ticker.
            known: The snapshot's positions by id.
            live: The broker's open positions by id.
            created: When the snapshot was written.

        Returns:
            Position rows by id, shaped like the broker's.
        """
        found = {}
        for order in self._history_.values():
            uid = order.get("PositionID")
            if order.get("Label") != self._label_ or uid is None or order["ClosingOrder"] or uid in known or uid in live: continue
            if self._symbols_.get(order["Symbol"]) != ticker or order["OrderStatus"] != "Filled": continue
            opening = self._opening_(uid)
            if opening is None or opening["ExecutionTimestamp"] <= created: continue
            found[uid] = {"PositionID": uid, "Direction": order["Direction"], "EntryTimestamp": opening["ExecutionTimestamp"], "EntryPrice": opening["ExecutionPrice"], "Volume": opening["Volume"], "StopLossPrice": order.get("StopLossPrice"), "TakeProfitPrice": order.get("TakeProfitPrice"), "Comment": order.get("Comment"), "Label": self._label_}
        return found

    def _filled_(self, ticker: str, uid: int, known_orders: dict) -> list[dict]:
        """Builds the fill event of a pending order that opened a position while down.

        Returns:
            A one-event list, empty when the order was not in the snapshot.
        """
        opening = self._opening_(uid)
        order = self._history_.get(opening["OrderID"]) if opening is not None else None
        if order is None or order["OrderID"] not in known_orders: return []
        record = known_orders[order["OrderID"]]
        return [self._event_(opening["ExecutionTimestamp"], ticker, f"Filled{record['Direction']}{record['OrderType']}Order", order=record)]

    def _lane_positions_(self, ticker: str, lane: dict, created: datetime) -> tuple[list[dict], set]:
        """Builds the position events of a lane: opens, closes, decreases, increases and stop loss and take profit changes.

        Args:
            ticker: The lane's ticker.
            lane: The lane's snapshot.
            created: When the snapshot was written.

        Returns:
            The events and the ids of the pending orders that were filled.
        """
        events, filled = [], set()
        known = {record["UID"]: record for record in lane["Positions"]}
        known_orders = {record["UID"]: record for record in lane["Orders"]}
        live = {uid: row for uid, row in self._positions_.items() if self._ticker_(row["Symbol"]) == ticker}
        orphans = self._orphans_(ticker, known, live, created)
        for uid in sorted(set(known) | set(live) | set(orphans)):
            row = live.get(uid)
            if uid not in known:
                source = row if row is not None else orphans[uid]
                fill = self._filled_(ticker, uid, known_orders)
                filled.update(event["Order"]["UID"] for event in fill)
                opened = self._position_(ticker, {**source, "Volume": (self._opening_(uid) or source)["Volume"]}, None)
                events += fill
                events.append(self._event_(self._moment_of_(source["EntryTimestamp"]), ticker, f"Opened{opened['Direction']}Position", opened))
                remaining = row["Volume"] if row is not None else 0.0
                events += self._closing_events_(ticker, opened, self._closings_(uid, opened["Volume"] - remaining))
                if row is not None and not self._same_(row["StopLossPrice"], opened["StopLossPrice"]): events.append(self._event_(self._moment_, ticker, f"Modified{opened['Direction']}PositionStopLoss", self._position_(ticker, row, None)))
                continue
            record = known[uid]
            remaining = row["Volume"] if row is not None else 0.0
            if row is None or record["Volume"] - remaining > 1e-9:
                events += self._closing_events_(ticker, record, self._closings_(uid, record["Volume"] - remaining))
            if row is None: continue
            current = self._position_(ticker, row, record)
            if remaining - record["Volume"] > 1e-9:
                increase = next((deal for deal in reversed(self._deals_) if deal["PositionID"] == uid and not deal["Closing"]), None)
                events.append(self._event_(increase["ExecutionTimestamp"] if increase else self._moment_, ticker, f"Increased{record['Direction']}PositionVolume", current))
            if not self._same_(record["StopLossPrice"], row["StopLossPrice"]): events.append(self._event_(self._moment_, ticker, f"Modified{record['Direction']}PositionStopLoss", current))
            if not self._same_(record["TakeProfitPrice"], row["TakeProfitPrice"]): events.append(self._event_(self._moment_, ticker, f"Modified{record['Direction']}PositionTakeProfit", current))
        return events, filled

    def _lane_orders_(self, ticker: str, lane: dict, filled: set) -> list[dict]:
        """Builds the order events of a lane: opens, cancellations, expirations and modifications.

        Args:
            ticker: The lane's ticker.
            lane: The lane's snapshot.
            filled: The ids of the orders already reported as filled.

        Returns:
            The events; an order that vanished without a cancellation or expiry is added to `Problems`.
        """
        events = []
        known = {record["UID"]: record for record in lane["Orders"]}
        live = {uid: row for uid, row in self._orders_.items() if self._ticker_(row["Symbol"]) == ticker}
        for uid in sorted(set(known) | set(live)):
            if uid in filled: continue
            row = live.get(uid)
            if uid not in known:
                order = self._order_(row)
                events.append(self._event_(self._moment_of_(row.get("LastUpdateTimestamp")) or self._moment_, ticker, f"Opened{order['Direction']}{order['OrderType']}Order", order=order))
                continue
            record = known[uid]
            prefix = f"{record['Direction']}{record['OrderType']}Order"
            if row is None:
                history = self._history_.get(uid)
                status = history["OrderStatus"] if history is not None else None
                moment = self._moment_of_(history.get("LastUpdateTimestamp")) if history is not None else self._moment_
                if status == "Cancelled": events.append(self._event_(moment, ticker, f"Closed{prefix}", order=record))
                elif status == "Expired": events.append(self._event_(moment, ticker, f"Expired{prefix}", order=record))
                else: self.Problems.append(f"Order {uid}: gone while down · {status or 'No history'}")
                continue
            current = {**record, **{key: value for key, value in self._order_(row).items() if key != "Label"}}
            for field, suffix in (("Volume", "Volume"), ("StopPrice", "StopPrice"), ("LimitPrice", "LimitPrice"), ("StopLossPrice", "StopLoss"), ("TakeProfitPrice", "TakeProfit")):
                if not self._same_(record.get(field), current.get(field)): events.append(self._event_(self._moment_, ticker, f"Modified{prefix}{suffix}", order=current))
            if record.get("ExpirationTimestamp") != current.get("ExpirationTimestamp"): events.append(self._event_(self._moment_, ticker, f"Modified{prefix}Expiry", order=current))
        return events

    def _observed_(self, record: dict) -> bool:
        """Tells whether the broker shows the effect of an action that was about to be sent.

        Args:
            record: The action record from the outbox.

        Returns:
            True when the effect is visible: an open's reference exists, a close's target is gone or a modification's value is in place.
        """
        name = record["ActionID"]
        references = {self._reference_(row.get("Comment")) for row in (*self._positions_.values(), *self._orders_.values(), *self._history_.values())}
        if name.startswith("Open"): return not record.get("Reference") or record["Reference"] in references
        if name.endswith("Position") and name.startswith("Close"): return record["PositionID"] not in self._positions_
        if name.endswith("Order") and name.startswith("Close"): return record["OrderID"] not in self._orders_
        position = self._positions_.get(record.get("PositionID"))
        order = self._orders_.get(record.get("OrderID"))
        if name.endswith("PositionVolume"): return position is not None and self._same_(position["Volume"], record["Volume"])
        if name.endswith("PositionStopLoss"): return position is not None and self._same_(position["StopLossPrice"], record["StopLoss"])
        if name.endswith("PositionTakeProfit"): return position is not None and self._same_(position["TakeProfitPrice"], record["TakeProfit"])
        if order is None: return False
        if name.endswith("Volume"): return self._same_(order["Volume"], record["Volume"])
        if name.endswith("StopPrice"): return self._same_(order.get("StopPrice"), record["StopPrice"])
        if name.endswith("LimitPrice"): return self._same_(order.get("LimitPrice"), record["LimitPrice"])
        if name.endswith("StopLoss"): return self._same_(order.get("StopLossPrice"), record["StopLoss"])
        if name.endswith("TakeProfit"): return self._same_(order.get("TakeProfitPrice"), record["TakeProfit"])
        if name.endswith("Expiry"): return self._iso_(order.get("ExpirationTimestamp")) == record.get("Expiry")
        return True

    def _denials_(self, created: datetime) -> list[dict]:
        """Builds a denial for every outbox action whose effect the broker does not show, so the strategy learns it never took place.

        Args:
            created: The time given to the events.
        """
        events, default = [], self._state_["Lanes"][0]["Ticker"]
        for record in self._outbox_:
            if not record["ActionID"].startswith(("Open", "Modify", "Close", "Increase", "Decrease")): continue
            if not self._observed_(record): events.append(self._event_(created, record.get("Security") or default, "Denied", action=record["ActionID"]))
        return events

    def events(self, created: datetime) -> list[dict]:
        """Builds every missed event.

        Args:
            created: When the snapshot was written.

        Returns:
            The denials first, then the lane events in time order.
        """
        events = []
        for lane in self._state_["Lanes"]:
            moved, filled = self._lane_positions_(lane["Ticker"], lane, created)
            events += moved + self._lane_orders_(lane["Ticker"], lane, filled)
        return self._denials_(created) + sorted(events, key=lambda event: event["Time"])