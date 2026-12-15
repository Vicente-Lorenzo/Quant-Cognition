"""The node of a state machine: `StateAPI`, a named state holding one transition slot per event, plain or routed by source."""
from typing import Any, Callable, Union
from typing_extensions import Self
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI
from Library.Engine.Transition import TransitionAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class StateAPI(DataclassAPI):
    """
    A named state whose transitions are indexed by event number, so dispatch is one list lookup.

    Args:
        Name: The state's name, shown in the logged transitions.
        End: Whether the machine is finished once it reaches this state.
        events: The number of events the machine knows; sizes both transition tables.
    """

    Name: Union[str, None]
    End: bool

    events: InitVar[int]
    # Per event: the transition taken whatever the source, or None
    _transitions_: list = field(init=False, repr=False)
    # Per event: a dict of source to transition, or None when no transition of that event is routed
    _routes_: list = field(init=False, repr=False)

    def __post_init__(self, events: int) -> None:
        """Sizes both transition tables to the number of events, every slot empty."""
        self._transitions_ = [None] * events
        self._routes_ = [None] * events

    def on(self, *, source: Any = MISSING, event: Any, action: Union[Callable[[Any], Union[list, None]], None] = None, to: Union[Self, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        """
        Wires an event of this state; keyword-only, so a declaration always names what it sets.

        Args:
            source: The source, or a list, tuple or set of sources, the transition serves; omitted, it serves every source
                that has no routed transition of its own.
            event: The event, an enum member or its number.
            action: Called with the event's arguments when the transition is taken.
            to: The target state; omitted, the machine stays in this state.
            reason: The label of the logged transition; None keeps it silent.
        """
        # An enum member carries its number in `value`; a bare number is used as given
        try: index = event.value
        except AttributeError: index = int(event)
        transition = TransitionAPI(To=self if to is MISSING else to, Action=action, Reason=reason)
        if source is MISSING:
            self._transitions_[index] = transition
            return
        routes = self._routes_[index] if self._routes_[index] is not None else {}
        for each in (source if isinstance(source, (list, tuple, set, frozenset)) else (source,)): routes[each] = transition
        self._routes_[index] = routes

__all__ = ["StateAPI"]