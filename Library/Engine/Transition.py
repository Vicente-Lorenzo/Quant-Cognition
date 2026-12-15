"""The edge of a state machine: `TransitionAPI`, the target state, the action run on the way and the reason logged for it."""
from __future__ import annotations

from typing import Any, Callable, Union, TYPE_CHECKING
from dataclasses import dataclass

from Library.Database.Dataclass import DataclassAPI

if TYPE_CHECKING:
    from Library.Engine.State import StateAPI

@dataclass(slots=True)
class TransitionAPI(DataclassAPI):
    """
    One wired event of a state: where the machine goes and what it does on the way.

    Args:
        To: The state the machine moves to; the source state itself for a self-loop.
        Action: Called with the event's arguments; returns the actions it produced, or None.
        Reason: The label of the logged transition; None keeps the transition silent.
    """

    To: StateAPI
    Action: Union[Callable[[Any], Union[list, None]], None]
    Reason: Union[str, None]

    def perform(self, args: Any) -> Union[list, None]:
        """
        Runs the action, if any, on the event's arguments.

        Returns:
            The action's result: the actions it produced, or None (also when there is no action).
        """
        return self.Action(args) if self.Action is not None else None

__all__ = ["TransitionAPI"]