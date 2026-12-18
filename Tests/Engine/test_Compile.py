"""Tests of triggers and of the checks that refuse a badly defined state machine before it runs."""
from enum import IntEnum

import pytest

from Library.Engine import EngineAPI, MachineAPI

class EventID(IntEnum):
    """Event identifiers used by the tests."""

    Start = 0
    Bar = 1
    Stop = 2

def _machine_(**wiring) -> tuple:
    """Builds a valid machine: `Idle` starts into `Active`, and both stop into `Done`.

    Returns:
        The machine and its three states.
    """
    machine = MachineAPI(Name="Probe", Events=len(EventID))
    idle, active, done = machine.state(name="Idle"), machine.state(name="Active"), machine.state(name="Done", end=True)
    idle.on(event=EventID.Start, to=active)
    idle.on(event=EventID.Stop, to=done)
    active.on(event=EventID.Stop, to=done)
    return machine, idle, active, done

def _refused_(machine: MachineAPI, *texts: str, **options) -> str:
    """Compiles a machine that must be refused and checks what the refusal says.

    Returns:
        The message.
    """
    with pytest.raises(ValueError, match="Machine Probe: Refused") as caught: machine.compile(**options)
    for text in texts: assert text in str(caught.value), str(caught.value)
    return str(caught.value)

# Triggers

@pytest.mark.parametrize("passes, state, ran", [(True, "Active", [7]), (False, "Idle", [])])
def test_a_trigger_decides_whether_the_action_runs_and_the_state_changes(passes, state, ran):
    """The action and the move both happen when the trigger passes, and neither does when it does not."""
    machine = MachineAPI(Name="Probe", Events=len(EventID))
    idle, active, done = machine.state(name="Idle"), machine.state(name="Active"), machine.state(name="Done", end=True)
    seen = []
    idle.on(event=EventID.Bar, trigger=lambda update: passes, action=lambda update: [seen.append(update)], to=active)
    idle.on(event=EventID.Stop, to=done)
    active.on(event=EventID.Stop, to=done)
    assert machine.perform(EventID.Bar, 7) == ([None] if passes else [])
    assert machine.At.Name == state and seen == ran

def test_a_route_needs_neither_a_trigger_nor_an_action():
    """A route with only an event and a target moves the machine whenever the event occurs."""
    machine, _, active, _ = _machine_()
    assert machine.perform(EventID.Start, None) == [] and machine.At is active

@pytest.mark.parametrize("value, state", [(1, "High"), (-1, "Low"), (0, "Other")])
def test_routes_of_one_event_are_tried_in_order_and_the_last_one_may_need_no_trigger(value, state):
    """The first route whose trigger passes is taken, and a route without a trigger serves as the last resort."""
    machine, _, active, done = _machine_()
    for name in ("High", "Low", "Other"): machine.state(name=name).on(event=EventID.Stop, to=done)
    active.on(event=EventID.Bar, trigger=lambda update: update > 0, to=machine.state(name="High"))
    active.on(event=EventID.Bar, trigger=lambda update: update < 0, to=machine.state(name="Low"))
    active.on(event=EventID.Bar, to=machine.state(name="Other"))
    machine.perform(EventID.Start, None)
    machine.perform(EventID.Bar, value)
    assert machine.At.Name == state

def test_the_triggers_after_the_one_that_passed_are_not_asked():
    """A trigger that passes ends the search, so the later ones are never called."""
    machine, _, active, done = _machine_()
    asked = []
    active.on(event=EventID.Bar, trigger=lambda update: asked.append("First") or True, action=lambda update: None)
    active.on(event=EventID.Bar, trigger=lambda update: asked.append("Second") or True, to=done)
    machine.perform(EventID.Start, None)
    machine.perform(EventID.Bar, None)
    assert asked == ["First"] and machine.At is active

def test_a_source_tries_its_own_routes_before_the_general_ones():
    """When none of a source's own triggers passes, the routes that name no source are tried."""
    machine, _, active, _ = _machine_()
    seen = []
    active.on(event=EventID.Bar, action=lambda update: seen.append("General"))
    active.on(source="Daily", event=EventID.Bar, trigger=lambda update: update, action=lambda update: seen.append("Daily"))
    machine.perform(EventID.Start, None)
    for update, source in ((True, "Daily"), (False, "Daily"), (True, "Hour")): machine.perform(EventID.Bar, update, source)
    assert seen == ["Daily", "General", "General"]

def test_a_trigger_that_answers_nothing_does_not_pass_and_is_reported_once(monkeypatch):
    """A trigger that returns None, as one missing its `return` does, counts as not passed and is warned about a single time."""
    machine, _, active, done = _machine_()
    warned = []
    monkeypatch.setattr(type(machine._log_), "warning", lambda self, message, *_, **__: warned.append(message()))
    active.on(event=EventID.Bar, trigger=lambda update: None, to=done)
    machine.perform(EventID.Start, None)
    for _ in range(3): assert machine.perform(EventID.Bar, None) == []
    assert machine.At is active and len(warned) == 1 and "Active" in warned[0] and "Bar" in warned[0]

def test_a_failing_trigger_or_action_leaves_the_machine_where_it_was():
    """An exception inside a trigger or an action reaches the caller and the state does not change."""
    machine, _, active, done = _machine_()
    active.on(event=EventID.Bar, trigger=lambda update: update[0], action=lambda update: update[1], to=done)
    machine.perform(EventID.Start, None)
    for update in ([], [True]):
        with pytest.raises(IndexError): machine.perform(EventID.Bar, update)
        assert machine.At is active

# Mistakes refused at the line that wires them

@pytest.mark.parametrize("wiring, error, text", [
    ({"event": 9}, ValueError, "9 is not one of its 3 events"),
    ({"event": -1}, ValueError, "-1 is not one of its 3 events"),
    ({"event": EventID.Bar, "trigger": None}, TypeError, "The trigger must be a function"),
    ({"event": EventID.Bar, "trigger": True}, TypeError, "The trigger must be a function"),
    ({"event": EventID.Bar, "action": None}, TypeError, "The action must be a function"),
    ({"event": EventID.Bar, "action": []}, TypeError, "The action must be a function"),
    ({"event": EventID.Bar, "action": lambda: None}, TypeError, "The action must take the update"),
    ({"event": EventID.Bar, "trigger": lambda update, extra: True}, TypeError, "The trigger must take the update"),
    ({"event": EventID.Bar, "to": "Done"}, TypeError, "The target must be a state")
])
def test_a_wrong_argument_is_refused_where_it_is_written(wiring, error, text):
    """An unknown event, a function called instead of named, one that cannot take the update and a target that is no state are refused at once."""
    _, idle, _, _ = _machine_()
    with pytest.raises(error, match="State Idle: Refused") as caught: idle.on(**wiring)
    assert text in str(caught.value)

class _Author_:
    """The kinds of function an author may name in a route."""

    def method(self, update): return True
    def extended(self, update, scale=1.0): return True
    def anything(self, *updates, **options): return True
    def short(self): return True
    def keyword(self, update, *, scale): return True
    @staticmethod
    def static(update): return True
    @classmethod
    def shared(cls, update): return True
    def __call__(self, update): return True

@pytest.mark.parametrize("function", [_Author_().method, _Author_().extended, _Author_().anything, _Author_.static, _Author_.shared, _Author_(), bool, lambda update: True])
def test_every_function_that_can_take_the_update_is_accepted(function):
    """Methods, static and class methods, callable objects, built-ins, optional extras and catch-all arguments all serve as a trigger and as an action."""
    _, idle, active, _ = _machine_()
    idle.on(event=EventID.Bar, trigger=function, action=function, to=active)

@pytest.mark.parametrize("function", [_Author_().short, _Author_().keyword])
def test_a_method_that_cannot_take_the_update_is_refused(function):
    """A method with no room for the update, or one that needs a further named argument, is refused."""
    _, idle, _, _ = _machine_()
    with pytest.raises(TypeError, match="must take the update"): idle.on(event=EventID.Bar, trigger=function)

def test_a_state_asked_for_twice_must_agree_on_whether_it_ends_the_machine():
    """Asking for an existing state with another `end` is refused, instead of ignoring the request."""
    machine, *_ = _machine_()
    with pytest.raises(ValueError, match="State Done: Refused"): machine.state(name="Done", end=False)
    with pytest.raises(ValueError, match="State Active: Refused"): machine.state(name="Active", end=True)
    assert machine.state(name="Active") is machine.state(name="Active", end=False)

# Badly defined logic, refused before the machine runs

def test_a_route_after_one_without_a_trigger_is_refused():
    """A route that follows one without a trigger can never run, whether or not it has a trigger of its own."""
    for options in ({}, {"trigger": lambda update: True}):
        machine, _, active, done = _machine_()
        active.on(event=EventID.Bar, action=lambda update: None)
        active.on(event=EventID.Bar, to=done, **options)
        _refused_(machine, "Active", "Bar", "Done", "can never run", "has no trigger")

def test_a_route_after_one_without_a_trigger_is_refused_for_a_source_too():
    """The same rule holds among the routes of one source, which is named."""
    machine, _, active, done = _machine_()
    active.on(source="Daily", event=EventID.Bar, action=lambda update: None)
    active.on(source="Daily", event=EventID.Bar, trigger=lambda update: True, to=done)
    _refused_(machine, "Active", "Bar", "Daily", "can never run")

def test_the_same_trigger_twice_on_one_event_is_refused():
    """The second route with a trigger already tried can never be the first to pass."""
    author, (machine, _, active, done) = _Author_(), _machine_()
    active.on(event=EventID.Bar, trigger=author.method, action=lambda update: None)
    active.on(event=EventID.Bar, trigger=author.method, to=done)
    _refused_(machine, "Active", "Bar", "can never run", "same trigger")

def test_a_state_no_route_leads_to_is_refused():
    """A state that cannot be reached from the first one is refused by name."""
    machine, _, _, done = _machine_()
    machine.state(name="Lost").on(event=EventID.Stop, to=done)
    _refused_(machine, "Lost", "No route leads to it")

def test_a_state_reached_only_by_a_route_that_never_runs_is_refused():
    """A route that can never run does not make its target reachable."""
    machine, _, active, done = _machine_()
    lost = machine.state(name="Lost")
    lost.on(event=EventID.Stop, to=done)
    active.on(event=EventID.Bar, action=lambda update: None)
    active.on(event=EventID.Bar, to=lost)
    _refused_(machine, "can never run", "Lost", "No route leads to it")

def test_a_state_that_can_never_finish_is_refused():
    """States that only lead to each other, or nowhere, are refused: the machine would be stuck in them."""
    machine, _, active, _ = _machine_()
    trap, loop = machine.state(name="Trap"), machine.state(name="Loop")
    active.on(event=EventID.Bar, to=trap)
    trap.on(event=EventID.Bar, to=loop)
    loop.on(event=EventID.Bar, to=trap)
    _refused_(machine, "Trap", "Loop", "No route from it reaches an end state")

def test_a_route_into_another_machine_is_refused():
    """A target that belongs to another machine is refused even when its name exists here too."""
    machine, _, active, _ = _machine_()
    _, _, foreign, _ = _machine_()
    active.on(event=EventID.Bar, to=foreign)
    _refused_(machine, "Active", "Bar", "belongs to another machine")

def test_a_route_out_of_an_end_state_is_refused():
    """A finished machine takes no further route."""
    machine, _, active, done = _machine_()
    done.on(event=EventID.Bar, to=active)
    _refused_(machine, "Done", "Bar", "end state")

@pytest.mark.parametrize("options", [{}, {"trigger": lambda update: True}])
def test_a_route_that_does_nothing_is_refused(options):
    """A last route with no action, no target and no reason has no effect, with or without a trigger."""
    machine, _, active, _ = _machine_()
    active.on(event=EventID.Bar, **options)
    _refused_(machine, "Active", "Bar", "does nothing")

def test_a_route_that_only_holds_back_the_next_ones_is_accepted():
    """Ignoring an event under a condition, or for one source, is a purpose when another route follows."""
    machine, _, active, done = _machine_()
    active.on(event=EventID.Bar, trigger=lambda update: update == 0)
    active.on(source="Daily", event=EventID.Bar)
    active.on(event=EventID.Bar, to=done)
    machine.perform(EventID.Start, None)
    machine.perform(EventID.Bar, 0, "Hour")
    machine.perform(EventID.Bar, 1, "Daily")
    assert machine.At is active
    machine.perform(EventID.Bar, 1, "Hour")
    assert machine.At is done

def test_a_machine_without_states_without_an_end_or_already_finished_is_refused():
    """A machine needs a first state that is not an end and an end it can reach."""
    _refused_(MachineAPI(Name="Probe", Events=1), "has no state")
    endless = MachineAPI(Name="Probe", Events=1)
    endless.state(name="Forever")
    _refused_(endless, "has no end state")
    finished = MachineAPI(Name="Probe", Events=1)
    finished.state(name="Done", end=True)
    _refused_(finished, "Done", "starts in an end state")

def test_the_finishing_event_must_end_the_machine_from_every_state():
    """Every state must answer the event that finishes a run, without a condition and by moving to an end state."""
    machine, *_ = _machine_()
    machine.compile(finish=EventID.Stop)
    machine, _, active, _ = _machine_()
    deaf, unsure, stray = (machine.state(name=name) for name in ("Deaf", "Unsure", "Stray"))
    active.on(event=EventID.Bar, to=deaf)
    deaf.on(event=EventID.Bar, to=unsure)
    unsure.on(event=EventID.Bar, to=stray)
    unsure.on(event=EventID.Stop, trigger=lambda update: True, to=machine.state(name="Done", end=True))
    stray.on(event=EventID.Stop, to=active)
    message = _refused_(machine, "[Deaf]", "[Unsure]", "[Stray]", "must always end the machine", finish=EventID.Stop)
    assert "[Idle]" not in message and "[Active]" not in message

def test_the_finishing_event_is_checked_on_a_machine_compiled_without_one():
    """Compiling again with a finishing event checks it, whether its routes are general or bound to a source."""
    machine, _, active, _ = _machine_()
    deaf = machine.state(name="Deaf")
    active.on(event=EventID.Bar, to=deaf)
    deaf.on(event=EventID.Bar, to=active)
    machine.compile()
    _refused_(machine, "1 Problem ", "[Deaf] Stop", finish=EventID.Stop)
    machine, _, active, done = _machine_()
    active.on(source="Daily", event=EventID.Stop, to=done, reason="Daily")
    machine.compile()
    machine.compile(finish=EventID.Stop)

def test_a_source_of_its_own_may_not_escape_the_finishing_event():
    """A source whose own route answers the finishing event elsewhere than an end state is refused."""
    machine, idle, active, _ = _machine_()
    active.on(source="Daily", event=EventID.Stop, to=idle)
    _refused_(machine, "1 Problem ", "[Active] Stop", finish=EventID.Stop)

def test_every_problem_is_reported_at_once():
    """One refusal lists all the problems, so the author fixes them in one pass."""
    machine, _, active, done = _machine_()
    machine.state(name="Lost")
    active.on(event=EventID.Bar, action=lambda update: None)
    active.on(event=EventID.Bar, to=done)
    done.on(event=EventID.Bar, action=lambda update: None)
    _refused_(machine, "4 Problems", "can never run", "end state", "No route leads to it", "No route from it reaches an end state")

# A machine in use

def test_a_machine_is_checked_on_its_first_event_when_nobody_compiled_it():
    """No machine runs unchecked: the first event compiles it."""
    machine, *_ = _machine_()
    machine.state(name="Lost")
    with pytest.raises(ValueError, match="Machine Probe: Refused"): machine.perform(EventID.Start, None)

def test_an_engine_refuses_a_badly_defined_machine_when_it_is_built():
    """The machines of an engine are checked before the first event reaches any of them."""
    good, bad = _machine_()[0], _machine_()[0]
    bad.state(name="Lost")
    with pytest.raises(ValueError, match="Machine Probe: Refused"): EngineAPI(machines=[good, bad])

def test_a_compiled_machine_can_no_longer_be_wired():
    """A route or a state added after the checks would escape them, so both are refused; asking for a known state still works."""
    machine, idle, active, _ = _machine_()
    machine.compile()
    machine.compile()
    with pytest.raises(RuntimeError, match="State Idle: Refused"): idle.on(event=EventID.Bar, to=active)
    with pytest.raises(RuntimeError, match="State New: Refused"): machine.state(name="New")
    assert machine.state(name="Idle") is idle

def test_a_machine_restored_before_its_first_event_is_checked_from_its_first_state():
    """Resuming in a later state does not make the earlier ones unreachable."""
    machine, *_ = _machine_()
    machine.restore("Active")
    machine.perform(EventID.Stop, None)
    assert machine.At.Name == "Done"

def test_an_action_may_not_move_its_own_machine():
    """A state set from inside an action would be lost to the route's target, so it is refused."""
    machine, _, active, _ = _machine_()
    active.on(event=EventID.Bar, action=lambda update: machine.restore("Idle"))
    machine.perform(EventID.Start, None)
    with pytest.raises(RuntimeError, match="Machine Probe: Failed.*Active.*Bar"): machine.perform(EventID.Bar, None)

@pytest.mark.parametrize("answer", ["Buy", 1, {"Buy": 1}, object()])
def test_an_action_must_answer_a_list_or_nothing(answer):
    """An action that returns a single order, or anything that is not a list, is refused naming the route."""
    machine, _, active, _ = _machine_()
    active.on(event=EventID.Bar, action=lambda update: answer)
    machine.perform(EventID.Start, None)
    with pytest.raises(TypeError, match="Machine Probe: Failed.*Active.*Bar.*list"): machine.perform(EventID.Bar, None)

def test_the_wiring_shows_the_number_of_routes_by_their_sources():
    """The wiring of an event still names each state and its sources once, whatever the number of routes."""
    machine, _, active, done = _machine_()
    active.on(event=EventID.Bar, trigger=lambda update: False, to=done)
    active.on(event=EventID.Bar, action=lambda update: None)
    active.on(source="Daily", event=EventID.Bar, action=lambda update: None)
    expected = [("Active", None), ("Active", ("Daily",))]
    assert machine.wiring(EventID.Bar) == expected
    machine.compile()
    assert machine.wiring(EventID.Bar) == expected