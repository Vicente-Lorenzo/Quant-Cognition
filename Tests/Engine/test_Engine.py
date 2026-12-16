"""Tests of states, transitions, machines and the engine that drives several machines with the same events."""
from enum import IntEnum

from Library.Engine import MachineAPI, EngineAPI, StateAPI, TransitionAPI

class EventID(IntEnum):
    """Event identifiers used by the tests."""

    Complete = 0
    Shutdown = 1
    BarClosed = 2
    Tick = 3

class ActionAPI:
    """Stand-in for an action emitted by a transition."""

    pass

def _complete_update_():
    """Return an arbitrary update object."""
    return object()

def test_state_creation():
    """A new state has its name, is not an end state and becomes the machine's current state."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    state = machine.state(name="Start")
    assert state.Name == "Start"
    assert state.End is False
    assert machine.At is state

def test_state_get_or_create():
    """Asking twice for the same state name returns the same state."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="Start")
    s2 = machine.state(name="Start")
    assert s1 is s2

def test_state_end_flag_only_set_on_creation():
    """The end flag of a state is fixed when it is created and later requests do not change it."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="Start", end=False)
    s2 = machine.state(name="Start", end=True)
    assert s1 is s2
    assert s1.End is False

def test_machine_first_state_becomes_initial():
    """The first state created is the initial state."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="A")
    machine.state(name="B")
    assert machine.At is s1

def test_machine_transition_changes_state():
    """Performing an event moves the machine to the target state of its transition."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=EventID.Complete, to=s2, reason="Done")
    machine.perform(EventID.Complete, _complete_update_())
    assert machine.At is s2

def test_machine_transition_runs_action_and_returns_actions():
    """Performing an event runs the transition action and returns the actions it produces."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    def my_action(update):
        """Return one action."""
        return [ActionAPI()]
    s1.on(event=EventID.Complete, action=my_action, to=s2, reason="Done")
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert len(actions) == 1
    assert isinstance(actions[0], ActionAPI)

def test_machine_perform_no_transition_returns_empty():
    """An event with no transition returns no actions."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    machine.state(name="Start")
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert actions == []

def test_machine_action_returning_none_yields_empty_list():
    """An action that returns None gives an empty list and the transition still happens."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    s1 = machine.state(name="S1")
    s2 = machine.state(name="S2", end=True)
    s1.on(event=EventID.Complete, action=lambda u: None, to=s2)
    actions = machine.perform(EventID.Complete, _complete_update_())
    assert actions == []
    assert machine.At is s2

def test_transition_perform_returns_action_result():
    """A transition returns what its action returns."""
    s = StateAPI(Name="X", End=True, events=len(EventID))
    t = TransitionAPI(To=s, Action=lambda u: [ActionAPI()], Reason="x")
    result = t.perform(None)
    assert len(result) == 1

def test_transition_perform_with_no_action_returns_none():
    """A transition without an action returns None."""
    s = StateAPI(Name="X", End=True, events=len(EventID))
    t = TransitionAPI(To=s, Action=None, Reason=None)
    assert t.perform(None) is None

def test_engine_is_terminated_when_all_machines_at_end():
    """The engine is terminated when every machine is in an end state."""
    m1 = MachineAPI(Name="A", Events=len(EventID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    m2.state(name="End", end=True)
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is True

def test_engine_is_not_terminated_when_any_machine_not_at_end():
    """The engine is not terminated while any machine is outside an end state."""
    m1 = MachineAPI(Name="A", Events=len(EventID))
    m1.state(name="End", end=True)
    m2 = MachineAPI(Name="B", Events=len(EventID))
    m2.state(name="Running")
    engine = EngineAPI(machines=[m1, m2])
    assert engine.IsTerminated is False

def test_engine_perform_returns_first_non_empty_actions():
    """The engine returns the actions of the machines, skipping those that produce none."""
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
    """An event moves every machine, including those that produce no actions."""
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
    """A machine works with any integer enumeration as its events."""
    class TestEvent(IntEnum):
        """Events of the custom enumeration."""

        Start = 0
        Stop = 1
    machine = MachineAPI(Name="Custom", Events=len(TestEvent))
    s1 = machine.state(name="Active")
    s2 = machine.state(name="Done", end=True)
    s1.on(event=TestEvent.Stop, to=s2, reason="Stopped")
    machine.perform(TestEvent.Stop, None)
    assert machine.At is s2

def test_engine_accepts_raw_int_events():
    """A machine accepts plain integers as events."""
    machine = MachineAPI(Name="RawInt", Events=10)
    s1 = machine.state(name="A")
    s2 = machine.state(name="B", end=True)
    s1.on(event=5, to=s2)
    machine.perform(5, None)
    assert machine.At is s2

def test_a_transition_without_a_target_stays_in_its_state():
    """A transition with no target state runs its action and keeps the machine in its state."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(event=EventID.BarClosed, action=lambda update: seen.append(update))
    machine.perform(EventID.BarClosed, "bar")
    assert machine.At is waiting and seen == ["bar"]

def test_a_transition_is_declared_by_keyword_only():
    """Declaring a transition with a positional event raises TypeError."""
    state = MachineAPI(Name="Test", Events=len(EventID)).state(name="S")
    try: state.on(EventID.BarClosed)
    except TypeError: return
    raise AssertionError("a positional event was accepted")

def test_a_routed_transition_wins_for_its_source_and_the_plain_one_serves_the_rest():
    """A transition bound to a source handles that source and the unrouted one handles every other source and events without one."""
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
    """A transition bound to a list of sources handles each of them and no other."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting = machine.state(name="Waiting")
    seen = []
    waiting.on(source=["Daily", "Signal"], event=EventID.BarClosed, action=lambda update: seen.append(update))
    for source in ("Daily", "Signal", "Hour"): machine.perform(EventID.BarClosed, source, source)
    assert seen == ["Daily", "Signal"]
    assert machine.handles(EventID.BarClosed, "Daily") and not machine.handles(EventID.BarClosed, "Hour") and not machine.handles(EventID.Tick)

def test_the_engine_hands_the_source_to_every_machine():
    """The engine passes the event source to every machine, so only the matching transitions act."""
    first, second = MachineAPI(Name="First", Events=len(EventID)), MachineAPI(Name="Second", Events=len(EventID))
    first.state(name="S").on(source="Daily", event=EventID.BarClosed, action=lambda update: [ActionAPI()])
    second.state(name="S").on(event=EventID.BarClosed, action=lambda update: [ActionAPI()])
    engine = EngineAPI(machines=[first, second])
    assert len(engine.perform(EventID.BarClosed, None, "Daily")) == 2
    assert len(engine.perform(EventID.BarClosed, None, "Hour")) == 1

def test_the_wiring_names_each_state_and_the_sources_it_routes():
    """The wiring of an event lists each state that handles it with its routed sources, or None when it handles every source."""
    machine = MachineAPI(Name="Test", Events=len(EventID))
    waiting, idle = machine.state(name="Waiting"), machine.state(name="Idle")
    waiting.on(source=["Daily", "Signal"], event=EventID.BarClosed, action=lambda update: None)
    idle.on(event=EventID.BarClosed, action=lambda update: None)
    assert machine.wiring(EventID.BarClosed) == [("Waiting", ("Daily", "Signal")), ("Idle", None)] and machine.wiring(EventID.Tick) == []