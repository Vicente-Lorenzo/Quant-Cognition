from typing import Any, Union
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI
from Library.Logging import LoggingAPI
from Library.Engine.State import StateAPI
from Library.Utility.Typing import MISSING

@dataclass(slots=True)
class MachineAPI(DataclassAPI):

    Name: Union[str, None]
    Events: int
    At: Union[StateAPI, None] = field(default=None, init=False)

    _states_: dict[str, StateAPI] = field(default_factory=dict, init=False, repr=False)
    _log_: Union[LoggingAPI, None] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._log_ = LoggingAPI(self.Name)

    def _state_(self, name: str, end: bool) -> StateAPI:
        return StateAPI(Name=name, End=end, events=self.Events)

    def state(self, name: str, end: bool = False) -> StateAPI:
        existing = self._states_.get(name)
        if existing is not None: return existing
        new_state = self._state_(name, end)
        self._states_[name] = new_state
        if self.At is None: self.At = new_state
        return new_state

    def states(self) -> list[str]:
        return list(self._states_)

    def restore(self, name: str) -> None:
        state = self._states_.get(name)
        if state is None: raise KeyError(f"Machine Restore: Refused · {self.Name} has no state {name}")
        self.At = state

    def wiring(self, event: Any) -> list[tuple[str, Union[tuple, None]]]:
        try: index = event.value
        except AttributeError: index = int(event)
        wired = []
        for name, state in self._states_.items():
            if state._transitions_[index] is not None: wired.append((name, None))
            if state._routes_[index] is not None: wired.append((name, tuple(state._routes_[index])))
        return wired

    def handles(self, event: Any, source: Any = MISSING) -> bool:
        try: index = event.value
        except AttributeError: index = int(event)
        routes = self.At._routes_[index]
        return self.At._transitions_[index] is not None or (routes is not None and source in routes)

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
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