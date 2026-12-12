from typing import Any, Sequence, Union

from Library.Engine import EngineAPI, MachineAPI
from Library.Protocol.Update import UpdateID
from Library.Utility.Typing import MISSING

class LifecycleAPI(EngineAPI):

    __slots__ = ("_routes_", "_route_", "_every_", "_tags_", "_tag_")

    def __init__(self,
                 system_machine: Union[MachineAPI, None] = None,
                 strategy_machine: Union[MachineAPI, None] = None,
                 signal_machine: Union[MachineAPI, None] = None,
                 risk_machine: Union[MachineAPI, None] = None,
                 portfolio_machine: Union[MachineAPI, None] = None,
                 lanes: Sequence[tuple] = (),
                 tags: Sequence[str] = ()) -> None:
        system = system_machine or self._dummy_()
        portfolio = (portfolio_machine,) if portfolio_machine is not None else ()
        super().__init__(machines=[
            system,
            strategy_machine or self._dummy_(),
            signal_machine or self._dummy_(),
            risk_machine or self._dummy_(),
            *portfolio
        ])
        self._routes_ = [self._machines_, *([system, strategy or self._dummy_(), signal or self._dummy_(), risk or self._dummy_(), *portfolio] for strategy, signal, risk in lanes)]
        self._route_ = self._machines_
        self._every_ = self._machines_ if len(self._routes_) == 1 else [*self._machines_, *(machine for route in self._routes_[1:] for machine in route[1:4])]
        self._tags_ = tuple(tags) if tags else (None,)
        self._tag_ = self._tags_[0]

    @property
    def Deciders(self) -> list[MachineAPI]:
        return self._machines_[2:]

    @property
    def System(self) -> MachineAPI:
        return self._machines_[0]

    @property
    def Portfolio(self) -> Union[MachineAPI, None]:
        return self._machines_[4] if len(self._machines_) > 4 else None

    def lane(self, index: int) -> list[MachineAPI]:
        return self._routes_[index][1:4]

    @property
    def IsTerminated(self) -> bool:
        return all(machine.At.End for machine in self._every_)

    def _mark_(self, actions: list, tag: Union[str, None]) -> list:
        if tag is not None:
            for action in actions:
                if action.Security is None: action.Security = tag
        return actions

    def focus(self, lane: int) -> None:
        self._route_ = self._routes_[lane]
        self._tag_ = self._tags_[lane]

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
        actions = []
        for machine in self._route_:
            result = machine.perform(event, args, source)
            if result: actions.extend(result)
        return self._mark_(actions, self._tag_) if self._tag_ is not None else actions

    def broadcast(self, event: Any, updates: list) -> list:
        actions = list(self._machines_[0].perform(event, updates[0]))
        for lane, route in enumerate(self._routes_):
            for machine in route[1:4]: actions.extend(self._mark_(list(machine.perform(event, updates[lane])), self._tags_[lane]))
        for machine in self._machines_[4:]: actions.extend(machine.perform(event, updates[0]))
        return actions

    def settle(self, event: Any, args: Any, source: Any = MISSING) -> list:
        actions = []
        for machine in self._route_[:2]: actions.extend(machine.perform(event, args, source))
        return self._mark_(actions, self._tag_)

    def review(self, event: Any, args: Any) -> list:
        if len(self._machines_) < 5: return [proposal.Action for proposal in args.Proposals]
        return list(self._machines_[4].perform(event, args))

    def decide(self, event: Any, args: Any, source: Any = MISSING) -> list:
        actions = []
        for machine in self._route_[2:]: actions.extend(machine.perform(event, args, source))
        return self._mark_(actions, self._tag_)

    @staticmethod
    def _dummy_() -> MachineAPI:
        machine = MachineAPI(Name="Dummy Management", Events=len(UpdateID))
        execution = machine.state(name="Execution")
        termination = machine.state(name="Termination", end=True)
        execution.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

__all__ = ["LifecycleAPI"]