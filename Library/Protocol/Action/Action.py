"""The base of every command Python sends to the C# Connector, its identifiers and the commands that carry no order.

`ActionID` numbers every command on the wire (mirrored to C#); `ActionAPI` serializes a command and converts it to and from a plain record;
the concrete commands here are lifecycle (`Init`, `Execution`, `Complete`, `Shutdown`), price and equity targets and stream subscriptions.
"""
from __future__ import annotations

import math

from enum import Enum, IntFlag
from datetime import datetime
from typing import Any, Union, ClassVar
from dataclasses import dataclass, field, fields

from Library.Market.Price import Direction
from Library.Protocol.Binary import BinaryAPI
from Library.Database.Dataclass import DataclassAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Typing import MISSING, cast

class ActionID(EnumerationAPI):
    """The wire number of each command; the C# Connector holds the same table."""

    Init = 0
    Execution = 1
    AskAboveTarget = 2
    AskBelowTarget = 3
    BidAboveTarget = 4
    BidBelowTarget = 5
    OpenBuyStopOrder = 6
    OpenSellStopOrder = 7
    ModifyBuyStopOrderVolume = 8
    ModifySellStopOrderVolume = 9
    ModifyBuyStopOrderStopPrice = 10
    ModifySellStopOrderStopPrice = 11
    ModifyBuyStopOrderStopLoss = 12
    ModifySellStopOrderStopLoss = 13
    ModifyBuyStopOrderTakeProfit = 14
    ModifySellStopOrderTakeProfit = 15
    CloseBuyStopOrder = 16
    CloseSellStopOrder = 17
    OpenBuyLimitOrder = 18
    OpenSellLimitOrder = 19
    ModifyBuyLimitOrderVolume = 20
    ModifySellLimitOrderVolume = 21
    ModifyBuyLimitOrderLimitPrice = 22
    ModifySellLimitOrderLimitPrice = 23
    ModifyBuyLimitOrderStopLoss = 24
    ModifySellLimitOrderStopLoss = 25
    ModifyBuyLimitOrderTakeProfit = 26
    ModifySellLimitOrderTakeProfit = 27
    CloseBuyLimitOrder = 28
    CloseSellLimitOrder = 29
    OpenBuyStopLimitOrder = 30
    OpenSellStopLimitOrder = 31
    ModifyBuyStopLimitOrderVolume = 32
    ModifySellStopLimitOrderVolume = 33
    ModifyBuyStopLimitOrderStopPrice = 34
    ModifySellStopLimitOrderStopPrice = 35
    ModifyBuyStopLimitOrderLimitPrice = 36
    ModifySellStopLimitOrderLimitPrice = 37
    ModifyBuyStopLimitOrderStopLoss = 38
    ModifySellStopLimitOrderStopLoss = 39
    ModifyBuyStopLimitOrderTakeProfit = 40
    ModifySellStopLimitOrderTakeProfit = 41
    CloseBuyStopLimitOrder = 42
    CloseSellStopLimitOrder = 43
    OpenBuyPosition = 44
    OpenSellPosition = 45
    IncreaseBuyPositionVolume = 46
    IncreaseSellPositionVolume = 47
    DecreaseBuyPositionVolume = 48
    DecreaseSellPositionVolume = 49
    ModifyBuyPositionVolume = 50
    ModifySellPositionVolume = 51
    ModifyBuyPositionStopLoss = 52
    ModifySellPositionStopLoss = 53
    ModifyBuyPositionTakeProfit = 54
    ModifySellPositionTakeProfit = 55
    CloseBuyPosition = 56
    CloseSellPosition = 57
    Subscribe = 58
    Unsubscribe = 59
    Shutdown = 60
    Complete = 61
    ModifyBuyStopOrderExpiry = 62
    ModifySellStopOrderExpiry = 63
    ModifyBuyLimitOrderExpiry = 64
    ModifySellLimitOrderExpiry = 65
    ModifyBuyStopLimitOrderExpiry = 66
    ModifySellStopLimitOrderExpiry = 67
    Message = 68
    Weigh = 69
    Suspend = 70
    Resume = 71
    EquityBelowTarget = 72

@dataclass(slots=True)
class ActionAPI(DataclassAPI):
    """A command to the Connector: a numbered `ActionID`, the trade `Direction` it concerns, the `Mandate` (name) that wants it and the `Security` (ticker) of the mandate it acts on.

    Subclasses set `ActionID` and `serialize` their fields in wire order.
    """

    ActionID: ClassVar[ActionID]
    Direction: ClassVar[Direction] = Direction.Neutral
    Security: Union[str, None] = field(default=None, kw_only=True)
    Mandate: Union[str, None] = field(default=None, kw_only=True)
    Own: bool = field(default=MISSING, kw_only=True, repr=False, compare=False)

    def serialize(self) -> bytes:
        """Packs the command for the wire.

        Returns:
            The bytes: the action number then the fields.

        Raises:
            NotImplementedError: Always, in the base class.
        """
        raise NotImplementedError

    @staticmethod
    def _plain_(value: Any) -> Any:
        """Converts a field to a form a record can hold.

        Args:
            value: The field.

        Returns:
            An enumeration's name, a datetime in ISO format, or the value itself.
        """
        if isinstance(value, Enum): return value.name
        if isinstance(value, datetime): return value.isoformat()
        return value

    def record(self) -> dict:
        """Describes the command as a plain dict, for storage and display.

        Returns:
            The action's name under `ActionID` and every field that was supplied, in plain form.
        """
        return {"ActionID": self.ActionID.name, **{each.name: self._plain_(getattr(self, each.name)) for each in fields(self) if getattr(self, each.name) is not MISSING}}

    @staticmethod
    def kinds() -> dict:
        """Maps each action number to its class.

        Returns:
            The classes the `Action` package exports, by `ActionID`.
        """
        from Library.Protocol import Action as package
        kinds = (getattr(package, name) for name in package.__all__)
        return {kind.__dict__["ActionID"]: kind for kind in kinds if isinstance(kind, type) and "ActionID" in kind.__dict__}

    @classmethod
    def parse(cls, record: dict) -> ActionAPI:
        """Rebuilds a command from its record.

        Args:
            record: What `record` returned.

        Returns:
            The command of the recorded kind; an `Expiry` text becomes a datetime.
        """
        values = {name: value for name, value in record.items() if name != "ActionID"}
        if values.get("Expiry"): values["Expiry"] = datetime.fromisoformat(values["Expiry"])
        return cls.kinds()[ActionID[record["ActionID"]]](**values)

@dataclass(slots=True)
class _EmptyActionAPI_(ActionAPI):
    """A command without fields: only its number is sent."""

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B')

    def serialize(self) -> bytes:
        """Packs the action number."""
        return self._binary_.pack(self.ActionID.value)

@dataclass(slots=True)
class CompleteActionAPI(ActionAPI):
    """Action that ends the answer to a batch of updates.

    Attributes:
        Again: Whether the Connector must call once more, after telling everything the answer causes.
    """

    ActionID: ClassVar[ActionID] = ActionID.Complete
    Again: bool = False

    def serialize(self) -> bytes:
        """Packs the action number, followed by a byte when one more call is asked for."""
        return bytes((self.ActionID.value, 1)) if self.Again else bytes((self.ActionID.value,))

@dataclass(slots=True)
class ShutdownActionAPI(_EmptyActionAPI_):
    """Action that ends a run that was terminated."""

    ActionID: ClassVar[ActionID] = ActionID.Shutdown

@dataclass(slots=True)
class MessageActionAPI(ActionAPI):
    """Action that tells other strategies or the portfolio something, in the same instant; it never leaves for the broker and changes no rule for an order.

    Attributes:
        To: A mandate, a strategy for all its mandates, `Portfolio`, or `None` for everyone; the sender never hears itself.
        Subject: What it is about, which a trigger can select.
        Value: What goes with it.
    """

    ActionID: ClassVar[ActionID] = ActionID.Message
    To: Union[str, None] = None
    Subject: str = ""
    Value: Any = None

@dataclass(slots=True)
class WeighActionAPI(ActionAPI):
    """Action with which the portfolio moves the weight of the mandate it names; it never leaves for the broker, and nothing held is touched.

    Attributes:
        Weight: What the volumes the mandate opens are multiplied by from now on, zero or more.
    """

    ActionID: ClassVar[ActionID] = ActionID.Weigh
    Weight: float = 1.0

@dataclass(slots=True)
class SuspendActionAPI(ActionAPI):
    """Action with which the portfolio suspends the mandate it names: it runs on and manages what it holds, opens nothing, and its waiting orders are cancelled.

    Attributes:
        Reason: Why, which every refusal then tells.
    """

    ActionID: ClassVar[ActionID] = ActionID.Suspend
    Reason: str = ""

@dataclass(slots=True)
class ResumeActionAPI(ActionAPI):
    """Action with which the portfolio lets a suspended mandate open again."""

    ActionID: ClassVar[ActionID] = ActionID.Resume

@dataclass(slots=True)
class InitActionAPI(ActionAPI):
    """The first command: identifies the process and the run to the Connector.

    Attributes:
        ProcessID: The Python process id.
        Label: The run's label.
        Mandates: A line for each mandate, its parts joined by `|`: its name when that is not its product's, the product, then a product and a timeframe for each market.
            The portfolio's own markets are a last line without a name and a product.
        Spread: The widest spread, in pips, at which an order that raises exposure may leave, or `None`.
        Age: The oldest quote, in seconds, at which one may leave, or `None`.
    """

    ActionID: ClassVar[ActionID] = ActionID.Init
    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'i', 's', 's', 'D', 'D')
    ProcessID: int
    Label: str
    Mandates: str
    Spread: Union[float, None] = None
    Age: Union[float, None] = None

    def serialize(self) -> bytes:
        """Packs the action number, process id, label, mandates and the limits of the quote."""
        return self._binary_.pack(self.ActionID.value, self.ProcessID, self.Label, self.Mandates, self.Spread, self.Age)

@dataclass(slots=True)
class ExecutionActionAPI(_EmptyActionAPI_):
    """Action sent once every warmup has its window, to start execution."""

    ActionID: ClassVar[ActionID] = ActionID.Execution

@dataclass(slots=True)
class _AskTargetActionAPI_(ActionAPI):
    """A command that arms an ask price target.

    Attributes:
        Ask: The target price; `None` when it is not a number.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'D')
    Ask: Union[float, None]

    def __post_init__(self):
        """Converts the target to a float, `None` when that fails."""
        self.Ask = cast(self.Ask, float, None)

    def serialize(self) -> bytes:
        """Packs the action number and the target."""
        return self._binary_.pack(self.ActionID.value, self.Ask)

@dataclass(slots=True)
class AskAboveTargetActionAPI(_AskTargetActionAPI_):
    """Action that signals when the ask rises above the target."""

    ActionID: ClassVar[ActionID] = ActionID.AskAboveTarget

@dataclass(slots=True)
class AskBelowTargetActionAPI(_AskTargetActionAPI_):
    """Action that signals when the ask falls below the target."""

    ActionID: ClassVar[ActionID] = ActionID.AskBelowTarget

@dataclass(slots=True)
class _BidTargetActionAPI_(ActionAPI):
    """A command that arms a bid price target.

    Attributes:
        Bid: The target price; `None` when it is not a number.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'D')
    Bid: Union[float, None]

    def __post_init__(self):
        """Converts the target to a float, `None` when that fails."""
        self.Bid = cast(self.Bid, float, None)

    def serialize(self) -> bytes:
        """Packs the action number and the target."""
        return self._binary_.pack(self.ActionID.value, self.Bid)

@dataclass(slots=True)
class BidAboveTargetActionAPI(_BidTargetActionAPI_):
    """Action that signals when the bid rises above the target."""

    ActionID: ClassVar[ActionID] = ActionID.BidAboveTarget

@dataclass(slots=True)
class BidBelowTargetActionAPI(_BidTargetActionAPI_):
    """Action that signals when the bid falls below the target."""

    ActionID: ClassVar[ActionID] = ActionID.BidBelowTarget

@dataclass(slots=True)
class EquityBelowTargetActionAPI(ActionAPI):
    """Action that signals, at a tick of a mandate that holds something, when the open result falls to the level at which a loss limit acts. The run arms it itself, never a strategy.

    The level is told as an open result and not as an equity, so what others do on the account moves nothing.

    Attributes:
        Alone: Whether the result is that of its mandate alone, instead of the whole run's.
        Result: The open result, in the account's currency; minus infinity is never reached and infinity always.
        Until: When the day of a daily loss ends, naive and in UTC, from which it signals whatever the result; `None` without one.
    """

    ActionID: ClassVar[ActionID] = ActionID.EquityBelowTarget
    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'B', 'd', 'q')
    Alone: bool = False
    Result: float = -math.inf
    Until: Union[datetime, None] = None

    def serialize(self) -> bytes:
        """Packs the action number, whose result it is, the result and the end of the day in epoch milliseconds, zero without one."""
        return self._binary_.pack(self.ActionID.value, int(self.Alone), self.Result, 0 if self.Until is None else datetime_to_epoch(self.Until))

class Stream(IntFlag):
    """The event streams the Connector can send, as flags that add up in a subscription."""

    Tick = 1
    BarOpened = 2
    BarClosed = 4
    Order = 8
    Position = 16
    Trade = 32
    All = Tick | BarOpened | BarClosed | Order | Position | Trade

    @classmethod
    def of(cls, update: str) -> Union[Stream, None]:
        """Finds the stream that carries an update, as the Connector sends it.

        Args:
            update: The update's name, such as `OpenedBuyPosition`.

        Returns:
            The stream: `Trade` for every update that closes volume; None for one that is always sent, such as a price target.
        """
        if update in (cls.Tick.name, cls.BarOpened.name, cls.BarClosed.name): return cls[update]
        if "Order" in update: return cls.Order
        if "Position" not in update: return None
        return cls.Position if update.startswith(("Opened", "Increased", "Modified")) else cls.Trade

@dataclass(slots=True)
class _StreamActionAPI_(ActionAPI):
    """A command that names streams.

    Attributes:
        Streams: The `Stream` flags.
    """

    _binary_: ClassVar[BinaryAPI] = BinaryAPI('B', 'B')
    Streams: int

    def serialize(self) -> bytes:
        """Packs the action number and the stream flags."""
        return self._binary_.pack(self.ActionID.value, self.Streams)

@dataclass(slots=True)
class SubscribeActionAPI(_StreamActionAPI_):
    """Action that starts the named streams."""

    ActionID: ClassVar[ActionID] = ActionID.Subscribe

@dataclass(slots=True)
class UnsubscribeActionAPI(_StreamActionAPI_):
    """Action that stops the named streams."""

    ActionID: ClassVar[ActionID] = ActionID.Unsubscribe

__all__ = [
    "ActionID",
    "ActionAPI",
    "CompleteActionAPI",
    "ShutdownActionAPI",
    "MessageActionAPI",
    "WeighActionAPI",
    "SuspendActionAPI",
    "ResumeActionAPI",
    "InitActionAPI",
    "ExecutionActionAPI",
    "AskAboveTargetActionAPI",
    "AskBelowTargetActionAPI",
    "BidAboveTargetActionAPI",
    "BidBelowTargetActionAPI",
    "EquityBelowTargetActionAPI",
    "Stream",
    "SubscribeActionAPI",
    "UnsubscribeActionAPI"
]