"""Tests for `LifecycleAPI`: the trading engine of one system, strategy, signal and risk machine, built on `Library.Engine`."""
from Library.Engine import MachineAPI
from Library.Protocol.Update import UpdateID, CompleteUpdateAPI
from Library.System.Lifecycle import LifecycleAPI

def _complete_update_():
    """Returns a complete update with every part empty, enough for an event that reads none of them."""
    return CompleteUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None)

def test_lifecycle_api_default_construction():
    """A lifecycle built from its default machines starts unterminated."""
    engine = LifecycleAPI()
    assert engine.IsTerminated is False

def test_lifecycle_api_termination_via_shutdown():
    """A shutdown update drives every default machine to its end."""
    engine = LifecycleAPI()
    engine.perform(UpdateID.Shutdown, _complete_update_())
    assert engine.IsTerminated is True

def test_lifecycle_api_with_custom_machines():
    """Given machines replace the defaults: four machines already at their end leave the lifecycle terminated."""
    sys_m = MachineAPI(Name="Sys", Events=len(UpdateID))
    sys_m.state(name="End", end=True)
    strat_m = MachineAPI(Name="Strat", Events=len(UpdateID))
    strat_m.state(name="End", end=True)
    sig_m = MachineAPI(Name="Sig", Events=len(UpdateID))
    sig_m.state(name="End", end=True)
    risk_m = MachineAPI(Name="Risk", Events=len(UpdateID))
    risk_m.state(name="End", end=True)
    engine = LifecycleAPI(system_machine=sys_m, strategy_machine=strat_m, signal_machine=sig_m, risk_machine=risk_m)
    assert engine.IsTerminated is True