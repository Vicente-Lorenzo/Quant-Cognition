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

def _waiting_(name: str = "Test") -> tuple:
    """Build a machine that waits in one state until a shutdown ends it.

    Returns:
        The machine, its waiting state and its end state.
    """
    machine = MachineAPI(Name=name, Events=len(EventID))
    waiting, done = machine.state(name="Waiting"), machine.state(name="Done", end=True)
    waiting.on(event=EventID.Shutdown, to=done)
    return machine, waiting, done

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
    machine, _, _ = _waiting_()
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

def test_engine_is_terminated_once_every_machine_is_at_its_end():
    """The engine is not terminated while any machine is outside an end state, and is once all of them reached theirs."""
    first, second = _waiting_("A")[0], _waiting_("B")[0]
    engine = EngineAPI(machines=[first, second])
    assert engine.IsTerminated is False
    first.perform(EventID.Shutdown, None)
    assert engine.IsTerminated is False
    second.perform(EventID.Shutdown, None)
    assert engine.IsTerminated is True

def test_engine_moves_every_machine_and_gathers_the_actions_of_those_that_have_any():
    """An event moves every machine, including those that produce no actions, and the engine returns the actions of the others."""
    first, first_waiting, first_done = _waiting_("A")
    second, second_waiting, second_done = _waiting_("B")
    first_waiting.on(event=EventID.Complete, to=first_done)
    second_waiting.on(event=EventID.Complete, action=lambda u: [ActionAPI()], to=second_done)
    engine = EngineAPI(machines=[first, second])
    assert len(engine.perform(EventID.Complete, _complete_update_())) == 1
    assert first.At is first_done and second.At is second_done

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
    machine, waiting, _ = _waiting_()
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
    machine, waiting, _ = _waiting_()
    seen = []
    waiting.on(event=EventID.BarClosed, action=lambda update: seen.append(("Any", update)))
    waiting.on(source="Daily", event=EventID.BarClosed, action=lambda update: seen.append(("Daily", update)))
    machine.perform(EventID.BarClosed, 1, "Daily")
    machine.perform(EventID.BarClosed, 2, "Hour")
    machine.perform(EventID.BarClosed, 3)
    assert seen == [("Daily", 1), ("Any", 2), ("Any", 3)]

def test_a_list_of_sources_routes_each_of_them_and_nothing_else():
    """A transition bound to a list of sources handles each of them and no other."""
    machine, waiting, _ = _waiting_()
    seen = []
    waiting.on(source=["Daily", "Signal"], event=EventID.BarClosed, action=lambda update: seen.append(update))
    for source in ("Daily", "Signal", "Hour"): machine.perform(EventID.BarClosed, source, source)
    assert seen == ["Daily", "Signal"]
    assert machine.handles(EventID.BarClosed, "Daily") and not machine.handles(EventID.BarClosed, "Hour") and not machine.handles(EventID.Tick)

def test_the_engine_hands_the_source_to_every_machine():
    """The engine passes the event source to every machine, so only the matching transitions act."""
    (first, first_waiting, _), (second, second_waiting, _) = _waiting_("First"), _waiting_("Second")
    first_waiting.on(source="Daily", event=EventID.BarClosed, action=lambda update: [ActionAPI()])
    second_waiting.on(event=EventID.BarClosed, action=lambda update: [ActionAPI()])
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