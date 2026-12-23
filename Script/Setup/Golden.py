"""Setup.Golden: records the golden runs the tests compare the engine against.

For each entry of the matrix it runs the backtest in cTrader (the online run), stores its inputs and exports under `Tests/Golden/Online`, then replays the same account, window and inputs in the Python engine (the offline twin) and stores that under `Tests/Golden/Offline`.
"""
import re
import sys
import json
import uuid
import subprocess
from typing import Union
from pathlib import Path
from datetime import datetime, timedelta
from argparse import ArgumentParser, Namespace
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Market.Tape import TapeAPI
from Library.Utility.Typing import MISSING
from Library.Database import PostgresDatabaseAPI
from Library.Utility.Command import CommandAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Markets import MarketsAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import epoch_to_datetime
from Library.System.Automate import AutomateAPI, OutcomeAPI
from Library.Utility.Path import inspect_temporary, traceback_root
from Library.Utility.IO import copy, copy_tree, mkdir, read_yaml, remove, write_yaml

class GoldenCommandAPI(CommandAPI):
    """The command that records the online and offline goldens of the matrix, several in parallel."""

    def __init__(self) -> None:
        """Names the command `Golden`."""
        super().__init__(name="Golden")
        self._golden_ = traceback_root() / "Tests" / "Golden"

    @staticmethod
    def _bar_(log: str, label: str, ticker: str = "") -> datetime:
        """Finds a bar's time in a run log.

        Args:
            log: The log text.
            label: The log label preceding the time.
            ticker: The ticker to prefer when the log names several.

        Returns:
            The time.
        """
        found = re.search(rf"{label} (\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d) · {re.escape(ticker)}\b", log) if ticker else None
        found = found or re.search(rf"{label} (\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d)", log)
        return datetime.strptime(found.group(1), "%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _closing_(provider: str, ticker: str, boundary: datetime) -> datetime:
        """Finds when the first tick after a boundary arrives, to end the offline replay exactly where the online run did.

        Args:
            provider: The security's provider.
            ticker: The security's ticker.
            boundary: The end of the last bar.

        Returns:
            The first tape time within the next week, plus one microsecond.
        """
        with PostgresDatabaseAPI(database="Quant") as db:
            security = SecurityAPI(Provider=provider, Ticker=ticker, db=db, autoload=True)
            tape = TapeAPI.read(db, security.UID, boundary, boundary + timedelta(days=7))
        return epoch_to_datetime(int(tape.Stamps[0])) + timedelta(microseconds=1)

    @staticmethod
    def _clear_(folder: Path) -> None:
        """Empties a folder.

        Args:
            folder: The folder, recreated empty.
        """
        remove(folder, safe=False)
        mkdir(folder, safe=False)

    @staticmethod
    def _inputs_(run: Path, target: Path, several: bool) -> None:
        """Copies the parameters and contract inputs between a run and a golden folder.

        Args:
            run: The run folder.
            target: The golden folder.
            several: True for a multi-ticker run, whose inputs are folders.
        """
        for name in ("Parameters", "Contract"):
            if several: copy_tree(target / name, run / "Input" / name, safe=False)
            else: copy(target / f"{name}.yml", run / "Input" / f"{name}.yml", safe=False)

    @staticmethod
    def _exports_(source: Path, target: Path, tickers: list) -> None:
        """Copies a run's CSV exports to a golden folder.

        Args:
            source: The run's export folder.
            target: The golden folder.
            tickers: The run's tickers; several mean per-ticker folders and a shared account net.
        """
        names = ("Trades", "Positions", "Orders", "Deals", "Net")
        if len(tickers) > 1:
            copy(target / "Account" / "Net.csv", source / "Account" / "Net.csv", safe=False)
            for ticker in tickers:
                for name in names: copy(target / ticker / f"{name}.csv", source / ticker / f"{name}.csv", safe=False)
        else:
            for name in names: copy(target / f"{name}.csv", source / f"{name}.csv", safe=False)

    def _pin_(self, name: str, entry: dict) -> Path:
        """Returns the parameters pinned for a golden, writing the strategy's realtime defaults when none is.

        Args:
            name: The golden's name.
            entry: Its matrix entry.
        """
        pin = self._golden_ / "Matrix" / (name if entry.get("Symbols") and not (self._golden_ / "Matrix" / f"{name}.yml").is_file() else f"{name}.yml")
        if not pin.exists(): write_yaml(pin, CatalogAPI.CATALOG[entry["Strategy"]].defaults("Realtime"), safe=False)
        return pin

    @staticmethod
    def _until_(outcome: OutcomeAPI) -> Union[datetime, None]:
        """Finds where a stopped online run ended.

        Args:
            outcome: The online run's outcome.

        Returns:
            One millisecond after the last close in the report when the log shows the backtest was stopped; None otherwise.
        """
        if outcome.Report is None or "Backtesting STOPPED" not in outcome.Log.read_text(encoding="utf-8", errors="replace"): return None
        closes = [item["closeTime"] for item in json.loads(outcome.Report.read_text(encoding="utf-8-sig")).get("history", {}).get("items", [])]
        return epoch_to_datetime(max(closes)) + timedelta(milliseconds=1) if closes else None

    def _twin_(self, name: str, run: Path, balance: float, until: Union[datetime, None]) -> int:
        """Replays an online run in the Python engine and stores the result as the offline golden.

        Args:
            name: The golden's name.
            run: The online run folder.
            balance: The account's starting balance.
            until: Where the online run stopped, or None to end at the last bar's close.

        Returns:
            The number of trades the engine produced.

        Raises:
            RuntimeError: When the engine run failed.
        """
        manifest = json.loads((run / "Run.json").read_text(encoding="utf-8"))
        tickers, log = manifest["Ticker"].split(","), (run / "Run.log").read_text(encoding="utf-8", errors="replace")
        several, offline = len(tickers) > 1, self._golden_ / "Offline" / name
        minutes = TimeframeAPI(UID=TimeframeAPI.normalize(manifest["Timeframe"])).Minutes
        self._clear_(offline)
        self._inputs_(run, offline, several)
        scope = manifest["Scope"][tickers[0]] if several else manifest["Scope"]
        # A run that starts from the stored ticks goes on from the last bar of its history until the last thing it was told; one that waits for bars has its first and last
        chart = manifest["Timeframe"]
        if "Phase Warmup: Loaded" in log:
            # The engine always steps on its chart too, which may be finer or coarser than anything the strategy hears
            markets = read_yaml(offline / ("Parameters" if several else "") / f"{tickers[0] if several else 'Parameters'}.yml", safe=False).get("MarketManagement")
            chart = min(TimeframeAPI(UID=market.Timeframes[0]) for market in MarketsAPI.declare(markets, TimeframeAPI.normalize(chart)) if not market.Securities).UID
            start, last = (datetime.fromisoformat(re.search(rf"{label} (\S+ \S+)", log).group(1)) for label in ("Phase Warmup: Last Bar", "Phase Execution: Last Batch"))
            stop = until or last + timedelta(milliseconds=1)
        else:
            start = self._bar_(log, "Phase Execution: First Bar") - timedelta(minutes=minutes) if several else self._bar_(log, "Phase Warmup: First Bar")
            stop = until or self._closing_(scope[0], tickers[0], self._bar_(log, "Phase Execution: Last Bar") + timedelta(minutes=minutes))
        relative = offline.relative_to(traceback_root()).as_posix()
        parameters, contract = (f"{relative}/Parameters", f"{relative}/Contract") if several else (f"{relative}/Parameters.yml", f"{relative}/Contract.yml")
        build = inspect_temporary("Golden", uuid.uuid4().hex)
        command = ["Backtesting", "--strategy", manifest["Strategy"], "--provider", manifest["Provider"], "--ticker", manifest["Ticker"], "--timeframe", chart, "--start", start.isoformat(sep=" "), "--stop", stop.isoformat(sep=" "),
                   "--account-asset", manifest["Currency"], "--account-balance", f"{balance:g}", "--account-leverage", f"{manifest['Leverage']:g}", "--account-stop-out-level", f"{manifest['StopOut']:g}", "--account-margin-mode", manifest["MarginMode"],
                   "--account-type", manifest["AccountType"], "--account-digits", str(manifest["AssetDigits"]), "--console", "Warning", "--file", "Warning", "--storage", "Warning", "--export", "--parameters", parameters, "--contract", contract, "--description", name, "--run", str(build)]
        process = subprocess.run([sys.executable, "-m", "Library.System.Main", *command], cwd=traceback_root(), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if process.returncode: raise RuntimeError(f"Golden Twin: Failed ({name}) · {process.stderr[-800:]}")
        copy(offline / "Run.json", build / "Run.json", safe=False)
        self._exports_(build / "Output" / "Export", offline, tickers)
        remove(build, safe=False)
        return sum(max(0, len((offline / (f"{ticker}/" if several else "") / "Trades.csv").read_text(encoding="utf-8").splitlines()) - 1) for ticker in tickers)

    def online(self, automate: AutomateAPI, name: str, entry: dict) -> OutcomeAPI:
        """Runs one matrix entry as a backtest in cTrader.

        Args:
            automate: The cTrader automation.
            name: The golden's name.
            entry: Its matrix entry.

        Returns:
            The run's outcome.
        """
        asset, kind, leverage = entry["Account"]
        pin = self._pin_(name, entry).relative_to(traceback_root()).as_posix()
        parameters = {"Strategy": entry["Strategy"], "SymbolText": ",".join(entry.get("Symbols") or []), "Parameters": pin}
        account = automate.demo(asset=asset, kind=kind, leverage=leverage)
        return automate.backtest(account=account, symbol=entry["Chart"], period=entry["Timeframe"], start=entry["Window"][0], stop=entry["Window"][1], description=name, parameters=parameters, balance=float(entry.get("Balance", 10000.0)))

    def _attempt_(self, automate: AutomateAPI, name: str, entry: dict) -> tuple[bool, str]:
        """Records one golden, turning a failure into a result.

        Args:
            automate: The cTrader automation.
            name: The golden's name.
            entry: Its matrix entry.

        Returns:
            Whether it succeeded and the line to print.
        """
        try: return True, self._record_(automate, name, entry)
        except Exception as error: return False, f"{name}: Failed · {error}"

    def _record_(self, automate: AutomateAPI, name: str, entry: dict) -> str:
        """Runs one golden online, stores it and replays it offline.

        Args:
            automate: The cTrader automation.
            name: The golden's name.
            entry: Its matrix entry.

        Returns:
            A line comparing the online and offline trade counts.

        Raises:
            RuntimeError: When the online run failed.
        """
        outcome = self.online(automate, name, entry)
        if outcome.Code != 0 or outcome.Run is None: raise RuntimeError(f"Golden Record: Failed ({name}) · {outcome.Log}")
        manifest = json.loads((outcome.Run / "Run.json").read_text(encoding="utf-8"))
        tickers, online = manifest["Ticker"].split(","), self._golden_ / "Online" / name
        self._clear_(online)
        copy(online / "Run.json", outcome.Run / "Run.json", safe=False)
        self._inputs_(outcome.Run, online, len(tickers) > 1)
        self._exports_(outcome.Run / "Output" / "Export", online, tickers)
        recorded = sum(max(0, len((online / (f"{ticker}/" if len(tickers) > 1 else "") / "Trades.csv").read_text(encoding="utf-8").splitlines()) - 1) for ticker in tickers)
        replayed = self._twin_(name, outcome.Run, float(entry.get("Balance", 10000.0)), self._until_(outcome))
        return f"{name}: {manifest['Ticker']} · {manifest['Currency']} {manifest['AccountType']} 1:{manifest['Leverage']:g} · trades cTrader {recorded} · engine {replayed}"

    def matrix(self) -> dict:
        """Returns the matrix of goldens, from `Tests/Golden/Matrix.yml`."""
        return read_yaml(self._golden_ / "Matrix.yml", safe=False)

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the arguments.

        Args:
            parser: The parser to fill.
        """
        parser.add_argument("--only", default=MISSING, help="Golden names separated by , · every one of the matrix when absent")
        parser.add_argument("--workers", type=int, default=3)
        parser.add_argument("--timeout", type=float, default=3600.0)

    def run(self, args: Namespace) -> int:
        """Records the chosen goldens, `--workers` at a time.

        Args:
            args: The parsed arguments.

        Returns:
            The exit code: 1 when any failed, else 0.

        Raises:
            LookupError: When a named golden is not in the matrix.
        """
        log = LoggingAPI()
        log.console.set_level(VerboseLevel.Warning)
        matrix = self.matrix()
        names = [name.strip() for name in args.only.split(",")] if args.only else list(matrix)
        unknown = [name for name in names if name not in matrix]
        if unknown: raise LookupError(f"Golden Record: Refused · Unknown {' · '.join(unknown)}")
        automate, failed = AutomateAPI(timeout=args.timeout), 0
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for recorded, line in pool.map(lambda name: self._attempt_(automate, name, matrix[name]), names):
                failed += not recorded
                print(line, flush=True)
        return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(GoldenCommandAPI().main())