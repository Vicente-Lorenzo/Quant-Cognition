"""Tests for the file of a run of several strategies: what `PlanAPI` reads and refuses, and the runs made from it."""
import filecmp
import json
from datetime import date
from pathlib import Path

import pytest

from Library.Database.Dataframe import pl
from Library.Strategy.Portfolio import ExposureAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.Strategy.Rule.Test import TestStrategyAPI
from Library.Strategy.Syntax import SweepAPI
from Library.System import Main
from Library.System.Main import SystemCommandAPI
from Library.System.Plan import PlanAPI
from Library.Utility.IO import read_yaml, write_yaml
from Library.Utility.Parameter import Parameter

FLOOR = """
Portfolio: {Strategy: Exposure, MaxPositions: 9, Ranking: Risk}
Limits: {Positions: 12, TotalLoss: [20.0, Close]}
Mandates:
  Fast: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30}
  Slow: {Strategy: Test, Products: EURUSD, Timeframe: Hour, MoneyManagement: {RiskPercentage: [0.1]}, Weight: 0.5, Limits: {Positions: 2, DailyLoss: [1.0, Close]}}
  Steps:
    Strategy: Script
    Products: [GBPUSD]
    Timeframe: H4
    SignalManagement: {Script: [2 Buy 10000 Stop 25, 9 Close P1, 12 Sell 5000]}
"""

def _written_(folder: Path, text: str) -> Path:
    """Write a file of mandates.

    Args:
        folder: The folder that receives it.
        text: Its content.

    Returns:
        Its path.
    """
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Floor.yml").write_text(text, encoding="utf-8")
    return folder / "Floor.yml"

def _run_(folder: Path, *arguments: str) -> Path:
    """Run a backtest of two weeks of 2023 from the command line and return the run's folder.

    Args:
        folder: The run's folder.
        *arguments: What to trade, and any further argument.
    """
    assert SystemCommandAPI().main(["Backtesting", "--start", "2023-01-02", "--stop", "2023-01-13", "--account-asset", "USD", "--account-balance", "100000", "--console", "Warning", "--file", "Warning", "--export", "--run", str(folder), *arguments]) == 0
    return folder

def _different_(first: Path, second: Path) -> list:
    """List the exports two runs do not share byte for byte.

    Args:
        first: A run's folder.
        second: Another's.
    """
    roots = [folder / "Output" / "Export" for folder in (first, second)]
    exports = [{path.relative_to(root).as_posix() for path in root.rglob("*.csv")} for root in roots]
    assert exports[0]
    return sorted(exports[0] ^ exports[1]) + [name for name in sorted(exports[0] & exports[1]) if not filecmp.cmp(roots[0] / name, roots[1] / name, shallow=False)]

def test_a_file_lists_its_mandates_in_order(tmp_path):
    """Every product of a mandate becomes a mandate of its own, named after both, in the order of the file."""
    plan = PlanAPI(_written_(tmp_path, FLOOR))
    assert [(each.Name, each.Strategy, each.Product, each.Timeframe) for each in plan.Mandates] == [("Fast EURUSD", TestStrategyAPI, "EURUSD", "M30"), ("Fast USDJPY", TestStrategyAPI, "USDJPY", "M30"),
                                                                                                    ("Slow EURUSD", TestStrategyAPI, "EURUSD", "H1"), ("Steps GBPUSD", ScriptStrategyAPI, "GBPUSD", "H4")]
    assert plan.Mandates[2].Changes == {"MoneyManagement": {"RiskPercentage": [0.1]}} and plan.Mandates[0].Changes == {}
    assert plan.Limits == {"Positions": 12, "TotalLoss": [20.0, "Close"]} and [each.Limits for each in plan.Mandates] == [{}, {}, {"Positions": 2, "DailyLoss": [1.0, "Close"]}, {}]
    assert [each.Weight for each in plan.Mandates] == [1.0, 1.0, 0.5, 1.0]
    assert plan.portfolio([]).data == {"Portfolio": ["Exposure"], "MaxPositions": [9], "Ranking": ["Risk"]}

ENTRY = "{Strategy: Test, Products: [EURUSD], Timeframe: H1}"

def test_a_weight_may_differ_by_product(tmp_path):
    """A mandate of several products gives one weight for all or one for each, and one it leaves out weighs one."""
    text = "Mandates:\n  A: {Strategy: Test, Products: [EURUSD, GBPUSD, USDJPY], Timeframe: H1, Weight: {eurusd: 1.5, USDJPY: 0}}\n  B: {Strategy: Trend, Products: [EURUSD, GBPUSD], Timeframe: H1, Weight: 2}"
    assert [(each.Name, each.Weight) for each in PlanAPI(_written_(tmp_path, text)).Mandates] == [("A EURUSD", 1.5), ("A GBPUSD", 1.0), ("A USDJPY", 0.0), ("B EURUSD", 2.0), ("B GBPUSD", 2.0)]

TRIAL = """
Portfolio: {Strategy: Exposure, MaxPositions: 1}
Limits: {Positions: 1}
Mandates:
  Fast: {Strategy: Test, Products: [EURUSD], Timeframe: H1}
  Late: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30, Weight: {USDJPY: 0.5}, Limits: {Positions: 2}, Trial: 2023-01-04}
"""

def test_a_mandate_on_trial_stands_apart(tmp_path):
    """A mandate with the first day of its trial is not among those that trade; it is listed on its own, once for each product, with all that the file says of it."""
    plan = PlanAPI(_written_(tmp_path, TRIAL))
    assert [(each.Name, each.Trial) for each in plan.Mandates] == [("Fast EURUSD", None)]
    assert [(each.Name, each.Trial, each.Weight, each.Limits) for each in plan.Trials] == [("Late EURUSD", date(2023, 1, 4), 1.0, {"Positions": 2}), ("Late USDJPY", date(2023, 1, 4), 0.5, {"Positions": 2})]
    assert PlanAPI(_written_(tmp_path, FLOOR)).Trials == []

def test_a_trial_is_read_as_a_file_of_its_own(tmp_path):
    """Asked for one trial, the file gives that mandate alone, without the portfolio and the limits that judge the others together; a name that is not on trial is refused."""
    plan = PlanAPI(_written_(tmp_path, TRIAL), trial="Late USDJPY")
    assert [each.Name for each in plan.Mandates] == ["Late USDJPY"] and plan.Portfolio is None and plan.Limits == {}
    for name in ("Fast EURUSD", "Late", "Later USDJPY"):
        with pytest.raises(ValueError, match=f"Portfolio File: Refused · {name} is not on trial · Late EURUSD · Late USDJPY"): PlanAPI(tmp_path / "Floor.yml", trial=name)
    with pytest.raises(ValueError, match="Fast EURUSD is not on trial · No mandate is"): PlanAPI(_written_(tmp_path, FLOOR), trial="Fast EURUSD")

def test_new_weights_leave_a_trial_as_it_is(tmp_path):
    """The file written with other weights keeps what it says of a mandate on trial, its first day included."""
    content = PlanAPI(_written_(tmp_path, TRIAL)).weighted({"Fast EURUSD": 1.25})
    write_yaml(tmp_path / "New.yml", content, safe=False, sets=SweepAPI)
    plan = PlanAPI(tmp_path / "New.yml")
    assert plan.Mandates[0].Weight == 1.25 and plan.Trials == PlanAPI(tmp_path / "Floor.yml").Trials

@pytest.mark.parametrize("text, refusal", [
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Trial: true}", "Mandate A · Trial · True is not a day, as 2026-12-23"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Trial: }", "Mandate A · Trial · None is not a day"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Trial: 2023-01-04 10:00:00}", "Mandate A · Trial · 2023-01-04 10:00:00 is not a day"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Trial: 2023-01-04}", "Every mandate is on trial, so none trades"),
    (f"Mandates:\n  Fast: {ENTRY}\n  fast: {{Strategy: Test, Products: [EURUSD], Timeframe: M30, Trial: 2023-01-04}}", "Fast EURUSD and fast EURUSD would share a folder"),
    (f"Mandates:\n  A: {ENTRY}\n  A: {ENTRY}", "A is written twice"),
    (f"Mandate:\n  A: {ENTRY}", "Mandate is not one of Portfolio · Limits · Mandates"),
    ("Limits: {Positions: 3}", "It has no mandates"),
    ("Mandates: [EURUSD]", "Mandates is not a list of names, each with its settings"),
    ("Mandates:\n  A: EURUSD", "Mandate A is not a list of names, each with its settings"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD]}", "Mandate A has no Timeframe"),
    ("Mandates:\n  A: {Strategy: Test, Timeframe: H1}", "Mandate A has no Products"),
    ("Mandates:\n  A: {Strategy: Test, Products: [], Timeframe: H1}", "Mandate A has no Products"),
    ("Mandates:\n  A: {Products: [EURUSD], Timeframe: H1}", "Mandate A has no Strategy"),
    ("Mandates:\n  A: {Strategy: Tset, Products: [EURUSD], Timeframe: H1}", "Mandate A · Tset is not one of the strategies"),
    ("Mandates:\n  A: {Strategy: [Test], Products: [EURUSD], Timeframe: H1}", "Mandate A · ['Test'] is not one of the strategies"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, MoneyManagment: {RiskPercentage: [1.0]}}", "Mandate A · MoneyManagment is not one of Strategy · Products · Timeframe"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, MoneyManagement: 3}", "Mandate A · MoneyManagement is not a list of names, each with its settings"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, MoneyManagement: {MaxVolume: [1.0]}}", "Mandate A · MoneyManagement · MaxVolume is not one of DrawdownFactor"),
    ("Mandates:\n  A: {Strategy: Script, Products: [EURUSD], Timeframe: H1, RiskManagement: {StopLossScale: [1.0]}}", "Mandate A · RiskManagement · StopLossScale is not one of its settings, for it has none"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Limits: {Exposure: 3}}", "Mandate A · Limits · Exposure is not one of the limits of one mandate"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Limits: {TotalLoss: [3, Halt]}}", "Mandate A · Limits · Limit TotalLoss: Refused · Halt is not one of Stop · Close"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Limits: {Positions: 0.9}}", "Mandate A · Limits · Limit Positions: Refused · 0.9 is not a whole number of zero or more"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Weight: half}", "Mandate A · Weight · half is not a number of zero or more"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Weight: }", "Mandate A · Weight · None is not a number of zero or more"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, Weight: -1}", "Mandate A · Weight · -1 is not a number of zero or more"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD, GBPUSD], Timeframe: H1, Weight: {EURUSD: 1, USDJPY: 2}}", "Mandate A · Weight · USDJPY"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD, GBPUSD], Timeframe: H1, Weight: {EURUSD: much}}", "Mandate A · Weight · much is not a number of zero or more"),
    ("Mandates:\n  A/B: {Strategy: Test, Products: [EURUSD], Timeframe: H1}", "Mandate A/B · A/B EURUSD cannot name a folder"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: Hourl}", "Mandate A · Timeframe HOURL: Refused"),
    ("Mandates:\n  A: {Strategy: Test, Products: [EURUSD], Timeframe: H1, PortfolioManagement: {Portfolio: [Exposure]}}", "Mandate A · PortfolioManagement · Portfolio is not one of PositionMode"),
    (f"Mandates:\n  Fast: {ENTRY}\n  fast: {{Strategy: Test, Products: [EURUSD], Timeframe: M30}}", "Fast EURUSD and fast EURUSD would share a folder"),
    ("Mandates:\n  A: {Strategy: Test, Products: [US500, US 500], Timeframe: H1}", "A US500 and A US500 would share a folder"),
    (f"Portfolio: {{MaxPositions: 3}}\nMandates:\n  A: {ENTRY}", "Portfolio has no Strategy"),
    (f"Portfolio: {{Strategy: Exposur}}\nMandates:\n  A: {ENTRY}", "Portfolio Exposur: Refused · Unknown"),
    (f"Portfolio: {{Strategy: Exposure, MaxPosition: 3}}\nMandates:\n  A: {ENTRY}", "Portfolio · MaxPosition is not one of Exposure's settings"),
    (f"Portfolio: {{Strategy: Exposure, MarketManagement: D1}}\nMandates:\n  A: {ENTRY}", "Portfolio MarketManagement: Refused · Expected names with their values"),
    (f"Limits: {{Position: 3}}\nMandates:\n  A: {ENTRY}", "Limits · Limit Position: Refused"),
    (f"Limits: {{DailyLoss: .nan}}\nMandates:\n  A: {ENTRY}", "Limits · Limit DailyLoss: Refused · nan is not a percentage above 0 and up to 100"),
    ("Mandates: {A: [", "It cannot be read")])
def test_a_file_that_says_something_it_cannot_mean_is_refused_by_name(tmp_path, text, refusal):
    """What a file misspells, repeats or leaves out is refused with its name, never skipped.

    Args:
        tmp_path: Folder that receives the file.
        text: The file's content.
        refusal: Text the error must hold.
    """
    with pytest.raises(ValueError) as error: PlanAPI(_written_(tmp_path, text))
    assert refusal in str(error.value)

def test_a_file_that_is_not_there_is_refused(tmp_path):
    """A path without a file is refused, not read as an empty one."""
    with pytest.raises(ValueError, match="Portfolio File: Refused · .*Floor.yml does not exist"): PlanAPI(tmp_path / "Floor.yml")

@pytest.mark.parametrize("flag, value", [("--strategy", "Trend"), ("--ticker", "EURUSD"), ("--chart", "EURUSD"), ("--timeframe", "Daily")])
def test_what_the_file_names_is_not_given_beside_it(tmp_path, flag, value):
    """The strategy, the products and the timeframe come from the file, so a flag that names one is refused, even with its default value.

    Args:
        tmp_path: Folder that receives the file.
        flag: The flag.
        value: Its value.
    """
    with pytest.raises(ValueError, match=f"Portfolio File: Refused · {flag} is given beside it"): _run_(tmp_path / "Run", "--portfolio", str(_written_(tmp_path, FLOOR)), flag, value)

def test_mandates_that_ask_for_different_portfolios_need_the_file_to_name_one(tmp_path):
    """Without a portfolio in the file the one the mandates' parameters ask for is used, and two that differ are refused; what each says of its own positions does not count."""
    plan = PlanAPI(_written_(tmp_path, FLOOR[FLOOR.index("Limits"):]))
    asked = [Parameter({"PortfolioManagement": {"Portfolio": ["Exposure"], "MaxPositions": [most], "PositionMode": [mode]}}, tmp_path / "None.yml") for most, mode in ((2, "Native"), (2, "Hedging"), (3, "Native"))]
    assert plan.portfolio(asked[:2]) is asked[0].PortfolioManagement
    with pytest.raises(ValueError, match="Fast EURUSD and Slow EURUSD ask for different portfolios"): plan.portfolio(asked)

def test_mandates_that_would_trade_the_same_are_refused_once_their_parameters_are_known(tmp_path):
    """Two mandates of one strategy, product, timeframe, parameters and limits are the same, also when one of them writes a default out or a value alone; one difference is enough to tell them apart."""
    entry = lambda name, *more: f"  {name}: {{{' · '.join(('Strategy: Test, Products: [EURUSD], Timeframe: H1', *more)).replace(' · ', ', ')}}}"
    risk = lambda value: Parameter({"MoneyManagement": {"RiskPercentage": value}}, tmp_path / "None.yml")
    plan = PlanAPI(_written_(tmp_path, "\n".join(("Mandates:", entry("A"), entry("B", "MoneyManagement: {RiskPercentage: 0.5}")))))
    plan.compare([risk([0.5]), risk([1.0])])
    with pytest.raises(ValueError, match="A EURUSD and B EURUSD are the same"): plan.compare([risk([0.5]), risk(0.5)])
    PlanAPI(_written_(tmp_path, "\n".join(("Mandates:", entry("A"), entry("B", "Limits: {Positions: 2}"))))).compare([risk([0.5]), risk([0.5])])

def test_the_command_refuses_mandates_that_trade_the_same(tmp_path):
    """A run made from a file in which a mandate restates the default of another one stops before it loads anything."""
    default = TestStrategyAPI.defaults("Backtesting")["MoneyManagement"]["RiskPercentage"]
    file = _written_(tmp_path, f"Mandates:\n  A: {{Strategy: Test, Products: [EURUSD], Timeframe: D1}}\n  B: {{Strategy: Test, Products: [EURUSD], Timeframe: D1, MoneyManagement: {{RiskPercentage: {default}}}}}")
    with pytest.raises(ValueError, match="A EURUSD and B EURUSD are the same"): _run_(tmp_path / "Run", "--portfolio", str(file))

def test_a_file_of_parameters_does_not_stand_for_every_mandate(tmp_path):
    """The parameters of a run made from a file come from a folder with one file for each mandate."""
    file = _written_(tmp_path, FLOOR)
    with pytest.raises(ValueError, match="--parameters is not a folder"): _run_(tmp_path / "Run", "--portfolio", str(file), "--parameters", str(file))

def test_a_file_of_one_mandate_equals_the_run_without_it(tmp_path):
    """One mandate in a file exports, byte for byte, what the same strategy exports when the command line names it."""
    file = _written_(tmp_path, "Mandates:\n  Only: {Strategy: Test, Products: [EURUSD], Timeframe: H1}")
    assert _different_(_run_(tmp_path / "File", "--portfolio", str(file)), _run_(tmp_path / "Flags", "--strategy", "Test", "--ticker", "EURUSD", "--timeframe", "H1")) == []

def test_a_trial_equals_the_run_of_its_strategy_alone(tmp_path):
    """`--trial` runs one mandate of the file on its own, byte for byte as the command line runs that strategy, whatever the portfolio and the limits of the others allow; a refusal only says that the limit is the mandate's."""
    file = _written_(tmp_path, TRIAL)
    alone, flags = _run_(tmp_path / "Trial", "--portfolio", str(file), "--trial", "Late EURUSD"), _run_(tmp_path / "Flags", "--strategy", "Test", "--ticker", "EURUSD", "--timeframe", "M30", "--max-positions", "2")
    decisions = alone / "Output" / "Export" / "Decisions.csv"
    told = decisions.read_bytes()
    assert b",Mandate Positions 2 at 2" in told
    decisions.write_bytes(told.replace(b",Mandate Positions", b",Positions"))
    assert _different_(alone, flags) == []

def test_a_trial_changes_nothing_for_the_others(tmp_path):
    """The run of a file is the same with a mandate on trial in it and without that mandate."""
    without = "\n".join(line for line in TRIAL.splitlines() if "Late" not in line)
    assert _different_(_run_(tmp_path / "With", "--portfolio", str(_written_(tmp_path / "A", TRIAL))), _run_(tmp_path / "Without", "--portfolio", str(_written_(tmp_path / "B", without)))) == []

def test_a_trial_needs_its_file(tmp_path):
    """`--trial` names a mandate of a file, so without one it is refused."""
    with pytest.raises(ValueError, match="--trial names a mandate of a file · Give it with --portfolio"): _run_(tmp_path / "Run", "--trial", "Late EURUSD")

def test_a_run_folder_replays_itself(tmp_path):
    """The folder of a run keeps the file as it was read and every mandate's parameters, and running from them alone gives the same exports."""
    file = _written_(tmp_path, FLOOR)
    first = _run_(tmp_path / "First", "--portfolio", str(file))
    entry = first / "Input"
    assert (entry / "Portfolio.yml").read_bytes() == file.read_bytes()
    names = ["Fast EURUSD", "Fast USDJPY", "Slow EURUSD", "Steps GBPUSD"]
    assert sorted(path.stem for path in (entry / "Parameters").iterdir()) == names
    assert read_yaml(entry / "Parameters" / "Slow EURUSD.yml")["MoneyManagement"]["RiskPercentage"] == [0.1]
    manifest = json.loads((first / "Run.json").read_text(encoding="utf-8"))
    assert (manifest["Strategy"], manifest["Ticker"], manifest["Timeframe"]) == ("Test,Script", "EURUSD,USDJPY,GBPUSD", "M30,H1,H4")
    assert manifest["Mandates"]["Slow EURUSD"] == {"Strategy": "Test", "Ticker": "EURUSD", "Timeframe": "H1"} and list(manifest["Mandates"]) == names
    exports = first / "Output" / "Export"
    assert {path.name for path in exports.iterdir()} == {*names, "Account"}
    volumes = {name: pl.read_csv(exports / name / "Trades.csv")[:, 4] for name in names}
    assert all(len(each) for each in volumes.values()) and 5 * volumes["Slow EURUSD"].mean() < volumes["Fast EURUSD"].mean()
    assert _different_(first, _run_(tmp_path / "Second", "--portfolio", str(entry / "Portfolio.yml"), "--parameters", str(entry / "Parameters"))) == []

def test_the_portfolio_and_the_limits_of_the_file_reach_the_engine(tmp_path, monkeypatch):
    """The run is reviewed by the portfolio the file names and kept within its limits, where a flag wins over the file."""
    built = []

    class Recorder(Main.BacktestingAPI):
        """Backtest that keeps itself once built, for the test to look at."""

        def _assemble_(self) -> None:
            """Assemble the run as usual and keep it."""
            super()._assemble_()
            built.append((self.portfolio, self._limits_, [mandate.Name for mandate in self.mandates], self._mandate_limits_, [mandate.Weight for mandate in self.mandates]))

    monkeypatch.setattr(Main, "BacktestingAPI", Recorder)
    _run_(tmp_path / "Run", "--portfolio", str(_written_(tmp_path, FLOOR)), "--max-positions", "7")
    portfolio, limits, names, own, weights = built[0]
    assert own == ({}, {}, {"Positions": 2, "DailyLoss": [1.0, "Close"]}, {}) and weights == [1.0, 1.0, 0.5, 1.0]
    assert isinstance(portfolio, ExposureAPI) and (portfolio.MaxPositions, portfolio.Ranking.name) == (9, "Risk")
    assert portfolio.Products == {}
    assert limits == {"Positions": 7, "TotalLoss": [20.0, "Close"]} and names == ["Fast EURUSD", "Fast USDJPY", "Slow EURUSD", "Steps GBPUSD"]

class _Live_:
    """Live engine that keeps what it was built with instead of trading."""

    def __init__(self, **settings) -> None:
        """Keep the settings."""
        type(self).Settings = settings

    def __enter__(self) -> "_Live_":
        """Enter the run."""
        return self

    def __exit__(self, *failure) -> None:
        """Leave the run."""

    def run(self) -> None:
        """Do nothing."""

    @classmethod
    def refuse(cls, iid: str, log) -> None:
        """Keep the channel of a run that is refused before it starts."""
        cls.Refused = iid

@pytest.mark.parametrize("system", ["Live", "Simulation"])
def test_the_live_engine_takes_the_file_a_backtest_takes(tmp_path, monkeypatch, system):
    """Every mandate of the file reaches the live engine with its name, its strategy, its timeframe, its limits and its weight, beside the portfolio and the account's limits, and the run keeps the file."""
    monkeypatch.setattr(Main, "RealtimeAPI", _Live_)
    file = _written_(tmp_path, FLOOR)
    assert SystemCommandAPI().main([system, "--portfolio", str(file), "--iid", "7", "--console", "Warning", "--file", "Warning", "--run", str(tmp_path / "Run")]) == 0
    given = _Live_.Settings
    assert given["names"] == ["Fast EURUSD", "Fast USDJPY", "Slow EURUSD", "Steps GBPUSD"] and given["weights"] == [1.0, 1.0, 0.5, 1.0]
    assert given["strategy"] == [TestStrategyAPI] * 3 + [ScriptStrategyAPI] and [each.UID for each in given["timeframe"]] == ["M30", "M30", "H1", "H4"]
    assert [each.Ticker.UID for each in given["security"]] == ["EURUSD", "USDJPY", "EURUSD", "GBPUSD"] and given["parameters"][2].MoneyManagement.RiskPercentage == [0.1]
    assert given["limits"] == {"Positions": 12, "TotalLoss": [20.0, "Close"]} and given["mandate_limits"] == [{}, {}, {"Positions": 2, "DailyLoss": [1.0, "Close"]}, {}]
    assert given["portfolio"].Portfolio == ["Exposure"] and (tmp_path / "Run" / "Input" / "Portfolio.yml").read_bytes() == file.read_bytes()

def test_a_live_run_whose_file_is_refused_tells_the_cbot(tmp_path, monkeypatch):
    """A flag beside the file, or a file that cannot mean anything, refuses the run, and the cBot that waits for it is told."""
    monkeypatch.setattr(Main, "RealtimeAPI", _Live_)
    for iid, arguments in (("8", ("--portfolio", str(_written_(tmp_path, FLOOR)), "--ticker", "GBPUSD")), ("9", ("--portfolio", str(tmp_path / "None.yml")))):
        with pytest.raises(ValueError, match="Portfolio File: Refused"): SystemCommandAPI().main(["Live", *arguments, "--iid", iid, "--console", "Silent", "--file", "Warning", "--run", str(tmp_path / iid)])
        assert _Live_.Refused == iid

def test_the_markets_of_the_files_portfolio_reach_the_engine(tmp_path, monkeypatch):
    """The portfolio of the file reads its own markets and indicators on every product of the run, and the run it leaves replays itself."""
    built = []

    class Recorder(Main.BacktestingAPI):
        """Backtest that keeps its portfolio once built, for the test to look at."""

        def _assemble_(self) -> None:
            """Assemble the run as usual and keep its portfolio."""
            super()._assemble_()
            built.append(self.portfolio)

    monkeypatch.setattr(Main, "BacktestingAPI", Recorder)
    text = FLOOR.replace("Ranking: Risk", "Ranking: Risk, MarketManagement: {Daily: D1, Cross: [USDCHF, H4]}, TechnicalManagement: {Daily: {Volatility: [ATR, 14]}}")
    first = _run_(tmp_path / "First", "--portfolio", str(_written_(tmp_path, text)))
    second = _run_(tmp_path / "Second", "--portfolio", str(first / "Input" / "Portfolio.yml"), "--parameters", str(first / "Input" / "Parameters"))
    assert _different_(first, second) == [] and len(built) == 2
    for portfolio in built:
        assert {ticker: list(product.Markets) for ticker, product in portfolio.Products.items()} == {**{ticker: ["Daily"] for ticker in ("EURUSD", "USDJPY", "GBPUSD")}, "USDCHF": ["Cross"]}
        assert all(portfolio.Products[ticker].Market.Bar is not None for ticker in portfolio.Products) and portfolio.Products["GBPUSD"].Technical.Volatility.Result.last() > 0.0