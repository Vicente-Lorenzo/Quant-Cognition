"""Tests for the answers of the portfolio and of the hard limits: every order is judged when its own bar closes and its strategy is told in the same instant."""
from datetime import datetime

import pytest

from Library.Protocol.Action import ActionID, OpenBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import ExposureAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Portfolio import PassingAPI, _dealt_, quant

class AnsweringAPI(ScriptStrategyAPI):
    """A script that notes what it is told of its orders and answers with the steps of its setting `Replies`, each `<event> <step>` once."""

    Told: list = []

    def _note_(self, event: UpdateID, update) -> list:
        """Note an event and answer it.

        Args:
            event: The event.
            update: Its update.
        """
        self.Told.append((update.Book, event.name, getattr(update, "Action", None), getattr(update, "Reason", None)))
        replies = self.__dict__.setdefault("_replies_", [str(step).split() for step in (self.SignalManagement["Replies"] or [])])
        place = next((place for place, words in enumerate(replies) if words[0] == event.name), None)
        return [] if place is None else self._act_(update, replies.pop(place)[1:])

    def signal_management(self):
        """Build the script's machine and wire the answers and the fills."""
        machine = super().signal_management()
        for event in (UpdateID.Approved, UpdateID.Denied): machine._states_["Running"].on(event=event, action=lambda update, event=event: self._note_(event, update))
        return machine

    def _remember_position_(self, update) -> list:
        """Remember an opened position and note it.

        Args:
            update: The opened position.
        """
        super()._remember_position_(update)
        return self._note_(UpdateID[f"Opened{update.Position.Direction.name}Position"], update)

class SmallAPI(PassingAPI):
    """A portfolio that refuses every opening above its setting `Most` and says why."""

    def _weigh_(self, update) -> list:
        """Lets the small openings and everything else through.

        Args:
            update: The proposals.
        """
        for proposal in update.Proposals:
            if self._opening_(proposal.Action) and proposal.Action.Volume > self._setting_("Most", 10_000.0): proposal.Reason = "Too Large"
        return [proposal.Action for proposal in update.Proposals if proposal.Reason is None]

@pytest.fixture(autouse=True)
def answering(monkeypatch) -> None:
    """Make the portfolios of these tests known by name and empty what the strategies noted."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, SmallAPI, ExposureAPI))
    AnsweringAPI.Told = []

def _run_(quant: dict, mandates: dict, portfolio: str = "", limits: dict = MISSING, **sections) -> BacktestingAPI:
    """Run answering scripts over the first week of 2023, on an account in dollars.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, timeframe, steps, replies)` of each mandate, by its name.
        portfolio: The portfolio's name, none when empty.
        limits: The hard limits of the account.
        **sections: What the portfolio is given beside its name.

    Returns:
        The finished engine.
    """
    pick = lambda values: values[0] if len(mandates) == 1 else values
    parameters = [Parameter({"SignalManagement": {"Script": list(steps), "Replies": list(replies)}, "PortfolioManagement": {"PositionMode": ["Native"]}}, "Mandate.yml") for _, _, steps, replies in mandates.values()]
    system = BacktestingAPI(strategy=AnsweringAPI, security=pick([quant[ticker] for ticker, *_ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, *_ in mandates.values()]), resolution=MISSING,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, "Hedged"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=pick(parameters), limits=limits or None, portfolio=Parameter({"Portfolio": [portfolio], **sections}, "Portfolio.yml") if portfolio else MISSING)
    with system: system.run()
    return system

def _told_(system: BacktestingAPI, name: str) -> list:
    """Return the events a mandate was told of its orders, each with the volume of the order and the reason.

    Args:
        system: The engine.
        name: The mandate.
    """
    book = next(mandate.Book for mandate in system.mandates if mandate.Name == name)
    return [(event, getattr(action, "Volume", None), reason) for owner, event, action, reason in AnsweringAPI.Told if owner is book]

def test_an_order_is_judged_when_its_own_bar_closes(quant):
    """A portfolio that lets everything through changes no trade, since no order waits for the other products to close the same bar."""
    steps = tuple(f"{hour} {'Buy' if hour % 3 else 'Sell'} 10000 Stop 15 Target 25" for hour in range(2, 90, 4)), ()
    mandates = {"First": ("EURUSD", "H1", *steps), "Second": ("USDJPY", "H1", *steps), "Third": ("GBPUSD", "M30", *steps)}
    free, reviewed = (_dealt_(_run_(quant, mandates, portfolio)) for portfolio in ("", "Passing"))
    assert free == reviewed and all(len(deals) > 10 for deals in free)

@pytest.mark.parametrize("names", [("First",), ("First", "Second")], ids=["alone", "several"])
def test_the_refusal_of_a_portfolio_is_told_with_its_reason(quant, names):
    """The strategy hears which order was refused and why, and what it orders instead leaves in the same instant, at the price the first one would have had."""
    mandates = {name: (ticker, "H1", ("5 Buy 50000",), ("Denied Buy 5000",)) for name, ticker in zip(names, ("EURUSD", "USDJPY"))}
    small, free = _run_(quant, mandates, "Small"), _run_(quant, {name: (ticker, "H1", ("5 Buy 5000",), ()) for name, (ticker, *_) in mandates.items()})
    for name in names: assert _told_(small, name) == [("Denied", 50_000.0, "Too Large"), ("Approved", 5_000.0, None), ("OpenedBuyPosition", None, None)]
    held = [[[(position.EntryTimestamp.DateTime, position.EntryPrice.Price, position.Volume) for position in mandate.Book.BuyPositions] for mandate in system.mandates] for system in (small, free)]
    assert held[0] == held[1] and all(len(each) == 1 for each in held[0])

@pytest.mark.parametrize("portfolio", ["", "Passing"], ids=["alone", "reviewed"])
def test_an_approval_is_told_before_the_fill(quant, portfolio):
    """An order that is let through is told so at once, with the order itself, whether or not there is a portfolio, and its fill follows as before."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 10000", "9 Sell 20000"), ("Approved Buy 1000",))}, portfolio)
    assert _told_(system, "First") == [("Approved", 10_000.0, None), ("Approved", 1_000.0, None), ("OpenedBuyPosition", None, None), ("OpenedBuyPosition", None, None), ("Approved", 20_000.0, None), ("OpenedSellPosition", None, None)]
    entries = [position.EntryTimestamp.DateTime for position in system.mandates[0].Book.BuyPositions]
    assert len(entries) == 2 and entries[0] == entries[1]

def test_an_order_the_limits_refuse_is_told_once(quant):
    """An order the portfolio lets through and a hard limit refuses is told as refused, never as approved."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 9000", "5 Buy 8000"), ())}, "Small", limits={"Volume": 8_500.0})
    assert _told_(system, "First") == [("Denied", 9_000.0, "Volume 9000 above 8500"), ("Approved", 8_000.0, None), ("OpenedBuyPosition", None, None)]

def test_the_same_order_sent_again_is_not_told_twice(quant):
    """Sending the very order whose refusal is being answered changes nothing, so it is logged and the exchange ends."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 50000",), ("Denied Buy 50000", "Denied Buy 50000"))}, "Small")
    assert _told_(system, "First") == [("Denied", 50_000.0, "Too Large")]

def test_an_order_judged_by_the_exposure_portfolio_is_told_the_limit_it_would_pass(quant):
    """The ready-made portfolio says which of its settings an order would break."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 10000", "7 Buy 10000"), ())}, "Exposure", MaxPositions=[1])
    assert [each for each in _told_(system, "First") if each[0] != "OpenedBuyPosition"] == [("Approved", 10_000.0, None), ("Denied", 10_000.0, "MaxPositions 1")]