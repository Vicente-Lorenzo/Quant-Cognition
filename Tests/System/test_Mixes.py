"""End to end tests that backtests, optimizations and learning runs take any bars and any mix of them: time, tick and Renko.

These tests need the `Quant` tape and skip when it is unavailable.
"""
import sys
import json
import filecmp
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Strategy.Hybrid.DDPG import DDPGStrategyAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI
from Library.Strategy.Syntax import SweepAPI
from Library.System import BacktestingAPI, LearningAPI, OptimizationAPI
from Library.Universe.Contract import CommissionType, SlippageType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.IO import write_yaml
from Library.Utility.Parameter import Parameter
from Library.Utility.Path import traceback_root
from Library.Utility.Typing import MISSING

COSTS = dict(spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING))
MIX = {"MarketManagement": {"Signal": "M30", "Daily": "M45", "Minute": "R5"}}

class _Pupil_(DDPGStrategyAPI):
    """Learning strategy that records the market and the moment of every bar it learns from."""

    Steps = []

    def _step_(self, update):
        """Record the bar's market and moment, then learn from it.

        Args:
            update: Bar-closed update.
        """
        self.Steps.append((update.Market.Name, update.Bar.Timestamp.DateTime))
        return super()._step_(update)

@pytest.fixture(scope="module")
def security():
    """Load EURUSD with its contract.

    Returns:
        The security.

    Raises:
        Skipped: When the database or the EURUSD tape is unavailable.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            found = SecurityAPI(Provider="Spotware", Ticker="EURUSD", db=db, autoload=True)
            if TapeAPI.first(db, found.UID) is None: pytest.skip("No EURUSD tape")
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")
    return found

def _timeframe_(uid: str) -> TimeframeAPI:
    """Load a timeframe.

    Args:
        uid: Its name.
    """
    with PostgresDatabaseAPI(database="Quant") as db: return TimeframeAPI(UID=uid, db=db, autoload=True)

def _start_(folder: Path, strategy: str, timeframe: str, start: str, stop: str, parameters: dict, *extra: str, tickers: str = "EURUSD") -> subprocess.Popen:
    """Start a backtest from the command line.

    Args:
        folder: The run folder.
        strategy: The strategy.
        timeframe: The timeframe.
        start: The start.
        stop: The stop.
        parameters: The parameters laid over the strategy's own.
        *extra: Further arguments.
        tickers: The securities.

    Returns:
        The process.
    """
    pinned = folder.parent / f"{folder.name}.yml"
    write_yaml(pinned, parameters, safe=False)
    arguments = ["Backtesting", "--strategy", strategy, "--ticker", tickers, "--timeframe", timeframe, "--start", start, "--stop", stop, "--account-asset", "USD",
                 "--console", "Warning", "--file", "Warning", "--report", "--export", "--parameters", str(pinned), "--run", str(folder), *extra]
    return subprocess.Popen([sys.executable, "-m", "Library.System.Main", *arguments], cwd=traceback_root(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def _trades_(folder: Path) -> int:
    """Count the trades a run exported.

    Args:
        folder: The run folder.
    """
    return len((folder / "Output" / "Export" / "Trades.csv").read_text(encoding="utf-8").splitlines()) - 1

def _different_(first: Path, second: Path) -> list:
    """List the exports that differ between two runs.

    Args:
        first: A run folder.
        second: Another.
    """
    exports = sorted(path.relative_to(first / "Output" / "Export") for path in (first / "Output" / "Export").rglob("*.csv"))
    assert exports
    return [str(path) for path in exports if not filecmp.cmp(first / "Output" / "Export" / path, second / "Output" / "Export" / path, shallow=False)]

@pytest.mark.parametrize("strategy, timeframe, stop, parameters", [("Test", "T100", "2023-01-10", {}), ("Test", "R10", "2023-01-14", {}), ("Context", "M30", "2023-01-14", MIX)], ids=["ticks", "bricks", "mix"])
def test_a_run_on_any_bar_reports_and_repeats_itself(security, tmp_path, strategy, timeframe, stop, parameters):
    """A run on tick bars, on Renko bars or on a mix trades, writes its report and exports the same files when run again."""
    runs = {name: _start_(tmp_path / name, strategy, timeframe, "2023-01-09", stop, parameters) for name in ("First", "Again")}
    assert {name: run.wait(timeout=300) for name, run in runs.items()} == {"First": 0, "Again": 0}
    assert _trades_(tmp_path / "First") > 0 and (tmp_path / "First" / "Output" / "Result.json").is_file()
    assert _different_(tmp_path / "First", tmp_path / "Again") == []

def test_a_window_without_a_bar_ends_normally(security, tmp_path):
    """A day too quiet for one brick of 500 pips ends normally, with a report and no trade, and its manifest says how the strategy was built, which only a finished run tells."""
    assert _start_(tmp_path / "Empty", "Test", "R500", "2023-01-09", "2023-01-09", {}).wait(timeout=300) == 0
    assert _trades_(tmp_path / "Empty") == 0 and (tmp_path / "Empty" / "Output" / "Result.json").is_file()
    assert list(json.loads((tmp_path / "Empty" / "Run.json").read_text(encoding="utf-8"))["Layouts"]) == ["EURUSD"]

def test_a_history_too_short_for_the_warmup_is_told(security, tmp_path):
    """A run that starts a few days into the stored history says how many of the bars its indicators need were found; one with enough history says nothing."""
    with PostgresDatabaseAPI(database="Quant") as db: first = TapeAPI.first(db, security.UID)
    runs = {}
    for name, start in (("Short", first + timedelta(days=5)), ("Enough", first + timedelta(days=365))):
        runs[name] = _start_(tmp_path / name, "Test", "D1", str(start.date()), str((start + timedelta(days=10)).date()), {})
    assert {name: run.wait(timeout=300) for name, run in runs.items()} == {"Short": 0, "Enough": 0}
    told = {name: "Phase Warmup: Short · " in "".join(path.read_text(encoding="utf-8") for path in (tmp_path / name).rglob("*.log")) for name in runs}
    assert told == {"Short": True, "Enough": False}

def test_several_securities_on_bricks_share_one_account_in_time_order(security, tmp_path):
    """Three securities on Renko bars under `Exposure` trade, their account's equity rises in time without repeating a moment, and the named benchmark is drawn."""
    folder = tmp_path / "Several"
    assert _start_(folder, "Test", "R10", "2023-01-09", "2023-01-14", {"PortfolioManagement": {"Portfolio": ["Exposure"]}}, "--benchmark", "EURUSD", tickers="EURUSD,GBPUSD,USDCHF").wait(timeout=300) == 0
    rows = (folder / "Output" / "Export" / "Account" / "Equity.csv").read_text(encoding="utf-8").splitlines()[1:]
    moments = [row.split(",")[0] for row in rows]
    assert len(moments) > 10 and moments == sorted(set(moments))
    logs = "".join(path.read_text(encoding="utf-8") for path in folder.rglob("*.log"))
    assert "Benchmark Operation: Skipped" not in logs
    assert "EURUSD" in (folder / "Output" / "Result.json").read_text(encoding="utf-8")

def test_a_walk_over_bricks_is_refused_by_name(security, tmp_path):
    """A brick's prices are the levels of its box, which nothing traded at, so bricks cannot be the steps a run is filled on."""
    system = BacktestingAPI(strategy=TrendStrategyAPI, security=security, timeframe=_timeframe_("H1"), resolution="R5", parameters=Parameter(TrendStrategyAPI.defaults("Backtesting"), "."), start="2023-01-09", stop="2023-01-10",
                            account=("USD", 10000.0, 30.0, None), report=False, export=False, run=tmp_path / "Bricks", **COSTS)
    with pytest.raises(ValueError, match="Resolution R5: Failed · Due to brick prices"):
        with system: system.run()

def test_an_optimization_searches_one_kind_of_bar_against_another(security, tmp_path):
    """A search of a market's bars scores each kind on its own bars, alone and with workers alike, and a backtest of the winner reproduces its exports."""
    class Search(OptimizationAPI):
        """Optimization that keeps every score."""

        def _sweep_(self, grid, start, stop, tracker):
            """Score a grid and keep the scores by market.

            Args:
                grid: The candidates.
                start: The window's start.
                stop: The window's stop.
                tracker: The progress bar.
            """
            scored = super()._sweep_(grid, start, stop, tracker)
            self.Scores = {candidate.overrides["MarketManagement"]["Signal"][0]: score for candidate, score in scored}
            return scored

    parameters = Parameter(TrendStrategyAPI.defaults("Backtesting") | {"MarketManagement": {"Signal": "M30"}}, ".")
    space, scores = Parameter({"MarketManagement": {"Signal": [SweepAPI("M30", "R10")]}}, "."), {}
    for workers in (1, 2):
        search = Search(strategy=TrendStrategyAPI, security=security, timeframe=_timeframe_("H1"), resolution=MISSING, parameters=parameters, space=space, start="2023-01-02", stop="2023-01-28",
                        account=("USD", 10000.0, 30.0, None), fitness="AccountReturn", workers=workers, report=False, export=True, run=tmp_path / f"Search {workers}", **COSTS)
        with search: search.run()
        scores[workers], winner = search.Scores, search._parameters_.data
    assert set(scores[1]) == {"M30", "R10"} and None not in scores[1].values() and len(set(scores[1].values())) == 2 and scores[1] == scores[2]
    assert winner["MarketManagement"]["Signal"] == [max(scores[1], key=scores[1].get)]
    assert _start_(tmp_path / "Replay", "Trend", "H1", "2023-01-02", "2023-01-28", winner).wait(timeout=300) == 0
    assert _trades_(tmp_path / "Replay") > 0
    assert _different_(tmp_path / "Search 1", tmp_path / "Replay") == [] and _different_(tmp_path / "Search 2", tmp_path / "Replay") == []

def test_a_learning_run_trains_on_its_first_market_and_observes_the_others(security, tmp_path):
    """A learning run on hourly bars with bricks beside them learns once per hourly bar, observes the averages of both and repeats itself."""
    slow = {"ATR": ["ATR", 14], "ER": ["ER", 24], "RVFast": ["RV", 16], "RVSlow": ["RV", 48], "Average": ["SMA", 24]}
    seen = {}
    for name, markets, technical in [("Alone", {"Signal": "H1"}, {"Signal": slow}), ("First", {"Signal": "H1", "Brick": "R10"}, {"Signal": slow, "Brick": {"Average": ["SMA", 8], "Pace": ["ROC", 4]}}), ("Again", {"Signal": "H1", "Brick": "R10"}, {"Signal": slow, "Brick": {"Average": ["SMA", 8], "Pace": ["ROC", 4]}})]:
        _Pupil_.Steps = []
        parameters = Parameter(DDPGStrategyAPI.defaults("Learning") | {"MarketManagement": markets, "TechnicalManagement": technical}, ".")
        system = LearningAPI(strategy=_Pupil_, security=security, timeframe=_timeframe_("H1"), parameters=parameters, start="2023-01-02", stop="2023-01-21", account=("USD", 10000.0, 30.0, None),
                             reward="LogReturn", episodes=1, seed=7, threads=1, report=False, export=True, run=tmp_path / name, **COSTS)
        with system: system.run()
        seen[name] = (_Pupil_.Steps, system.strategy._observation_.shape())
    assert {market for market, _ in seen["First"][0]} == {"Signal"} and seen["First"][0] == seen["Alone"][0]
    # The brick's average gives two features and its pace one
    assert seen["First"][1] == seen["Alone"][1] + 3
    assert _different_(tmp_path / "First", tmp_path / "Again") == [] and seen["First"] == seen["Again"]

def test_the_workers_of_a_search_pay_what_the_search_pays(security, monkeypatch):
    """Two workers score the candidates as a search without workers does, each cost and the delay included."""
    scores, sweep = {}, OptimizationAPI._sweep_
    monkeypatch.setattr(OptimizationAPI, "_sweep_", lambda self, *arguments: scores.setdefault(name, sweep(self, *arguments)))
    costs = {"spread": (SpreadType.Markup, 4.0), "commission": (CommissionType.Lots, 3.0), "swap": (SwapType.Amount, -0.5, -0.5), "slippage": (SlippageType.Impact, 9.0), "delay": 2_000}
    plain = {"slippage": (SlippageType.Off, 0.0), "delay": 0}
    for name, workers, changes in (("Alone", 1, {}), ("Workers", 2, {}), ("Free", 1, {"slippage": plain["slippage"]}), ("Instant", 1, {"delay": plain["delay"]})):
        search = OptimizationAPI(strategy=TrendStrategyAPI, security=security, timeframe=_timeframe_("H1"), resolution=MISSING, parameters=Parameter(TrendStrategyAPI.defaults("Backtesting"), "."),
                                 space=Parameter({"MarketManagement": {"Signal": [SweepAPI("M30", "H1")]}}, "."), start="2023-01-02", stop="2023-01-14", account=("USD", 10000.0, 30.0, None), fitness="AccountReturn",
                                 workers=workers, report=False, export=False, **{**COSTS, **costs, **changes})
        with search: search.run()
    found = {name: sorted((candidate.index, fitness) for candidate, fitness in pairs) for name, pairs in scores.items()}
    assert len(found["Alone"]) == 2 and None not in [fitness for _, fitness in found["Alone"]]
    assert found["Workers"] == found["Alone"] and found["Free"] != found["Alone"] != found["Instant"]

def test_an_optimization_scores_its_candidates_under_the_files_limits(security, tmp_path):
    """A daily loss limit in the parameters changes the candidates' scores, and a backtest of the winner under the same file reproduces the search's exports."""
    scores, trades = {}, {}
    for name, section in (("Free", {}), ("Limited", {"LimitManagement": {"DailyLoss": [0.1]}})):
        search = OptimizationAPI(strategy=TrendStrategyAPI, security=security, timeframe=_timeframe_("H1"), resolution=MISSING, parameters=Parameter(TrendStrategyAPI.defaults("Backtesting") | section, "."),
                                 space=Parameter({"MarketManagement": {"Signal": [SweepAPI("M30", "H1")]}}, "."), start="2023-01-02", stop="2023-01-28", account=("USD", 10000.0, 30.0, None), fitness="AccountReturn",
                                 workers=1, report=False, export=True, run=tmp_path / name, **COSTS)
        with search: search.run()
        scores[name], trades[name] = search.portfolio.Book.Equity, _trades_(tmp_path / name)
        assert _start_(tmp_path / f"{name} Replay", "Trend", "H1", "2023-01-02", "2023-01-28", search._parameters_.data).wait(timeout=300) == 0
        assert _different_(tmp_path / name, tmp_path / f"{name} Replay") == []
    assert scores["Limited"] != scores["Free"] and 0 < trades["Limited"] < trades["Free"]