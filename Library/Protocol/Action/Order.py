"""Commands that open, modify and cancel pending orders: stop, limit and stop-limit.

Every command has a buy and a sell form that differ only in their `ActionID` and `Direction`.
"""
from typing import Union, ClassVar
from datetime import datetime
from dataclasses import dataclass

from Library.Market.Price import Direction
from Library.Utility.Typing import cast
from Library.Utility.Datetime import datetime_to_epoch
from Library.Protocol.Binary import BinaryAPI
from Library.Protocol.Action.Action import ActionAPI, ActionID

@dataclass(slots=True)
class _OpenStopOrderActionAPI_(ActionAPI):
    """A command that opens a stop order.

    Attributes:
        Volume: The volume.
        StopPrice: The trigger price; `None` when it is not a number.
        StopLoss: The stop loss price or `None`.
        TakeProfit: The take profit price or `None`.
        Expiry: When the order lapses, or `None` for never.
        Reference: A caller's label for the order.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'd', 'd', 'D', 'D', 'q', 's')
    Volume: float
    StopPrice: float
    StopLoss: Union[float, None]
    TakeProfit: Union[float, None]
    Expiry: Union[datetime, None] = None
    Reference: Union[str, None] = None

    def __post_init__(self):
        """Converts the prices to floats, `None` where that fails."""
        self.StopPrice = cast(self.StopPrice, float, None)
        self.StopLoss = cast(self.StopLoss, float, None)
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, volume, stop price, stop loss, take profit, expiry (epoch, 0 for none) and reference."""
        return self._binary_.pack(self.ActionID.value, self.Volume, self.StopPrice, self.StopLoss, self.TakeProfit, datetime_to_epoch(self.Expiry) if self.Expiry else 0, self.Reference)

@dataclass(slots=True)
class _OpenLimitOrderActionAPI_(ActionAPI):
    """A command that opens a limit order.

    Attributes:
        Volume: The volume.
        LimitPrice: The limit price; `None` when it is not a number.
        StopLoss: The stop loss price or `None`.
        TakeProfit: The take profit price or `None`.
        Expiry: When the order lapses, or `None` for never.
        Reference: A caller's label for the order.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'd', 'd', 'D', 'D', 'q', 's')
    Volume: float
    LimitPrice: float
    StopLoss: Union[float, None]
    TakeProfit: Union[float, None]
    Expiry: Union[datetime, None] = None
    Reference: Union[str, None] = None

    def __post_init__(self):
        """Converts the prices to floats, `None` where that fails."""
        self.LimitPrice = cast(self.LimitPrice, float, None)
        self.StopLoss = cast(self.StopLoss, float, None)
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, volume, limit price, stop loss, take profit, expiry (epoch, 0 for none) and reference."""
        return self._binary_.pack(self.ActionID.value, self.Volume, self.LimitPrice, self.StopLoss, self.TakeProfit, datetime_to_epoch(self.Expiry) if self.Expiry else 0, self.Reference)

@dataclass(slots=True)
class _OpenStopLimitOrderActionAPI_(ActionAPI):
    """A command that opens a stop-limit order.

    Attributes:
        Volume: The volume.
        StopPrice: The trigger price; `None` when it is not a number.
        LimitPrice: The limit price once triggered; `None` when it is not a number.
        StopLoss: The stop loss price or `None`.
        TakeProfit: The take profit price or `None`.
        Expiry: When the order lapses, or `None` for never.
        Reference: A caller's label for the order.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'd', 'd', 'd', 'D', 'D', 'q', 's')
    Volume: float
    StopPrice: float
    LimitPrice: float
    StopLoss: Union[float, None]
    TakeProfit: Union[float, None]
    Expiry: Union[datetime, None] = None
    Reference: Union[str, None] = None

    def __post_init__(self):
        """Converts the prices to floats, `None` where that fails."""
        self.StopPrice = cast(self.StopPrice, float, None)
        self.LimitPrice = cast(self.LimitPrice, float, None)
        self.StopLoss = cast(self.StopLoss, float, None)
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, volume, stop price, limit price, stop loss, take profit, expiry (epoch, 0 for none) and reference."""
        return self._binary_.pack(self.ActionID.value, self.Volume, self.StopPrice, self.LimitPrice, self.StopLoss, self.TakeProfit, datetime_to_epoch(self.Expiry) if self.Expiry else 0, self.Reference)

@dataclass(slots=True)
class _ModifyOrderVolumeActionAPI_(ActionAPI):
    """A command that sets the volume of an order.

    Attributes:
        OrderID: The order.
        Volume: The new volume.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'd')
    OrderID: int
    Volume: float

    def serialize(self) -> bytes:
        """Packs the action number, order and volume."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, self.Volume)

@dataclass(slots=True)
class _ModifyOrderStopPriceActionAPI_(ActionAPI):
    """A command that sets the stop price of an order.

    Attributes:
        OrderID: The order.
        StopPrice: The new price; `None` when it is not a number.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'd')
    OrderID: int
    StopPrice: float

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.StopPrice = cast(self.StopPrice, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, order and stop price."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, self.StopPrice)

@dataclass(slots=True)
class _ModifyOrderLimitPriceActionAPI_(ActionAPI):
    """A command that sets the limit price of an order.

    Attributes:
        OrderID: The order.
        LimitPrice: The new price; `None` when it is not a number.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'd')
    OrderID: int
    LimitPrice: float

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.LimitPrice = cast(self.LimitPrice, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, order and limit price."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, self.LimitPrice)

@dataclass(slots=True)
class _ModifyOrderStopLossActionAPI_(ActionAPI):
    """A command that sets the stop loss of an order.

    Attributes:
        OrderID: The order.
        StopLoss: The price, or `None` to remove it.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'D')
    OrderID: int
    StopLoss: Union[float, None]

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.StopLoss = cast(self.StopLoss, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, order and stop loss."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, self.StopLoss)

@dataclass(slots=True)
class _ModifyOrderTakeProfitActionAPI_(ActionAPI):
    """A command that sets the take profit of an order.

    Attributes:
        OrderID: The order.
        TakeProfit: The price, or `None` to remove it.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'D')
    OrderID: int
    TakeProfit: Union[float, None]

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, order and take profit."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, self.TakeProfit)

@dataclass(slots=True)
class _CloseOrderActionAPI_(ActionAPI):
    """A command that cancels an order.

    Attributes:
        OrderID: The order.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i')
    OrderID: int

    def serialize(self) -> bytes:
        """Packs the action number and order."""
        return self._binary_.pack(self.ActionID.value, self.OrderID)

@dataclass(slots=True)
class OpenBuyStopOrderActionAPI(_OpenStopOrderActionAPI_):
    """Action that opens a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenBuyStopOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenSellStopOrderActionAPI(_OpenStopOrderActionAPI_):
    """Action that opens a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenSellStopOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopOrderVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopOrderVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopOrderStopPriceActionAPI(_ModifyOrderStopPriceActionAPI_):
    """Action that changes the stop price of a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopOrderStopPrice
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopOrderStopPriceActionAPI(_ModifyOrderStopPriceActionAPI_):
    """Action that changes the stop price of a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopOrderStopPrice
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class CloseBuyStopOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseBuyStopOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class CloseSellStopOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseSellStopOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class OpenBuyLimitOrderActionAPI(_OpenLimitOrderActionAPI_):
    """Action that opens a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenBuyLimitOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenSellLimitOrderActionAPI(_OpenLimitOrderActionAPI_):
    """Action that opens a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenSellLimitOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyLimitOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyLimitOrderVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellLimitOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellLimitOrderVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyLimitOrderLimitPriceActionAPI(_ModifyOrderLimitPriceActionAPI_):
    """Action that changes the limit price of a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyLimitOrderLimitPrice
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellLimitOrderLimitPriceActionAPI(_ModifyOrderLimitPriceActionAPI_):
    """Action that changes the limit price of a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellLimitOrderLimitPrice
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyLimitOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyLimitOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellLimitOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellLimitOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyLimitOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyLimitOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellLimitOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellLimitOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class CloseBuyLimitOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseBuyLimitOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class CloseSellLimitOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseSellLimitOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class OpenBuyStopLimitOrderActionAPI(_OpenStopLimitOrderActionAPI_):
    """Action that opens a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenBuyStopLimitOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenSellStopLimitOrderActionAPI(_OpenStopLimitOrderActionAPI_):
    """Action that opens a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.OpenSellStopLimitOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderVolumeActionAPI(_ModifyOrderVolumeActionAPI_):
    """Action that sets the volume of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderStopPriceActionAPI(_ModifyOrderStopPriceActionAPI_):
    """Action that changes the stop price of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderStopPrice
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderStopPriceActionAPI(_ModifyOrderStopPriceActionAPI_):
    """Action that changes the stop price of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderStopPrice
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderLimitPriceActionAPI(_ModifyOrderLimitPriceActionAPI_):
    """Action that changes the limit price of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderLimitPrice
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderLimitPriceActionAPI(_ModifyOrderLimitPriceActionAPI_):
    """Action that changes the limit price of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderLimitPrice
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderStopLossActionAPI(_ModifyOrderStopLossActionAPI_):
    """Action that changes the stop loss of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderStopLoss
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderTakeProfitActionAPI(_ModifyOrderTakeProfitActionAPI_):
    """Action that changes the take profit of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderTakeProfit
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class CloseBuyStopLimitOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseBuyStopLimitOrder
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class CloseSellStopLimitOrderActionAPI(_CloseOrderActionAPI_):
    """Action that cancels a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.CloseSellStopLimitOrder
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class _ModifyOrderExpiryActionAPI_(ActionAPI):
    """A command that sets the expiry of an order.

    Attributes:
        OrderID: The order.
        Expiry: When the order lapses, or `None` for never.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'q')
    OrderID: int
    Expiry: Union[datetime, None]

    def serialize(self) -> bytes:
        """Packs the action number, order and expiry (epoch, 0 for none)."""
        return self._binary_.pack(self.ActionID.value, self.OrderID, datetime_to_epoch(self.Expiry) if self.Expiry else 0)

@dataclass(slots=True)
class ModifyBuyStopOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a buy stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopOrderExpiry
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a sell stop order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopOrderExpiry
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyLimitOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a buy limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyLimitOrderExpiry
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellLimitOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a sell limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellLimitOrderExpiry
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyStopLimitOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a buy stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyStopLimitOrderExpiry
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellStopLimitOrderExpiryActionAPI(_ModifyOrderExpiryActionAPI_):
    """Action that changes the expiry of a sell stop limit order."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellStopLimitOrderExpiry
    Direction: ClassVar[Direction] = Direction.Sell

__all__ = [
    "OpenBuyStopOrderActionAPI",
    "OpenSellStopOrderActionAPI",
    "ModifyBuyStopOrderVolumeActionAPI",
    "ModifySellStopOrderVolumeActionAPI",
    "ModifyBuyStopOrderStopPriceActionAPI",
    "ModifySellStopOrderStopPriceActionAPI",
    "ModifyBuyStopOrderStopLossActionAPI",
    "ModifySellStopOrderStopLossActionAPI",
    "ModifyBuyStopOrderTakeProfitActionAPI",
    "ModifySellStopOrderTakeProfitActionAPI",
    "CloseBuyStopOrderActionAPI",
    "CloseSellStopOrderActionAPI",
    "OpenBuyLimitOrderActionAPI",
    "OpenSellLimitOrderActionAPI",
    "ModifyBuyLimitOrderVolumeActionAPI",
    "ModifySellLimitOrderVolumeActionAPI",
    "ModifyBuyLimitOrderLimitPriceActionAPI",
    "ModifySellLimitOrderLimitPriceActionAPI",
    "ModifyBuyLimitOrderStopLossActionAPI",
    "ModifySellLimitOrderStopLossActionAPI",
    "ModifyBuyLimitOrderTakeProfitActionAPI",
    "ModifySellLimitOrderTakeProfitActionAPI",
    "CloseBuyLimitOrderActionAPI",
    "CloseSellLimitOrderActionAPI",
    "OpenBuyStopLimitOrderActionAPI",
    "OpenSellStopLimitOrderActionAPI",
    "ModifyBuyStopLimitOrderVolumeActionAPI",
    "ModifySellStopLimitOrderVolumeActionAPI",
    "ModifyBuyStopLimitOrderStopPriceActionAPI",
    "ModifySellStopLimitOrderStopPriceActionAPI",
    "ModifyBuyStopLimitOrderLimitPriceActionAPI",
    "ModifySellStopLimitOrderLimitPriceActionAPI",
    "ModifyBuyStopLimitOrderStopLossActionAPI",
    "ModifySellStopLimitOrderStopLossActionAPI",
    "ModifyBuyStopLimitOrderTakeProfitActionAPI",
    "ModifySellStopLimitOrderTakeProfitActionAPI",
    "CloseBuyStopLimitOrderActionAPI",
    "CloseSellStopLimitOrderActionAPI",
    "ModifyBuyStopOrderExpiryActionAPI",
    "ModifySellStopOrderExpiryActionAPI",
    "ModifyBuyLimitOrderExpiryActionAPI",
    "ModifySellLimitOrderExpiryActionAPI",
    "ModifyBuyStopLimitOrderExpiryActionAPI",
    "ModifySellStopLimitOrderExpiryActionAPI"
]