"""Tests for the report of each mandate: it adds up to the account, tells how a mandate goes with the others and how much of what it holds another one holds against it."""
from datetime import datetime, timedelta
from random import Random

import numpy as np
import pytest

from Library.Book.Statistic import opposed_volumes
from Library.Database.Dataframe import pl
from Library.Market.Price import Direction
from Library.Statistic.Metric import align_series, daily_series
from Tests.System.test_Portfolio import quant
from Tests.System.test_Weight import _run_

START = datetime(2023, 1, 2)
SCRIPTS = {"First": ("EURUSD", "H1", ("2 Buy 10000 Stop 40", "9 Buy 30000 Stop 40", "20 Sell 8000", "50 Buy 6000", "70 Buy 900000")), "Second": ("EURUSD", "H1", ("5 Sell 20000 Stop 60", "33 Buy 9000 Target 20")),
           "Third": ("USDJPY", "H1", ("3 Buy 15000 Stop 50 Target 50", "30 Sell 15000 Stop 50 Target 50")), "Idle": ("USDJPY", "H1", ())}

@pytest.fixture(scope="module")
def report(quant, tmp_path_factory) -> tuple:
    """Run four mandates, one of them idle, with their report, and read it back.

    Returns:
        The finished engine, its export folder and the report.
    """
    folder = tmp_path_factory.mktemp("Report")
    system = _run_(quant, SCRIPTS, limits={"Volume": 50_000.0}, export=str(folder))
    [path] = folder.rglob("Mandates.csv")
    return system, path.parent.parent, pl.read_csv(path)

def test_the_report_adds_up_to_the_account(report):
    """One row per mandate in the run's order and the account last, whose trades, results, costs, shares and refusals are the sums of the others."""
    system, _, table = report
    *mandates, account = table.rows(named=True)
    assert [row["Mandate"] for row in mandates] == list(SCRIPTS) and account["Mandate"] == "Account" and [row["Security"] for row in mandates] == ["EURUSD", "EURUSD", "USDJPY", "USDJPY"]
    for name in ("Total Trades", "Net P&L (USD)", "Net Return (%)", "Spread P&L (USD)", "Commission P&L (USD)", "Swap P&L (USD)", "Share of Net P&L (%)", "Refused Orders"):
        assert sum(row[name] for row in mandates) == pytest.approx(account[name], abs=1e-6), name
    assert account["Net P&L (USD)"] == pytest.approx(system.portfolio.Book.Equity - 100_000.0, abs=0.02) and account["Share of Net P&L (%)"] == pytest.approx(100.0)
    assert [row["Refused Orders"] for row in mandates] == [1, 0, 0, 0] and [row["Total Trades"] for row in mandates] == [4, 2, 2, 0]
    drawdowns = [pl.read_csv(report[1] / row["Mandate"] / "Net.csv").filter(pl.col("Statistical Metrics") == "Max. Equity Drawdown Rel.")["Net Total Metrics (Aggregated)"][0] for row in table.rows(named=True)]
    assert [row["Max. Equity Drawdown Rel. (%)"] for row in table.rows(named=True)] == pytest.approx(drawdowns)

def test_the_correlation_equals_numpys(report):
    """How the daily result of a mandate goes with that of the others together; a mandate that did nothing has none."""
    system, _, table = report
    track = system.portfolio.Book.EquityCurve.Track
    spine, total = [stamp for stamp, _ in track], np.array(daily_series(*zip(*track)))
    for mandate, row in zip(system.mandates, table.rows(named=True)):
        own = np.array(daily_series(spine, [100_000.0 if value is None else value for value in align_series(spine, mandate.Book.EquityCurve.Track)]))
        if mandate.Name == "Idle": assert row["Correlation [ρ]"] is None
        else: assert row["Correlation [ρ]"] == pytest.approx(np.corrcoef(np.diff(own), np.diff(total - own))[0, 1])

def test_what_two_mandates_hold_against_each_other_is_told(report):
    """`First` and `Second` trade one product both ways, the others never against each other."""
    first, second, third, idle, account = report[2].rows(named=True)
    assert first["Opposed Volume"] == second["Opposed Volume"] == 20_000.0 and 0 < first["Opposed Share (%)"] <= 100 and 0 < second["Opposed Share (%)"] <= 100
    assert third["Opposed Volume"] == idle["Opposed Volume"] == 0.0 and account["Opposed Volume"] is None

def test_opposed_volumes_by_hand():
    """Ten hours long 100, against 40 for five of them and 300 for one more: at most 100 is opposed, for 300 of its 1000 volume-hours."""
    hour = lambda count: START + timedelta(hours=count)
    spans = {"Long": ("EURUSD", [(hour(0), hour(10), Direction.Buy, 100.0)]), "Short": ("EURUSD", [(hour(2), hour(7), Direction.Sell, 40.0), (hour(8), hour(9), Direction.Sell, 300.0)]), "Other": ("USDJPY", [(hour(0), hour(10), Direction.Sell, 100.0)])}
    assert opposed_volumes(spans) == {"Long": (100.0, pytest.approx(30.0)), "Short": (100.0, pytest.approx(60.0)), "Other": (0.0, 0.0)}
    # One that ends as the other begins was never opposed
    assert opposed_volumes({"Long": ("EURUSD", [(hour(0), hour(1), Direction.Buy, 5.0)]), "Short": ("EURUSD", [(hour(1), hour(2), Direction.Sell, 5.0)])}) == {"Long": (0.0, 0.0), "Short": (0.0, 0.0)}

@pytest.mark.parametrize("seed", range(5))
def test_opposed_volumes_equal_a_count_minute_by_minute(seed):
    """Against the slow way, on random positions of three mandates on two products."""
    source, spans = Random(seed), {}
    for name in ("A", "B", "C"):
        spans[name] = source.choice(("EURUSD", "USDJPY")), [(START + timedelta(minutes=begin), START + timedelta(minutes=begin + source.randint(1, 60)), source.choice((Direction.Buy, Direction.Sell)), float(source.randint(1, 9))) for begin in (source.randint(0, 200) for _ in range(12))]
    peak, against, held = dict.fromkeys(spans, 0.0), dict.fromkeys(spans, 0.0), dict.fromkeys(spans, 0.0)
    for minute in (START + timedelta(minutes=count) for count in range(262)):
        amounts = {name: [sum(volume for start, stop, side, volume in each if start <= minute < stop and side is direction) for direction in (Direction.Buy, Direction.Sell)] for name, (_, each) in spans.items()}
        for name, (long, short) in amounts.items():
            others = [sum(amounts[other][side] for other in spans if other != name and spans[other][0] == spans[name][0]) for side in (0, 1)]
            opposed = min(long, others[1]) + min(short, others[0])
            peak[name], against[name], held[name] = max(peak[name], opposed), against[name] + opposed, held[name] + long + short
    assert opposed_volumes(spans) == {name: (peak[name], pytest.approx(100 * against[name] / held[name])) for name in spans}