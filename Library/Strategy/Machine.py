"""State machine classes that can address a named market on a bar event.

Main classes: `MarketStateAPI` and `MarketMachineAPI`, the market-aware counterparts of the engine's `StateAPI` and `MachineAPI`.
"""
from typing import Any, Callable, Union
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.Engine import MachineAPI, StateAPI
from Library.Logging import LoggingAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Markets import MarketsAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class MarketStateAPI(StateAPI):
    """
    A machine state whose bar transitions may name the market they react to.

    `Markets` is the strategy's market table, shared with the machine.
    """

    Markets: dict = field(default_factory=dict, repr=False)

    def on(self, *, market: Any = MISSING, event: Any, trigger: Union[Callable[[Any], bool], Missing] = MISSING, action: Union[Callable[[Any], Union[list, None]], Missing] = MISSING, to: Union[Self, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        """
        Adds a route, resolving an optional market selector into market names; `StateAPI.on` explains how the routes of an event compete.

        Args:
            market: The market name, timeframe or collection of them the transition reacts to; no market constraint when omitted.
            event: The update that triggers the transition.
            trigger: Called with the update; the route is taken only when it answers true. Omitted, it always is.
            action: The callback run when the route is taken; it may return actions to emit.
            to: The state entered afterwards; the same state when omitted.
            reason: The transition's log reason.

        Raises:
            ValueError: A market is named for an event that is not a bar event, or no market matches the selector.
        """
        if market is not MISSING and event not in (UpdateID.BarOpened, UpdateID.BarClosed): raise ValueError(f"Strategy Wiring: Refused · {getattr(event, 'name', event)} belongs to the security · only a bar event names its market")
        source = MarketsAPI.select(self.Markets, market) if market is not MISSING else MISSING
        StateAPI.on(self, source=source, event=event, trigger=trigger, action=action, to=to, reason=reason)

@dataclass(slots=True)
class MarketMachineAPI(MachineAPI):
    """
    A state machine whose states are market-aware.

    `Markets` is the strategy's market table and `Mandate` the run mandate the machine logs under.
    """

    Markets: dict = field(default_factory=dict, repr=False)
    Mandate: Union[str, Missing] = field(default=MISSING, repr=False)

    def __post_init__(self) -> None:
        """Creates the machine's logger under its mandate."""
        self._log_ = LoggingAPI(self.Mandate, self.Name)

    def _state_(self, name: str, end: bool) -> MarketStateAPI:
        """
        Creates a market-aware state.

        Args:
            name: The state's name.
            end: Whether the state is terminal.

        Returns:
            The new state, sharing the machine's events and market table.
        """
        return MarketStateAPI(Name=name, End=end, events=self.Events, Markets=self.Markets)

__all__ = ["MarketStateAPI", "MarketMachineAPI"]