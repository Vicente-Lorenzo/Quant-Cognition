"""A state machine: `MachineAPI`, named states wired by event, checked as a whole before it runs, whose current state advances on each performed event."""
from typing import Any, Union
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI
from Library.Logging import LoggingAPI
from Library.Engine.State import StateAPI
from Library.Engine.Transition import TransitionAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class MachineAPI(DataclassAPI):
    """
    A machine of named states over a fixed number of events; the first state created is the initial one.

    `compile` refuses a machine whose logic is badly defined and closes it to changes; it runs at the latest on the first event.

    Args:
        Name: The machine's name, which tags its logger.
        Events: The number of events every state can wire.
        At: The current state; None until the first state is created.
    """

    Name: Union[str, None]
    Events: int
    At: Union[StateAPI, None] = field(default=None, init=False)

    _states_: dict[str, StateAPI] = field(default_factory=dict, init=False, repr=False)
    _compiled_: bool = field(default=False, init=False, repr=False)
    _log_: Union[LoggingAPI, None] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        """Binds a logger tagged with the machine's name."""
        self._log_ = LoggingAPI(self.Name)

    def _state_(self, name: str, end: bool) -> StateAPI:
        """Builds a state sized to this machine's events; a subclass seam for a richer state."""
        return StateAPI(Name=name, End=end, events=self.Events)

    def state(self, name: str, end: Union[bool, Missing] = MISSING) -> StateAPI:
        """
        Returns the state of that name, creating it on first use; the first one created becomes the current state.

        Args:
            name: The state's name.
            end: Whether the state finishes the machine; omitted, a new state does not and an existing one is returned as it is.

        Returns:
            The existing or new state.

        Raises:
            ValueError: The state exists with the opposite `end`.
            RuntimeError: The machine was already compiled and has no such state.
        """
        existing = self._states_.get(name)
        if existing is not None:
            if end is not MISSING and end != existing.End: raise ValueError(f"State {name}: Refused · Machine {self.Name} already has it as {'an end' if existing.End else 'a running'} state")
            return existing
        if self._compiled_: raise RuntimeError(f"State {name}: Refused · Machine {self.Name} is already running · Create every state before it starts")
        new_state = self._state_(name, bool(end))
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

    def _competing_(self, state: StateAPI) -> list[str]:
        """
        Finds the routes of a state that can never run, and those that would do nothing.

        Args:
            state: The state.

        Returns:
            One line per problem.
        """
        problems = []
        for source, routes, followed in state.ladders():
            place = f"[{state.Name}] {routes[0].Event}" + ("" if source is MISSING else f" of {source}")
            for position, route in enumerate(routes[1:], start=1):
                earlier = next((each for each in routes[:position] if each.Trigger is None or each.Trigger == route.Trigger), None)
                if earlier is None: continue
                cause = "has no trigger, so give it one or move it last" if earlier.Trigger is None else "has the same trigger"
                problems.append(f"{place} · The route to {route.To.Name} can never run · The one to {earlier.To.Name} before it {cause}")
            last = routes[-1]
            # The last route has nothing left to hold back, so without an effect of its own it is a mistake
            if not followed and last.Action is None and last.To is state and last.Reason is None: problems.append(f"{place} · The last route does nothing · Give it an action or a target")
        return problems

    def _targets_(self, state: StateAPI) -> list[StateAPI]:
        """Returns the states the routes of a state can really lead to, leaving out the routes that never run."""
        targets = []
        for _, routes, _ in state.ladders():
            for route in routes:
                targets.append(route.To)
                if route.Trigger is None: break
        return targets

    @staticmethod
    def _unfinished_(finish: Any, states: list[StateAPI]) -> list[str]:
        """
        Finds the states that the finishing event might not end.

        Args:
            finish: The event that must end the machine.
            states: The states to look at, none of them an end.

        Returns:
            One line per state.
        """
        problems, index, name = [], getattr(finish, "value", finish), getattr(finish, "name", finish)
        for state in states:
            general = tuple(state._transitions_[index] or ())
            # Whatever the source and the triggers answer, the route taken must land on an end state
            for routes in (general, *((*routes, *general) for routes in (state._routes_[index] or {}).values())):
                if any(route.Trigger is None for route in routes) and all(route.To.End for route in routes): continue
                problems.append(f"[{state.Name}] {name} · It must always end the machine · Wire it without a trigger to an end state")
                break
        return problems

    def _problems_(self, finish: Any) -> list[str]:
        """
        Lists what is wrong with the machine's logic.

        Args:
            finish: The event that must end the machine from every state, `MISSING` when there is none.

        Returns:
            One line per problem; empty for a well defined machine.
        """
        states = list(self._states_.values())
        if not states: return ["It has no state"]
        if not any(state.End for state in states): return ["It has no end state, so it would never finish"]
        if states[0].End: return [f"[{states[0].Name}] It starts in an end state, so it would never run"]
        problems, known = [], set(map(id, states))
        for state in states:
            if state.End:
                problems += [f"[{state.Name}] {routes[0].Event} · A route leaves from an end state, where the machine has finished" for _, routes, _ in state.ladders()]
                continue
            problems += self._competing_(state)
            problems += [f"[{state.Name}] {route.Event} · The target {route.To.Name} belongs to another machine" for _, routes, _ in state.ladders() for route in routes if id(route.To) not in known]
        targets = {id(state): [target for target in self._targets_(state) if id(target) in known] if not state.End else [] for state in states}
        # Forward from the first state: what can be reached. Backward from the end states: what can still finish
        reached, frontier = {id(states[0])}, [states[0]]
        while frontier:
            for target in targets[id(frontier.pop())]:
                if id(target) not in reached: reached.add(id(target)); frontier.append(target)
        finishing = {id(state) for state in states if state.End}
        growing = True
        while growing:
            found = {id(state) for state in states if id(state) not in finishing and any(id(target) in finishing for target in targets[id(state)])}
            finishing |= found
            growing = bool(found)
        problems += [f"[{state.Name}] No route leads to it" for state in states if id(state) not in reached]
        stuck = [state for state in states if id(state) not in finishing]
        problems += [f"[{state.Name}] No route from it reaches an end state" for state in stuck]
        if finish is not MISSING: problems += self._unfinished_(finish, [state for state in states if not state.End and id(state) in finishing])
        return problems

    def compile(self, finish: Any = MISSING) -> None:
        """
        Checks the machine's logic as a whole and closes it to changes, as a compiler does with a program; done once.

        Refused are: a route that can never run because one before it always passes or has the same trigger; a route that does
        nothing; a state no route leads to; a state from which no end state can be reached; a route out of an end state or into
        another machine; and a machine with no state, with no end or that starts in one.

        Args:
            finish: The event that finishes a run, when there is one: every state must answer it by ending the machine.

        Raises:
            ValueError: The logic is badly defined; the message lists every problem.
        """
        if self._compiled_ and finish is MISSING: return
        # A machine compiled before without a finishing event still answers for it here
        problems = self._unfinished_(finish, [state for state in self._states_.values() if not state.End]) if self._compiled_ else self._problems_(finish)
        if problems: raise ValueError(f"Machine {self.Name}: Refused · {len(problems)} Problem{'s' if len(problems) > 1 else ''} · " + " · ".join(f"({number}) {problem}" for number, problem in enumerate(problems, start=1)))
        for state in self._states_.values(): state.seal()
        self._compiled_ = True

    def wiring(self, event: Any) -> list[tuple[str, Union[tuple, None]]]:
        """
        Lists where an event is wired, for the wiring log at start.

        Args:
            event: The event, an enum member or its number.

        Returns:
            One pair per state that answers the event: the state's name and None for its general routes, or the tuple of
            sources that have routes of their own.
        """
        try: index = event.value
        except AttributeError: index = int(event)
        wired = []
        for name, state in self._states_.items():
            if state._transitions_[index] is not None: wired.append((name, None))
            if state._routes_[index] is not None: wired.append((name, tuple(state._routes_[index])))
        return wired

    def handles(self, event: Any, source: Any = MISSING) -> bool:
        """Tells whether the current state has a route for the event: a general one, or one bound to that source."""
        try: index = event.value
        except AttributeError: index = int(event)
        routes = self.At._routes_[index]
        return self.At._transitions_[index] is not None or (routes is not None and source in routes)

    def _mute_(self, route: TransitionAPI) -> None:
        """Warns, once for each route, that a trigger answered None, as one missing its `return` does."""
        route._muted_ = True
        self._log_.warning(lambda: f"Machine Trigger: No Answer ([{self.At.Name}] · {route.Event}) · Taken as false · A trigger returns True or False")

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """
        Takes the first route of the current state whose trigger passes, runs its action and moves to its target.

        The routes bound to the source are tried before the general ones. With no route, or when no trigger passes, nothing
        happens. A real change of state is logged at Info and a self-loop at Debug; a route without a reason is silent. An
        exception in a trigger or an action leaves the state as it was.

        Args:
            event: The event, an enum member or its number.
            args: Handed to the route's trigger and action.
            source: Who raised the event; selects the routes bound to it.

        Returns:
            The actions the route produced; empty when none was taken or its action returned None.

        Raises:
            ValueError: This is the machine's first event and its logic is badly defined.
            TypeError: The action returned something other than a list or None.
            RuntimeError: The action moved the machine itself.
        """
        if not self._compiled_: self.compile()
        # `_value_` is the member's plain attribute; `value` goes through a descriptor that costs more than the rest of the dispatch
        try: index = event._value_
        except AttributeError: index = int(event)
        state = self.At
        routes = state._routes_[index]
        transitions = state._transitions_[index] if routes is None else routes.get(source, state._transitions_[index])
        if transitions is None: return []
        for transition in transitions:
            if transition.Trigger is None: break
            passed = transition.Trigger(args)
            if passed: break
            if passed is None and not transition._muted_: self._mute_(transition)
        else: return []
        actions = transition.Action(args) if transition.Action is not None else None
        if self.At is not state: raise RuntimeError(f"Machine {self.Name}: Failed · [{state.Name}] {transition.Event} · The action moved the machine to {self.At.Name} · Only a route moves it")
        if transition.Reason is not None:
            log = self._log_.debug if transition.To is state else self._log_.info
            log(lambda: f"[{state.Name}] → ({transition.Reason}) → [{transition.To.Name}]")
        self.At = transition.To
        if actions is None: return []
        if not isinstance(actions, list): raise TypeError(f"Machine {self.Name}: Failed · [{state.Name}] {transition.Event} · The action must return a list or nothing · Got {type(actions).__name__}")
        return actions

__all__ = ["MachineAPI"]