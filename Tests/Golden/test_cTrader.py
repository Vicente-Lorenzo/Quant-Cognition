import json

import pytest

from Library.System.Automate import AutomateAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Path import traceback_root
from Script.Setup.Golden import GoldenCommandAPI

ROOT = traceback_root()
ONLINE = sorted((ROOT / "Tests" / "Golden" / "Online").glob("Golden *"))
WINDOWS = {"Golden 4": ("01/01/2015", "01/01/2026")}

@pytest.fixture(scope="module")
def automate() -> AutomateAPI:
    return AutomateAPI(timeout=4 * 3600)

def _rows_(path, drop: bool) -> list:
    rows = path.read_text(encoding="utf-8").splitlines()
    return [row.split(",", 1)[1] for row in rows] if drop else rows

def _differences_(recorded, produced) -> list:
    differences = []
    for file in sorted(recorded.rglob("*.csv")):
        other = produced / file.relative_to(recorded)
        if not other.is_file():
            differences.append(f"{file.relative_to(recorded).as_posix()} missing")
            continue
        expected = _rows_(file, False)
        drop = not expected[0].startswith("Security,") and other.read_text(encoding="utf-8").startswith("Security,")
        if _rows_(other, drop) != expected: differences.append(f"{file.relative_to(recorded).as_posix()} differs")
    return differences

@pytest.mark.parametrize("golden", ONLINE, ids=lambda golden: golden.name)
def test_an_online_golden_runs_again_in_ctrader_as_recorded(golden, automate):
    recorder = GoldenCommandAPI()
    matrix = recorder.matrix()
    if golden.name in matrix:
        outcome = recorder.online(automate, golden.name, matrix[golden.name])
        assert outcome.Code == 0 and outcome.Run is not None, outcome.Log
        assert _differences_(golden, outcome.Run / "Output" / "Export") == []
        return
    manifest = json.loads((golden / "Run.json").read_text(encoding="utf-8"))
    tickers = manifest["Ticker"].split(",")
    chart = manifest.get("Chart") or tickers[0]
    start, stop = WINDOWS.get(golden.name, ("01/01/2023", "01/01/2024"))
    account = automate.demo(asset=manifest["Currency"], kind=manifest["AccountType"])
    parameters = {"Strategy": manifest["Strategy"], "SymbolText": ",".join(ticker for ticker in tickers if ticker != chart)}
    outcome = automate.backtest(account=account, symbol=chart, period=TimeframeAPI.normalize(manifest["Timeframe"]).value.lower(), start=start, stop=stop, description=golden.name, parameters=parameters)
    assert outcome.Code == 0 and outcome.Run is not None, outcome.Log
    assert _differences_(golden, outcome.Run / "Output" / "Export") == []