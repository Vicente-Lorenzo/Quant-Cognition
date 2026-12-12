from enum import IntEnum

from Library.Engine import MachineAPI, EngineAPI, StateAPI, TransitionAPI
from Library.Protocol.Update import UpdateID, CompleteUpdateAPI
from Library.Protocol.Action import CompleteActionAPI
from Library.System.Lifecycle import LifecycleAPI

def _complete_update_():
    return CompleteUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None)

def test_state_creation():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    state = machine.state(name="Start")
    assert state.Name == "Start"
    assert state.End is False
    assert machine.At is state

def test_state_get_or_create():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="Start")
    s2 = machine.state(name="Start")
    assert s1 is s2

def test_state_end_flag_only_set_on_creation():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="Start", end=False)
    s2 = machine.state(name="Start", end=True)
    assert s1 is s2
    assert s1.End is False

def test_machine_first_state_becomes_initial():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="A")
    machine.state(name="B")
    assert machine.At is s1

def test_machine_transition_changes_state():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=UpdateID.Complete, to=s2, reason="Done")
    machine.perform(UpdateID.Complete, _complete_update_())
    assert machine.At is s2

def test_machine_transition_runs_action_and_returns_actions():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    def my_action(update):
        return [CompleteActionAPI()]
    s1.on(event=UpdateID.Complete, action=my_action, to=s2, reason="Done")
    actions = machine.perform(UpdateID.Complete, _complete_update_())
    assert len(actions) == 1
    assert isinstance(actions[0], CompleteActionAPI)

def test_machine_perform_no_transition_returns_empty():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    machine.state(name="Start")
    actions = machine.perform(UpdateID.Complete, _complete_update_())
    assert actions == []

def test_machine_action_returning_none_yields_empty_list():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=UpdateID.Complete, action=lambda u: None, to=s2)
    actions = machine.perform(UpdateID.Complete, _complete_update_())
    assert actions == []
    assert machine.At is s2

def test_transition_perform_returns_action_result():
    s = StateAPI(Name="X", End=True, events=len(UpdateID))
    t = TransitionAPI(To=s, Action=lambda u: [CompleteActionAPI()], Reason="x")
    result = t.perform(None)
    assert len(result) == 1

def test_transition_perform_with_no_action_returns_none():
    s = StateAPI(Name="X", End=True, events=len(UpdateID))
    t = TransitionAPI(To=s, Action=None, Reason=None)
    assert t.perform(None) is None

def test_engine_is_terminated_when_all_machines_at_end():
    m1 = MachineAPI(Name="A", Events=len(UpdateID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(UpdateID))
    m2.state(name="End", end=True)
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is True

def test_engine_is_not_terminated_when_any_machine_not_at_end():
    m1 = MachineAPI(Name="A", Events=len(UpdateID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(UpdateID))
    m2.state(name="Running")
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is False

def test_engine_perform_returns_first_non_empty_actions():
    m1 = MachineAPI(Name="A", Events=len(UpdateID))
    a1 = m1.state(name="A1")
    a2 = m1.state(name="A2")
    a1.on(event=UpdateID.Complete, to=a2)
    m2 = MachineAPI(Name="B", Events=len(UpdateID))
    b1 = m2.state(name="B1")
    b2 = m2.state(name="B2")
    b1.on(event=UpdateID.Complete, action=lambda u: [CompleteActionAPI()], to=b2)
    engine = EngineAPI(machines=[m1, m2])
    actions = engine.perform(UpdateID.Complete, _complete_update_())
    assert len(actions) == 1

def test_engine_perform_transitions_all_machines():
    m1 = MachineAPI(Name="A", Events=len(UpdateID))
    a1 = m1.state(name="A1")
    a2 = m1.state(name="A2")
    a1.on(event=UpdateID.Complete, to=a2)
    m2 = MachineAPI(Name="B", Events=len(UpdateID))
    b1 = m2.state(name="B1")
    b2 = m2.state(name="B2")
    b1.on(event=UpdateID.Complete, action=lambda u: [CompleteActionAPI()], to=b2)
    engine = EngineAPI(machines=[m1, m2])
    engine.perform(UpdateID.Complete, _complete_update_())
    assert m1.At is a2
    assert m2.At is b2

def test_engine_portable_with_custom_enum():
    class TestEvent(IntEnum):

        Start = 0
        Stop = 1
    machine = MachineAPI(Name="Custom", Events=len(TestEvent))
    s1 = machine.state(name="Active")
    s2 = machine.state(name="Done", end=True)
    s1.on(event=TestEvent.Stop, to=s2, reason="Stopped")
    machine.perform(TestEvent.Stop, None)
    assert machine.At is s2

def test_engine_accepts_raw_int_events():
    machine = MachineAPI(Name="RawInt", Events=10)
    s1 = machine.state(name="A")
    s2 = machine.state(name="B", end=True)
    s1.on(event=5, to=s2)
    machine.perform(5, None)
    assert machine.At is s2

def test_lifecycle_api_default_construction():
    engine = LifecycleAPI()
    assert engine.IsTerminated is False

def test_lifecycle_api_termination_via_shutdown():
    engine = LifecycleAPI()
    engine.perform(UpdateID.Shutdown, _complete_update_())
    assert engine.IsTerminated is True

def test_lifecycle_api_with_custom_machines():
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

def test_a_transition_without_a_target_stays_in_its_state():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(event=UpdateID.BarClosed, action=lambda update: seen.append(update))
    machine.perform(UpdateID.BarClosed, "bar")
    assert machine.At is waiting and seen == ["bar"]

def test_a_transition_is_declared_by_keyword_only():
    state = MachineAPI(Name="Test", Events=len(UpdateID)).state(name="S")
    try: state.on(UpdateID.BarClosed)
    except TypeError: return
    raise AssertionError("a positional event was accepted")

def test_a_routed_transition_wins_for_its_source_and_the_plain_one_serves_the_rest():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(event=UpdateID.BarClosed, action=lambda update: seen.append(("Any", update)))
    waiting.on(source="Daily", event=UpdateID.BarClosed, action=lambda update: seen.append(("Daily", update)))
    machine.perform(UpdateID.BarClosed, 1, "Daily")
    machine.perform(UpdateID.BarClosed, 2, "Hour")
    machine.perform(UpdateID.BarClosed, 3)
    assert seen == [("Daily", 1), ("Any", 2), ("Any", 3)]

def test_a_list_of_sources_routes_each_of_them_and_nothing_else():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(source=["Daily", "Signal"], event=UpdateID.BarClosed, action=lambda update: seen.append(update))
    for source in ("Daily", "Signal", "Hour"): machine.perform(UpdateID.BarClosed, source, source)
    assert seen == ["Daily", "Signal"]
    assert machine.handles(UpdateID.BarClosed, "Daily") and not machine.handles(UpdateID.BarClosed, "Hour") and not machine.handles(UpdateID.Tick)

def test_the_engine_hands_the_source_to_every_machine():
    first, second = MachineAPI(Name="First", Events=len(UpdateID)), MachineAPI(Name="Second", Events=len(UpdateID))
    first.state(name="S").on(source="Daily", event=UpdateID.BarClosed, action=lambda update: [CompleteActionAPI()])
    second.state(name="S").on(event=UpdateID.BarClosed, action=lambda update: [CompleteActionAPI()])
    engine = EngineAPI(machines=[first, second])
    assert len(engine.perform(UpdateID.BarClosed, None, "Daily")) == 2
    assert len(engine.perform(UpdateID.BarClosed, None, "Hour")) == 1

def test_the_wiring_names_each_state_and_the_sources_it_routes():
    machine = MachineAPI(Name="Test", Events=len(UpdateID))
    waiting, idle = machine.state(name="Waiting"), machine.state(name="Idle")
    waiting.on(source=["Daily", "Signal"], event=UpdateID.BarClosed, action=lambda update: None)
    idle.on(event=UpdateID.BarClosed, action=lambda update: None)
    assert machine.wiring(UpdateID.BarClosed) == [("Waiting", ("Daily", "Signal")), ("Idle", None)] and machine.wiring(UpdateID.Tick) == []