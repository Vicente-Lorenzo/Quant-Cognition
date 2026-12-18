"""A set of state machines driven together: `EngineAPI` hands every event to each machine and gathers their actions."""
from typing import Any
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI
from Library.Engine.Machine import MachineAPI
from Library.Utility.Typing import MISSING

@dataclass(slots=True)
class EngineAPI(DataclassAPI):
    """
    Several machines that see the same events, in order; the engine is finished once all of them are.

    Every machine is compiled as the engine is built, so a badly defined one is refused before the first event.

    Args:
        machines: The machines, in the order they receive each event.
    """

    machines: InitVar[list[MachineAPI]]
    _machines_: list[MachineAPI] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self, machines: list[MachineAPI]) -> None:
        """Keeps the machines in the order given and compiles them."""
        self._machines_ = machines
        for machine in machines: machine.compile()

    @property
    def IsTerminated(self) -> bool:
        """Whether every machine sits in an end state."""
        return all(m.At.End for m in self._machines_)

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """
        Performs the event on every machine, in order.

        Args:
            event: The event, an enum member or its number.
            args: Handed to each transition's action.
            source: Who raised the event; selects routed transitions.

        Returns:
            The actions of every machine, concatenated in machine order.
        """
        actions = []
        for m in self._machines_:
            r = m.perform(event, args, source)
            if r: actions.extend(r)
        return actions

__all__ = ["EngineAPI"]