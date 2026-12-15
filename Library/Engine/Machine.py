"""A state machine: `MachineAPI`, named states wired by event, whose current state advances on each performed event."""
from typing import Any, Union
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI
from Library.Logging import LoggingAPI
from Library.Engine.State import StateAPI
from Library.Utility.Typing import MISSING

@dataclass(slots=True)
class MachineAPI(DataclassAPI):
    """
    A machine of named states over a fixed number of events; the first state created is the initial one.

    Args:
        Name: The machine's name, which tags its logger.
        Events: The number of events every state can wire.
        At: The current state; None until the first state is created.
    """

    Name: Union[str, None]
    Events: int
    At: Union[StateAPI, None] = field(default=None, init=False)

    _states_: dict[str, StateAPI] = field(default_factory=dict, init=False, repr=False)
    _log_: Union[LoggingAPI, None] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        """Binds a logger tagged with the machine's name."""
        self._log_ = LoggingAPI(self.Name)

    def _state_(self, name: str, end: bool) -> StateAPI:
        """Builds a state sized to this machine's events; a subclass seam for a richer state."""
        return StateAPI(Name=name, End=end, events=self.Events)

    def state(self, name: str, end: bool = False) -> StateAPI:
        """
        Returns the state of that name, creating it on first use; the first one created becomes the current state.

        Args:
            name: The state's name.
            end: Whether the state finishes the machine; read only when the state is created.

        Returns:
            The existing or new state.
        """
        existing = self._states_.get(name)
        if existing is not None: return existing
        new_state = self._state_(name, end)
        self._states_[name] = new_state
        if self.At is None: self.At = new_state
        return new_state

    def states(self) -> list[str]:
        """Returns the names of the states in creation order."""
        return list(self._states_)

    def restore(self, name: str) -> None:
        """
        Moves the machine to a named state without performing any transition, as when resuming a saved run.

        Raises:
            KeyError: The machine has no state of that name.
        """
        state = self._states_.get(name)
        if state is None: raise KeyError(f"Machine Restore: Refused · {self.Name} has no state {name}")
        self.At = state

    def wiring(self, event: Any) -> list[tuple[str, Union[tuple, None]]]:
        """
        Lists where an event is wired, for the wiring log at start.

        Args:
            event: The event, an enum member or its number.

        Returns:
            One pair per wired transition: the state's name and None for a plain transition, or the tuple of sources
            for a routed one.
        """
        try: index = event.value
        except AttributeError: index = int(event)
        wired = []
        for name, state in self._states_.items():
            if state._transitions_[index] is not None: wired.append((name, None))
            if state._routes_[index] is not None: wired.append((name, tuple(state._routes_[index])))
        return wired

    def handles(self, event: Any, source: Any = MISSING) -> bool:
        """Tells whether the current state has a transition for the event: a plain one, or one routed for that source."""
        try: index = event.value
        except AttributeError: index = int(event)
        routes = self.At._routes_[index]
        return self.At._transitions_[index] is not None or (routes is not None and source in routes)

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """
        Takes the current state's transition for the event, runs its action and moves to its target.

        A transition routed for the source wins over the plain one. A real change of state is logged at Info and a
        self-loop at Debug; a transition without a reason is silent.

        Args:
            event: The event, an enum member or its number.
            args: Handed to the transition's action.
            source: Who raised the event; selects a routed transition.

        Returns:
            The actions the transition produced; empty when the event is not wired or the action returned None.
        """
        try: index = event.value
        except AttributeError: index = int(event)
        transition, routes = self.At._transitions_[index], self.At._routes_[index]
        if routes is not None: transition = routes.get(source, transition)
        if transition is None:
            return []
        ret = transition.perform(args)
        if transition.Reason is not None:
            log = self._log_.debug if transition.To is self.At else self._log_.info
            log(lambda: f"[{self.At.Name}] → ({transition.Reason}) → [{transition.To.Name}]")
        self.At = transition.To
        return ret if ret is not None else []

__all__ = ["MachineAPI"]