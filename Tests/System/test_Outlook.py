"""Tests that an order is judged after what was let through before it in the same instant: by the caps, the weights, a suspension, the limits and the volume it would close."""
from random import Random

import pytest

from Library.Protocol.Action import ActionID, SuspendActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio.Exposure import ExposureAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Outlook import OutlookAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Message import NOTES
from Tests.System.test_Portfolio import PassingAPI, quant
from Tests.System.test_Record import AddingStrategyAPI, NettingStrategyAPI
from Tests.System.test_Weight import SteeringAPI, _volumes_

class StoppingAPI(PassingAPI):
    """A portfolio that suspends whoever sends it the message `Stop`."""

    def portfolio_management(self):
        """Build the reviewing machine and wire the messages."""
        machine = super().portfolio_management()
        machine._states_["Watching"].on(event=UpdateID.Message, trigger=lambda update: update.Subject == "Stop", action=lambda update: [SuspendActionAPI(Mandate=update.From, Reason="Asked")])
        return machine

@pytest.fixture(autouse=True)
def steering(monkeypatch) -> None:
    """Make the portfolios of these tests known by name and empty the notes."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, SteeringAPI, StoppingAPI, ExposureAPI))
    NOTES.clear()

def _run_(quant: dict, mandates: dict, portfolio: dict = MISSING, mode: str = "Native", kind: str = "Hedged", weights=MISSING, limits: dict = None, strategy: type = NettingStrategyAPI) -> BacktestingAPI:
    """Run scripts that also answer over the first week of 2023, on an account in dollars.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, steps, replies)` of each mandate, by its name.
        portfolio: The settings of the portfolio, without one when missing.
        mode: The position mode.
        kind: The account's kind.
        weights: The weight each starts with; one when missing.
        limits: The hard limits of the account.
        strategy: The strategy of every mandate.

    Returns:
        The finished engine.
    """
    pick = lambda values: values[0] if len(mandates) == 1 else values
    parameters = [Parameter({"SignalManagement": {"Script": list(steps), "Replies": list(replies)}, "PortfolioManagement": {"PositionMode": [mode]}}, "Mandate.yml") for _, steps, replies in mandates.values()]
    system = BacktestingAPI(strategy=strategy, security=pick([quant[ticker] for ticker, *_ in mandates.values()]), timeframe=pick([TimeframeAPI(UID="H1") for _ in mandates]), resolution=MISSING,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, kind), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=pick(parameters), weights=weights, limits=limits,
                            portfolio=MISSING if portfolio is MISSING else Parameter({name: value if isinstance(value, list) else [value] for name, value in portfolio.items()}, "Portfolio.yml"))
    with system: system.run()
    return system

# Each holds one position of 10,000 and not two: about 0.35% of the balance as margin, which is also the risk of a position without a stop
CAPS = [{"MaxPositions": 1}, {"MaxCurrencyRisk": 0.5}, {"MaxNetCurrencyRisk": 0.5}, {"MaxMarginUsage": 0.5}]

@pytest.mark.parametrize("cap", CAPS, ids=lambda cap: next(iter(cap)))
def test_a_cap_counts_what_was_let_through_before_the_answer(quant, cap):
    """A strategy that orders again as soon as it hears that its order goes is refused once the cap is full, in the same instant."""
    system = _run_(quant, {"First": ("EURUSD", ("5 Buy 10000",), ("Approved Buy 10000",))}, {"Portfolio": ["Exposure"], **cap}, limits={"RoundsPerInstant": 6})
    assert _volumes_(system) == [[10_000.0]] and [note[1] for note in NOTES] == ["Approved", "Denied"] and next(iter(cap)) in NOTES[1][2]

@pytest.mark.parametrize("cap", [{"MaxPositions": 1}, {"MaxNetCurrencyRisk": 0.5}], ids=lambda cap: next(iter(cap)))
def test_a_cap_counts_what_another_mandate_was_let_through(quant, cap):
    """An order given in answer to the message of a mandate that has just ordered finds that order already counted."""
    system = _run_(quant, {"First": ("EURUSD", ("5 Buy 10000", "5 Say Second Go"), ()), "Second": ("GBPUSD", (), ("Go Buy 10000",))}, {"Portfolio": ["Exposure"], **cap})
    assert _volumes_(system) == [[10_000.0], []]

def test_a_waiting_order_that_filled_keeps_its_stop_until_its_position_is_told(quant):
    """What is ordered on hearing the fill meets the risk that order brought, 0.01% with its stop of ten pips, and not that of a position without one."""
    system = _run_(quant, {"First": ("EURUSD", ("2 BuyLimit 10000 1 Stop 10",), ())}, {"Portfolio": ["Exposure"], "MaxCurrencyRisk": 0.2}, strategy=AddingStrategyAPI)
    assert [note[1:] for note in NOTES] == [("Approved", None)] * 2 and {position.Volume for position in system.mandates[0].Book.BuyPositions} <= {10_000.0, 3_000.0}

def test_a_close_let_through_gives_its_place_back_at_once(quant):
    """A strategy that turns around under a cap of one position opens the other side as soon as it hears that its close goes."""
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 10000", "5 Close P1", "5 Say Second Go"), ("Turn Sell 10000",)), "Second": ("GBPUSD", (), ("Go Say First Turn",))}, {"Portfolio": ["Exposure"], "MaxPositions": 1})
    [mandate, _] = system.mandates
    assert [position.Volume for position in mandate.Book.SellPositions] == [10_000.0] and not mandate.Book.BuyPositions

@pytest.mark.parametrize("steps", [("5 Close P1", "5 Sell 10000"), ("5 Sell 10000", "5 Sell 10000"), ("5 Sell 6000", "5 Sell 6000")], ids=["close and sell", "sell twice", "sell past it"])
def test_a_suspended_mandate_does_not_turn_a_netted_position_in_two_orders(quant, steps):
    """Two orders that each only close the position would open the other side together, so the second is refused."""
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 10000", *steps), ())}, {"Portfolio": ["Steering"], "Plan": ["4 First Suspend"]}, kind="Netted")
    assert _volumes_(system) == [[4_000.0] if "6000" in steps[0] else []] and [note for note in NOTES if note[1] == "Denied"] == [("First", "Denied", "Suspended")]

@pytest.mark.parametrize("kind", ["Hedged", "Netted"])
def test_what_opens_after_a_close_of_the_same_instant_is_weighed(quant, kind):
    """A close and an opposite order are weighed alike on both kinds of account: the close whole and the order by the weight."""
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 20000", "5 Close P1", "5 Sell 10000"), ())}, kind=kind, weights=0.5)
    assert [position.Volume for position in system.mandates[0].Book.SellPositions] == [5_000.0] and not system.mandates[0].Book.BuyPositions

def test_a_reached_loss_does_not_let_a_netted_position_turn_in_two_orders(quant):
    """Once the loss is reached a close goes, and the order after it, which has nothing left to close, does not."""
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 200000", "40 Close P1", "40 Sell 200000"), ())}, kind="Netted", limits={"TotalLoss": 0.2})
    assert _volumes_(system) == [[]] and [note for note in NOTES if note[1] == "Denied"] == [("First", "Denied", "Total Loss 0.2% reached")]

@pytest.mark.parametrize("portfolio, limits", [(MISSING, None), (MISSING, {"Positions": 9}), ({"Portfolio": ["Passing"]}, None), ({"Portfolio": ["Steering"], "Plan": ["7 First Suspend"]}, None)], ids=["alone", "limited", "overseen", "suspended"])
@pytest.mark.parametrize("answered", [False, True], ids=["together", "in answer"])
def test_two_net_orders_of_one_instant_close_two_volumes(quant, portfolio, limits, answered):
    """The second closes what the first left, whether both come together or one answers a message, with or without somebody to judge them.

    The portfolio counts the bars of both mandates, so its seventh is the fourth of the first.
    """
    steps = ("5 Net Sell 4000", "5 Say Second Go") if answered else ("5 Net Sell 4000", "5 Net Sell 4000")
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 10000", *steps), ("More Net Sell 4000",)), "Second": ("GBPUSD", (), ("Go Say First More",))}, portfolio, "Hybrid", limits=limits)
    assert _volumes_(system) == [[2_000.0], []]

def test_an_order_a_strategy_cancels_is_not_cancelled_again_by_its_suspension(quant, monkeypatch):
    """A cancellation already let through in the instant is enough."""
    sent, send = [], BacktestingAPI.send_action
    monkeypatch.setattr(BacktestingAPI, "send_action", lambda self, action: (sent.append(action.ActionID) if self._executors_ or not self.portfolio else None, send(self, action))[1])
    system = _run_(quant, {"First": ("EURUSD", ("2 BuyLimit 10000 900", "5 Cancel O1", "5 Say Portfolio Stop"), ()), "Second": ("GBPUSD", (), ())}, {"Portfolio": ["Stopping"]})
    assert _volumes_(system) == [[], []] and system.mandates[0].Suspended == "Asked" and sent.count(ActionID.CloseBuyLimitOrder) == 1

def _held_(book) -> tuple:
    """Return what a book or an outlook holds and has waiting: each volume with its stop, zero for none, longs apart from shorts.

    Args:
        book: The book or the outlook.
    """
    return tuple(sorted((round(item.Volume, 6), 0.0 if item.StopLossPrice is None else round(item.StopLossPrice.Price, 5)) for item in items) for items in (book.BuyPositions, book.SellPositions, book.BuyOrders, book.SellOrders))

@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("kind, mode", [("Hedged", "Native"), ("Hedged", "Hybrid"), ("Netted", "Native")], ids=["hedged", "hybrid", "netted"])
def test_the_outlook_is_what_the_book_becomes(quant, monkeypatch, kind, mode, seed):
    """Whatever a strategy orders in one instant, the outlook worked out before it leaves is what the book holds once the broker has answered."""
    source, steps, expected, compared = Random(seed), [], [], []
    for bar in range(2, 70, 3):
        for _ in range(source.randint(1, 4)):
            number, volume = source.randint(1, 8), 1000 * source.randint(1, 20)
            steps.append(f"{bar} " + source.choice((f"Buy {volume}", f"Sell {volume}", f"{'Net ' if mode == 'Hybrid' else ''}{source.choice(('Buy', 'Sell'))} {volume}", f"Close P{number}", f"Increase P{number} {volume}",
                                                    f"Decrease P{number} {volume}", f"Resize P{number} {volume}", f"StopLoss P{number} 900", f"BuyLimit {volume} 900", f"SellStop {volume} 900", f"Cancel O{number}", f"Volume O{number} {volume}")))
    decide = BacktestingAPI._decide_
    def compare(system, engine, actions):
        """Compare the book with the outlook of the bar before, then work the next one out."""
        closed, leaving = system._event_ is UpdateID.BarClosed, decide(system, engine, actions)
        if closed and expected:
            assert _held_(system.mandates[0].Book) == expected.pop()
            compared.append(leaving)
        if closed and leaving: expected.append(_held_(OutlookAPI(system.mandates[0], [action for action in leaving if system._trading_(action)])))
        return leaving
    monkeypatch.setattr(BacktestingAPI, "_decide_", compare)
    _run_(quant, {"First": ("EURUSD", tuple(steps), ())}, mode=mode, kind=kind)
    assert len(compared) > 15

def test_an_outlook_leaves_the_book_as_it_is(quant):
    """What changes in an outlook is a copy: the positions, their volumes and their stops stay what they were in the book."""
    from Library.Protocol.Action import CloseSellPositionActionAPI, ModifyBuyPositionStopLossActionAPI, ModifyBuyPositionVolumeActionAPI
    system = _run_(quant, {"First": ("EURUSD", ("2 Buy 10000 Stop 900", "3 Sell 5000"), ())})
    mandate = system.mandates[0]
    [long], [short], before = mandate.Book.BuyPositions, mandate.Book.SellPositions, _held_(mandate.Book)
    outlook = OutlookAPI(mandate)
    assert outlook.BuyPositions == [long] and outlook.position(long.UID) is long and outlook.Balance == mandate.Book.Balance
    for action in (ModifyBuyPositionVolumeActionAPI(PositionID=long.UID, Volume=7000.0), ModifyBuyPositionStopLossActionAPI(PositionID=long.UID, StopLoss=1.0), CloseSellPositionActionAPI(PositionID=short.UID)): outlook.add(action)
    assert _held_(outlook) == ([(7_000.0, 1.0)], [], [], []) and outlook.position(short.UID) is None and _held_(mandate.Book) == before