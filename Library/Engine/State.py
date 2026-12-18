"""The node of a state machine: `StateAPI`, a named state holding the routes of every event, general or bound to a source."""
from typing import Any, Callable, Union
from typing_extensions import Self
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI
from Library.Engine.Transition import TransitionAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class StateAPI(DataclassAPI):
    """
    A named state whose routes are indexed by event number, so dispatch is one list lookup.

    An event may have several routes. They are tried in the order they were wired, those of the event's own source before
    the general ones, and the first whose trigger passes is taken; a route without a trigger always passes.

    Args:
        Name: The state's name, shown in the logged transitions.
        End: Whether the machine is finished once it reaches this state.
        events: The number of events the machine knows; sizes both tables.
    """

    Name: Union[str, None]
    End: bool

    events: InitVar[int]
    # Per event: the routes that serve every source, in the order they are tried, or None
    _transitions_: list = field(init=False, repr=False)
    # Per event: a dict of source to its own routes, or None; once sealed each source's routes end with the general ones
    _routes_: list = field(init=False, repr=False)
    _sealed_: bool = field(default=False, init=False, repr=False)

    def __post_init__(self, events: int) -> None:
        """Sizes both tables to the number of events, every slot empty."""
        self._transitions_ = [None] * events
        self._routes_ = [None] * events

    def _function_(self, role: str, event: str, value: Any) -> Union[Callable, None]:
        """
        Checks a function named by a route.

        Args:
            role: What it is, `trigger` or `action`.
            event: The event's name.
            value: The function, or `MISSING` when the route has none.

        Returns:
            The function, or None when it was not given.

        Raises:
            TypeError: It is not a function, or it cannot take the event's arguments.
        """
        if value is MISSING: return None
        if not callable(value): raise TypeError(f"State {self.Name}: Refused · {event} · The {role} must be a function · Got {value!r} · Name the function without calling it")
        if not TransitionAPI.accepts(value): raise TypeError(f"State {self.Name}: Refused · {event} · The {role} must take the update and nothing else · Got {getattr(value, '__qualname__', value)}")
        return value

    def on(self, *, source: Any = MISSING, event: Any, trigger: Union[Callable[[Any], bool], Missing] = MISSING, action: Union[Callable[[Any], Union[list, None]], Missing] = MISSING, to: Union[Self, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        """
        Adds a route for an event of this state; keyword-only, so a declaration always names what it sets.

        When the event occurs and the trigger passes, the action runs and the machine moves to the target. Everything but
        the event is optional, so `on(event=X, to=state)` reads as "if X occurs, go to that state".

        Args:
            source: The source, or a list, tuple or set of sources, the route serves; omitted, it serves every source, after
                that source's own routes.
            event: The event, an enum member or its number.
            trigger: Called with the event's arguments; the route is taken only when it answers true. It must change nothing.
            action: Called with the event's arguments when the route is taken.
            to: The target state; omitted, the machine stays in this state.
            reason: The label of the logged transition; None keeps it silent.

        Raises:
            RuntimeError: The machine was already compiled.
            ValueError: The machine has no such event.
            TypeError: The trigger or the action is not a function that takes the update, or the target is not a state.
        """
        # An enum member carries its number in `value`; a bare number is used as given
        try: index = event.value
        except AttributeError: index = int(event)
        name = str(getattr(event, "name", event))
        if self._sealed_: raise RuntimeError(f"State {self.Name}: Refused · {name} · The machine is already running · Wire every route before it starts")
        if not 0 <= index < len(self._transitions_): raise ValueError(f"State {self.Name}: Refused · {name} is not one of its {len(self._transitions_)} events")
        if to is not MISSING and not isinstance(to, StateAPI): raise TypeError(f"State {self.Name}: Refused · {name} · The target must be a state · Got {to!r}")
        transition = TransitionAPI(To=self if to is MISSING else to, Action=self._function_("action", name, action), Reason=reason, Trigger=self._function_("trigger", name, trigger), Event=name)
        if source is MISSING:
            if self._transitions_[index] is None: self._transitions_[index] = []
            self._transitions_[index].append(transition)
            return
        if self._routes_[index] is None: self._routes_[index] = {}
        for each in (source if isinstance(source, (list, tuple, set, frozenset)) else (source,)): self._routes_[index].setdefault(each, []).append(transition)

    def ladders(self) -> list[tuple[Any, list, bool]]:
        """
        Lists the routes that compete for the same event, in the order they are tried.

        Returns:
            One `(source, routes, followed)` per event and source, the source `MISSING` for the general routes; `followed`
            tells whether the general routes are tried after the source's own.
        """
        found = []
        for general, routed in zip(self._transitions_, self._routes_):
            if general is not None: found.append((MISSING, general, False))
            if routed is not None: found.extend((source, routes, general is not None) for source, routes in routed.items())
        return found

    def seal(self) -> None:
        """Closes the state to new routes and joins the general routes to each source's own, so dispatch reads one tuple."""
        if self._sealed_: return
        for index, routed in enumerate(self._routes_):
            general = tuple(self._transitions_[index] or ())
            self._transitions_[index] = general or None
            # The general routes are out of reach behind a route of the source's own that always passes
            if routed is not None: self._routes_[index] = {source: tuple(routes) if routes[-1].Trigger is None else (*routes, *general) for source, routes in routed.items()}
        self._sealed_ = True

__all__ = ["StateAPI"]