"""Tests for a mandate that may open nothing: one the portfolio suspends and one a reached loss limit holds back. It manages what it holds, and none of its orders is left waiting."""
from types import SimpleNamespace

import pytest

from Library.Database.Dataframe import np
from Library.Logging import LoggingAPI
from Library.Protocol.Action import ActionID, ResumeActionAPI, SuspendActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.System import Realtime
from Library.System.Backtesting import BacktestingAPI
from Library.System.Mandate import MandateAPI
from Library.System.Realtime import RealtimeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Tests.System.test_Portfolio import PassingAPI, _dealt_, quant
from Tests.System.test_Weight import NOTES, NotingStrategyAPI, SteeringAPI, _run_, _volumes_

class WaitingStrategyAPI(NotingStrategyAPI):
    """A script that also notes when each of its waiting orders is cancelled, and may suspend a mandate itself: `<bar> Suspend <mandate>`."""

    def _act_(self, update, words: list) -> list:
        """Suspend a mandate, or take the script's own step.

        Args:
            update: What it answers.
            words: The step's words.
        """
        return [SuspendActionAPI(Mandate=words[1])] if words[0] == "Suspend" else super()._act_(update, words)

    def signal_management(self):
        """Build the script's machine and note the cancellations."""
        machine = super().signal_management()
        for event in (UpdateID.ClosedBuyLimitOrder, UpdateID.ClosedSellLimitOrder, UpdateID.ClosedBuyStopOrder, UpdateID.ClosedSellStopOrder):
            machine._states_["Running"].on(event=event, action=lambda update: NOTES.append((update.Security.Ticker.UID, update.Order.OrderType.name, update.Order.LastUpdateTimestamp.DateTime)))
        return machine

class ShuttingAPI(PassingAPI):
    """A portfolio that lets the first order through and suspends its mandate with the same answer."""

    def _weigh_(self, update) -> list:
        """Let the proposals through and suspend whoever proposed them.

        Args:
            update: The proposals.
        """
        return [*super()._weigh_(update), *(SuspendActionAPI(Mandate=proposal.Mandate, Reason="Once") for proposal in update.Proposals)]

@pytest.fixture(autouse=True)
def steering(monkeypatch) -> None:
    """Make the portfolios of these tests known by name and empty the notes."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, SteeringAPI, ShuttingAPI))
    NOTES.clear()

def _cancelled_() -> list:
    """Return the notes that are cancellations."""
    return [note for note in NOTES if isinstance(note, tuple)]

def test_a_suspended_mandate_can_only_reduce(quant):
    """It may close, shrink and protect what it holds, and opens or enlarges nothing until it is resumed; the other mandate trades on."""
    steps = ("2 Buy 10000 Stop 90", "4 Sell 6000", "5 Increase P1 20000", "6 Decrease P1 7000", "7 StopLoss P1 80", "8 BuyLimit 5000 90", "10 Buy 3000", "12 Close P1")
    plan = ["4 First Suspend Too Much Risk", "9 First Resume"]
    system = _run_(quant, {"First": ("EURUSD", "H1", steps)}, portfolio={"Portfolio": ["Steering"], "Plan": plan}, strategy=WaitingStrategyAPI)
    assert NOTES == [10_000.0, "Suspended · Too Much Risk", "Suspended · Too Much Risk", 7_000.0, None, "Suspended · Too Much Risk", 3_000.0, None] and _volumes_(system) == [[3_000.0]]
    other = {"First": ("EURUSD", "H1", ("2 Buy 10000", "4 Buy 6000")), "Second": ("USDJPY", "H1", ("2 Buy 10000", "4 Buy 6000"))}
    assert _volumes_(_run_(quant, other, portfolio={"Portfolio": ["Steering"], "Plan": ["5 First Suspend"]})) == [[10_000.0], [10_000.0, 6_000.0]] and "Suspended" in NOTES

def test_a_suspended_mandate_may_shrink_a_netted_position_but_not_turn_it(quant):
    """An order against the position passes while it only closes, and one that would open the other side is refused whole, as a hard limit does."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 Buy 10000", "5 Sell 4000", "6 Sell 20000"))}, portfolio={"Portfolio": ["Steering"], "Plan": ["4 First Suspend"]}, kind="Netted")
    assert NOTES == [10_000.0, 4_000.0, "Suspended"] and _volumes_(system) == [[6_000.0]]

def test_suspending_cancels_waiting_entries(quant):
    """Its orders are taken back in the instant it is suspended, once each, those of the other mandate stay, and after it resumes a new one may wait again."""
    steps = ("2 BuyLimit 10000 900", "3 SellStop 9000 900", "8 BuyLimit 4000 900")
    system = _run_(quant, {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", steps)}, portfolio={"Portfolio": ["Steering"], "Plan": ["9 First Suspend", "14 First Resume"]}, strategy=WaitingStrategyAPI)
    first = _cancelled_()
    assert [note[:2] for note in first] == [("EURUSD", "Limit"), ("EURUSD", "Stop")] and len({note[2] for note in first}) == 1
    assert _volumes_(system) == [[4_000.0], [10_000.0, 4_000.0, 9_000.0]]

def test_a_cancellation_the_broker_refuses_is_asked_again_on_the_next_bar(quant, monkeypatch):
    """An order that still waits is asked for once a bar, so a broker that refuses at first cannot leave it to fill."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 BuyLimit 10000 900",))}, strategy=WaitingStrategyAPI)
    mandate, asked = system.mandates[0], []
    mandate.Suspended = "Weak"
    for bar in ("10:00", "10:00", "11:00", "11:00"):
        monkeypatch.setattr(system, "_last_bar_time_", lambda market, bar=bar: bar)
        asked.append([action.ActionID.name for action in system._withdrawn_()[0]])
        system._underway_.clear()
    assert asked == [["CloseBuyLimitOrder"], [], ["CloseBuyLimitOrder"], []]

def test_a_close_the_broker_refuses_is_asked_again_when_its_product_trades(quant, monkeypatch):
    """A position that a reached loss limit cannot close is asked for once at each tick of its own product, whatever the others do, until it closes."""
    asked, send = [], BacktestingAPI.send_action
    def refusing(engine, action) -> None:
        """Refuse the first four closes of the second product, as a broker does while its market is closed."""
        if engine._tag_ is not None and action.ActionID is ActionID.CloseBuyPosition:
            asked.append((action.Mandate, NOW[0]._now_()))
            if action.Mandate == "Second" and sum(name == "Second" for name, _ in asked) < 5: return engine._deny_(action, "MarketClosed")
        send(engine, action)
    NOW = []
    monkeypatch.setattr(BacktestingAPI, "send_action", refusing)
    monkeypatch.setattr(BacktestingAPI, "_wire_", lambda system, engine, wire=BacktestingAPI._wire_: (NOW.append(system), wire(system, engine)))
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 Buy 200000",)), "Second": ("USDJPY", "H1", ("2 Buy 1000",))}, limits={"TotalLoss": [0.2, "Close"]})
    first, second = ([moment for name, moment in asked if name == each] for each in ("First", "Second"))
    stamps = system._executors_[1]._dataset_.Ticks.Stamps
    assert _volumes_(system) == [[], []] and len(first) == 1 and len(second) == 5 and second[0] == first[0]
    later = [datetime_to_epoch(moment) for moment in second[1:]]
    assert later == stamps[np.searchsorted(stamps, datetime_to_epoch(second[0]), side="right"):][:4].tolist()

def test_an_order_let_through_with_the_suspension_does_not_wait(quant):
    """An order the portfolio approved in the very answer that suspends its mandate leaves, and is taken back as soon as it waits."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 BuyLimit 10000 900", "5 Buy 1000"))}, portfolio={"Portfolio": ["Shutting"]}, strategy=WaitingStrategyAPI)
    assert _volumes_(system) == [[]] and len(_cancelled_()) == 1 and NOTES[-1] == "Suspended · Once"

@pytest.mark.parametrize("scope", ["limits", "own"])
@pytest.mark.parametrize("limit, bar", [("TotalLoss", 0.2), ("DailyLoss", 0.2)])
def test_a_reached_loss_leaves_no_entry_waiting(quant, scope, limit, bar):
    """A loss limit takes back the entries it holds for at the tick it is reached, as one that also closes does, and keeps the position; a mandate's own touches only that mandate."""
    steps = ("2 Buy 200000", "2 SellStop 9000 900", "3 BuyLimit 8000 900")
    mandates = {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", ("2 BuyLimit 7000 900",))}
    seen = {}
    for closes in (False, True):
        NOTES.clear()
        limits = {limit: [bar, "Close"] if closes else bar}
        system = _run_(quant, mandates, strategy=WaitingStrategyAPI, **{scope: limits if scope == "limits" else [limits, {}]})
        seen[closes] = _cancelled_(), _volumes_(system)
    (kept, held), (closed, left) = seen[False], seen[True]
    assert kept == closed and len(kept) == (3 if scope == "limits" else 2) and kept[0][2].minute != 0
    waiting = [] if scope == "limits" else [7_000.0]
    assert held == [[200_000.0], waiting] and left == [[], waiting]

def test_a_restart_finds_weights_and_suspensions(quant):
    """A run whose strategies start again from the saved state after every cycle weighs and refuses as one that never stops."""
    steps = tuple(f"{bar} {side} 10000 Stop 40 Target 40" for bar, side in zip(range(2, 60, 3), ("Buy", "Sell") * 10))
    mandates, results = {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", steps)}, []
    for revival in (0, 1):
        NOTES.clear()
        results.append((_dealt_(_run_(quant, mandates, [0.5, 1.0], {"Portfolio": ["Steering"], "Plan": ["9 First 2", "20 Second Suspend Weak", "50 Second Resume"]}, revival=revival)), list(NOTES)))
    assert results[0] == results[1] and {5_000.0, 10_000.0, 20_000.0, "Suspended · Weak"} <= set(results[0][1])

def test_a_saved_weight_gives_way_to_a_new_one_in_the_file(quant):
    """What the portfolio made of a weight holds across a restart until a person writes another weight in the file."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ())}, 0.5, {"Portfolio": ["Steering"], "Plan": ["4 First 0.75", "6 First Suspend Weak"]})
    mandate, state = system.mandates[0], system._saved_state_()
    for given, weight in ((0.5, 0.75), (2.0, 2.0)):
        system._mandate_weights_, mandate.Weight, mandate.Suspended = (given,), given, None
        system.restore(state, book=False)
        assert (mandate.Weight, mandate.Suspended) == (weight, "Weak")
    del state["Mandates"][0]["Weight"], state["Mandates"][0]["Suspended"]
    mandate.Weight, mandate.Suspended = 2.0, None
    system.restore(state, book=False)
    assert (mandate.Weight, mandate.Suspended) == (2.0, None)

def test_a_state_saved_before_mandates_had_names_goes_back_by_product(quant):
    """An earlier snapshot knows a mandate by its product and lacks its limits, its balance and what the portfolio remembers, which then stay as they are."""
    mandates = {"EURUSD": ("EURUSD", "H1", ("2 Buy 1000",)), "USDJPY": ("USDJPY", "H1", ("2 Sell 2000",))}
    system = _run_(quant, mandates, [0.5, 2.0], {"Portfolio": ["Steering"], "Plan": ["4 USDJPY Suspend Weak"]})
    state = system._saved_state_()
    for key in ("PortfolioMemory", "PortfolioBars"): del state[key]
    for record in state["Mandates"]:
        for key in ("Mandate", "Limits", "Balance"): del record[key]
    state["Mandates"].reverse()
    for mandate in system.mandates: mandate.Suspended = None
    system.restore(state, book=False)
    assert [(mandate.Name, mandate.Weight, mandate.Suspended) for mandate in system.mandates] == [("EURUSD", 0.5, None), ("USDJPY", 2.0, "Weak")] and system.portfolio._bars_ > 4

def test_only_a_portfolio_that_remembers_something_shows_in_the_fingerprint(quant):
    """The fingerprint of a run with the plain portfolio stays what it was, so the snapshots of the runs that are up today still fit."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ())}, portfolio={"Portfolio": ["Steering"], "Plan": []})
    layout, portfolio = system.layout(), system.portfolio
    portfolio.memory = dict
    assert system.layout() != layout
    portfolio.memory = lambda: {"Bars": 1, "Peak": 2.0}
    assert system.layout() != layout

@pytest.mark.parametrize("saved, present, told", [
    ({"EURUSD": "EURUSD"}, {"Fast": "EURUSD"}, "Mandates EURUSD saved · Fast on EURUSD now"),
    ({"Fast": "EURUSD", "Slow": "EURUSD"}, {"Fast": "EURUSD", "Slow": "USDJPY"}, "Mandates Fast on EURUSD · Slow on EURUSD saved · Fast on EURUSD · Slow on USDJPY now"),
    ({"Fast": "EURUSD", "Slow": "EURUSD"}, {"Fast": "EURUSD"}, "Mandates Fast on EURUSD · Slow on EURUSD saved · Fast on EURUSD now"),
    ({"Fast": "EURUSD"}, {"Fast": "EURUSD", "Slow": "EURUSD"}, "Mandates Fast on EURUSD saved · Fast on EURUSD · Slow on EURUSD now")
])
def test_a_saved_state_goes_back_to_the_mandates_it_came_from(saved, present, told):
    """A deployment with a mandate more, less, under another name or on another product has no state for it, so it halts and says so."""
    engine = object.__new__(RealtimeAPI)
    engine._latest_, engine._saved_, engine._recovering_ = {"Layout": "Same"}, {"Mandates": [{"Mandate": name, "Ticker": ticker} for name, ticker in saved.items()]}, True
    engine.account = None
    engine.layout, engine.mandates = lambda: "Same", [SimpleNamespace(Name=name, Ticker=ticker) for name, ticker in present.items()]
    def halt(reason: str) -> None:
        """Stop as the engine would."""
        raise RuntimeError(reason)
    engine._halt_ = halt
    with pytest.raises(RuntimeError) as error: engine._recover_()
    assert str(error.value) == told

def test_the_portfolio_cannot_lift_what_a_person_suspended():
    """A person's suspension stands beside the portfolio's: a mandate opens again once both are lifted, and only the person lifts the first."""
    mandate = MandateAPI(*[None] * 10)
    engine = SimpleNamespace(mandates=[mandate], _log_=LoggingAPI(), _steered_=lambda action: mandate)
    RealtimeAPI._suspend_(engine, SuspendActionAPI(Mandate="First", Reason="Weak"))
    assert mandate.Halt == "Weak"
    mandate.Stopped = True
    assert mandate.Halt == "By a Person"
    RealtimeAPI._readmit_(engine, ResumeActionAPI(Mandate="First"))
    assert mandate.Suspended is None and mandate.Halt == "By a Person"
    mandate.Stopped = False
    assert mandate.Halt is None

def _pressed_(names: str, *mandates: str) -> SimpleNamespace:
    """Return what a live run reads a person's buttons with: the task's arguments and the mandates of the run.

    Args:
        names: The value of `--suspended`.
        *mandates: The names of the mandates.
    """
    engine = SimpleNamespace(mandates=[SimpleNamespace(Name=name, Stopped=False, Suspended=None) for name in mandates], _halting_=False, _paused_=False, _checked_=0.0, _db_=None, _deployment_="Task", Warned=[])
    engine._log_ = SimpleNamespace(info=lambda text: None, warning=lambda text: engine.Warned.append(text()))
    engine._pause_ = lambda asked: RealtimeAPI._pause_(engine, asked)
    engine.Settings = SimpleNamespace(paused=False, suspended=names)
    return engine

def test_a_live_run_reads_the_suspensions_again(monkeypatch):
    """Pressed while the run goes, the button counts at the next look and so does its release; a name the run does not have is told and leaves the others as asked."""
    engine = _pressed_("Second", "First", "Second")
    monkeypatch.setattr(Realtime.DeploymentAPI, "load", classmethod(lambda cls, db, uid: ({}, engine.Settings)))
    RealtimeAPI._refresh_(engine)
    assert [mandate.Stopped for mandate in engine.mandates] == [False, True] and engine._halting_ and not engine.Warned
    engine.Settings.suspended = None
    RealtimeAPI._refresh_(engine)
    assert engine.mandates[1].Stopped, "It looks at most every ten seconds"
    engine._checked_ = 0.0
    RealtimeAPI._refresh_(engine)
    assert [mandate.Stopped for mandate in engine.mandates] == [False, False]
    engine.Settings.suspended, engine._checked_ = "First, Thrid", 0.0
    RealtimeAPI._refresh_(engine)
    assert [mandate.Stopped for mandate in engine.mandates] == [True, False] and engine.Warned == ["Deployment Refresh: Failed · Mandate Thrid: Refused · Not in the run · First · Second"]

def test_a_mandate_cannot_suspend(quant):
    """Only the portfolio suspends and resumes, and it names one of the run's mandates."""
    with pytest.raises(ValueError, match="Suspend First: Refused · Only the portfolio steers a mandate"): _run_(quant, {"First": ("EURUSD", "H1", ("3 Suspend First",))}, strategy=WaitingStrategyAPI)
    with pytest.raises(ValueError, match="Action Routing: Refused · Third is not one of the run's mandates"):
        _run_(quant, {"First": ("EURUSD", "H1", ()), "Second": ("USDJPY", "H1", ())}, portfolio={"Portfolio": ["Steering"], "Plan": ["3 Third Suspend"]})