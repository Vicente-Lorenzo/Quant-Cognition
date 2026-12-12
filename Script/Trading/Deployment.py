import sys
import json
import hashlib
import subprocess
from pathlib import Path
from argparse import Namespace
from typing import Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Auth.Role import RoleAPI
from Library.Book.Account import AccountAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification import NotificationAPI, Severity
from Library.Recovery import BrokerAPI, SnapshotAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.Scheduler.Run import RunAPI
from Library.System.Automate import AutomateAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.System import SystemAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.IO import read_json, read_yaml
from Library.Utility.Path import inspect_persistent, inspect_temporary, traceback_root
from Library.Utility.Runtime import windowless
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI
from Script.Setup.Enum import render_all

class DeploymentServiceAPI(DataServiceAPI):

    def __init__(self, *, settings: Namespace, vault: Union[str, Missing] = MISSING, poll: float = 10.0, scan: int = 500) -> None:
        super().__init__(database=settings.database, vault=vault)
        self._settings_ = settings
        self._poll_ = poll
        self._scan_ = scan
        self._manager_ = ManagerAPI(database=settings.database)
        self._broker_ = BrokerAPI(database=settings.database)
        self._notification_ = NotificationAPI(database=settings.database)
        self._uid_: Union[str, None] = None

    @staticmethod
    def path() -> str:
        return "Script/Trading/Deployment.py"

    @staticmethod
    def digest(path: Path) -> str:
        return hashlib.sha256(json.dumps(read_yaml(path), default=str, separators=(",", ":")).encode("utf-8")).hexdigest()

    def _identify_(self) -> dict:
        run = self._manager_.run(Path(self._settings_.run).name) if self._settings_.run else None
        task = self._manager_.task(run["TID"]) if run is not None else None
        if task is None: raise LookupError("Deployment Lookup: Refused · A deployment runs only through its Scheduler task")
        self._uid_ = task["UID"]
        return task

    def _stopping_(self) -> bool:
        if self.stopped(): return True
        task = self._manager_.task(self._uid_)
        return task is None or task["Enabled"] is False

    def _root_(self) -> Path:
        if not self._settings_.commit: return traceback_root()
        code = inspect_persistent("Deployments", self._uid_, "Code")
        if not (code / ".git").exists(): subprocess.run(["git", "worktree", "add", "--detach", str(code), self._settings_.commit], cwd=traceback_root(), check=True, capture_output=True, **windowless())
        algo = code / "Sources" / "Robots" / "Connector.algo"
        if not algo.is_file(): AutomateAPI(database=self._database_).build(code / "Sources" / "Robots" / "Connector" / "Connector.sln")
        return code

    @staticmethod
    def _running_(db, task: str) -> bool:
        row = db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', parameters={"tid": task})
        return row is not None and row["Status"] == "Running"

    def _tested_(self) -> bool:
        digest = self.digest(Path(self._settings_.parameters))
        folders = [folder for base in (inspect_temporary(SystemAPI.RUNS), inspect_persistent(SystemAPI.RUNS)) if base.is_dir() for folder in base.iterdir() if (folder / SystemAPI.MANIFEST).is_file()]
        for folder in sorted(folders, key=lambda folder: folder.stat().st_mtime, reverse=True)[:self._scan_]:
            manifest = read_json(folder / SystemAPI.MANIFEST)
            if manifest.get("System") != "Backtesting" or manifest.get("Strategy") != self._settings_.strategy: continue
            parameters = folder / "Input" / "Parameters.yml"
            if parameters.is_file() and self.digest(parameters) == digest: return True
        return False

    def _neighbors_(self, account: dict) -> list[tuple[dict, Namespace]]:
        found = []
        for task in self._manager_.tasks(workflow="Trading", enabled=True):
            if task["UID"] == self._uid_ or task["Path"] != self.path(): continue
            try: settings = DeploymentAPI.parse(task["Arguments"])
            except (Exception, SystemExit): continue
            try: same = int(self._broker_.account(settings.account)["AccountId"]) == int(account["AccountId"])
            except LookupError: same = False
            if same: found.append((task, settings))
        return found

    def _orphans_(self, db) -> int:
        if db.first(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, columns=["Sequence"], condition='"Task" = :task:', parameters={"task": self._uid_}) is not None: return 0
        with self._broker_.client(self._settings_.account) as client:
            positions = [row for row in client.book.positions(legacy=False).to_dicts() if row["Label"] == self._uid_]
            orders = [row for row in client.book.orders(legacy=False).to_dicts() if row["Label"] == self._uid_]
        return len(positions) + len(orders)

    def _preflight_(self, task: dict, account: dict, root: Path) -> list[str]:
        problems = []
        if account.get("Live"):
            owner = self._manager_.principal(task["Owner"])
            if owner is None or owner[1] is not RoleAPI.Administrator or RoleAPI.coerce(task["RunRole"]) is not RoleAPI.Administrator or RoleAPI.coerce(task["EditRole"]) is not RoleAPI.Administrator: problems.append("A live account runs only from a task an Administrator owns and only Administrators may run and edit")
        try: password = self._vault_.resolve(service="Spotware", name="cTrader CLI", by=self._vault_.administrator())
        except Exception: password = None
        if password is None: problems.append("No Spotware · cTrader CLI password in the vault")
        if not Path(self._settings_.parameters).is_file(): problems.append(f"No parameters file at {self._settings_.parameters}")
        elif not self._tested_(): problems.append("No backtest of these parameters among the run folders")
        if render_all() != (root / "Sources" / "Robots" / "Connector" / "Connector" / "Enum.cs").read_text(encoding="utf-8"): problems.append("The Connector's enums differ from Python's · run python -m Script.Setup.Enum and rebuild")
        with PostgresDatabaseAPI(database=self._database_) as db:
            for name in ("Data.Market", "Data.Book"):
                if not self._running_(db, name): problems.append(f"{name} is not running · the tape or the account may be stale")
            book = db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"Number" = :number:', parameters={"number": account.get("Login")})
            if book is not None and book.get("AccountType") == "Netted":
                tickers = set(DeploymentAPI.tickers(self._settings_))
                for other, settings in self._neighbors_(account):
                    shared = tickers & set(DeploymentAPI.tickers(settings))
                    if shared: problems.append(f"{other['Name']} trades {', '.join(sorted(shared))} on the same netting account")
            if book is not None and book.get("MarginLevel") and book.get("MarginStopLevel") and book["MarginLevel"] < 2.0 * book["MarginStopLevel"]: problems.append(f"Margin level {book['MarginLevel']:.0f}% within twice the stop-out")
            orphans = self._orphans_(db)
            if orphans: problems.append(f"{orphans} positions or orders at the broker carry this deployment's label but nothing was saved · close them or adopt them by hand")
        return problems

    def _parameters_(self, root: Path) -> dict:
        tickers = DeploymentAPI.tickers(self._settings_)
        chart = self._settings_.chart or tickers[0]
        return {
            "Strategy": self._settings_.strategy,
            "SymbolText": ",".join(ticker for ticker in tickers if ticker != chart),
            "Parameters": str(Path(self._settings_.parameters).resolve()),
            "Deployment": self._uid_,
            "Root": str(root) if root != traceback_root() else "",
            "Timeout": self._settings_.timeout,
            "Handshake": self._settings_.handshake,
            "Console": "Info",
            "File": "Info"
        }

    def _halt_(self, task: dict, reason: str) -> None:
        self._log_.error(lambda: f"Deployment Supervision: Halted ({task['Name']}) · {reason}")
        self._notification_.notify("Operations", Severity.Critical, f"{task['Name']} · Halted · {reason}", source=self._uid_)
        self._manager_.halt(self._uid_, reason)

    def work(self) -> None:
        task = self._identify_()
        account = self._broker_.account(self._settings_.account)
        root = self._root_()
        problems = self._preflight_(task, account, root)
        if problems: return self._halt_(task, f"Pre-flight refused · {' · '.join(problems)}")
        self.ready(task["Name"])
        tickers = DeploymentAPI.tickers(self._settings_)
        automate = AutomateAPI(database=self._database_, algo=root / "Sources" / "Robots" / "Connector.algo", live=bool(account.get("Live")))
        self._log_.info(lambda: f"Deployment Supervision: Launching ({task['Name']}) · {'Live' if account.get('Live') else 'Demo'} {BrokerAPI.masked(account.get('Login'))}")
        outcome = automate.deploy(account=int(account["Login"]), symbol=self._settings_.chart or tickers[0], period=TimeframeAPI.normalize(self._settings_.timeframe).value.lower(), description=f"Deployment {task['Name']}", parameters=self._parameters_(root), stopping=self._stopping_, poll=self._poll_)
        if self._stopping_():
            self._log_.info(lambda: f"Deployment Supervision: Stopped ({task['Name']}) · Exit {outcome.Code}")
            return
        raise RuntimeError(f"Run ended while the deployment was on · Exit {outcome.Code}")

def main() -> int:
    settings = DeploymentAPI.parser().parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log: return DeploymentServiceAPI(settings=settings).serve()

if __name__ == "__main__":
    raise SystemExit(main())