"""Drives cTrader's command line (`ctrader-cli`): `AutomateAPI` backtests, optimizes and runs the Connector cBot on an account and returns an `OutcomeAPI` naming the log, the report and the runs the cBot started."""
import os
import json
import time
import subprocess
from enum import Enum
from pathlib import Path
from datetime import date, datetime
from dataclasses import dataclass
from contextlib import contextmanager
from typing import Callable, Union

import psutil

from Library.Book.Account import AccountAPI
from Library.Credential import VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Library.Protocol.Transport import TransportAPI
from Library.System.System import SystemAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.IO import mkdir, read_json, write_json
from Library.Utility.Path import inspect_local, inspect_temporary, traceback_root
from Library.Utility.Pipe import PipeAPI
from Library.Utility.Runtime import await_exit, terminate, windowless
from Library.Utility.Typing import MISSING, Missing

@dataclass(frozen=True)
class OutcomeAPI:
    """What a cTrader command line run left behind.

    `Code` is the exit code of the command, `Log` its console log, `Report` the report file when one was written, and `Runs` the
    folders of the system runs the cBot started, in the order they started.
    """

    Code: int
    Log: Path
    Report: Union[Path, None]
    Runs: tuple

    @property
    def Run(self) -> Union[Path, None]:
        """The last system run the cBot started, or `None` when it started none."""
        return self.Runs[-1] if self.Runs else None

class AutomateAPI:
    """Runs the Connector cBot through cTrader's command line, never on a live account unless asked to.

    The account's credentials come from the vault and reach the command line through a pipe, never as an argument. Accounts
    must belong to the Book mirror, and only demo ones are accepted unless `live` is set.
    """

    def __init__(self, *, credential: str = "cTrader CLI", database: str = "Quant", executable: Union[Path, str, Missing] = MISSING, algo: Union[Path, str, Missing] = MISSING, runs: Union[Path, str, Missing] = MISSING, live: bool = False, timeout: float = 3600.0) -> None:
        """Locates the command line and the cBot, and opens the vault.

        Args:
            credential: The name of the Spotware credential in the vault.
            database: The database holding the vault and the Book mirror.
            executable: The `ctrader-cli` executable; the latest installed one when missing.
            algo: The Connector cBot's `.algo` file; the repository's own build when missing.
            runs: The folder the system runs are written to; the temporary `Runs` folder when missing.
            live: Whether a live account is accepted.
            timeout: The longest wait in seconds for a command and for its Python runs to end.
        """
        self._credential_ = credential
        self._database_ = database
        self._vault_ = VaultAPI(database=database)
        self._executable_ = Path(executable) if executable else self.locate()
        self._algo_ = Path(algo) if algo else traceback_root() / "Sources" / "Robots" / "Connector.algo"
        self._folder_ = Path(runs) if runs else inspect_temporary(SystemAPI.RUNS)
        self._live_ = live
        self._timeout_ = timeout
        self._accounts_: Union[list, None] = None
        self._log_ = LoggingAPI()

    @staticmethod
    def _masked_(account: int) -> str:
        """Hides an account number but its last three digits for logs and errors.

        Args:
            account: The account number.
        """
        return f"…{str(account)[-3:]}"

    @staticmethod
    def _stem_(name: str) -> str:
        """Names the files of one command, in the temporary `Automate` folder.

        Args:
            name: The command's description.

        Returns:
            The path without extension, led by the UTC time.
        """
        return str(inspect_temporary("Automate", f"{utc_now():%Y%m%d-%H%M%S} {name}"))

    @staticmethod
    def _date_(value: Union[date, datetime, str]) -> str:
        """Writes a date the way the command line reads it.

        Args:
            value: A date, a datetime or text, which passes unchanged.

        Returns:
            `dd/mm/yyyy`, with ` HH:MM` when the datetime has a time.
        """
        if isinstance(value, str): return value
        if isinstance(value, datetime) and value.time() != datetime.min.time(): return f"{value:%d/%m/%Y %H:%M}"
        return f"{value:%d/%m/%Y}"

    @staticmethod
    def _value_(value) -> str:
        """Writes a parameter value the way the command line reads it.

        Args:
            value: A boolean, an enumeration, a list or tuple, or any other value.

        Returns:
            Booleans in lowercase, enumerations by name, sequences joined by `,`, anything else as text.
        """
        if isinstance(value, bool): return str(value).lower()
        if isinstance(value, Enum): return value.name
        if isinstance(value, (list, tuple)): return ",".join(AutomateAPI._value_(each) for each in value)
        return str(value)

    @classmethod
    def _parameters_(cls, parameters: dict) -> list[str]:
        """Turns the cBot's parameters into command line options.

        Args:
            parameters: The parameters by name.

        Returns:
            One `--name=value` per parameter whose text is not empty.
        """
        return [f"--{name}={text}" for name, text in ((name, cls._value_(value)) for name, value in parameters.items()) if text]

    @staticmethod
    def _settings_(period: str, description: str, parameters: Union[dict, Missing]) -> dict:
        """Builds the cBot's parameters of a run.

        Args:
            period: The chart's timeframe.
            description: The run's description, by which its folders are found afterwards.
            parameters: The caller's parameters, which may override `Terminal` and `TimeframePicker`.

        Returns:
            The parameters, the description last.
        """
        return {"Terminal": False, "TimeframePicker": period, **(parameters or {}), "Description": description}

    @classmethod
    def _sweep_(cls, settings: dict, sweep: dict) -> dict:
        """Builds the parameter file of an optimization.

        Args:
            settings: The cBot's parameters.
            sweep: The parameters to optimize: a `(min, max, step)` tuple for a range, any other sequence for a list of values.

        Returns:
            The `parameters` entries: the fixed ones, then the ranges, then the lists.
        """
        fixed = [{"Name": name, "Value": text, "Optimize": False} for name, text in ((name, cls._value_(value)) for name, value in settings.items() if name not in sweep) if text]
        ranges = [{"Name": name, "Optimize": True, "Min": cls._value_(values[0]), "Max": cls._value_(values[1]), "Step": cls._value_(values[2])} for name, values in sweep.items() if isinstance(values, tuple)]
        choices = [{"Name": name, "Optimize": True, "Values": [cls._value_(value) for value in values]} for name, values in sweep.items() if not isinstance(values, tuple)]
        return {"parameters": fixed + ranges + choices}

    @staticmethod
    def _decoded_(text: str):
        """Reads the first JSON value in a command's output.

        Args:
            text: The output, which may carry text before the JSON.

        Returns:
            The decoded value.

        Raises:
            ValueError: If the output holds no JSON.
        """
        for index, character in enumerate(text):
            if character not in "{[": continue
            try: return json.JSONDecoder().raw_decode(text, index)[0]
            except ValueError: continue
        raise ValueError(f"Automate Output: Failed · No JSON ({text.strip()[:200]})")

    @staticmethod
    def _identifier_(run: Path) -> Union[str, None]:
        """Reads the identifier the connector uses for a system run.

        Args:
            run: The run folder.

        Returns:
            The `--iid` of the command in the run's manifest, or `None` when it has none.
        """
        arguments = read_json(run / SystemAPI.MANIFEST).get("Command", "").split()
        return arguments[arguments.index("--iid") + 1].strip('"') if "--iid" in arguments else None

    @staticmethod
    def _alive_(identifier: str) -> list[int]:
        """Finds the Python processes of a run.

        Args:
            identifier: The run's identifier.

        Returns:
            The ids of the Python processes whose command line holds the identifier, this process excluded.
        """
        own = os.getpid()
        return [process.info["pid"] for process in psutil.process_iter(["pid", "name", "cmdline"]) if process.info["pid"] != own and (process.info["name"] or "").lower().startswith("python") and identifier in " ".join(process.info["cmdline"] or [])]

    def _command_(self, arguments: list) -> list[str]:
        """Builds a command line.

        Args:
            arguments: The command and its arguments.

        Returns:
            The executable followed by the arguments as text.
        """
        return [str(self._executable_), *(str(argument) for argument in arguments)]

    def _arguments_(self, command: str, *, account: int, symbol: str, period: str, description: str, parameters: Union[dict, Missing]) -> list:
        """Builds the arguments that start the cBot.

        Args:
            command: The command line command (`backtest`, `optimize` or `run`).
            account: The account number.
            symbol: The chart's symbol.
            period: The chart's timeframe.
            description: The run's description.
            parameters: The cBot's parameters.

        Returns:
            The command, the cBot, its options and its parameters.
        """
        return [command, self._algo_, "--full-access", "--exit-on-stop", f"--account={account}", f"--symbol={symbol}", f"--period={period}", *self._parameters_(self._settings_(period, description, parameters))]

    def _identity_(self) -> tuple[str, bytes]:
        """Reads the Spotware identity from the vault.

        Returns:
            The cTrader ID and its secret, encoded.

        Raises:
            LookupError: If the vault has no such credential.
        """
        with self._vault_.scope(): values = self._vault_.resolve(service="Spotware", name=self._credential_, by=self._vault_.administrator())
        if not values: raise LookupError(f"Credential Resolve: Failed · No Spotware · {self._credential_} credential in the vault")
        return values["Identifier"], values["Secret"].Value.encode("utf-8")

    @contextmanager
    def _launched_(self, arguments: list, log: Path):
        """Starts the command line with the account's credentials and stops it on exit.

        The secret goes through a pipe that only the launched process may read, and the command's output goes to a log file. A
        command still running when the block ends is terminated.

        Args:
            arguments: The command and its arguments.
            log: The file the output is written to.

        Yields:
            The process.
        """
        identifier, secret = self._identity_()
        mkdir(log.parent, safe=False)
        with PipeAPI(secret) as pipe, open(log, "w", encoding="utf-8", errors="replace") as output:
            process = subprocess.Popen(self._command_([*arguments, f"--ctid={identifier}", f"--pwd-file={pipe.Path}"]), stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | windowless().get("creationflags", 0))
            pipe.admit(process.pid)
            try: yield process
            finally:
                if process.poll() is None: terminate(process.pid)

    def _called_(self, arguments: list, name: str) -> str:
        """Runs a command that does not trade and returns its output.

        Args:
            arguments: The command and its arguments.
            name: The command's name, for the log file and the errors.

        Returns:
            The output.

        Raises:
            RuntimeError: If the command exits with an error.
        """
        log = Path(f"{self._stem_(name)}.log")
        with self._launched_(arguments, log) as process: code = process.wait(timeout=self._timeout_)
        text = log.read_text(encoding="utf-8", errors="replace")
        if code: raise RuntimeError(f"Automate {name.title()}: Failed · Exit {code} · {log}")
        return text

    def _listed_(self, account: int) -> Union[dict, None]:
        """Reads an account from the Book mirror.

        Args:
            account: The account number.

        Returns:
            The account's row, or `None` when the mirror has no such account.
        """
        with PostgresDatabaseAPI(database=self._database_) as db:
            condition, parameters = db.where(Number=int(account))
            return db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition=condition, parameters=parameters)

    def _admit_(self, account: int) -> None:
        """Checks that an account may be used.

        Args:
            account: The account number.

        Raises:
            LookupError: If the account is not in the Book mirror.
            PermissionError: If the account is not a demo one and `live` is not set.
        """
        listed = self._listed_(account)
        if listed is None: raise LookupError(f"Automate Account: Refused · Not an account of the Book mirror ({self._masked_(account)})")
        if listed.get("Environment") != "Demo" and not self._live_: raise PermissionError(f"Automate Account: Refused · A live account ({self._masked_(account)}) · Demo accounts only unless live=True")

    def _runs_(self, description: str, started: datetime, launched: float) -> list[Path]:
        """Finds the system runs a command started.

        Args:
            description: The command's description, which the runs carry in their manifest.
            started: When the command started.
            launched: The same moment as a file time, to skip older folders cheaply.

        Returns:
            The run folders, in the order they started.
        """
        found = []
        for folder in self._folder_.iterdir():
            manifest = folder / SystemAPI.MANIFEST
            if folder.stat().st_mtime < launched or not manifest.is_file(): continue
            data = read_json(manifest)
            if data.get("Description") == description and datetime.fromisoformat(data.get("StartedAt", "1970-01-01")) >= started: found.append((data["StartedAt"], folder))
        return [folder for _, folder in sorted(found)]

    def _settle_(self, runs: list[Path]) -> None:
        """Waits until the Python processes of the runs have ended.

        Args:
            runs: The run folders.

        Raises:
            TimeoutError: If a process still runs after the timeout.
        """
        deadline = time.monotonic() + self._timeout_
        for identifier in filter(None, map(self._identifier_, runs)):
            # Asked again after each wait: a process that ended may have left another behind
            while alive := self._alive_(identifier):
                if await_exit(alive, deadline - time.monotonic()): raise TimeoutError(f"Automate Run: Failed · Python still running after {self._timeout_:.0f}s ({identifier})")

    def _interrupt_(self, process: subprocess.Popen, runs: list[Path]) -> None:
        """Stops a running cBot, asking it first.

        The cBot is asked through its runs' stop events, which lets it close its positions and its run cleanly; it is terminated
        only when it has no run to ask or does not stop within the timeout.

        Args:
            process: The command line process.
            runs: The runs the cBot started.
        """
        if any([TransportAPI.stop(identifier) for identifier in filter(None, map(self._identifier_, runs))]):
            try:
                process.wait(timeout=self._timeout_)
                return
            except subprocess.TimeoutExpired: pass
        self._log_.warning(lambda: f"Automate Stop: Failed · The cBot did not stop on request · Terminating {process.pid}")
        terminate(process.pid)

    def _execute_(self, arguments: list, *, account: int, description: str, stem: str, report: Union[Path, Missing] = MISSING, duration: Union[float, Missing] = MISSING) -> OutcomeAPI:
        """Runs one command on an account and collects its outcome.

        Args:
            arguments: The command and its arguments.
            account: The account number.
            description: The run's description.
            stem: The path, without extension, of the command's files.
            report: The report file the command writes.
            duration: The seconds to let the cBot run before stopping it; when missing, the command runs to its end within the timeout.

        Returns:
            The outcome, with the report only if the command wrote it.

        Raises:
            LookupError: If the account is not in the Book mirror.
            PermissionError: If the account is a live one and `live` is not set.
            subprocess.TimeoutExpired: If a command without a duration outlasts the timeout.
            TimeoutError: If a Python run outlasts the timeout.
        """
        self._admit_(account)
        started, launched, log = utc_now(), time.time(), Path(f"{stem}.log")
        self._log_.info(lambda: f"Automate Run: Launched ({description}) · {arguments[0].title()} · {self._masked_(account)}")
        with self._launched_(arguments, log) as process:
            try: process.wait(timeout=duration if duration else self._timeout_)
            except subprocess.TimeoutExpired:
                if not duration: raise
                self._interrupt_(process, self._runs_(description, started, launched))
        runs = self._runs_(description, started, launched)
        self._settle_(runs)
        outcome = OutcomeAPI(Code=process.returncode, Log=log, Report=report if report and report.is_file() else None, Runs=tuple(runs))
        self._log_.info(lambda: f"Automate Run: Completed ({description}) · Exit {outcome.Code} · {len(runs)} Run(s)")
        return outcome

    @staticmethod
    def locate() -> Path:
        """Finds the newest installed command line.

        Returns:
            The path of `ctrader-cli.exe`.

        Raises:
            FileNotFoundError: If cTrader has no installation.
        """
        installs = sorted(inspect_local("Spotware", "cTrader").glob("*/ctrader-cli.exe"), key=lambda path: path.stat().st_mtime)
        if not installs: raise FileNotFoundError("Automate Lookup: Failed · No ctrader-cli.exe under Spotware/cTrader")
        return installs[-1]

    def accounts(self) -> list[dict]:
        """Lists the accounts of the cTrader ID, asking the command line once.

        Returns:
            The accounts as the command line reports them.
        """
        if self._accounts_ is None: self._accounts_ = list(self._decoded_(self._called_(["accounts"], "accounts")))
        return self._accounts_

    def demo(self, *, asset: str, kind: str = "Hedged", leverage: Union[float, Missing] = MISSING, provider: str = "Spotware(cTrader)") -> int:
        """Finds a demo account of the Book mirror.

        Args:
            asset: The account's currency.
            kind: The account type.
            leverage: The leverage to require; when missing, any.
            provider: The provider's UID in the mirror.

        Returns:
            The number of the account with the highest leverage, the lowest number on a tie.

        Raises:
            LookupError: If no account matches.
        """
        with PostgresDatabaseAPI(database=self._database_) as db:
            condition, parameters = db.where(Provider=provider, Environment="Demo", AccountType=kind, Asset=asset, **({"Leverage": float(leverage)} if leverage else {}))
            rows = db.records(schema=AccountAPI.Schema, table=AccountAPI.Table, condition=condition, order='"Leverage" DESC, "Number" ASC', parameters=parameters)
        if not rows: raise LookupError(f"Automate Account: Failed · No {provider} {kind} demo account in {asset}{f' at 1:{leverage:g}' if leverage else ''}")
        return int(rows[0]["Number"])

    def metadata(self) -> dict:
        """Reads the cBot's metadata from its `.algo` file.

        Returns:
            The metadata the command line prints.
        """
        process = subprocess.run(self._command_(["metadata", self._algo_]), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout_, **windowless())
        return self._decoded_(process.stdout)

    def build(self, project: Union[Path, str, Missing] = MISSING) -> dict:
        """Builds the cBot's project.

        Args:
            project: The solution to build; the repository's Connector when missing.

        Returns:
            The build result the command line prints.

        Raises:
            RuntimeError: If the build fails.
        """
        project = Path(project) if project else traceback_root() / "Sources" / "Robots" / "Connector" / "Connector.sln"
        process = subprocess.run(self._command_(["build", project, "-q"]), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout_, **windowless())
        result = self._decoded_(process.stdout)
        if not result.get("success"): raise RuntimeError(f"Automate Build: Failed · {' · '.join(str(error) for error in result.get('errors') or []) or process.stdout.strip()[-400:]}")
        self._log_.info(lambda: f"Automate Build: Completed ({project.name})")
        return result

    def backtest(self, *, account: int, symbol: str, period: str, start: Union[date, datetime, str], stop: Union[date, datetime, str], description: str, parameters: Union[dict, Missing] = MISSING, balance: float = 10000.0, data: str = "ticks") -> OutcomeAPI:
        """Runs cTrader's backtest of the cBot.

        Args:
            account: The account number.
            symbol: The chart's symbol.
            period: The chart's timeframe.
            start: The first day.
            stop: The last day.
            description: The run's description.
            parameters: The cBot's parameters.
            balance: The starting balance.
            data: The data mode, `ticks` by default.

        Returns:
            The outcome; its report is cTrader's JSON report.
        """
        stem = self._stem_(description)
        report = Path(f"{stem}.json")
        arguments = self._arguments_("backtest", account=account, symbol=symbol, period=period, description=description, parameters=parameters)
        arguments += [f"--start={self._date_(start)}", f"--end={self._date_(stop)}", f"--data-mode={data}", f"--balance={balance:.2f}", "--commission-auto", "--precise-conversion", f"--report-json={report}"]
        return self._execute_(arguments, account=account, description=description, stem=stem, report=report)

    def optimize(self, *, account: int, symbol: str, period: str, start: Union[date, datetime, str], stop: Union[date, datetime, str], description: str, sweep: dict, parameters: Union[dict, Missing] = MISSING, balance: float = 10000.0, data: str = "ticks", method: str = "grid", cores: Union[int, Missing] = MISSING) -> OutcomeAPI:
        """Runs cTrader's optimization of the cBot.

        Args:
            account: The account number.
            symbol: The chart's symbol.
            period: The chart's timeframe.
            start: The first day.
            stop: The last day.
            description: The run's description.
            sweep: The parameters to optimize, as `_sweep_` reads them.
            parameters: The cBot's fixed parameters.
            balance: The starting balance.
            data: The data mode, `ticks` by default.
            method: The optimization method, `grid` by default.
            cores: The cores to use; when missing, the command's default.

        Returns:
            The outcome; its report is the optimization result file.
        """
        stem = self._stem_(description)
        settings, report = Path(f"{stem}.optset"), Path(f"{stem}.optres")
        write_json(settings, self._sweep_(self._settings_(period, description, parameters), sweep), safe=False)
        arguments = [argument for argument in self._arguments_("optimize", account=account, symbol=symbol, period=period, description=description, parameters=parameters) if not str(argument).startswith("--period=")]
        arguments += [f"--timeframe={period}", f"--params={settings}", f"--start={self._date_(start)}", f"--end={self._date_(stop)}", f"--data-mode={data}", f"--balance={balance:.2f}", "--commission-auto", "--precise-conversion", f"--method={method}", f"--optres={report}"]
        if cores: arguments.append(f"--cores={cores}")
        return self._execute_(arguments, account=account, description=description, stem=stem, report=report)

    def deploy(self, *, account: int, symbol: str, period: str, description: str, stopping: Callable[[], bool], parameters: Union[dict, Missing] = MISSING, poll: float = 10.0) -> OutcomeAPI:
        """Runs the cBot until the caller asks it to stop.

        Args:
            account: The account number.
            symbol: The chart's symbol.
            period: The chart's timeframe.
            description: The run's description.
            stopping: Asked every `poll` seconds; the cBot is stopped once it returns `True`.
            parameters: The cBot's parameters.
            poll: The seconds between asks.

        Returns:
            The outcome, with no report.
        """
        arguments = self._arguments_("run", account=account, symbol=symbol, period=period, description=description, parameters=parameters)
        self._admit_(account)
        started, launched, stem = utc_now(), time.time(), self._stem_(description)
        log = Path(f"{stem}.log")
        self._log_.info(lambda: f"Automate Deploy: Launched ({description}) · {self._masked_(account)}")
        with self._launched_(arguments, log) as process:
            while True:
                try:
                    process.wait(timeout=poll)
                    break
                except subprocess.TimeoutExpired:
                    if not stopping(): continue
                    self._interrupt_(process, self._runs_(description, started, launched))
                    break
        runs = self._runs_(description, started, launched)
        self._settle_(runs)
        return OutcomeAPI(Code=process.returncode, Log=log, Report=None, Runs=tuple(runs))

    def run(self, *, account: int, symbol: str, period: str, description: str, duration: float, parameters: Union[dict, Missing] = MISSING) -> OutcomeAPI:
        """Runs the cBot for a fixed time.

        Args:
            account: The account number.
            symbol: The chart's symbol.
            period: The chart's timeframe.
            description: The run's description.
            duration: The seconds to let it run before stopping it.
            parameters: The cBot's parameters.

        Returns:
            The outcome, with no report.
        """
        arguments = self._arguments_("run", account=account, symbol=symbol, period=period, description=description, parameters=parameters)
        return self._execute_(arguments, account=account, description=description, stem=self._stem_(description), duration=duration)