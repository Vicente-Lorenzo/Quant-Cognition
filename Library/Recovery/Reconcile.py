"""Reconciliation of a strategy's snapshot with the broker.

`ReconcileAPI` compares what the strategy knew when it stopped with what the broker holds now and turns the difference into the updates live trading would have delivered.
"""
from datetime import datetime
from typing import Union

class ReconcileAPI:
    """Turns the difference between a snapshot and the broker's current picture into the missed events, mandate by mandate.

    Only the positions and orders carrying the deployment's label, on its symbols, are considered. Each belongs to the mandate its comment names, or else to the one named like its product. Problems found while
    reconciling (an unexplained volume, a vanished order or a mandate the run does not have) are listed in `Problems`.

    Args:
        state: The snapshot's state, with its mandates.
        outbox: The actions the strategy was about to send.
        positions: The broker's open positions.
        orders: The broker's pending orders.
        deals: The broker's deals.
        history: The broker's order history.
        symbols: The tickers by broker symbol id.
        lots: The lot size by mandate.
        points: The price step by mandate.
        label: The deployment's label on positions and orders.
        moment: The time given to events that have no time of their own.
    """

    def __init__(self, *, state: dict, outbox: list[dict], positions: list[dict], orders: list[dict], deals: list[dict], history: list[dict], symbols: dict, lots: dict, points: dict, label: str, moment: datetime) -> None:
        """Indexes the broker's rows by id, keeping the labeled ones on known symbols and the filled deals in execution order."""
        self._state_ = state
        self._outbox_ = outbox
        self._references_ = {record["Reference"] for record in outbox if record.get("Reference")}
        self._symbols_ = symbols
        self._lots_ = lots
        self._points_ = points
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
        """Extracts the order reference from a comment: all of it, or the second part of `type|reference` and `type|reference|mandate`."""
        parts = (comment or "").split("|")
        return parts[min(len(parts) - 1, 1)] or None

    def _sent_(self, row: dict) -> bool:
        """Tells whether a broker's row comes from an action of the outbox, which makes it later than the snapshot whatever the two clocks say."""
        return self._reference_(row.get("Comment")) in self._references_

    @staticmethod
    def _type_(comment: Union[str, None]) -> str:
        """Extracts the position type from a comment: Continuation or Normal."""
        head = (comment or "Normal").split("|")[0]
        return head if head in ("Normal", "Continuation") else "Normal"

    @staticmethod
    def _event_(moment: datetime, mandate: str, update: str, position: Union[dict, None] = None, trade: Union[dict, None] = None, order: Union[dict, None] = None, action: Union[str, None] = None, deal: int = 0) -> dict:
        """Builds an event record; `deal` is the id of the deal behind it, which orders the events of one moment."""
        return {"Time": moment, "Mandate": mandate, "Update": update, "Position": position, "Trade": trade, "Order": order, "Action": action, "Deal": deal}

    def _owner_(self, row: dict) -> Union[str, None]:
        """Returns the mandate a broker's position or order belongs to: the one named last in `type|reference|mandate`, else the one named like its product; `None` on a symbol the run does not trade."""
        parts = (row.get("Comment") or "").split("|")
        return parts[2] if len(parts) > 2 else self._symbols_.get(row["Symbol"])

    @staticmethod
    def _name_(record: dict) -> str:
        """Returns the name of a mandate of the snapshot; one saved before mandates had names goes by its product."""
        return record.get("Mandate") or record["Ticker"]

    def _quantity_(self, mandate: str, volume: float) -> float:
        """Converts a volume to a quantity in lots, leaving it as it is for a mandate without a lot size."""
        lot = self._lots_.get(mandate)
        return volume / lot if lot else volume

    def _position_(self, mandate: str, row: dict, known: Union[dict, None]) -> dict:
        """Builds the strategy's record of a position from the broker's row, keeping what an earlier record already knew.

        Args:
            mandate: The mandate that holds it.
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
            "Quantity": self._quantity_(mandate, row["Volume"]),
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

    def _trade_(self, mandate: str, position: dict, deal: dict) -> dict:
        """Builds the strategy's record of a trade from the closing deal of a position.

        Args:
            mandate: The mandate that holds it.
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
            "Quantity": self._quantity_(mandate, volume),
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

    @staticmethod
    def _moved_(deal: dict) -> float:
        """Returns how much a deal added to its position's volume, negative for a closing deal."""
        if not deal["Closing"]: return deal["Volume"]
        return -(deal["ClosedVolume"] if deal["ClosedVolume"] is not None else deal["Volume"])

    def _changes_(self, uid: int, volume: float, remaining: float, deals: list[dict], created: datetime) -> list[dict]:
        """Finds the deals that took a position from the volume last known to the one it has now.

        Normally they are the ones after the snapshot. When those do not add up the two clocks disagree, and the latest deals that do are taken. A change that no
        run of deals explains is added to `Problems`.

        Args:
            uid: The position id.
            volume: The volume last known.
            remaining: The volume now, 0 for a closed position.
            deals: The position's deals, oldest first.
            created: When the last volume was known.

        Returns:
            The deals, oldest first.
        """
        later = [deal for deal in deals if deal["ExecutionTimestamp"] > created]
        if abs(volume + sum(self._moved_(deal) for deal in later) - remaining) <= 1e-6: return later
        before = remaining
        for index in range(len(deals), -1, -1):
            if index < len(deals): before -= self._moved_(deals[index])
            if abs(before - volume) <= 1e-6: return deals[index:]
        self.Problems.append(f"Position {uid}: {volume:g} known and {remaining:g} now, no run of its {len(deals)} deals explains the change")
        return []

    def _change_events_(self, mandate: str, position: dict, deals: list[dict]) -> list[dict]:
        """Turns the deals of a position into events: an increase for each opening one, a decrease for each closing one that leaves some volume and the closing event, named by its reason, for the last.

        Args:
            mandate: The mandate that holds it.
            position: The position record before the deals.
            deals: The deals, oldest first.
        """
        events = []
        for deal in deals:
            moment, volume = deal["ExecutionTimestamp"], max(0.0, position["Volume"] + self._moved_(deal))
            after = {**position, "Volume": volume, "Quantity": self._quantity_(mandate, volume)}
            # A partial close may take the oldest volume first, so the entry price of what remains is worked out from the price of what was closed
            if deal["Closing"] and deal["EntryPrice"] is not None and volume > 1e-9: after["EntryPrice"] = (position["EntryPrice"] * position["Volume"] + deal["EntryPrice"] * self._moved_(deal)) / volume
            if not deal["Closing"]:
                after["EntryPrice"] = (position["EntryPrice"] * position["Volume"] + deal["ExecutionPrice"] * deal["Volume"]) / volume
                after["CommissionPnL"] = (position.get("CommissionPnL") or 0.0) + (deal.get("Commission") or 0.0)
                events.append(self._event_(moment, mandate, f"Increased{position['Direction']}PositionVolume", after, deal=deal["DealID"]))
                position = after
                continue
            reason, trade = self._reason_(position, deal), self._trade_(mandate, position, deal)
            if volume <= 1e-9:
                events.append(self._event_(moment, mandate, f"{reason}{position['Direction']}Position", position, trade, deal=deal["DealID"]))
                break
            events.append(self._event_(moment, mandate, f"{'MarginCallDecreased' if reason == 'MarginCall' else 'Decreased'}{position['Direction']}PositionVolume", after, trade, deal=deal["DealID"]))
            position = after
        return events

    def _protection_(self, uid: int) -> dict:
        """Returns the last levels of a position that is gone, which the broker keeps on its stop-loss and take-profit order, filled or canceled; empty when it had none."""
        orders = [row for row in self._history_.values() if row["PositionID"] == uid and row["OrderType"] == "StopLossTakeProfit"]
        if not orders: return {}
        order = max(orders, key=lambda row: row["LastUpdateTimestamp"])
        return {"StopLossPrice": order["StopPrice"], "TakeProfitPrice": order["LimitPrice"]}

    @staticmethod
    def _field_(name: str) -> tuple[str, str]:
        """Returns the field of a position's or order's record that an action changes and the action's own name for it.

        Args:
            name: The action's name.
        """
        suffix = next(suffix for suffix in ("StopLoss", "TakeProfit", "Expiry", "StopPrice", "LimitPrice", "Volume") if name.endswith(suffix))
        return {"StopLoss": "StopLossPrice", "TakeProfit": "TakeProfitPrice", "Expiry": "ExpirationTimestamp"}.get(suffix, suffix), suffix

    def _matches_(self, mandate: str, name: str, current: dict, record: dict) -> bool:
        """Tells whether a position or an order holds the value an action gives it; a price may differ by less than a point, since the broker rounds it.

        Args:
            mandate: The mandate's name.
            name: The action's name.
            current: The position or order as the broker has it.
            record: The action record.
        """
        field, value = self._field_(name)
        if field not in current: return False
        held, wanted = current[field], record[value]
        if field == "ExpirationTimestamp": return self._iso_(held) == wanted
        if field == "Volume" or held is None or wanted is None: return self._same_(held, wanted)
        return round(abs(held - wanted) / self._points_[mandate], 6) < 1.0

    def _settled_(self, mandate: str, kind: str, record: dict, current: dict, created: datetime) -> tuple[dict, list[dict]]:
        """Applies to a record the modifications the outbox was sending that took place; a position's volume is left to its deals.

        They are dated at the snapshot, since the strategy would have been answered at once.

        Args:
            mandate: The mandate's name.
            kind: `Position` or `Order`.
            record: The record in the snapshot.
            current: The position or order as the broker has it, or had it last.
            created: When the snapshot was written.

        Returns:
            The record after them and one event for each.
        """
        events = []
        for action in self._outbox_:
            name = action["ActionID"]
            if not name.startswith("Modify") or name.endswith("PositionVolume") or action.get(f"{kind}ID") != record["UID"] or not self._matches_(mandate, name, current, action): continue
            field, _ = self._field_(name)
            record = {**record, field: current[field]}
            events.append(self._event_(created, mandate, name.replace("Modify", "Modified", 1), **{kind.lower(): record}))
        return record, events

    def _deals_of_(self, uid: int) -> list[dict]:
        """Returns the deals of a position, oldest first."""
        return [deal for deal in self._deals_ if deal["PositionID"] == uid]

    def _opening_(self, uid: int) -> Union[dict, None]:
        """Finds the first opening deal of a position."""
        return next((deal for deal in self._deals_ if deal["PositionID"] == uid and not deal["Closing"]), None)

    def _orphans_(self, mandate: str, known: dict, live: dict, created: datetime) -> dict:
        """Finds the positions opened and gone while down, which neither the snapshot nor the broker's open positions show.

        They are recovered from the order history: filled opening orders with the deployment's label and the mandate's name, whose first deal came after the snapshot or whose action was in the outbox.

        Args:
            mandate: The mandate's name.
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
            if self._owner_(order) != mandate or order["OrderStatus"] != "Filled": continue
            opening = self._opening_(uid)
            # The broker's clock may run behind this one, so an order the outbox was sending counts even when its deal looks earlier than the snapshot
            if opening is None or (opening["ExecutionTimestamp"] <= created and not self._sent_(order)): continue
            found[uid] = {"PositionID": uid, "Direction": order["Direction"], "EntryTimestamp": opening["ExecutionTimestamp"], "EntryPrice": opening["ExecutionPrice"], "Volume": opening["Volume"], "StopLossPrice": None, "TakeProfitPrice": None, **self._protection_(uid), "Comment": order.get("Comment"), "Label": self._label_}
        return found

    @staticmethod
    def _pending_() -> tuple:
        """Returns the order types that wait at a price."""
        return "Limit", "Stop", "StopLimit"

    def _placed_(self, mandate: str, row: dict) -> dict:
        """Builds the placement event of a pending order the snapshot did not know.

        Args:
            mandate: The mandate that placed it.
            row: The broker's row.
        """
        order = self._order_(row)
        return self._event_(self._moment_of_(row.get("EntryTimestamp") or row.get("LastUpdateTimestamp")) or self._moment_, mandate, f"Opened{order['Direction']}{order['OrderType']}Order", order=order)

    def _filled_(self, mandate: str, uid: int, known_orders: dict, created: datetime) -> list[dict]:
        """Builds the events of a pending order that opened a position while down.

        Args:
            mandate: The mandate's name.
            uid: The position id.
            known_orders: The snapshot's orders by id.
            created: When the snapshot was written.

        Returns:
            The fill, after the placement when the snapshot did not know the order yet or after the changes it was being sent; empty when the position came from a market order.
        """
        opening = self._opening_(uid)
        order = self._history_.get(opening["OrderID"]) if opening is not None else None
        if order is None or (order["OrderID"] not in known_orders and order["OrderType"] not in self._pending_()): return []
        if order["OrderID"] in known_orders: record, events = self._settled_(mandate, "Order", known_orders[order["OrderID"]], self._order_(order), created)
        else: record, events = self._order_(order), [self._placed_(mandate, order)]
        return events + [self._event_(opening["ExecutionTimestamp"], mandate, f"Filled{record['Direction']}{record['OrderType']}Order", order=record, deal=opening["DealID"])]

    def _mandate_positions_(self, mandate: str, saved: dict, created: datetime) -> tuple[list[dict], set]:
        """Builds the position events of a mandate: opens, closes, decreases, increases and stop loss and take profit changes.

        Args:
            mandate: The mandate's name.
            saved: The mandate's snapshot.
            created: When the snapshot was written.

        Returns:
            The events and the ids of the pending orders that were filled.
        """
        events, filled = [], set()
        known = {record["UID"]: record for record in saved["Positions"]}
        known_orders = {record["UID"]: record for record in saved["Orders"]}
        live = {uid: row for uid, row in self._positions_.items() if self._owner_(row) == mandate}
        orphans = self._orphans_(mandate, known, live, created)
        for uid in sorted(set(known) | set(live) | set(orphans)):
            row = live.get(uid)
            if uid not in known:
                source = row if row is not None else orphans[uid]
                fill = self._filled_(mandate, uid, known_orders, created)
                filled.update(event["Order"]["UID"] for event in fill)
                opened = self._position_(mandate, {**source, "Volume": (self._opening_(uid) or source)["Volume"]}, None)
                opening, remaining = self._opening_(uid), row["Volume"] if row is not None else 0.0
                events += fill
                events.append(self._event_(self._moment_of_(source["EntryTimestamp"]), mandate, f"Opened{opened['Direction']}Position", opened, deal=opening["DealID"] if opening is not None else 0))
                events += self._change_events_(mandate, opened, self._changes_(uid, opened["Volume"], remaining, [deal for deal in self._deals_of_(uid) if deal is not opening], datetime.min))
                continue
            remaining, levels = row["Volume"] if row is not None else 0.0, row if row is not None else self._protection_(uid)
            record, settled = self._settled_(mandate, "Position", known[uid], levels, created)
            events += settled
            changes = self._change_events_(mandate, record, self._changes_(uid, record["Volume"], remaining, self._deals_of_(uid), created))
            # The levels someone else moved before the close are told just before it
            if row is None and changes:
                for field, suffix in (("StopLossPrice", "StopLoss"), ("TakeProfitPrice", "TakeProfit")):
                    if levels.get(field) is None or self._same_(record[field], levels[field]): continue
                    record = {**record, field: levels[field]}
                    events.append(self._event_(changes[-1]["Time"], mandate, f"Modified{record['Direction']}Position{suffix}", record))
            events += changes
            if row is None: continue
            current = self._position_(mandate, row, record)
            # The broker's own row is more exact than the average worked out from the deals
            if changes: changes[-1]["Position"] = current
            if not self._same_(record["StopLossPrice"], row["StopLossPrice"]): events.append(self._event_(self._moment_, mandate, f"Modified{record['Direction']}PositionStopLoss", current))
            if not self._same_(record["TakeProfitPrice"], row["TakeProfitPrice"]): events.append(self._event_(self._moment_, mandate, f"Modified{record['Direction']}PositionTakeProfit", current))
        return events, filled

    def _mandate_orders_(self, mandate: str, saved: dict, filled: set, created: datetime) -> list[dict]:
        """Builds the order events of a mandate: opens, cancellations, expirations and modifications.

        Args:
            mandate: The mandate's name.
            saved: The mandate's snapshot.
            filled: The ids of the orders already reported as filled.
            created: When the snapshot was written.

        Returns:
            The events; an order that vanished without a cancellation or expiry is added to `Problems`.
        """
        events = []
        known = {record["UID"]: record for record in saved["Orders"]}
        live = {uid: row for uid, row in self._orders_.items() if self._owner_(row) == mandate}
        # An order the outbox was sending may have been placed and gone while down, which only the history shows
        gone = {uid: row for uid, row in self._history_.items() if row["OrderType"] in self._pending_() and not row["ClosingOrder"] and row.get("Label") == self._label_ and self._owner_(row) == mandate and uid not in known and uid not in live and self._sent_(row)}
        for uid in sorted(set(known) | set(live) | set(gone)):
            if uid in filled: continue
            row = live.get(uid)
            if uid not in known:
                events.append(self._placed_(mandate, row if row is not None else gone[uid]))
                if row is not None: continue
            history = self._history_.get(uid)
            record, settled = known[uid] if uid in known else self._order_(gone[uid]), []
            if uid in known and (row or history) is not None: record, settled = self._settled_(mandate, "Order", record, self._order_(row or history), created)
            events += settled
            prefix = f"{record['Direction']}{record['OrderType']}Order"
            if row is None:
                status = history["OrderStatus"] if history is not None else None
                moment = self._moment_of_(history.get("LastUpdateTimestamp")) if history is not None else self._moment_
                if status == "Cancelled": events.append(self._event_(moment, mandate, f"Closed{prefix}", order=record))
                elif status == "Expired": events.append(self._event_(moment, mandate, f"Expired{prefix}", order=record))
                else: self.Problems.append(f"Order {uid}: gone while down · {status or 'No history'}")
                continue
            current = {**record, **{key: value for key, value in self._order_(row).items() if key != "Label"}}
            for field, suffix in (("Volume", "Volume"), ("StopPrice", "StopPrice"), ("LimitPrice", "LimitPrice"), ("StopLossPrice", "StopLoss"), ("TakeProfitPrice", "TakeProfit")):
                if not self._same_(record.get(field), current.get(field)): events.append(self._event_(self._moment_, mandate, f"Modified{prefix}{suffix}", order=current))
            if record.get("ExpirationTimestamp") != current.get("ExpirationTimestamp"): events.append(self._event_(self._moment_, mandate, f"Modified{prefix}Expiry", order=current))
        return events

    def _ending_(self, kind: str, uid: int, events: list[dict]) -> Union[dict, None]:
        """Returns the event that ended a position or an order, or `None` when none did.

        Args:
            kind: `Position` or `Order`.
            uid: The identifier.
            events: The events of the mandates.
        """
        return next((event for event in events if event[kind] is not None and event[kind]["UID"] == uid and event["Update"].endswith(kind) and not event["Update"].startswith("Opened")), None)

    def _placement_(self, reference: str, events: list[dict]) -> Union[dict, None]:
        """Returns the event of the position opened at market, or of the pending order placed, that carries a reference, or `None` when there is none.

        Args:
            reference: The reference the opening action gave it.
            events: The events of the mandates.
        """
        orders = {row["OrderID"] for row in (*self._orders_.values(), *self._history_.values()) if row["OrderType"] in self._pending_() and self._reference_(row.get("Comment")) == reference}
        for event in events:
            if not event["Update"].startswith("Opened"): continue
            if event["Order"] is not None and event["Order"]["UID"] in orders: return event
            # A position that came from a pending order answers no action: the order did
            if event["Position"] is not None and not orders and self._reference_(event["Position"]["Comment"]) == reference: return event
        return None

    def _answer_(self, mandate: str, record: dict, events: list[dict]) -> Union[dict, None]:
        """Returns the event that answers an action of the outbox, or `None` when no event does.

        Args:
            mandate: The mandate that asked for it.
            record: The action record.
            events: The events of the mandates.
        """
        name, kind = record["ActionID"], "Order" if record.get("OrderID") is not None else "Position"
        if name.startswith("Open"): return self._placement_(record["Reference"], events) if record.get("Reference") else None
        uid = record[f"{kind}ID"]
        if name.startswith("Close"):
            ending = self._ending_(kind, uid, events)
            return ending if ending is not None and ending["Update"].startswith("Closed") else None
        change = name.removeprefix("Modify").removeprefix("Increase").removeprefix("Decrease")
        updates = (f"Increased{change}", f"Decreased{change}") if name.endswith("PositionVolume") else (f"Modified{change}",)
        return next((event for event in events if event["Update"] in updates and event[kind]["UID"] == uid and self._matches_(mandate, name, event[kind], record)), None)

    def _observed_(self, mandate: str, record: dict, events: list[dict]) -> bool:
        """Tells whether an action that no event answers took place all the same.

        Args:
            mandate: The mandate that asked for it.
            record: The action record from the outbox.
            events: The events of the mandates.

        Returns:
            True when an open's reference exists, when the target of a close is gone and nothing else ended it, and when the broker's current value is the one a change asked for.
        """
        name, kind = record["ActionID"], "Order" if record.get("OrderID") is not None else "Position"
        if name.startswith("Open"): return not record.get("Reference") or record["Reference"] in {self._reference_(row.get("Comment")) for row in (*self._positions_.values(), *self._orders_.values(), *self._history_.values())}
        uid, live = record[f"{kind}ID"], self._orders_ if kind == "Order" else self._positions_
        if name.startswith("Close"): return uid not in live and self._ending_(kind, uid, events) is None
        return uid in live and self._matches_(mandate, name, live[uid] if kind == "Position" else self._order_(live[uid]), record)

    def _settle_(self, created: datetime, happened: list[dict]) -> list[dict]:
        """Judges every action of the outbox by what the broker shows.

        An event that answers one is numbered by its place in the outbox, below every deal, so that the answers of one moment come in the order the actions were sent.

        Args:
            created: The time given to the denials.
            happened: The events of the mandates.

        Returns:
            A denial for every action whose effect the broker does not show, so the strategy learns it never took place.
        """
        events, default = [], self._name_(self._state_["Mandates"][0])
        for index, record in enumerate(self._outbox_, -len(self._outbox_)):
            if not record["ActionID"].startswith(("Open", "Modify", "Close", "Increase", "Decrease")): continue
            mandate = record.get("Mandate") or record.get("Security") or default
            answer = self._answer_(mandate, record, happened)
            # Of two actions that asked for the same, the first one brought it about
            if answer is not None: answer["Deal"] = index if answer["Deal"] >= 0 else answer["Deal"]
            elif not self._observed_(mandate, record, happened): events.append(self._event_(created, mandate, "Denied", action=record["ActionID"]))
        return events

    def _threaded_(self, events: list[dict]) -> list[dict]:
        """Lets every event change only what it names, so that a position's record is right after each of them whatever the order they came in.

        A level event keeps the volume and the other level of the event before it, and a volume or closing event keeps its levels.

        Args:
            events: The events in the order they are told.

        Returns:
            The same events.
        """
        held = {record["UID"]: record for mandate in self._state_["Mandates"] for record in mandate["Positions"]}
        for event in events:
            position = event["Position"]
            if position is None: continue
            before, update = held.get(position["UID"]), event["Update"]
            if before is not None and not update.startswith("Opened"):
                moved = self._field_(update)[0] if update.startswith("Modified") else None
                kept = ("StopLossPrice", "TakeProfitPrice") if moved is None else ("Volume", "Quantity", "EntryPrice", "StopLossPrice", "TakeProfitPrice")
                position = event["Position"] = {**position, **{field: before[field] for field in kept if field != moved}}
            held[position["UID"]] = position
        return events

    def events(self, created: datetime) -> list[dict]:
        """Builds every missed event.

        Args:
            created: When the snapshot was written.

        Returns:
            The denials first, then the mandate events in time order.
        """
        events, names = [], {self._name_(saved) for saved in self._state_["Mandates"]}
        # A person or a later run may have taken a mandate away, and what it left would then be managed by nobody
        self.Problems += [f"Position {uid}: opened by {self._owner_(row)}, which the run does not have" for uid, row in self._positions_.items() if self._owner_(row) not in names]
        self.Problems += [f"Order {uid}: placed by {self._owner_(row)}, which the run does not have" for uid, row in self._orders_.items() if self._owner_(row) not in names]
        for saved in self._state_["Mandates"]:
            mandate = self._name_(saved)
            moved, filled = self._mandate_positions_(mandate, saved, created)
            events += moved + self._mandate_orders_(mandate, saved, filled, created)
        return self._settle_(created, events) + self._threaded_(sorted(events, key=lambda event: (event["Time"], event["Deal"])))