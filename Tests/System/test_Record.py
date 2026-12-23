"""Tests for the record of a run's decisions: every order and message once, with who sent it and what the portfolio, the limits and the broker answered."""
import csv

from dataclasses import replace
from random import Random

import pytest

from Library.Strategy.Catalog import CatalogAPI
from Library.System.Record import RecordAPI
from Tests.System.test_Message import TalkingStrategyAPI
from Tests.System.test_Portfolio import PassingAPI, quant
from Tests.System.test_Weight import SteeringAPI, _run_

@pytest.fixture(autouse=True)
def steering(monkeypatch) -> None:
    """Make the portfolios of these tests known by name."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, SteeringAPI))

class NettingStrategyAPI(TalkingStrategyAPI):
    """A script that also closes the other side first: `<bar> Net <step>`."""

    def _act_(self, update, words: list) -> list:
        """Order net, or take the script's own step.

        Args:
            update: What it answers.
            words: The step's words.
        """
        return [replace(action, Net=True) for action in super()._act_(update, words[1:])] if words[0] == "Net" else super()._act_(update, words)

def _recorded_(tmp_path, quant: dict, mandates: dict, *rest, **settings) -> tuple:
    """Run and export, and read the record back.

    Args:
        tmp_path: Where the run writes.
        quant: The securities by ticker.
        mandates: The scripts.
        *rest: The weights and the portfolio's settings.
        **settings: What else the run is given.

    Returns:
        The finished engine and the rows of `Decisions.csv`.
    """
    system = _run_(quant, mandates, *rest, export=str(tmp_path), strategy=NettingStrategyAPI, **settings)
    [path] = tmp_path.rglob("Decisions.csv")
    with path.open(encoding="utf-8", newline="") as file: return system, list(csv.DictReader(file))

def _answers_(rows: list) -> list:
    """Return who asked for what and each answer, without the instant and the number."""
    return [(row["Sender"], row["Action"], row["Asked"], row["Weighted"], row["Portfolio"], row["Limits"], row["Broker"], row["Reason"]) for row in rows]

def test_every_stage_answers_on_record(quant, tmp_path):
    """One row per order: weighed, refused by a suspension, by a limit and by the broker, or carried out, each with its reason."""
    steps = ("2 Buy 10000 Stop 90", "3 Buy 90000", "4 Buy 400000", "5 BuyLimit 8000 900", "7 Sell 6000", "8 Decrease P1 2000", "9 Close P1", "9 Close P9")
    portfolio = {"Portfolio": ["Steering"], "Plan": ["6 First Suspend Too Much Risk"]}
    _, rows = _recorded_(tmp_path, quant, {"First": ("EURUSD", "H1", steps)}, 0.5, portfolio, limits={"Volume": 40_000.0, "Positions": 3})
    assert _answers_(rows)[:3] == [("EURUSD", "OpenBuyPosition", "10000.0", "5000.0", "Approved", "Approved", "Approved", ""),
                                   ("EURUSD", "OpenBuyPosition", "90000.0", "45000.0", "Approved", "Refused", "", "Volume 45000 above 40000"),
                                   ("EURUSD", "OpenBuyPosition", "400000.0", "200000.0", "Approved", "Refused", "", "Volume 200000 above 40000")]
    assert _answers_(rows)[3:] == [("EURUSD", "OpenBuyLimitOrder", "8000.0", "4000.0", "Approved", "Approved", "Approved", ""),
                                   ("Portfolio", "Suspend", "", "", "", "", "", "Too Much Risk"),
                                   ("Portfolio", "CloseBuyLimitOrder", "", "", "", "", "Approved", "Suspended · Too Much Risk"),
                                   ("EURUSD", "OpenSellPosition", "6000.0", "6000.0", "Refused", "", "", "Suspended · Too Much Risk"),
                                   ("EURUSD", "DecreaseBuyPositionVolume", "2000.0", "2000.0", "Approved", "Approved", "Approved", ""),
                                   ("EURUSD", "CloseBuyPosition", "", "", "Approved", "Approved", "Approved", "")]
    assert rows[0]["Details"] == "PositionType Normal · StopLoss 90.0" and rows[0]["Mandate"] == "EURUSD" and rows[0]["Security"] == "EURUSD" and rows[0]["Timestamp"].startswith("2023-01-0")
    assert rows[0]["UID"] == rows[-1]["UID"] != "" and rows[-1]["Details"] == f"PositionID {rows[0]['UID']}"

def test_the_broker_answers_on_record(quant, tmp_path):
    """What the broker refuses says so with its reason, and without a portfolio or a limit nobody else is asked."""
    _, rows = _recorded_(tmp_path, quant, {"First": ("EURUSD", "H1", ("2 Buy 9000000", "3 Buy 1000"))})
    assert _answers_(rows) == [("EURUSD", "OpenBuyPosition", "9000000.0", "9000000.0", "", "", "Refused", "NoMoney"), ("EURUSD", "OpenBuyPosition", "1000.0", "1000.0", "", "", "Approved", "")]

def test_a_net_order_is_one_row(quant, tmp_path):
    """An order that leaves as a close and an open is still one order, whether every part passes or only one."""
    steps = {"First": ("EURUSD", "H1", ("2 Buy 10000", "4 Net Sell 30000", "6 Net Buy 50000"))}
    system, rows = _recorded_(tmp_path, quant, steps, limits={"Volume": 25_000.0}, mode="Hybrid")
    assert _answers_(rows) == [("EURUSD", "OpenBuyPosition", "10000.0", "10000.0", "", "Approved", "Approved", ""),
                               ("EURUSD", "OpenSellPosition", "30000.0", "30000.0", "", "Approved", "Approved", ""),
                               ("EURUSD", "OpenBuyPosition", "50000.0", "50000.0", "", "Partly", "Approved", "Volume 30000 above 25000")]
    assert not system.mandates[0].Book.BuyPositions and not system.mandates[0].Book.SellPositions

def test_what_is_said_and_decided_is_on_record(quant, tmp_path):
    """Messages and the weights the portfolio moves are rows of their own, which nobody has to answer."""
    mandates = {"First": ("EURUSD", "H1", ("3 Say Second Idea 0.5",)), "Second": ("USDJPY", "H1", ())}
    _, rows = _recorded_(tmp_path, quant, mandates, portfolio={"Portfolio": ["Steering"], "Plan": ["40 Second 2"]})
    assert [(row["Sender"], row["Action"], row["Mandate"], row["Details"]) for row in rows] == [("First", "Message", "First", "To Second · Subject Idea · Value 0.5"), ("Portfolio", "Weigh", "Second", "Weight 2.0")]
    assert {row[stage] for row in rows for stage in ("Portfolio", "Limits", "Broker")} == {""}

@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("kind", ["Hedged", "Netted"])
def test_every_order_is_on_record_once(quant, tmp_path, kind, seed):
    """Against the book: each order the broker carried out is one row and none is left out, whatever the script and the account."""
    source, mandates = Random(seed), {}
    for name, ticker in (("First", "EURUSD"), ("Second", "USDJPY")):
        steps = [f"{source.randint(2, 60)} {source.choice(('Buy', 'Sell'))}{source.choice(('', '', 'Limit', 'Stop'))} {1000 * source.randint(2, 40)}" for _ in range(12)]
        steps = [f"{step} {source.randint(5, 30)}" if "Limit" in step or "Stop" in step else f"{step} Stop {source.randint(10, 60)}" for step in steps]
        mandates[name] = ticker, "H1", tuple(sorted(steps, key=lambda step: int(step.split()[0])))
    system, rows = _recorded_(tmp_path, quant, mandates, [0.5, 1.0], {"Portfolio": ["Passing"]}, kind=kind, limits={"Positions": 5})
    assert len(rows) == 24 and {row["Broker"] for row in rows} <= {"Approved", "Refused", ""} and all(row["Broker"] or row["Reason"] for row in rows)
    for mandate in system.mandates:
        waited = sorted(row["UID"] for row in rows if row["Mandate"] == mandate.Name and "Order" in row["Action"] and row["Broker"] == "Approved")
        orders = mandate.Book.Orders
        assert waited == sorted(str(uid) for uid in ([] if orders.is_empty() else orders["UID"]))

def test_a_run_that_does_not_export_records_nothing(quant):
    """A search or a run without exports keeps nothing in memory."""
    assert _run_(quant, {"First": ("EURUSD", "H1", ("2 Buy 10000",))})._decisions_ is None

@pytest.mark.parametrize("told, netted, asked", [
    ("OpenedBuyLimitOrder", False, ("OpenBuyLimitOrder",)), ("ModifiedSellPositionStopLoss", True, ("ModifySellPositionStopLoss",)), ("FilledBuyLimitOrder", True, ()), ("StopLossBuyPosition", True, ()),
    ("ClosedBuyPosition", False, ("CloseBuyPosition", "ModifyBuyPositionVolume", "DecreaseBuyPositionVolume")), ("ClosedBuyPosition", True, ("CloseBuyPosition", "ModifyBuyPositionVolume", "DecreaseBuyPositionVolume", "OpenSellPosition")),
    ("IncreasedSellPositionVolume", True, ("IncreaseSellPositionVolume", "ModifySellPositionVolume", "OpenSellPosition")), ("MarginCallDecreasedBuyPositionVolume", True, ())])
def test_an_update_names_the_orders_it_can_answer(told, netted, asked):
    """A netted account answers a market order with what became of the position it already holds; what nobody asked for answers nothing."""
    assert RecordAPI._asked_(told, netted) == asked
