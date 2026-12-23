"""Tests for the messages strategies and the portfolio send each other: they arrive in the same instant, reach whom they name, change no rule for an order, and end when the file caps the rounds."""
import csv

from random import Random

import pytest

from Library.Protocol.Action import MessageActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Portfolio import PassingAPI, _dealt_, quant

NOTES = []

def _said_(words: list) -> list:
    """Build the message of a step `Say <to> <subject> [value]`, to everyone when `to` is `Everyone`.

    Args:
        words: The step's words after its verb.
    """
    return [MessageActionAPI(To=None if words[0] == "Everyone" else words[0], Subject=words[1], Value=float(words[2]) if len(words) > 2 else None)]

def _listener_(update) -> str:
    """Return the name of the mandate an update is for.

    Args:
        update: The update.
    """
    return next(name for name, each in update.Portfolio.Mandates.items() if each.Book is update.Book)

class TalkingStrategyAPI(ScriptStrategyAPI):
    """A script that also talks, and takes a step of its setting `Replies`, each `<event or subject> <step>`, every time it hears that."""

    def _act_(self, update, words: list) -> list:
        """Send a message, or take the script's own step.

        Args:
            update: What it answers.
            words: The step's words.
        """
        return _said_(words[1:]) if words[0] == "Say" else super()._act_(update, words)

    def _answer_(self, heard: str, update) -> list:
        """Take every step that answers what was heard.

        Args:
            heard: The event or the subject.
            update: Its update.
        """
        steps = [str(step).split() for step in (self.SignalManagement["Replies"] or [])]
        return [action for words in steps if words[0] == heard for action in self._act_(update, words[1:])]

    def _hear_(self, update) -> list:
        """Note a message and answer it.

        Args:
            update: The message.
        """
        NOTES.append((_listener_(update), update.From, update.To, update.Subject, update.Value))
        return self._answer_(update.Subject, update)

    def _judged_(self, event: UpdateID, update) -> list:
        """Note what became of an order and answer it.

        Args:
            event: `Approved` or `Denied`.
            update: Its update.
        """
        NOTES.append((_listener_(update), event.name, getattr(update, "Reason", None)))
        return self._answer_(event.name, update)

    def signal_management(self):
        """Build the script's machine and wire the messages and the answers."""
        machine = super().signal_management()
        running = machine._states_["Running"]
        running.on(event=UpdateID.Message, action=self._hear_)
        for event in (UpdateID.Approved, UpdateID.Denied): running.on(event=event, action=lambda update, event=event: self._judged_(event, update))
        return machine

class HearingAPI(PassingAPI):
    """A portfolio that notes every message and answers those of its setting `Subject` with a message to everyone."""

    def _hear_(self, update) -> list:
        """Note a message and answer it.

        Args:
            update: The message.
        """
        NOTES.append(("Portfolio", update.From, update.To, update.Subject, update.Value))
        return _said_(["Everyone", "Noted"]) if update.Subject == self._setting_("Subject", None) else []

    def portfolio_management(self):
        """Build the reviewing machine and wire the messages."""
        machine = super().portfolio_management()
        next(state for name, state in machine._states_.items() if name not in ("Initialization", "Termination")).on(event=UpdateID.Message, action=self._hear_)
        return machine

class KeepingAPI(PassingAPI):
    """A portfolio that lets nothing be closed."""

    def _weigh_(self, update) -> list:
        """Let through whatever is not a close.

        Args:
            update: The proposals.
        """
        return [proposal.Action for proposal in update.Proposals if not proposal.Action.ActionID.name.startswith("Close")]

@pytest.fixture(autouse=True)
def talking(monkeypatch) -> None:
    """Make the portfolio of these tests known by name and empty the notes."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (HearingAPI, KeepingAPI))
    NOTES.clear()

def _run_(quant: dict, mandates: dict, portfolio: dict = MISSING, limits: dict = MISSING, export: str = MISSING) -> BacktestingAPI:
    """Run talking scripts over the first week of 2023, on an account in dollars.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, timeframe, steps, replies)` of each mandate, by its name.
        portfolio: The settings of the portfolio, without one when missing.
        limits: The hard limits of the account.
        export: Where to write the run, nowhere when missing.

    Returns:
        The finished engine.
    """
    pick = lambda values: values[0] if len(mandates) == 1 else values
    parameters = [Parameter({"SignalManagement": {"Script": list(steps), "Replies": list(replies)}, "PortfolioManagement": {"PositionMode": ["Native"]}}, "Mandate.yml") for *_, steps, replies in mandates.values()]
    system = BacktestingAPI(strategy=TalkingStrategyAPI, security=pick([quant[ticker] for ticker, *_ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, *_ in mandates.values()]), resolution=MISSING,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, "Hedged"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=export or False, parameters=pick(parameters), limits=limits or None, portfolio=MISSING if portfolio is MISSING else Parameter({"Portfolio": ["Hearing"], **portfolio}, "Portfolio.yml"))
    with system: system.run()
    return system

def _heard_() -> list:
    """Return the notes that are messages."""
    return [note for note in NOTES if len(note) == 5]

def test_a_message_arrives_in_the_same_instant(quant):
    """What a mandate orders on a message leaves with the order its sender gave beside it, so both fill at the sender's bar and not at the listener's next one."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("21 Buy 10000", "21 Say Second Go 0.5"), ()), "Second": ("USDJPY", "H4", (), ("Go Sell 10000",))})
    assert _heard_() == [("Second", "First", "Second", "Go", 0.5)]
    (sent,), (answered,) = system.mandates[0].Book.BuyPositions, system.mandates[1].Book.SellPositions
    assert abs((sent.EntryTimestamp.DateTime - answered.EntryTimestamp.DateTime).total_seconds()) < 60.0

@pytest.mark.parametrize("to, listeners", [("Second", ["Second"]), ("Talking", ["Second", "Third"]), ("Everyone", ["Second", "Third"]), ("First", []), ("Portfolio", [])])
@pytest.mark.parametrize("portfolio", [MISSING, {}], ids=["alone", "overseen"])
def test_a_message_reaches_whom_it_names(quant, to, listeners, portfolio):
    """A message goes to a mandate, to every mandate of a strategy, to everyone or to the portfolio, never back to its sender, and the portfolio hears each one once."""
    _run_(quant, {"First": ("EURUSD", "H1", (f"5 Say {to} Hello",), ()), "Second": ("USDJPY", "H1", (), ()), "Third": ("GBPUSD", "M30", (), ())}, portfolio)
    named = None if to == "Everyone" else to
    assert _heard_() == [(name, "First", named, "Hello", None) for name in listeners + ([] if portfolio is MISSING else ["Portfolio"])]

def test_the_portfolio_answers_like_anyone(quant):
    """What the portfolio says comes from `Portfolio` and reaches the mandates, not the portfolio itself."""
    _run_(quant, {"First": ("EURUSD", "H1", ("5 Say Portfolio Help 2",), ()), "Second": ("USDJPY", "H1", (), ())}, {"Subject": ["Help"]})
    assert _heard_() == [("Portfolio", "First", "Portfolio", "Help", 2.0), ("First", "Portfolio", None, "Noted", None), ("Second", "Portfolio", None, "Noted", None)]

def test_a_receiver_that_is_not_in_the_run_is_refused_by_name(quant):
    """A message to nobody of the run would be lost without a word, so it is refused by name."""
    with pytest.raises(ValueError, match="Message Routing: Refused · Fourth is not in the run · First · Second"):
        _run_(quant, {"First": ("EURUSD", "H1", ("5 Say Fourth Hello",), ()), "Second": ("USDJPY", "H1", (), ())})

def test_a_message_to_a_mandate_that_has_not_begun_is_not_heard(quant):
    """A mandate whose first full bar is still to come has no price to answer with, so a message passes it by."""
    _run_(quant, {"First": ("EURUSD", "M15", ("1 Say Second Early", "60 Say Second Late"), ()), "Second": ("USDJPY", "H4", (), ("Early Buy 1000",))}, {})
    assert [note[0] for note in _heard_() if note[3] == "Early"] == ["Portfolio"] and [note[0] for note in _heard_() if note[3] == "Late"] == ["Second", "Portfolio"]

def test_an_order_in_answer_to_a_message_passes_the_limits(quant):
    """A message is only words: what is ordered because of it is judged like any order."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Say Second Go",), ()), "Second": ("USDJPY", "H1", (), ("Go Buy 9000", "Go Buy 7000"))}, limits={"Volume": 8_000.0})
    assert [note for note in NOTES if note[0] == "Second"] == [("Second", "First", "Second", "Go", None), ("Second", "Denied", "Volume 9000 above 8000"), ("Second", "Approved", None)]
    assert [position.Volume for position in system.mandates[1].Book.BuyPositions] == [7_000.0]

@pytest.mark.parametrize("rounds", [0, 1, 6])
def test_rounds_stop_a_talk_that_never_settles(quant, rounds):
    """Two strategies that always answer each other stop after the rounds the file allows, in every instant again, and the run goes on."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Say Second Ping", "9 Say Second Ping", "12 Buy 1000"), ("Pong Say Second Ping",)), "Second": ("USDJPY", "H1", (), ("Ping Say First Pong",))}, limits={"RoundsPerInstant": rounds})
    once = [("Second", "First", "Second", "Ping", None), ("First", "Second", "First", "Pong", None)] * (rounds + 1)
    assert _heard_() == once[:rounds + 1] * 2 and len(system.mandates[0].Book.BuyPositions) == 1

def test_rounds_stop_a_strategy_that_orders_on_every_approval(quant):
    """The orders past the rounds are refused and told once, while a close still goes; without anybody to stop it such a strategy would order for ever."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 1000",), ("Approved Buy 1000", "Denied Buy 1000"))}, limits={"RoundsPerInstant": 3})
    assert [note[1:] for note in NOTES] == [("Approved", None)] * 4 + [("Denied", "RoundsPerInstant 3 reached")] and len(system.mandates[0].Book.BuyPositions) == 4
    NOTES.clear()
    system = _run_(quant, {"First": ("EURUSD", "H1", ("3 Buy 1000", "5 Buy 2000"), ("Approved Close P1",))}, limits={"RoundsPerInstant": 0})
    assert [position.Volume for position in system.mandates[0].Book.BuyPositions] == [2_000.0]

def test_a_close_refused_past_the_rounds_is_told_once_too(quant, tmp_path):
    """A close still goes past the rounds, so one that the portfolio refuses there is told like the orders the rounds refuse; what answers that is dropped."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 Buy 1000", "3 Buy 1000", "5 Close P1"), ("Denied Close P2", "Denied Buy 2000", "Denied Say Everyone Again"))}, {"Portfolio": ["Keeping"]}, {"RoundsPerInstant": 0}, str(tmp_path))
    past = "RoundsPerInstant 0 reached"
    assert [note[1:] for note in NOTES if len(note) == 3] == [("Approved", None), ("Approved", None), ("Denied", "Portfolio"), ("Denied", past), ("Denied", "Portfolio")] and len(system.mandates[0].Book.BuyPositions) == 2
    [path] = tmp_path.rglob("Decisions.csv")
    with path.open(encoding="utf-8", newline="") as file: rows = [(row["Action"], row["Portfolio"], row["Limits"], row["Reason"]) for row in csv.DictReader(file)]
    # What the first denial was answered with is on record, each with what stopped it
    assert rows[3:6] == [("OpenBuyPosition", "", "Refused", past), ("Message", "", "", past), ("CloseBuyPosition", "Refused", "", "Portfolio")]

@pytest.mark.parametrize("seed", range(4))
def test_runs_that_talk_are_the_same_every_time(quant, seed):
    """Random strategies that order, talk and answer each other under a portfolio give the same messages, answers and trades twice."""
    source, names, tickers = Random(seed), ("First", "Second", "Third"), ("EURUSD", "USDJPY", "GBPUSD")
    def step() -> str:
        """Draw an order or a message."""
        side, volume = source.choice(("Buy", "Sell")), source.randrange(1, 9) * 1000
        return source.choice((f"{side} {volume} Stop 20 Target 20", f"Say {source.choice((*names, 'Everyone', 'Talking', 'Portfolio'))} {source.choice('ABC')} {volume}"))
    mandates = {name: (ticker, source.choice(("H1", "M30", "M15")), tuple(f"{bar} {step()}" for bar in sorted(source.sample(range(2, 90), 30))), tuple(f"{heard} {step()}" for heard in ("A", "B", "Denied", "Approved")))
                for name, ticker in zip(names, tickers)}
    results = []
    for _ in range(2):
        NOTES.clear()
        results.append((_dealt_(_run_(quant, mandates, {"Subject": ["C"]}, {"RoundsPerInstant": 5, "Positions": 12, "Volume": 6_000.0})), list(NOTES)))
    assert results[0] == results[1] and len(results[0][1]) > 100 and {"Denied", "Approved"} <= {note[1] for note in results[0][1]}