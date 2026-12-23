"""The dispatcher of a run: `DispatcherAPI` is the engine that holds the machines of the system, the strategy, the signal, the risk and the portfolio, and routes each update to them."""
from typing import Any, Sequence, Union

from Library.Engine import EngineAPI, MachineAPI
from Library.Protocol.Update import UpdateID
from Library.System.View import ViewAPI
from Library.Utility.Typing import MISSING

class DispatcherAPI(EngineAPI):
    """Routes a run's updates to its machines, one route per mandate.

    Mandate 0 is the run's own machines; each further mandate brings its own strategy, signal and risk machines and shares the
    system and portfolio machines. `focus` selects the mandate an update belongs to, and every action a mandate's machines
    return is tagged with its security.
    """

    __slots__ = ("_routes_", "_route_", "_every_", "_tags_", "_tag_", "_reads_", "_read_", "_portfolio_", "_apart_", "_view_")

    def __init__(self,
                 system_machine: Union[MachineAPI, None] = None,
                 strategy_machine: Union[MachineAPI, None] = None,
                 signal_machine: Union[MachineAPI, None] = None,
                 risk_machine: Union[MachineAPI, None] = None,
                 portfolio_machine: Union[MachineAPI, None] = None,
                 mandates: Sequence[tuple] = (),
                 tags: Sequence[tuple] = (),
                 reads: Sequence[frozenset] = (),
                 apart: bool = False,
                 view: Union[ViewAPI, None] = None) -> None:
        """Builds the engine and the route of every mandate.

        Args:
            system_machine: The run's system machine; a dummy that only terminates when absent.
            strategy_machine: Mandate 0's strategy machine, or a dummy.
            signal_machine: Mandate 0's signal machine, or a dummy.
            risk_machine: Mandate 0's risk machine, or a dummy.
            portfolio_machine: The portfolio machine, when the run has one.
            mandates: The `(strategy, signal, risk)` machines of every mandate after the first; a missing machine becomes a dummy.
            tags: The `(name, security)` of each mandate, mandate 0 first; empty leaves the actions untagged.
            reads: The products each mandate reads and does not trade, mandate 0 first.
            apart: Whether the portfolio machine hears the bars of markets of its own, and so none of the mandates'.
            view: The portfolio as every update shows it, when the run has one to show.

        Raises:
            ValueError: If the logic of a machine is badly defined.
        """
        system = system_machine or self._dummy_()
        portfolio = (portfolio_machine,) if portfolio_machine is not None else ()
        # A run ends by shutting every machine down, so one that ignores the shutdown in any state is refused before the run starts
        for machine in (system, strategy_machine, signal_machine, risk_machine, *portfolio, *(machine for mandate in mandates for machine in mandate)):
            if machine is not None: machine.compile(finish=UpdateID.Shutdown)
        super().__init__(machines=[
            system,
            strategy_machine or self._dummy_(),
            signal_machine or self._dummy_(),
            risk_machine or self._dummy_(),
            *portfolio
        ])
        self._routes_ = [self._machines_[:4], *([system, strategy or self._dummy_(), signal or self._dummy_(), risk or self._dummy_()] for strategy, signal, risk in mandates)]
        self._route_ = self._routes_[0]
        self._portfolio_ = portfolio_machine
        # Termination looks at every machine of every mandate, not only the focused route
        self._every_ = self._machines_ if len(self._routes_) == 1 else [*self._machines_, *(machine for route in self._routes_[1:] for machine in route[1:4])]
        self._tags_ = tuple(tags) if tags else (None,)
        self._reads_ = tuple(reads) if reads else (frozenset(),) * len(self._tags_)
        self._tag_, self._read_ = self._tags_[0], self._reads_[0]
        self._apart_, self._view_ = apart, view

    @property
    def Deciders(self) -> list[MachineAPI]:
        """The machines that decide: signal, risk and the portfolio's, of mandate 0."""
        return self._machines_[2:]

    @property
    def System(self) -> MachineAPI:
        """The run's system machine."""
        return self._machines_[0]

    @property
    def Portfolio(self) -> Union[MachineAPI, None]:
        """The portfolio machine, or `None` when the run has none."""
        return self._portfolio_

    def mandate(self, index: int) -> list[MachineAPI]:
        """Returns the strategy, signal and risk machines of a mandate.

        Args:
            index: The mandate's position.
        """
        return self._routes_[index][1:4]

    @property
    def IsTerminated(self) -> bool:
        """Whether every machine of every mandate has reached its end state."""
        return all(machine.At.End for machine in self._every_)

    def hears(self, event: Any) -> bool:
        """Tells whether any machine of the run waits for an event.

        Args:
            event: The event.
        """
        return any(machine.wiring(event) for machine in self._every_)

    def _mark_(self, actions: list, tag: Union[tuple, None], reads: frozenset) -> list:
        """Tags the actions that name neither a mandate nor a security with the mandate's.

        Args:
            actions: The actions a mandate produced.
            tag: The mandate's name and security, or `None` to leave them as they are.
            reads: The products the mandate only reads.

        Returns:
            The same list.

        Raises:
            ValueError: If an action that names no mandate is for a product this one only reads, which another may well trade.
        """
        for action in actions if tag is not None or reads else ():
            if action.Mandate is not None: continue
            if action.Security in reads: raise ValueError(f"Action Routing: Refused · {action.Security} is only read{f' by {tag[0]}' if tag is not None else ''}")
            if tag is not None and action.Security is None: action.Mandate, action.Security = tag
        return actions

    def focus(self, mandate: int) -> None:
        """Selects the mandate that the next `perform`, `settle` and `decide` calls address.

        Args:
            mandate: The mandate's position.
        """
        self._route_ = self._routes_[mandate]
        self._tag_, self._read_ = self._tags_[mandate], self._reads_[mandate]

    def perform(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """Hands an event to every machine of the focused mandate.

        Args:
            event: The event.
            args: The event's payload.
            source: Who raised the event, when it matters.

        Returns:
            The actions the machines produced, tagged with the mandate's name and security.
        """
        actions = []
        if self._view_ is not None: args.Portfolio = self._view_
        for machine in self._route_:
            result = machine.perform(event, args, source)
            if result: actions.extend(result)
        if self._portfolio_ is not None and not (self._apart_ and event in (UpdateID.BarClosed, UpdateID.BarOpened)): actions.extend(self.oversee(event, args, source))
        return self._mark_(actions, self._tag_, self._read_) if self._tag_ is not None or self._read_ else actions

    def broadcast(self, event: Any, updates: list) -> list:
        """Hands an event to every mandate at once, each with its own update.

        Args:
            event: The event.
            updates: One update per mandate; the system and portfolio machines take mandate 0's.

        Returns:
            Every action produced, those of a mandate tagged with its name and security.
        """
        for update in updates if self._view_ is not None else (): update.Portfolio = self._view_
        actions = list(self._machines_[0].perform(event, updates[0]))
        for mandate, route in enumerate(self._routes_):
            for machine in route[1:4]: actions.extend(self._mark_(list(machine.perform(event, updates[mandate])), self._tags_[mandate], self._reads_[mandate]))
        if self._portfolio_ is not None: actions.extend(self.oversee(event, updates[0]))
        return actions

    def oversee(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """Hands an event to the portfolio machine.

        Args:
            event: The event.
            args: The event's payload.
            source: Who raised the event, when it matters.

        Returns:
            What it orders, marked as its own so that it is not asked to approve it.
        """
        if self._view_ is not None: args.Portfolio = self._view_
        actions = self._portfolio_.perform(event, args, source)
        for action in actions: action.Own = True
        return actions

    def deliver(self, event: Any, args: Any, portfolio: bool = False) -> list:
        """Hands an event to one listener alone: the focused mandate or the portfolio.

        Args:
            event: The event.
            args: The event's payload.
            portfolio: Whether it is for the portfolio machine.

        Returns:
            The actions produced, those of a mandate tagged with its name and security.
        """
        if portfolio: return self.oversee(event, args)
        actions = []
        if self._view_ is not None: args.Portfolio = self._view_
        for machine in self._route_[1:]: actions.extend(machine.perform(event, args))
        return self._mark_(actions, self._tag_, self._read_)

    def settle(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """Hands an event to the system and strategy machines of the focused mandate.

        Args:
            event: The event.
            args: The event's payload.
            source: Who raised the event, when it matters.

        Returns:
            The actions produced, tagged with the mandate's name and security.
        """
        actions = []
        if self._view_ is not None: args.Portfolio = self._view_
        for machine in self._route_[:2]: actions.extend(machine.perform(event, args, source))
        return self._mark_(actions, self._tag_, self._read_)

    def review(self, event: Any, args: Any) -> list:
        """Lets the portfolio machine review the proposals of the mandates.

        Args:
            event: The event.
            args: The payload carrying the `Proposals`.

        Returns:
            The portfolio machine's actions, those that nobody proposed marked as its own, or every proposal's action unchanged when the run has no portfolio machine.
        """
        if self._portfolio_ is None: return [proposal.Action for proposal in args.Proposals]
        if self._view_ is not None: args.Portfolio = self._view_
        actions = list(self._portfolio_.perform(event, args))
        for action in actions:
            if not any(action is proposal.Action for proposal in args.Proposals): action.Own = True
        return actions

    def decide(self, event: Any, args: Any, source: Any = MISSING) -> list:
        """Hands a closed bar to the signal, risk and portfolio machines of the focused mandate.

        Args:
            event: The event.
            args: The event's payload.
            source: Who raised the event, when it matters.

        Returns:
            The actions produced, tagged with the mandate's name and security.
        """
        actions = []
        if self._view_ is not None: args.Portfolio = self._view_
        for machine in self._route_[2:]: actions.extend(machine.perform(event, args, source))
        if self._portfolio_ is not None and not self._apart_: actions.extend(self.oversee(event, args, source))
        return self._mark_(actions, self._tag_, self._read_)

    @staticmethod
    def _dummy_() -> MachineAPI:
        """Builds the stand-in for an absent machine: it does nothing and ends on `Shutdown`.

        Returns:
            The machine.
        """
        machine = MachineAPI(Name="Dummy Management", Events=len(UpdateID))
        execution = machine.state(name="Execution")
        termination = machine.state(name="Termination", end=True)
        execution.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")
        return machine

__all__ = ["DispatcherAPI"]