from enum import IntEnum

from Library.Engine import MachineAPI, EngineAPI, StateAPI, TransitionAPI

class EventID(IntEnum):

    Complete = 0
    Shutdown = 1
    BarClosed = 2
    Tick = 3

class ActionAPI:

    pass

def _complete_update_():
    return object()

def test_state_creation():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    state = machine.state(name="Start")
    assert state.Name == "Start"
    assert state.End is False
    assert machine.At is state

def test_state_get_or_create():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="Start")
    s2 = machine.state(name="Start")
    assert s1 is s2

def test_state_end_flag_only_set_on_creation():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="Start", end=False)
    s2 = machine.state(name="Start", end=True)
    assert s1 is s2
    assert s1.End is False

def test_machine_first_state_becomes_initial():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="A")
    machine.state(name="B")
    assert machine.At is s1

def test_machine_transition_changes_state():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=EventID.Complete, to=s2, reason="Done")
    machine.perform(EventID.Complete, _complete_update_())
    assert machine.At is s2

def test_machine_transition_runs_action_and_returns_actions():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    def my_action(update):
        return [ActionAPI()]
    s1.on(event=EventID.Complete, action=my_action, to=s2, reason="Done")
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert len(actions) == 1
    assert isinstance(actions[0], ActionAPI)

def test_machine_perform_no_transition_returns_empty():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    machine.state(name="Start")
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert actions == []

def test_machine_action_returning_none_yields_empty_list():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=EventID.Complete, action=lambda u: None, to=s2)
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert actions == []
    assert machine.At is s2

def test_transition_perform_returns_action_result():
    s = StateAPI(Name="X", End=True, events=len(EventID))
    t = TransitionAPI(To=s, Action=lambda u: [ActionAPI()], Reason="x")
    result = t.perform(None)
    assert len(result) == 1

def test_transition_perform_with_no_action_returns_none():
    s = StateAPI(Name="X", End=True, events=len(EventID))
    t = TransitionAPI(To=s, Action=None, Reason=None)
    assert t.perform(None) is None

def test_engine_is_terminated_when_all_machines_at_end():
    m1 = MachineAPI(Name="A", Events=len(EventID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    m2.state(name="End", end=True)
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is True

def test_engine_is_not_terminated_when_any_machine_not_at_end():
    m1 = MachineAPI(Name="A", Events=len(EventID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    m2.state(name="Running")
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is False

def test_engine_perform_returns_first_non_empty_actions():
    m1 = MachineAPI(Name="A", Events=len(EventID))
    a1 = m1.state(name="A1")
    a2 = m1.state(name="A2")
    a1.on(event=EventID.Complete, to=a2)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    b1 = m2.state(name="B1")
    b2 = m2.state(name="B2")
    b1.on(event=EventID.Complete, action=lambda u: [ActionAPI()], to=b2)
    engine = EngineAPI(machines=[m1, m2])
    actions = engine.perform(EventID.Complete, _complete_update_())
    assert len(actions) == 1

def test_engine_perform_transitions_all_machines():
    m1 = MachineAPI(Name="A", Events=len(EventID))
    a1 = m1.state(name="A1")
    a2 = m1.state(name="A2")
    a1.on(event=EventID.Complete, to=a2)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    b1 = m2.state(name="B1")
    b2 = m2.state(name="B2")
    b1.on(event=EventID.Complete, action=lambda u: [ActionAPI()], to=b2)
    engine = EngineAPI(machines=[m1, m2])
    engine.perform(EventID.Complete, _complete_update_())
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

def test_a_transition_without_a_target_stays_in_its_state():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(event=EventID.BarClosed, action=lambda update: seen.append(update))
    machine.perform(EventID.BarClosed, "bar")
    assert machine.At is waiting and seen == ["bar"]

def test_a_transition_is_declared_by_keyword_only():
    state = MachineAPI(Name="Test", Events=len(EventID)).state(name="S")
    try: state.on(EventID.BarClosed)
    except TypeError: return
    raise AssertionError("a positional event was accepted")

def test_a_routed_transition_wins_for_its_source_and_the_plain_one_serves_the_rest():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(event=EventID.BarClosed, action=lambda update: seen.append(("Any", update)))
    waiting.on(source="Daily", event=EventID.BarClosed, action=lambda update: seen.append(("Daily", update)))
    machine.perform(EventID.BarClosed, 1, "Daily")
    machine.perform(EventID.BarClosed, 2, "Hour")
    machine.perform(EventID.BarClosed, 3)
    assert seen == [("Daily", 1), ("Any", 2), ("Any", 3)]

def test_a_list_of_sources_routes_each_of_them_and_nothing_else():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(source=["Daily", "Signal"], event=EventID.BarClosed, action=lambda update: seen.append(update))
    for source in ("Daily", "Signal", "Hour"): machine.perform(EventID.BarClosed, source, source)
    assert seen == ["Daily", "Signal"]
    assert machine.handles(EventID.BarClosed, "Daily") and not machine.handles(EventID.BarClosed, "Hour") and not machine.handles(EventID.Tick)

def test_the_engine_hands_the_source_to_every_machine():
    first, second = MachineAPI(Name="First", Events=len(EventID)), MachineAPI(Name="Second", Events=len(EventID))
    first.state(name="S").on(source="Daily", event=EventID.BarClosed, action=lambda update: [ActionAPI()])
    second.state(name="S").on(event=EventID.BarClosed, action=lambda update: [ActionAPI()])
    engine = EngineAPI(machines=[first, second])
    assert len(engine.perform(EventID.BarClosed, None, "Daily")) == 2
    assert len(engine.perform(EventID.BarClosed, None, "Hour")) == 1

def test_the_wiring_names_each_state_and_the_sources_it_routes():
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting, idle = machine.state(name="Waiting"), machine.state(name="Idle")
    waiting.on(source=["Daily", "Signal"], event=EventID.BarClosed, action=lambda update: None)
    idle.on(event=EventID.BarClosed, action=lambda update: None)
    assert machine.wiring(EventID.BarClosed) == [("Waiting", ("Daily", "Signal")), ("Idle", None)] and machine.wiring(EventID.Tick) == []