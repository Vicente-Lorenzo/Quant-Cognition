"""End to end test that skipping the ticks nothing can react to changes no fill."""
import sys
import filecmp
import subprocess

import pytest

from Library.Utility.Path import traceback_root

RUNS = [
    ("stops and targets", "Test", "EURUSD", "Hour", "2023-01-01", "2023-02-01", None),
    ("a trend followed", "Trend", "EURUSD", "Hour", "2023-01-01", "2023-02-01", None),
    ("waiting orders and trailing stops", "Script", "EURUSD", "Hour", "2023-01-09", "2023-01-21", "Tests/Golden/Matrix/Golden 21.yml"),
    ("two timeframes", "Context", "EURUSD", "Minute", "2023-01-02", "2023-01-05", None),
    ("tick bars", "Test", "EURUSD", "T500", "2023-01-09", "2023-01-14", None),
    ("bricks", "Test", "EURUSD", "R10", "2023-01-09", "2023-01-21", None)
]

@pytest.mark.parametrize("label, strategy, tickers, timeframe, start, stop, parameters", RUNS, ids=[run[0] for run in RUNS])
def test_the_full_walk_gives_the_same_fills(tmp_path, label, strategy, tickers, timeframe, start, stop, parameters):
    """A run that skips the ticks nothing can react to exports files identical to those of a run that visits every tick.

    Args:
        tmp_path: Folder that holds the two runs.
        label: What the run covers.
        strategy: The strategy.
        tickers: The securities.
        timeframe: The timeframe.
        start: The start.
        stop: The stop.
        parameters: The parameter file, or `None` for the strategy's own.
    """
    runs = {}
    for resolution in ("Auto", "T1"):
        arguments = ["Backtesting", "--strategy", strategy, "--ticker", tickers, "--timeframe", timeframe, "--start", start, "--stop", stop, "--account-asset", "EUR", "--resolution", resolution,
                     "--console", "Warning", "--file", "Warning", "--export", "--run", str(tmp_path / resolution), *(["--parameters", parameters] if parameters else [])]
        runs[resolution] = subprocess.Popen([sys.executable, "-m", "Library.System.Main", *arguments], cwd=traceback_root(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert {resolution: run.wait(timeout=300) for resolution, run in runs.items()} == {"Auto": 0, "T1": 0}
    skipped, walked = tmp_path / "Auto" / "Output" / "Export", tmp_path / "T1" / "Output" / "Export"
    exports = sorted(path.relative_to(walked) for path in walked.rglob("*.csv"))
    assert any(path.name == "Trades.csv" and len((walked / path).read_text(encoding="utf-8").splitlines()) > 1 for path in exports)
    assert [str(path) for path in exports if not filecmp.cmp(walked / path, skipped / path, shallow=False)] == []