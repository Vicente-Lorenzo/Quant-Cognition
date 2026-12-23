"""End to end test that a backtest revived from its snapshots after a crash produces the same exports as an uninterrupted one."""
import sys
import filecmp
import subprocess

import pytest

from Library.Utility.Path import traceback_root

FLOOR = """
Portfolio: {Strategy: Exposure, MaxPositions: 4, MaxNetCurrencyRisk: 1.5, Ranking: Risk}
Limits: {Positions: 12, Requests: 40}
Mandates:
  Fast: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30}
  Slow: {Strategy: Test, Products: EURUSD, Timeframe: H1, Weight: 0.5, Limits: {Positions: 1, DailyLoss: 0.5}}
  Steps: {Strategy: Test, Products: EURUSD, Timeframe: R10}
"""

RUNS = [
    ("Test every cycle", "Test", "EURUSD", "Hour", "2023-01-01", "2023-03-01", None, 1),
    ("Trend", "Trend", "EURUSD", "Hour", "2023-01-01", "2023-03-01", None, 3),
    ("Script with orders", "Script", "EURUSD", "Hour", "2023-01-09", "2023-01-21", "Tests/Golden/Matrix/Golden 21.yml", 1),
    ("Context on two timeframes", "Context", "EURUSD", "Minute", "2023-01-02", "2023-01-07", None, 7),
    ("DDPG", "DDPG", "EURUSD", "Hour", "2023-01-01", "2023-03-01", "Tests/Golden/Consistency/DDPG/Parameters.yml", 5),
    ("Test on two securities", "Test", "EURUSD,USDJPY", "Hour", "2023-01-01", "2023-02-15", None, 3),
    ("Limits over four securities", "Trend", "EURUSD,GBPUSD,USDJPY,AUDUSD", "Hour", "2023-01-01", "2023-04-01", "Tests/Golden/Matrix/Golden 36.yml", 2),
    ("A portfolio from its file", None, None, None, "2023-01-02", "2023-01-21", FLOOR, 5)
]

def _run_(folder, strategy: str, tickers: str, timeframe: str, start: str, stop: str, parameters, revive: int) -> int:
    """Run a backtest in a subprocess and return its exit code.

    Args:
        folder: Run folder receiving the exports.
        strategy: The strategy; `None` when `parameters` is the text of a file of mandates.
        revive: Number of crashes to simulate and revive from; 0 runs without interruption.
    """
    arguments = ["Backtesting", "--start", start, "--stop", stop, "--account-asset", "EUR", "--console", "Warning", "--file", "Warning", "--export", "--run", str(folder)]
    if strategy is None:
        file = folder.with_suffix(".yml")
        file.write_text(parameters, encoding="utf-8")
        arguments += ["--portfolio", str(file)]
    else: arguments += ["--strategy", strategy, "--ticker", tickers, "--timeframe", timeframe, *(["--parameters", parameters] if parameters else [])]
    if revive: arguments += ["--revive", str(revive)]
    return subprocess.run([sys.executable, "-m", "Library.System.Main", *arguments], cwd=traceback_root(), capture_output=True).returncode

@pytest.mark.parametrize("label, strategy, tickers, timeframe, start, stop, parameters, revive", RUNS, ids=[run[0] for run in RUNS])
def test_a_strategy_crashed_and_restored_from_its_snapshot_trades_as_if_it_never_stopped(tmp_path, label, strategy, tickers, timeframe, start, stop, parameters, revive):
    """A revived backtest exports files identical to those of an uninterrupted run, for each scenario in RUNS."""
    assert _run_(tmp_path / "Plain", strategy, tickers, timeframe, start, stop, parameters, 0) == 0
    assert _run_(tmp_path / "Revived", strategy, tickers, timeframe, start, stop, parameters, revive) == 0
    plain, revived = tmp_path / "Plain" / "Output" / "Export", tmp_path / "Revived" / "Output" / "Export"
    exports = sorted(plain.rglob("*.csv"))
    assert any(path.name == "Trades.csv" for path in exports)
    different = [str(path.relative_to(plain)) for path in exports if not filecmp.cmp(path, revived / path.relative_to(plain), shallow=False)]
    assert different == []