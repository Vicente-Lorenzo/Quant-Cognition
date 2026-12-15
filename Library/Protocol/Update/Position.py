"""Events about positions: opened, resized, protected, closed by a stop loss, take profit or margin call.

Every event has a buy and a sell form that differ only in their `Direction`.
"""
from typing import ClassVar
from dataclasses import dataclass

from Library.Market.Price import Direction
from Library.Protocol.Update.Update import UpdateAPI
from Library.Book.Position import PositionAPI
from Library.Book.Trade import TradeAPI
from Library.Market.Bar import BarAPI

@dataclass(slots=True)
class _PositionUpdateAPI_(UpdateAPI):
    """An event about one position.

    Attributes:
        Bar: The bar at the time.
        Position: The position.
    """

    Bar: BarAPI
    Position: PositionAPI

@dataclass(slots=True)
class _TradeUpdateAPI_(_PositionUpdateAPI_):
    """A position event that realized a trade.

    Attributes:
        Trade: The trade the event produced.
    """

    Trade: TradeAPI

@dataclass(slots=True)
class OpenedBuyPositionUpdateAPI(_PositionUpdateAPI_):
    """Event that a buy position was opened."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenedSellPositionUpdateAPI(_PositionUpdateAPI_):
    """Event that a sell position was opened."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class IncreasedBuyPositionVolumeUpdateAPI(_PositionUpdateAPI_):
    """Event that the volume of a buy position was increased."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class IncreasedSellPositionVolumeUpdateAPI(_PositionUpdateAPI_):
    """Event that the volume of a sell position was increased."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class DecreasedBuyPositionVolumeUpdateAPI(_TradeUpdateAPI_):
    """Event that the volume of a buy position was decreased."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class DecreasedSellPositionVolumeUpdateAPI(_TradeUpdateAPI_):
    """Event that the volume of a sell position was decreased."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyPositionStopLossUpdateAPI(_PositionUpdateAPI_):
    """Event that the stop loss of a buy position was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellPositionStopLossUpdateAPI(_PositionUpdateAPI_):
    """Event that the stop loss of a sell position was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifiedBuyPositionTakeProfitUpdateAPI(_PositionUpdateAPI_):
    """Event that the take profit of a buy position was changed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifiedSellPositionTakeProfitUpdateAPI(_PositionUpdateAPI_):
    """Event that the take profit of a sell position was changed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ClosedBuyPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that a buy position was closed."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ClosedSellPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that a sell position was closed."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class StopLossBuyPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that the stop loss closed a buy position."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class StopLossSellPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that the stop loss closed a sell position."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class TakeProfitBuyPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that the take profit closed a buy position."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class TakeProfitSellPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that the take profit closed a sell position."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class MarginCallBuyPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that a margin call (stop-out) closed a buy position."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class MarginCallSellPositionUpdateAPI(_TradeUpdateAPI_):
    """Event that a margin call (stop-out) closed a sell position."""

    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class MarginCallDecreasedBuyPositionVolumeUpdateAPI(_TradeUpdateAPI_):
    """Event that a margin call decreased the volume of a buy position."""

    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class MarginCallDecreasedSellPositionVolumeUpdateAPI(_TradeUpdateAPI_):
    """Event that a margin call decreased the volume of a sell position."""

    Direction: ClassVar[Direction] = Direction.Sell

__all__ = [
    "OpenedBuyPositionUpdateAPI",
    "OpenedSellPositionUpdateAPI",
    "IncreasedBuyPositionVolumeUpdateAPI",
    "IncreasedSellPositionVolumeUpdateAPI",
    "DecreasedBuyPositionVolumeUpdateAPI",
    "DecreasedSellPositionVolumeUpdateAPI",
    "ModifiedBuyPositionStopLossUpdateAPI",
    "ModifiedSellPositionStopLossUpdateAPI",
    "ModifiedBuyPositionTakeProfitUpdateAPI",
    "ModifiedSellPositionTakeProfitUpdateAPI",
    "ClosedBuyPositionUpdateAPI",
    "ClosedSellPositionUpdateAPI",
    "StopLossBuyPositionUpdateAPI",
    "StopLossSellPositionUpdateAPI",
    "TakeProfitBuyPositionUpdateAPI",
    "TakeProfitSellPositionUpdateAPI",
    "MarginCallBuyPositionUpdateAPI",
    "MarginCallSellPositionUpdateAPI",
    "MarginCallDecreasedBuyPositionVolumeUpdateAPI",
    "MarginCallDecreasedSellPositionVolumeUpdateAPI"
]