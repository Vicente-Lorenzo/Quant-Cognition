"""The edge of a state machine: `TransitionAPI`, the trigger that allows it, the action run on the way, the target state and the reason logged for it."""
from __future__ import annotations

from inspect import CO_VARARGS, signature
from typing import Any, Callable, Union, TYPE_CHECKING
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI

if TYPE_CHECKING:
    from Library.Engine.State import StateAPI

@dataclass(slots=True)
class TransitionAPI(DataclassAPI):
    """
    One route of a state: the event it answers, when it is taken, what it does on the way and where the machine goes.

    Args:
        To: The state the machine moves to; the source state itself for a self-loop.
        Action: Called with the event's arguments; returns the actions it produced, or None.
        Reason: The label of the logged transition; None keeps the transition silent.
        Trigger: Called with the event's arguments; the route is taken only when it answers true. None takes it always.
        Event: The event's name, for the messages that point at this route.
    """

    To: StateAPI
    Action: Union[Callable[[Any], Union[list, None]], None]
    Reason: Union[str, None]
    Trigger: Union[Callable[[Any], bool], None] = None
    Event: Union[str, None] = None

    # Set once the trigger answered None, so its warning is given a single time
    _muted_: bool = field(default=False, init=False, repr=False)

    @staticmethod
    def accepts(function: Callable) -> bool:
        """
        Tells whether a function can be called with the event's arguments alone.

        Args:
            function: A function, a method or any callable object.

        Returns:
            True when one positional argument is enough; also when the function hides its signature, as some built-ins do.
        """
        # The code object answers in a fraction of the time `signature` takes, and a strategy wires over a hundred functions
        code = getattr(function, "__code__", None)
        if code is None:
            try: signature(function).bind(None)
            except TypeError: return False
            except ValueError: return True
            return True
        given = 2 if getattr(function, "__self__", None) is not None else 1
        required = code.co_argcount - len(function.__defaults__ or ())
        return required <= given and (given <= code.co_argcount or bool(code.co_flags & CO_VARARGS)) and code.co_kwonlyargcount == len(function.__kwdefaults__ or ())

    def perform(self, args: Any) -> Union[list, None]:
        """
        Runs the action, if any, on the event's arguments.

        Returns:
            The action's result: the actions it produced, or None (also when there is no action).
        """
        return self.Action(args) if self.Action is not None else None

__all__ = ["TransitionAPI"]