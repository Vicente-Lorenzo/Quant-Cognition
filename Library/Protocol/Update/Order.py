"""Events about pending orders: opened, modified, closed, filled and expired.

Every event has a buy and a sell form that differ only in their `Direction`.
"""
from typing import ClassVar
from dataclasses import dataclass

from Library.Market.Price import Direction
from Library.Protocol.Update.Update import UpdateAPI
from Library.Book.Order import OrderAPI
from Library.Market.Bar import BarAPI

@dataclass(slots=True)
class _OrderUpdateAPI_(UpdateAPI):
    """An event about one order.

    Attributes:
        Bar: The bar at the time.
        Order: The order.
    """

    Bar: BarAPI
    Order: OrderAPI

@dataclass(slots=True)
class OpenedBuyStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop order was opened."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenedSellStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop order was opened."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a buy stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a sell stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopOrderStopPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop price of a buy stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopOrderStopPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop price of a sell stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a buy stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a sell stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a buy stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a sell stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ClosedBuyStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop order was closed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ClosedSellStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop order was closed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class FilledBuyStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop order was filled."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class FilledSellStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop order was filled."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ExpiredBuyStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop order was expired."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ExpiredSellStopOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop order was expired."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class OpenedBuyLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy limit order was opened."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenedSellLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell limit order was opened."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyLimitOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a buy limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellLimitOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a sell limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyLimitOrderLimitPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the limit price of a buy limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellLimitOrderLimitPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the limit price of a sell limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyLimitOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a buy limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellLimitOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a sell limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyLimitOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a buy limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellLimitOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a sell limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ClosedBuyLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy limit order was closed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ClosedSellLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell limit order was closed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class FilledBuyLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy limit order was filled."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class FilledSellLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell limit order was filled."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ExpiredBuyLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy limit order was expired."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ExpiredSellLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell limit order was expired."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class OpenedBuyStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop limit order was opened."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenedSellStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop limit order was opened."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderVolumeUpdateAPI(_OrderUpdateAPI_):
    """Event that the volume of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderStopPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop price of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderStopPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop price of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderLimitPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the limit price of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderLimitPriceUpdateAPI(_OrderUpdateAPI_):
    """Event that the limit price of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderStopLossUpdateAPI(_OrderUpdateAPI_):
    """Event that the stop loss of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderTakeProfitUpdateAPI(_OrderUpdateAPI_):
    """Event that the take profit of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ClosedBuyStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop limit order was closed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ClosedSellStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop limit order was closed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class FilledBuyStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop limit order was filled."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class FilledSellStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop limit order was filled."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ExpiredBuyStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a buy stop limit order was expired."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ExpiredSellStopLimitOrderUpdateAPI(_OrderUpdateAPI_):
    """Event that a sell stop limit order was expired."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a buy stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a sell stop order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyLimitOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a buy limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellLimitOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a sell limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyStopLimitOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a buy stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellStopLimitOrderExpiryUpdateAPI(_OrderUpdateAPI_):
    """Event that the expiry of a sell stop limit order was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

__all__ = [
    "OpenedBuyStopOrderUpdateAPI",
    "OpenedSellStopOrderUpdateAPI",
    "ModifiedBuyStopOrderVolumeUpdateAPI",
    "ModifiedSellStopOrderVolumeUpdateAPI",
    "ModifiedBuyStopOrderStopPriceUpdateAPI",
    "ModifiedSellStopOrderStopPriceUpdateAPI",
    "ModifiedBuyStopOrderStopLossUpdateAPI",
    "ModifiedSellStopOrderStopLossUpdateAPI",
    "ModifiedBuyStopOrderTakeProfitUpdateAPI",
    "ModifiedSellStopOrderTakeProfitUpdateAPI",
    "ClosedBuyStopOrderUpdateAPI",
    "ClosedSellStopOrderUpdateAPI",
    "FilledBuyStopOrderUpdateAPI",
    "FilledSellStopOrderUpdateAPI",
    "ExpiredBuyStopOrderUpdateAPI",
    "ExpiredSellStopOrderUpdateAPI",
    "OpenedBuyLimitOrderUpdateAPI",
    "OpenedSellLimitOrderUpdateAPI",
    "ModifiedBuyLimitOrderVolumeUpdateAPI",
    "ModifiedSellLimitOrderVolumeUpdateAPI",
    "ModifiedBuyLimitOrderLimitPriceUpdateAPI",
    "ModifiedSellLimitOrderLimitPriceUpdateAPI",
    "ModifiedBuyLimitOrderStopLossUpdateAPI",
    "ModifiedSellLimitOrderStopLossUpdateAPI",
    "ModifiedBuyLimitOrderTakeProfitUpdateAPI",
    "ModifiedSellLimitOrderTakeProfitUpdateAPI",
    "ClosedBuyLimitOrderUpdateAPI",
    "ClosedSellLimitOrderUpdateAPI",
    "FilledBuyLimitOrderUpdateAPI",
    "FilledSellLimitOrderUpdateAPI",
    "ExpiredBuyLimitOrderUpdateAPI",
    "ExpiredSellLimitOrderUpdateAPI",
    "OpenedBuyStopLimitOrderUpdateAPI",
    "OpenedSellStopLimitOrderUpdateAPI",
    "ModifiedBuyStopLimitOrderVolumeUpdateAPI",
    "ModifiedSellStopLimitOrderVolumeUpdateAPI",
    "ModifiedBuyStopLimitOrderStopPriceUpdateAPI",
    "ModifiedSellStopLimitOrderStopPriceUpdateAPI",
    "ModifiedBuyStopLimitOrderLimitPriceUpdateAPI",
    "ModifiedSellStopLimitOrderLimitPriceUpdateAPI",
    "ModifiedBuyStopLimitOrderStopLossUpdateAPI",
    "ModifiedSellStopLimitOrderStopLossUpdateAPI",
    "ModifiedBuyStopLimitOrderTakeProfitUpdateAPI",
    "ModifiedSellStopLimitOrderTakeProfitUpdateAPI",
    "ClosedBuyStopLimitOrderUpdateAPI",
    "ClosedSellStopLimitOrderUpdateAPI",
    "FilledBuyStopLimitOrderUpdateAPI",
    "FilledSellStopLimitOrderUpdateAPI",
    "ExpiredBuyStopLimitOrderUpdateAPI",
    "ExpiredSellStopLimitOrderUpdateAPI",
    "ModifiedBuyStopOrderExpiryUpdateAPI",
    "ModifiedSellStopOrderExpiryUpdateAPI",
    "ModifiedBuyLimitOrderExpiryUpdateAPI",
    "ModifiedSellLimitOrderExpiryUpdateAPI",
    "ModifiedBuyStopLimitOrderExpiryUpdateAPI",
    "ModifiedSellStopLimitOrderExpiryUpdateAPI"
]