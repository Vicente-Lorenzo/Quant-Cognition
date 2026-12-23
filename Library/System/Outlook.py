"""What a mandate will hold once the orders that were let through are carried out.

Main classes: `UnderwayAPI` (an order let through that nothing has answered yet) and `OutlookAPI` (the book as those orders will leave it).
"""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from typing import Any, Iterable, Union, TYPE_CHECKING

from Library.Book.Account import AccountType
from Library.Book.Book import BookAPI
from Library.Book.Order import OrderAPI, OrderType
from Library.Book.Position import PositionAPI
from Library.Market.Price import Direction
from Library.System.View import ViewAPI
from Library.Utility.Math import EPSILON

if TYPE_CHECKING:
    from Library.Protocol.Action import ActionAPI
    from Library.System.Limit import AdditionAPI
    from Library.System.Mandate import MandateAPI

@dataclass(slots=True)
class UnderwayAPI:
    """An order that was let through and that the book does not hold yet.

    Attributes:
        Mandate: The position of its mandate in the run.
        Action: The order.
        Addition: What it adds to the account, or `None` when no limit needs it.
        Opening: Whether it takes a place among the positions and orders.
        Adds: Whether it raises exposure; what only takes some away is followed within its instant alone.
    """

    Mandate: int
    Action: ActionAPI
    Addition: Union[AdditionAPI, None]
    Opening: bool
    Adds: bool

class OutlookAPI:
    """The book of a mandate as some orders will leave it.

    It reads like the book, which stays as it is: only the positions and waiting orders are its own, and those the orders do not touch are the
    book's. What an order opens has no `UID` before the broker gives it one, so nothing can name it, and is priced at the last quote. Nothing is worked out until it is read.
    """

    __slots__ = ("_mandate_", "_book_", "_ahead_", "_positions_", "_orders_", "_count_")

    def __init__(self, mandate: MandateAPI, actions: Iterable[ActionAPI] = ()) -> None:
        """Starts from the book.

        Args:
            mandate: The mandate.
            actions: The orders to carry out, in turn.
        """
        self._mandate_ = mandate
        self._book_ = mandate.Book
        self._ahead_: list[ActionAPI] = list(actions)
        self._positions_: Union[dict, None] = None
        self._orders_: Union[dict, None] = None
        self._count_: int = 0

    def __getattr__(self, name: str) -> Any:
        """Reads from the book whatever the orders do not change.

        Args:
            name: The name.
        """
        return getattr(self._book_, name)

    def add(self, action: ActionAPI) -> None:
        """Carries out one more order, after those before it.

        Args:
            action: The order.
        """
        self._ahead_.append(action)

    def _settle_(self) -> bool:
        """Carries out the orders that wait to be.

        Returns:
            Whether anything differs from the book.
        """
        # Taken away first, since working one in reads what those before it left
        ahead, self._ahead_ = self._ahead_, []
        if ahead:
            if self._positions_ is None:
                self._positions_ = {position.UID: position for position in (*self._book_.BuyPositions, *self._book_.SellPositions)}
                self._orders_ = {order.UID: order for order in (*self._book_.BuyOrders, *self._book_.SellOrders)}
            for action in ahead: self._carry_out_(action)
        return self._positions_ is not None

    def _carry_out_(self, action: ActionAPI) -> None:
        """Works one order in; one about something that is not held changes nothing.

        Args:
            action: The order.
        """
        name = action.ActionID.name
        if name.startswith("Open"): return self._open_(action)
        held, uid = (self._positions_, action.PositionID) if "Position" in name else (self._orders_, action.OrderID)
        item = held.get(uid)
        if item is None: return
        if name.startswith("Close"): del held[uid]
        elif name.endswith("Volume"):
            # An increase only raises and a decrease only lowers
            if not (name.startswith("Increase") and action.Volume < item.Volume or name.startswith("Decrease") and action.Volume > item.Volume): self._resize_(held, uid, action.Volume)
        # A target and an expiry count for nothing here
        elif name.endswith("StopLoss"): held[uid] = self._moved_(item, "_stop_loss_price_", "StopLossPrice", action.StopLoss)
        elif name.endswith("StopPrice"): held[uid] = self._moved_(item, "_stop_price_", "StopPrice", action.StopPrice)
        elif name.endswith("LimitPrice"): held[uid] = self._moved_(item, "_limit_price_", "LimitPrice", action.LimitPrice)

    @staticmethod
    def _moved_(item: Union[PositionAPI, OrderAPI], backing: str, name: str, level: Union[float, None]) -> Union[PositionAPI, OrderAPI]:
        """Returns a copy of a position or an order with one of its levels moved.

        Args:
            item: The position or order.
            backing: The attribute behind the level.
            name: The level.
            level: Its new price, or `None` for none.
        """
        moved = copy(item)
        # The price is an object that a copy shares, so it is replaced and not written to
        setattr(moved, backing, None)
        if level is not None: setattr(moved, name, level)
        return moved

    @staticmethod
    def _resize_(held: dict, uid: Any, volume: float) -> None:
        """Gives a position or an order another volume, and lets go of one without any.

        Args:
            held: The positions or the orders.
            uid: Its key.
            volume: The volume.
        """
        if volume <= EPSILON:
            del held[uid]
            return
        held[uid] = copy(held[uid])
        held[uid].Volume = volume

    def _open_(self, action: ActionAPI) -> None:
        """Works in an order that opens: on a netted account it joins, reduces or turns the position held, and a `Net` one closes the other side first.

        Args:
            action: The order.
        """
        self._count_ += 1
        key, security, volume = f"New {self._count_}", self._mandate_.Security, action.Volume
        if action.ActionID.name.endswith("Order"):
            kind = OrderType[action.ActionID.name.removeprefix("Open").removeprefix(action.Direction.name).removesuffix("Order")]
            self._orders_[key] = OrderAPI(Account=self._book_.Account, Security=security, Direction=action.Direction, OrderType=kind, Volume=volume, LimitPrice=getattr(action, "LimitPrice", None), StopPrice=getattr(action, "StopPrice", None), StopLossPrice=action.StopLoss)
            return
        if self._netted_():
            place, held = next(iter(self._positions_.items()), (None, None))
            if held is not None:
                left = held.Volume + (volume if held.Direction is action.Direction else -volume)
                self._resize_(self._positions_, place, left)
                if left >= -EPSILON: return
                volume = -left
        elif action.Net:
            plan, volume = self.offsets(action.Direction, volume)
            for position, taken in plan: self._resize_(self._positions_, position.UID, position.Volume - taken)
            if volume <= EPSILON: return
        quote = ViewAPI.quote(self._mandate_)
        entry = None if quote is None else (quote.Ask if action.Direction is Direction.Buy else quote.Bid).Price
        distance = action.StopLoss * security.Contract.PipSize if action.StopLoss and entry is not None else None
        stop = None if distance is None else entry - distance if action.Direction is Direction.Buy else entry + distance
        self._positions_[key] = PositionAPI(Account=self._book_.Account, Security=security, Type=action.PositionType, Direction=action.Direction, EntryPrice=entry, Volume=volume, StopLossPrice=stop)

    def _netted_(self) -> bool:
        """Tells whether the account holds one position a product."""
        account = self._book_.Account
        return account is not None and account.AccountType is AccountType.Netted

    def offsets(self, direction: Direction, volume: float) -> tuple[list[tuple[PositionAPI, float]], float]:
        """Plans which positions a `Net` order closes, oldest first; what has no `UID` yet cannot be closed.

        Args:
            direction: The direction of the order; it offsets the positions of the other side.
            volume: The volume of the order.

        Returns:
            The positions with the volume taken from each, and the volume left over.
        """
        return BookAPI.plan([position for position in (self.SellPositions if direction is Direction.Buy else self.BuyPositions) if position.UID is not None], volume)

    def position(self, uid: int) -> Union[PositionAPI, None]:
        """Finds a position.

        Args:
            uid: The UID.
        """
        return self._positions_.get(uid) if self._settle_() else self._book_.position(uid)

    def order(self, uid: int) -> Union[OrderAPI, None]:
        """Finds a waiting order.

        Args:
            uid: The UID.
        """
        return self._orders_.get(uid) if self._settle_() else self._book_.order(uid)

    @property
    def BuyPositions(self) -> list[PositionAPI]:
        """The long positions."""
        return [position for position in self._positions_.values() if position.IsLong] if self._settle_() else self._book_.BuyPositions

    @property
    def SellPositions(self) -> list[PositionAPI]:
        """The short positions."""
        return [position for position in self._positions_.values() if position.IsShort] if self._settle_() else self._book_.SellPositions

    @property
    def BuyOrders(self) -> list[OrderAPI]:
        """The waiting buy orders."""
        return [order for order in self._orders_.values() if order.IsBuy] if self._settle_() else self._book_.BuyOrders

    @property
    def SellOrders(self) -> list[OrderAPI]:
        """The waiting sell orders."""
        return [order for order in self._orders_.values() if order.IsSell] if self._settle_() else self._book_.SellOrders

__all__ = ["UnderwayAPI", "OutlookAPI"]