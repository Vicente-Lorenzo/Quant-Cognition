"""Tests of `AllocationAPI`: how a rule is judged and what it learns from, with days made by hand, and a whole run from a file to the file it writes."""
import math
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from Library.Statistic.Weight import WeightAPI, WeightType
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Allocation import AllocationAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Main import SystemCommandAPI
from Library.System.Plan import PlanAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.IO import read_yaml
from Library.Utility.Parameter import Parameter
from Tests.System.test_Portfolio import quant

DAYS = [date(2023, 1, 1) + timedelta(days=place) for place in range(365)]

def _steps_(first: int, way: str, step: int = 9) -> str:
    """Return a script that opens every few bars with a stop and a target, as the file writes it.

    Args:
        first: The first bar.
        way: The direction.
        step: The bars between two.
    """
    return "[" + ", ".join(f"{bar} {way} 100000 Stop 60 Target 60" for bar in range(first, 900, step)) + "]"

FILE = f"""
Portfolio: {{Strategy: Exposure, MinWeight: 0.2, MaxWeight: 2.5}}
Mandates:
  Long: {{Strategy: Script, Products: [EURUSD, USDJPY], Timeframe: H4, SignalManagement: {{Script: {_steps_(3, 'Buy')}}}, Weight: {{EURUSD: 1.5}}}}
  Short: {{Strategy: Script, Products: EURUSD, Timeframe: H4, SignalManagement: {{Script: {_steps_(5, 'Sell', 14)}}}}}
"""

def _file_(folder, text: str) -> PlanAPI:
    """Write a file of mandates and read it.

    Args:
        folder: The folder that receives it.
        text: Its content.
    """
    (folder / "Floor.yml").write_text(text, encoding="utf-8")
    return PlanAPI(folder / "Floor.yml")

def _engine_(quant: dict, folder, days: np.ndarray, monkeypatch, weights: str = "1, 1, 1", bounds: str = "", **settings) -> AllocationAPI:
    """Run the search over a year of days made by hand, in place of a backtest.

    Args:
        quant: The securities by ticker.
        folder: Where the file goes.
        days: What a unit of each of three mandates makes on each day.
        monkeypatch: The fixture.
        weights: The weights of the file.
        bounds: Settings of its portfolio.
        **settings: The rule, the windows and the like.

    Returns:
        The engine after the run.
    """
    names, given = ("A", "B", "C"), [float(weight) for weight in weights.split(",")]
    plan = _file_(folder, f"Portfolio: {{Strategy: Exposure{bounds}}}\nMandates:\n" + "\n".join(f"  {name}: {{Strategy: Script, Products: EURUSD, Timeframe: H1, SignalManagement: {{Script: [{place} Buy 1000]}}, Weight: {weight}}}" for place, (name, weight) in enumerate(zip(names, given), start=2)))
    system = AllocationAPI(plan=plan, strategy=[ScriptStrategyAPI] * 3, security=[quant["EURUSD"]] * 3, timeframe=[TimeframeAPI(UID="H1")] * 3, resolution=None, parameters=[Parameter({"SignalManagement": {"Script": []}}, "A.yml")] * 3, names=[entry.Name for entry in plan.Mandates],
                           start="2023-01-01", stop="2023-12-31", account=("USD", 100_000.0, 30.0, None), spread=(SpreadType.Accurate, None), commission=(CommissionType.Accurate, None), swap=(SwapType.Accurate, None, None), weights=given, portfolio=plan.portfolio([]), **settings)
    monkeypatch.setattr(system, "deploy", lambda: None)
    monkeypatch.setattr(system, "_replay_", lambda start, stop: 0.0)
    monkeypatch.setattr(system, "_learn_", lambda: (np.array(DAYS), np.column_stack((days * np.array(system._mandate_weights_), days @ np.array(system._mandate_weights_)))))
    system._assemble_()
    system.run()
    return system

def test_a_mandate_is_measured_by_what_a_unit_of_it_makes(quant, tmp_path, monkeypatch):
    """The weights of the file change the size of the days and not what is found, but for their sum, which is kept."""
    days = np.random.default_rng(1).normal([1.0, 2.0, 3.0], [10.0, 20.0, 40.0], (365, 3))
    even, uneven = (_engine_(quant, tmp_path, days, monkeypatch, weights=weights) for weights in ("1, 1, 1", "0.5, 1.5, 4"))
    found = [np.array([each["Found"] for each in system.outcome["Weights"].values()]) for system in (even, uneven)]
    assert found[0] * 2.0 == pytest.approx(found[1], abs=2e-4) and found[0].sum() == pytest.approx(3.0, abs=1e-3)
    assert found[0] == pytest.approx(3.0 * (1.0 / days.std(axis=0, ddof=1)) / (1.0 / days.std(axis=0, ddof=1)).sum(), abs=1e-3)
    assert even.outcome["Confirmation"]["Apart"] == 0.0 and even._mandate_weights_ == tuple(found[0])

def test_a_rule_that_holds_on_new_days_is_kept_and_takes_from_the_worthless(quant, tmp_path, monkeypatch):
    """With one mandate that only loses, the best Sharpe beats equal risk on every window and leaves that one at the smallest weight."""
    days = np.random.default_rng(2).normal([3.0, 3.0, -3.0], 10.0, (365, 3))
    outcome = _engine_(quant, tmp_path, days, monkeypatch, bounds=", MinWeight: 0.1", rule="Sharpe", training=3, validation=1, testing=2).outcome
    assert outcome["Rule"] == {"Asked": "Sharpe", "Kept": "Sharpe"} and outcome["Weights"]["C EURUSD"]["Found"] == 0.1
    assert len(outcome["Folds"]) == 6 and outcome["Test"]["Found"]["Sharpe"] > outcome["Test"]["Risk"]["Sharpe"]

def test_a_rule_that_only_fits_the_past_gives_way_to_equal_risk(quant, tmp_path, monkeypatch):
    """When each month pays the mandate that lost the month before, what a rule learned is wrong on the next window, and equal risk is delivered."""
    source, months = np.random.default_rng(3), np.array([day.month % 2 for day in DAYS])
    days = source.normal(0.0, 10.0, (365, 3)) + np.column_stack((np.where(months, 6.0, -6.0), np.where(months, -6.0, 6.0), np.ones(365)))
    outcome = _engine_(quant, tmp_path, days, monkeypatch, rule="Sharpe", training=1, validation=1, rolling=True).outcome
    assert outcome["Rule"] == {"Asked": "Sharpe", "Kept": "Risk"}
    last = days[[day >= date(2023, 12, 1) for day in DAYS]]
    assert [each["Found"] for each in outcome["Weights"].values()] == pytest.approx(WeightAPI(last, 3.0).propose(WeightType.Risk), abs=1e-3)

def test_no_window_sees_its_own_future(quant, tmp_path, monkeypatch):
    """Days changed from the start of the held-out window on change neither the folds nor the weights, only how these are judged there."""
    days = np.random.default_rng(4).normal(1.0, 10.0, (365, 3))
    changed = days.copy()
    changed[[day >= date(2023, 10, 31) for day in DAYS]] *= [-5.0, 9.0, 1.0]
    first, second = (_engine_(quant, tmp_path, each, monkeypatch, rule="Drawdown", training=4, validation=2, testing=2).outcome for each in (days, changed))
    assert (first["Folds"], first["Weights"], first["Rule"]) == (second["Folds"], second["Weights"], second["Rule"]) and first["Test"] != second["Test"]

def test_the_held_out_window_reaches_the_last_day_and_the_training_stops_a_purge_before_it(quant, tmp_path, monkeypatch):
    """The last day of the range is judged with the others, and the days right before the window, which a position may share with it, teach nothing."""
    days, first = np.random.default_rng(6).normal(1.0, 10.0, (365, 3)), date(2023, 10, 31)
    outcome = _engine_(quant, tmp_path, days, monkeypatch, testing=2).outcome
    assert outcome["Test"]["Given"]["Net"] == pytest.approx(days[[day >= first for day in DAYS]].sum(), abs=0.01)
    changed = days.copy()
    changed[[first - timedelta(days=10) <= day < first for day in DAYS]] *= 9.0
    bare, purged = ([_engine_(quant, tmp_path, each, monkeypatch, testing=2, purge=purge).outcome["Weights"] for each in (days, changed)] for purge in (None, 10))
    assert purged[0] == purged[1] and bare[0] != bare[1]

def test_a_yearly_ratio_counts_the_days_the_run_has(quant, tmp_path, monkeypatch):
    """The mean over the deviation of a day goes to a year by the days that were traded in one, Sundays included where the market opens on them."""
    days = np.random.default_rng(7).normal(1.0, 10.0, (365, 3))
    whole = days.sum(axis=1)
    held = _engine_(quant, tmp_path, days, monkeypatch, testing=2).outcome["Test"]["Given"]["Sharpe"]
    unseen = whole[[day >= date(2023, 10, 31) for day in DAYS]]
    assert held == pytest.approx(unseen.mean() / unseen.std(ddof=1) * math.sqrt(365.0), abs=1e-3)

def test_every_weight_it_writes_is_one_the_portfolio_takes(quant, tmp_path, monkeypatch):
    """A weight cut to four decimals stays within bounds that have more of them."""
    days = np.random.default_rng(8).normal([5.0, 0.0, -5.0], 10.0, (365, 3))
    system = _engine_(quant, tmp_path, days, monkeypatch, bounds=", MinWeight: 0.33333, MaxWeight: 1.33337", rule="Sharpe")
    found = [each["Found"] for each in system.outcome["Weights"].values()]
    assert min(found) == 0.33333 and max(found) == 1.33337 and all(system.portfolio.bound(weight) == weight for weight in found)

def test_the_days_begin_when_every_mandate_has():
    """Days before the first bar of a mandate would pass for days without risk, so nothing is learned from them, and the log says from when it is."""
    book = lambda first, moves: SimpleNamespace(InitialBalance=1000.0, EquityCurve=SimpleNamespace(Track=[(datetime(2023, 1, first + place, 12), 1000.0 + move) for place, move in enumerate(moves)]))
    early, late, told = book(2, [1.0, 3.0, 6.0, 10.0]), book(4, [5.0, 4.0]), []
    total = SimpleNamespace(InitialBalance=1000.0, EquityCurve=SimpleNamespace(Track=[(datetime(2023, 1, 2 + place, 12), 1000.0 + move) for place, move in enumerate([1.0, 3.0, 11.0, 14.0])]))
    system = SimpleNamespace(mandates=[SimpleNamespace(Name="Early", Book=early), SimpleNamespace(Name="Late", Book=late)], portfolio=SimpleNamespace(Book=total), _log_=SimpleNamespace(warning=lambda message: told.append(message())))
    dates, made = AllocationAPI._learn_(system)
    assert list(dates) == [date(2023, 1, 4), date(2023, 1, 5)] and made.tolist() == [[3.0, 5.0, 8.0], [4.0, -1.0, 3.0]]
    assert len(told) == 1 and "Late" in told[0] and "2023-01-04" in told[0]

@pytest.mark.parametrize("text, refusal", [
    ("Mandates:\n  A: {Strategy: Script, Products: EURUSD, Timeframe: H1}", "One mandate alone"),
    ("Mandates:\n  A: {Strategy: Script, Products: [EURUSD, USDJPY], Timeframe: H1, Weight: {USDJPY: 0}}", "A USDJPY has a weight of zero")
])
def test_a_file_that_leaves_nothing_to_find_is_refused(tmp_path, text, refusal):
    """One mandate alone and one that trades nothing are refused before anything is loaded."""
    _file_(tmp_path, text)
    with pytest.raises(ValueError, match=refusal): SystemCommandAPI().main(["Optimization", "--portfolio", str(tmp_path / "Floor.yml"), "--start", "2023-01-02", "--stop", "2023-01-06", "--console", "Warning", "--file", "Warning"])

def test_a_portfolio_that_moves_the_weights_itself_is_refused(tmp_path):
    """Its days belong to weights that changed on the way, so they tell nothing of those in the file."""
    _file_(tmp_path, FILE.replace("MinWeight: 0.2", "Tilt: 2, Lookback: 5, Period: 5, MinWeight: 0.2"))
    with pytest.raises(ValueError, match="moves the weights itself"): SystemCommandAPI().main(["Optimization", "--portfolio", str(tmp_path / "Floor.yml"), "--start", "2023-01-02", "--stop", "2023-01-31", "--account-asset", "USD", "--account-balance", "100000", "--console", "Warning", "--file", "Warning"])

@pytest.mark.parametrize("flag", [("--fitness", "SharpeRatio"), ("--selection", "Plateau"), ("--election", "Last"), ("--continuous",)])
def test_a_flag_that_the_weights_do_not_read_is_refused(tmp_path, flag):
    """What chooses the parameters of one strategy says nothing to the weights, so it is refused and not dropped in silence."""
    _file_(tmp_path, FILE)
    with pytest.raises(ValueError, match=f"{flag[0]} chooses parameters"): SystemCommandAPI().main(["Optimization", "--portfolio", str(tmp_path / "Floor.yml"), *flag, "--start", "2023-01-02", "--stop", "2023-01-06", "--console", "Warning", "--file", "Warning"])

def test_a_portfolio_that_opens_positions_itself_is_refused(tmp_path):
    """No weight touches what a portfolio opens itself, so a search would write weights that change nothing."""
    _file_(tmp_path, "Portfolio: {Strategy: Rotation, Lookback: 5, Period: 5, Volume: 10000}\nMandates:\n  A: {Strategy: Script, Products: [EURUSD, USDJPY], Timeframe: D1, SignalManagement: {Script: []}}")
    with pytest.raises(ValueError, match="opens positions itself"): SystemCommandAPI().main(["Optimization", "--portfolio", str(tmp_path / "Floor.yml"), "--start", "2023-01-02", "--stop", "2023-02-28", "--account-asset", "USD", "--account-balance", "100000", "--console", "Warning", "--file", "Warning"])

def test_a_rule_without_a_portfolio_is_refused():
    """The rule finds the weights of a file, so it says nothing to the optimization of one strategy."""
    with pytest.raises(ValueError, match="Give its file with --portfolio"): SystemCommandAPI().main(["Optimization", "--strategy", "Test", "--ticker", "EURUSD", "--rule", "Sharpe", "--start", "2023-01-02", "--stop", "2023-01-06", "--console", "Warning", "--file", "Warning"])

def test_the_file_it_writes_gives_the_run_it_delivered(quant, tmp_path):
    """From the command line: the file that comes out is the one that went in with the weights found, close to what was promised, and a backtest of it is the run that was delivered."""
    _file_(tmp_path, FILE)
    common = ["--start", "2023-01-02", "--stop", "2023-04-28", "--account-asset", "USD", "--account-balance", "100000", "--console", "Warning", "--file", "Warning", "--export"]
    assert SystemCommandAPI().main(["Optimization", "--portfolio", str(tmp_path / "Floor.yml"), "--rule", "Drawdown", "--training", "2", "--validation", "1", "--testing", "1", "--run", str(tmp_path / "Found"), *common]) == 0
    written, outcome = tmp_path / "Found" / "Output" / "Portfolio.yml", read_yaml(tmp_path / "Found" / "Output" / "Allocation.yml")
    found = {name: each["Found"] for name, each in outcome["Weights"].items()}
    assert {entry.Name: entry.Weight for entry in PlanAPI(written).Mandates} == found and sum(found.values()) == pytest.approx(3.5, abs=1e-3)
    assert min(found.values()) >= 0.2 and max(found.values()) <= 2.5 and outcome["Confirmation"]["Apart"] < 10.0
    before, after = read_yaml(tmp_path / "Floor.yml"), read_yaml(written)
    for content in (before, after):
        for body in content["Mandates"].values(): body.pop("Weight", None)
    assert before == after
    assert SystemCommandAPI().main(["Backtesting", "--portfolio", str(written), "--run", str(tmp_path / "Again"), *common]) == 0
    first, second = ({path.relative_to(folder).as_posix(): path.read_bytes() for path in (folder / "Output" / "Export").rglob("*.csv")} for folder in (tmp_path / "Found", tmp_path / "Again"))
    assert first and {name: first.get(name) for name in second} == second