"""Tests for `DispatcherAPI`: the trading engine of one system, strategy, signal and risk machine, built on `Library.Engine`."""
import pytest

from Library.Engine import MachineAPI
from Library.Protocol.Update import UpdateID, CompleteUpdateAPI
from Library.System.Dispatcher import DispatcherAPI

def _complete_update_():
    """Returns a complete update with every part empty, enough for an event that reads none of them."""
    return CompleteUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None)

def test_dispatcher_api_default_construction():
    """A dispatcher built from its default machines starts unterminated."""
    engine = DispatcherAPI()
    assert engine.IsTerminated is False

def test_dispatcher_api_termination_via_shutdown():
    """A shutdown update drives every default machine to its end."""
    engine = DispatcherAPI()
    engine.perform(UpdateID.Shutdown, _complete_update_())
    assert engine.IsTerminated is True

def _machine_(name: str, deaf: bool = False) -> MachineAPI:
    """Builds a machine that ends on a completed cycle and, unless it is deaf, on a shutdown.

    Args:
        name: The machine's name.
        deaf: Whether it ignores the shutdown.

    Returns:
        The machine.
    """
    machine = MachineAPI(Name=name, Events=len(UpdateID))
    running, done = machine.state(name="Running"), machine.state(name="Done", end=True)
    running.on(event=UpdateID.Complete, to=done)
    if not deaf: running.on(event=UpdateID.Shutdown, to=done)
    return machine

def test_dispatcher_api_with_custom_machines():
    """Given machines replace the defaults: once the four reach their own end the dispatcher is terminated."""
    engine = DispatcherAPI(system_machine=_machine_("Sys"), strategy_machine=_machine_("Strat"), signal_machine=_machine_("Sig"), risk_machine=_machine_("Risk"))
    assert engine.IsTerminated is False
    engine.perform(UpdateID.Complete, _complete_update_())
    assert engine.IsTerminated is True

@pytest.mark.parametrize("place", ["system_machine", "strategy_machine", "signal_machine", "risk_machine", "portfolio_machine", "mandates"])
def test_a_machine_that_ignores_the_shutdown_is_refused_wherever_it_sits(place):
    """Every machine of a run, those of the further mandates included, must end on a shutdown, or the dispatcher is not built."""
    deaf = _machine_("Deaf", deaf=True)
    with pytest.raises(ValueError, match=r"Machine Deaf: Refused.*\[Running\] Shutdown"): DispatcherAPI(**{place: [(None, None, deaf)] if place == "mandates" else deaf})