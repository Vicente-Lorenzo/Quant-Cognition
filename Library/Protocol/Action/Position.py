"""Commands that open, resize, protect and close positions.

Every command has a buy and a sell form that differ only in their `ActionID` and `Direction`.
"""
from typing import Union, ClassVar
from dataclasses import dataclass

from Library.Market.Price import Direction
from Library.Utility.Typing import cast
from Library.Protocol.Binary import BinaryAPI
from Library.Book.Position import PositionType
from Library.Protocol.Action.Action import ActionAPI, ActionID

@dataclass(slots=True)
class _OpenPositionActionAPI_(ActionAPI):
    """A command that opens a position.

    Attributes:
        PositionType: The kind of position.
        Volume: The volume.
        StopLoss: The stop loss price or `None`.
        TakeProfit: The take profit price or `None`.
        Net: Whether the position nets against the opposite one; it is carried in the record and not sent on the wire.
        Trailing: Whether the stop loss trails.
        Reference: A caller's label for the position.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 's', 'd', 'D', 'D', 'B', 's')
    PositionType: PositionType
    Volume: float
    StopLoss: Union[float, None]
    TakeProfit: Union[float, None]
    Net: bool = False
    Trailing: bool = False
    Reference: Union[str, None] = None

    def __post_init__(self):
        """Converts the position type and the protection prices, `None` for a price that is not a number."""
        self.PositionType = PositionType(self.PositionType)
        self.StopLoss = cast(self.StopLoss, float, None)
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, position type name, volume, stop loss, take profit, trailing flag and reference."""
        return self._binary_.pack(self.ActionID.value, self.PositionType.name, self.Volume, self.StopLoss, self.TakeProfit, int(self.Trailing), self.Reference)

@dataclass(slots=True)
class _PositionVolumeActionAPI_(ActionAPI):
    """A command that changes the volume of a position.

    Attributes:
        PositionID: The position.
        Volume: The volume to add, remove or set, by the command.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'd')
    PositionID: int
    Volume: float

    def serialize(self) -> bytes:
        """Packs the action number, position and volume."""
        return self._binary_.pack(self.ActionID.value, self.PositionID, self.Volume)

@dataclass(slots=True)
class _ModifyPositionStopLossActionAPI_(ActionAPI):
    """A command that sets the stop loss of a position.

    Attributes:
        PositionID: The position.
        StopLoss: The price, or `None` to remove it.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'D')
    PositionID: int
    StopLoss: Union[float, None]

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.StopLoss = cast(self.StopLoss, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, position and stop loss."""
        return self._binary_.pack(self.ActionID.value, self.PositionID, self.StopLoss)

@dataclass(slots=True)
class _ModifyPositionTakeProfitActionAPI_(ActionAPI):
    """A command that sets the take profit of a position.

    Attributes:
        PositionID: The position.
        TakeProfit: The price, or `None` to remove it.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 'D')
    PositionID: int
    TakeProfit: Union[float, None]

    def __post_init__(self):
        """Converts the price to a float, `None` when that fails."""
        self.TakeProfit = cast(self.TakeProfit, float, None)

    def serialize(self) -> bytes:
        """Packs the action number, position and take profit."""
        return self._binary_.pack(self.ActionID.value, self.PositionID, self.TakeProfit)

@dataclass(slots=True)
class _ClosePositionActionAPI_(ActionAPI):
    """A command that closes a position.

    Attributes:
        PositionID: The position.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i')
    PositionID: int

    def serialize(self) -> bytes:
        """Packs the action number and position."""
        return self._binary_.pack(self.ActionID.value, self.PositionID)

@dataclass(slots=True)
class OpenBuyPositionActionAPI(_OpenPositionActionAPI_):
    """Action that opens a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.OpenBuyPosition
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class OpenSellPositionActionAPI(_OpenPositionActionAPI_):
    """Action that opens a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.OpenSellPosition
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class IncreaseBuyPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that increases the volume of a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.IncreaseBuyPositionVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class IncreaseSellPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that increases the volume of a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.IncreaseSellPositionVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class DecreaseBuyPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that decreases the volume of a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.DecreaseBuyPositionVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class DecreaseSellPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that decreases the volume of a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.DecreaseSellPositionVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that sets the volume of a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyPositionVolume
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellPositionVolumeActionAPI(_PositionVolumeActionAPI_):
    """Action that sets the volume of a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellPositionVolume
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyPositionStopLossActionAPI(_ModifyPositionStopLossActionAPI_):
    """Action that changes the stop loss of a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyPositionStopLoss
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellPositionStopLossActionAPI(_ModifyPositionStopLossActionAPI_):
    """Action that changes the stop loss of a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellPositionStopLoss
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class ModifyBuyPositionTakeProfitActionAPI(_ModifyPositionTakeProfitActionAPI_):
    """Action that changes the take profit of a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifyBuyPositionTakeProfit
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class ModifySellPositionTakeProfitActionAPI(_ModifyPositionTakeProfitActionAPI_):
    """Action that changes the take profit of a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.ModifySellPositionTakeProfit
    Direction: ClassVar[Direction] = Direction.Sell

@dataclass(slots=True)
class CloseBuyPositionActionAPI(_ClosePositionActionAPI_):
    """Action that closes a buy position."""

    ActionID: ClassVar[ActionID] = ActionID.CloseBuyPosition
    Direction: ClassVar[Direction] = Direction.Buy

@dataclass(slots=True)
class CloseSellPositionActionAPI(_ClosePositionActionAPI_):
    """Action that closes a sell position."""

    ActionID: ClassVar[ActionID] = ActionID.CloseSellPosition
    Direction: ClassVar[Direction] = Direction.Sell

__all__ = [
    "OpenBuyPositionActionAPI",
    "OpenSellPositionActionAPI",
    "IncreaseBuyPositionVolumeActionAPI",
    "IncreaseSellPositionVolumeActionAPI",
    "DecreaseBuyPositionVolumeActionAPI",
    "DecreaseSellPositionVolumeActionAPI",
    "ModifyBuyPositionVolumeActionAPI",
    "ModifySellPositionVolumeActionAPI",
    "ModifyBuyPositionStopLossActionAPI",
    "ModifySellPositionStopLossActionAPI",
    "ModifyBuyPositionTakeProfitActionAPI",
    "ModifySellPositionTakeProfitActionAPI",
    "CloseBuyPositionActionAPI",
    "CloseSellPositionActionAPI"
]