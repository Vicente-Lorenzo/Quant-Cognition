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

    Code: int
    Log: Path
    Report: Union[Path, None]
    Runs: tuple

    @property
    def Run(self) -> Union[Path, None]:
        return self.Runs[-1] if self.Runs else None

class AutomateAPI:

    def __init__(self, *, credential: str = "cTrader CLI", database: str = "Quant", executable: Union[Path, str, Missing] = MISSING, algo: Union[Path, str, Missing] = MISSING, runs: Union[Path, str, Missing] = MISSING, live: bool = False, timeout: float = 3600.0) -> None:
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
        return f"…{str(account)[-3:]}"

    @staticmethod
    def _stem_(name: str) -> str:
        return str(inspect_temporary("Automate", f"{utc_now():%Y%m%d-%H%M%S} {name}"))

    @staticmethod
    def _date_(value: Union[date, datetime, str]) -> str:
        if isinstance(value, str): return value
        if isinstance(value, datetime) and value.time() != datetime.min.time(): return f"{value:%d/%m/%Y %H:%M}"
        return f"{value:%d/%m/%Y}"

    @staticmethod
    def _value_(value) -> str:
        if isinstance(value, bool): return str(value).lower()
        if isinstance(value, Enum): return value.name
        if isinstance(value, (list, tuple)): return ",".join(AutomateAPI._value_(each) for each in value)
        return str(value)

    @classmethod
    def _parameters_(cls, parameters: dict) -> list[str]:
        return [f"--{name}={text}" for name, text in ((name, cls._value_(value)) for name, value in parameters.items()) if text]

    @staticmethod
    def _settings_(period: str, description: str, parameters: Union[dict, Missing]) -> dict:
        return {"Terminal": False, "TimeframePicker": period, **(parameters or {}), "Description": description}

    @classmethod
    def _sweep_(cls, settings: dict, sweep: dict) -> dict:
        fixed = [{"Name": name, "Value": text, "Optimize": False} for name, text in ((name, cls._value_(value)) for name, value in settings.items() if name not in sweep) if text]
        ranges = [{"Name": name, "Optimize": True, "Min": cls._value_(values[0]), "Max": cls._value_(values[1]), "Step": cls._value_(values[2])} for name, values in sweep.items() if isinstance(values, tuple)]
        choices = [{"Name": name, "Optimize": True, "Values": [cls._value_(value) for value in values]} for name, values in sweep.items() if not isinstance(values, tuple)]
        return {"parameters": fixed + ranges + choices}

    @staticmethod
    def _decoded_(text: str):
        for index, character in enumerate(text):
            if character not in "{[": continue
            try: return json.JSONDecoder().raw_decode(text, index)[0]
            except ValueError: continue
        raise ValueError(f"Automate Output: Failed · No JSON ({text.strip()[:200]})")

    @staticmethod
    def _identifier_(run: Path) -> Union[str, None]:
        arguments = read_json(run / SystemAPI.MANIFEST).get("Command", "").split()
        return arguments[arguments.index("--iid") + 1].strip('"') if "--iid" in arguments else None

    @staticmethod
    def _alive_(identifier: str) -> list[int]:
        own = os.getpid()
        return [process.info["pid"] for process in psutil.process_iter(["pid", "name", "cmdline"]) if process.info["pid"] != own and (process.info["name"] or "").lower().startswith("python") and identifier in " ".join(process.info["cmdline"] or [])]

    def _command_(self, arguments: list) -> list[str]:
        return [str(self._executable_), *(str(argument) for argument in arguments)]

    def _arguments_(self, command: str, *, account: int, symbol: str, period: str, description: str, parameters: Union[dict, Missing]) -> list:
        return [command, self._algo_, "--full-access", "--exit-on-stop", f"--account={account}", f"--symbol={symbol}", f"--period={period}", *self._parameters_(self._settings_(period, description, parameters))]

    def _identity_(self) -> tuple[str, bytes]:
        with self._vault_.scope(): values = self._vault_.resolve(service="Spotware", name=self._credential_, by=self._vault_.administrator())
        if not values: raise LookupError(f"Credential Resolve: Failed · No Spotware · {self._credential_} credential in the vault")
        return values["Identifier"], values["Secret"].Value.encode("utf-8")

    @contextmanager
    def _launched_(self, arguments: list, log: Path):
        identifier, secret = self._identity_()
        mkdir(log.parent, safe=False)
        with PipeAPI(secret) as pipe, open(log, "w", encoding="utf-8", errors="replace") as output:
            process = subprocess.Popen(self._command_([*arguments, f"--ctid={identifier}", f"--pwd-file={pipe.Path}"]), stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | windowless().get("creationflags", 0))
            pipe.admit(process.pid)
            try: yield process
            finally:
                if process.poll() is None: terminate(process.pid)

    def _called_(self, arguments: list, name: str) -> str:
        log = Path(f"{self._stem_(name)}.log")
        with self._launched_(arguments, log) as process: code = process.wait(timeout=self._timeout_)
        text = log.read_text(encoding="utf-8", errors="replace")
        if code: raise RuntimeError(f"Automate {name.title()}: Failed · Exit {code} · {log}")
        return text

    def _listed_(self, account: int) -> Union[dict, None]:
        with PostgresDatabaseAPI(database=self._database_) as db:
            condition, parameters = db.where(Number=int(account))
            return db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition=condition, parameters=parameters)

    def _admit_(self, account: int) -> None:
        listed = self._listed_(account)
        if listed is None: raise LookupError(f"Automate Account: Refused · Not an account of the Book mirror ({self._masked_(account)})")
        if listed.get("Environment") != "Demo" and not self._live_: raise PermissionError(f"Automate Account: Refused · A live account ({self._masked_(account)}) · Demo accounts only unless live=True")

    def _runs_(self, description: str, started: datetime, launched: float) -> list[Path]:
        found = []
        for folder in self._folder_.iterdir():
            manifest = folder / SystemAPI.MANIFEST
            if folder.stat().st_mtime < launched or not manifest.is_file(): continue
            data = read_json(manifest)
            if data.get("Description") == description and datetime.fromisoformat(data.get("StartedAt", "1970-01-01")) >= started: found.append((data["StartedAt"], folder))
        return [folder for _, folder in sorted(found)]

    def _settle_(self, runs: list[Path]) -> None:
        deadline = time.monotonic() + self._timeout_
        for identifier in filter(None, map(self._identifier_, runs)):
            # Asked again after each wait: a process that ended may have left another behind
            while alive := self._alive_(identifier):
                if await_exit(alive, deadline - time.monotonic()): raise TimeoutError(f"Automate Run: Failed · Python still running after {self._timeout_:.0f}s ({identifier})")

    def _interrupt_(self, process: subprocess.Popen, runs: list[Path]) -> None:
        if any([TransportAPI.stop(identifier) for identifier in filter(None, map(self._identifier_, runs))]):
            try:
                process.wait(timeout=self._timeout_)
                return
            except subprocess.TimeoutExpired: pass
        self._log_.warning(lambda: f"Automate Stop: Failed · The cBot did not stop on request · Terminating {process.pid}")
        terminate(process.pid)

    def _execute_(self, arguments: list, *, account: int, description: str, stem: str, report: Union[Path, Missing] = MISSING, duration: Union[float, Missing] = MISSING) -> OutcomeAPI:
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
        installs = sorted(inspect_local("Spotware", "cTrader").glob("*/ctrader-cli.exe"), key=lambda path: path.stat().st_mtime)
        if not installs: raise FileNotFoundError("Automate Lookup: Failed · No ctrader-cli.exe under Spotware/cTrader")
        return installs[-1]

    def accounts(self) -> list[dict]:
        if self._accounts_ is None: self._accounts_ = list(self._decoded_(self._called_(["accounts"], "accounts")))
        return self._accounts_

    def demo(self, *, asset: str, kind: str = "Hedged", leverage: Union[float, Missing] = MISSING, provider: str = "Spotware(cTrader)") -> int:
        with PostgresDatabaseAPI(database=self._database_) as db:
            condition, parameters = db.where(Provider=provider, Environment="Demo", AccountType=kind, Asset=asset, **({"Leverage": float(leverage)} if leverage else {}))
            rows = db.records(schema=AccountAPI.Schema, table=AccountAPI.Table, condition=condition, order='"Leverage" DESC, "Number" ASC', parameters=parameters)
        if not rows: raise LookupError(f"Automate Account: Failed · No {provider} {kind} demo account in {asset}{f' at 1:{leverage:g}' if leverage else ''}")
        return int(rows[0]["Number"])

    def metadata(self) -> dict:
        process = subprocess.run(self._command_(["metadata", self._algo_]), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout_, **windowless())
        return self._decoded_(process.stdout)

    def build(self, project: Union[Path, str, Missing] = MISSING) -> dict:
        project = Path(project) if project else traceback_root() / "Sources" / "Robots" / "Connector" / "Connector.sln"
        process = subprocess.run(self._command_(["build", project, "-q"]), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout_, **windowless())
        result = self._decoded_(process.stdout)
        if not result.get("success"): raise RuntimeError(f"Automate Build: Failed · {' · '.join(str(error) for error in result.get('errors') or []) or process.stdout.strip()[-400:]}")
        self._log_.info(lambda: f"Automate Build: Completed ({project.name})")
        return result

    def backtest(self, *, account: int, symbol: str, period: str, start: Union[date, datetime, str], stop: Union[date, datetime, str], description: str, parameters: Union[dict, Missing] = MISSING, balance: float = 10000.0, data: str = "ticks") -> OutcomeAPI:
        stem = self._stem_(description)
        report = Path(f"{stem}.json")
        arguments = self._arguments_("backtest", account=account, symbol=symbol, period=period, description=description, parameters=parameters)
        arguments += [f"--start={self._date_(start)}", f"--end={self._date_(stop)}", f"--data-mode={data}", f"--balance={balance:.2f}", "--commission-auto", "--precise-conversion", f"--report-json={report}"]
        return self._execute_(arguments, account=account, description=description, stem=stem, report=report)

    def optimize(self, *, account: int, symbol: str, period: str, start: Union[date, datetime, str], stop: Union[date, datetime, str], description: str, sweep: dict, parameters: Union[dict, Missing] = MISSING, balance: float = 10000.0, data: str = "ticks", method: str = "grid", cores: Union[int, Missing] = MISSING) -> OutcomeAPI:
        stem = self._stem_(description)
        settings, report = Path(f"{stem}.optset"), Path(f"{stem}.optres")
        write_json(settings, self._sweep_(self._settings_(period, description, parameters), sweep), safe=False)
        arguments = [argument for argument in self._arguments_("optimize", account=account, symbol=symbol, period=period, description=description, parameters=parameters) if not str(argument).startswith("--period=")]
        arguments += [f"--timeframe={period}", f"--params={settings}", f"--start={self._date_(start)}", f"--end={self._date_(stop)}", f"--data-mode={data}", f"--balance={balance:.2f}", "--commission-auto", "--precise-conversion", f"--method={method}", f"--optres={report}"]
        if cores: arguments.append(f"--cores={cores}")
        return self._execute_(arguments, account=account, description=description, stem=stem, report=report)

    def deploy(self, *, account: int, symbol: str, period: str, description: str, stopping: Callable[[], bool], parameters: Union[dict, Missing] = MISSING, poll: float = 10.0) -> OutcomeAPI:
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
        arguments = self._arguments_("run", account=account, symbol=symbol, period=period, description=description, parameters=parameters)
        return self._execute_(arguments, account=account, description=description, stem=self._stem_(description), duration=duration)