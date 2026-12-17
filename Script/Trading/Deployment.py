"""Entry point of a live deployment: a service task of the Scheduler that checks the preconditions, then runs the cBot and supervises it until the task is stopped; any failure halts the deployment and notifies Operations."""
import sys
import json
import time
import hashlib
import subprocess
from pathlib import Path
from argparse import Namespace
from typing import Union

import psutil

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
from Library.System.Rehearsal import RehearsalAPI
from Library.System.System import SystemAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.IO import copy, read_json, read_yaml
from Library.Utility.Path import inspect_application, inspect_persistent, inspect_temporary, traceback_root
from Library.Utility.Runtime import windowless
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI

class DeploymentServiceAPI(DataServiceAPI):
    """Supervises one deployment of a strategy on a broker account.

    It refuses to start unless the pre-flight checks pass, then hands the run to `AutomateAPI` and polls whether the task was stopped or disabled.
    """

    def __init__(self, *, settings: Namespace, vault: Union[str, Missing] = MISSING, poll: float = 10.0, scan: int = 500, patience: float = 1800.0) -> None:
        """
        Args:
            settings: The parsed deployment arguments (account, strategy, parameters file, commit, chart and timeframe).
            vault: The database holding the vault; the same as the settings' database when missing.
            poll: Seconds between two looks at whether the task was stopped.
            scan: How many of the newest run folders `_tested_` examines.
            patience: Seconds the data services are given to catch up before the pre-flight judges them.
        """
        super().__init__(database=settings.database, vault=vault)
        self._settings_ = settings
        self._poll_ = poll
        self._scan_ = scan
        self._patience_ = patience
        self._manager_ = ManagerAPI(database=settings.database)
        self._broker_ = BrokerAPI(database=settings.database)
        self._rehearsal_ = RehearsalAPI(database=settings.database)
        self._notification_ = NotificationAPI(database=settings.database)
        self._uid_: Union[str, None] = None

    @staticmethod
    def path() -> str:
        """Returns the script path, relative to the repository, that the deployment tasks run."""
        return "Script/Trading/Deployment.py"

    @staticmethod
    def digest(path: Path) -> str:
        """Fingerprints a parameters file by content, independent of its formatting.

        Args:
            path: The YAML file.

        Returns:
            The SHA-256 of its parsed content.
        """
        return hashlib.sha256(json.dumps(read_yaml(path), default=str, separators=(",", ":")).encode("utf-8")).hexdigest()

    def _identify_(self) -> dict:
        """Finds the Scheduler task this process runs as.

        Returns:
            The task row; its UID is kept.

        Raises:
            LookupError: When the process was not started through a Scheduler run.
        """
        run = self._manager_.run(Path(self._settings_.run).name) if self._settings_.run else None
        task = self._manager_.task(run["TID"]) if run is not None else None
        if task is None: raise LookupError("Deployment Lookup: Refused · A deployment runs only through its Scheduler task")
        self._uid_ = task["UID"]
        return task

    def _stopping_(self) -> bool:
        """Tells whether the service was asked to stop, or its task was deleted or disabled; the supervision polls it."""
        if self.stopped(): return True
        task = self._manager_.task(self._uid_)
        return task is None or task["Enabled"] is False

    @staticmethod
    def _build_(code: Path) -> None:
        """Builds the cBot of a copy of the code, inside the copy.

        The .NET SDK builds it: cTrader's command line always publishes to the platform's own folder, which would replace the repository's cBot.

        Args:
            code: The folder of the copy.

        Raises:
            RuntimeError: When the build fails.
        """
        robots = code / "Sources" / "Robots"
        output = robots / "Connector" / "Connector" / "bin" / "Pinned"
        process = subprocess.run(["dotnet", "build", robots / "Connector" / "Connector" / "Connector.csproj", "--configuration", "Release", "-p:AlgoPublish=False", "--output", output], cwd=code, capture_output=True, text=True, encoding="utf-8", errors="replace", **windowless())
        if process.returncode: raise RuntimeError(f"Deployment Build: Failed · {(process.stdout + process.stderr).strip()[-400:]}")
        copy(robots / "Connector.algo", output / "Connector.algo", safe=False)

    def _root_(self) -> Path:
        """Returns the folder of the code to run.

        Without a commit that is the repository itself. With one, a detached worktree of that commit is created once under the persistent deployments folder and its cBot is built when missing, so the deployment keeps running that code while the repository moves on. Each commit has its own copy, and the copy's folder carries the application's name, so its runs land in the same data folder as the repository's.

        Raises:
            LookupError: When the repository has no such commit.
        """
        if not self._settings_.commit: return traceback_root()
        resolved = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{self._settings_.commit}^{{commit}}"], cwd=traceback_root(), capture_output=True, text=True, **windowless())
        if resolved.returncode: raise LookupError(f"Deployment Lookup: Refused · No commit {self._settings_.commit}")
        commit = resolved.stdout.strip()
        code = inspect_persistent("Deployments", self._uid_, commit[:12], inspect_application())
        # The worktree is created once and reused by later runs of the deployment
        if not (code / ".git").exists(): subprocess.run(["git", "worktree", "add", "--detach", str(code), commit], cwd=traceback_root(), check=True, capture_output=True, **windowless())
        if not (code / "Sources" / "Robots" / "Connector.algo").is_file(): self._build_(code)
        return code

    @staticmethod
    def _matched_(root: Path) -> bool:
        """Tells whether the cBot's enums are the ones its own Python side renders.

        The code of that folder renders them, so a pinned copy is never compared with a repository that has moved on.

        Args:
            root: The folder of the code to run.
        """
        process = subprocess.run([sys.executable, "-c", "import sys; from Script.Setup.Enum import render_all; sys.stdout.buffer.write(render_all().encode('utf-8'))"], cwd=root, check=True, capture_output=True, **windowless())
        return process.stdout.decode("utf-8") == (root / "Sources" / "Robots" / "Connector" / "Connector" / "Enum.cs").read_text(encoding="utf-8")

    @staticmethod
    def _running_(db, task: str) -> bool:
        """Tells whether the newest run of a task is still running and its process alive.

        A service killed with the Scheduler keeps its `Running` row until its lease ends, so the row alone would vouch for a dead one.

        Args:
            db: The open database.
            task: The task's UID.
        """
        row = db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', parameters={"tid": task})
        return row is not None and row["Status"] == "Running" and row["PID"] is not None and psutil.pid_exists(row["PID"])

    def _behind_(self) -> list[str]:
        """Names the data services a deployment depends on that are not running yet; one is running only once it has caught up."""
        with PostgresDatabaseAPI(database=self._database_) as db: return [name for name in ("Data.Market", "Data.Book") if not self._running_(db, name)]

    def _await_(self) -> bool:
        """Waits for the data services to catch up.

        After the machine or the Scheduler restarts everything starts together, and a deployment refused for being faster than its data would stay halted until someone noticed.

        Returns:
            False when the task was stopped meanwhile; True when the services are running or the patience ran out, which the pre-flight then reports.
        """
        deadline, waiting = time.monotonic() + self._patience_, False
        while behind := self._behind_():
            if self._stopping_(): return False
            if time.monotonic() >= deadline: return True
            if not waiting: self._log_.info(lambda behind=behind: f"Deployment Supervision: Waiting · {' · '.join(behind)} Catching Up")
            waiting = True
            self.stopped(self._poll_)
        return True

    def _tested_(self) -> bool:
        """Tells whether these parameters were backtested.

        Looks at the newest `scan` run folders, temporary and persistent, for a backtest of the same strategy whose input parameters have the same content.
        """
        digest = self.digest(Path(self._settings_.parameters))
        folders = [folder for base in (inspect_temporary(SystemAPI.RUNS), inspect_persistent(SystemAPI.RUNS)) if base.is_dir() for folder in base.iterdir() if (folder / SystemAPI.MANIFEST).is_file()]
        for folder in sorted(folders, key=lambda folder: folder.stat().st_mtime, reverse=True)[:self._scan_]:
            manifest = read_json(folder / SystemAPI.MANIFEST)
            if manifest.get("System") != "Backtesting" or manifest.get("Strategy") != self._settings_.strategy: continue
            parameters = folder / "Input" / "Parameters.yml"
            if parameters.is_file() and self.digest(parameters) == digest: return True
        return False

    def _neighbors_(self, account: dict) -> list[tuple[dict, Namespace]]:
        """Lists the other enabled deployments that trade on the same broker account.

        Args:
            account: The account record of this deployment.

        Returns:
            Each such task with its parsed settings; tasks with unreadable arguments or an unknown account are left out.
        """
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
        """Counts the positions and orders at the broker that carry this deployment's label while no state was saved.

        They are leftovers of a run whose state is lost and that cannot be resumed.

        Args:
            db: The open database.

        Returns:
            The count; 0 when a snapshot exists.
        """
        if db.first(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, columns=["Sequence"], condition='"Task" = :task:', parameters={"task": self._uid_}) is not None: return 0
        with self._broker_.client(self._settings_.account) as client:
            positions = [row for row in client.book.positions(legacy=False).to_dicts() if row["Label"] == self._uid_]
            orders = [row for row in client.book.orders(legacy=False).to_dicts() if row["Label"] == self._uid_]
        return len(positions) + len(orders)

    def _preflight_(self, task: dict, account: dict, root: Path) -> list[str]:
        """Checks everything a safe start needs.

        A live account needs an Administrator-owned task; the cTrader CLI password must be in the vault; the parameters must exist and have been backtested; the Connector's enums must match Python's; the Market and Book services must run; deployments on one netting account must not share a ticker; the margin level must stay beyond twice the stop-out; and no unrecoverable positions or orders may exist. A live account then needs a demo of the same strategy that its offline replay agrees with (`RehearsalAPI`).

        Args:
            task: The Scheduler task row.
            account: The account record.
            root: The folder of the code to run.

        Returns:
            The problems found; empty when the start is safe.
        """
        problems = []
        if account.get("Live"):
            owner = self._manager_.principal(task["Owner"])
            if owner is None or owner[1] is not RoleAPI.Administrator or RoleAPI.coerce(task["RunRole"]) is not RoleAPI.Administrator or RoleAPI.coerce(task["EditRole"]) is not RoleAPI.Administrator: problems.append("A live account runs only from a task an Administrator owns and only Administrators may run and edit")
        try: password = self._vault_.resolve(service="Spotware", name="cTrader CLI", by=self._vault_.administrator())
        except Exception: password = None
        if password is None: problems.append("No Spotware · cTrader CLI password in the vault")
        if not Path(self._settings_.parameters).is_file(): problems.append(f"No parameters file at {self._settings_.parameters}")
        elif not self._tested_(): problems.append("No backtest of these parameters among the run folders")
        # A stale Connector build would speak different enum values than the Python side
        if not self._matched_(root): problems.append("The Connector's enums differ from Python's · run python -m Script.Setup.Enum and rebuild")
        problems += [f"{name} is not running · the tape or the account may be stale" for name in self._behind_()]
        with PostgresDatabaseAPI(database=self._database_) as db:
            book = db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"Number" = :number:', parameters={"number": account.get("Login")})
            if book is not None and book.get("AccountType") == "Netted":
                tickers = set(DeploymentAPI.tickers(self._settings_))
                for other, settings in self._neighbors_(account):
                    shared = tickers & set(DeploymentAPI.tickers(settings))
                    if shared: problems.append(f"{other['Name']} trades {', '.join(sorted(shared))} on the same netting account")
            # Refuses to start close to a stop-out
            if book is not None and book.get("MarginLevel") and book.get("MarginStopLevel") and book["MarginLevel"] < 2.0 * book["MarginStopLevel"]: problems.append(f"Margin level {book['MarginLevel']:.0f}% within twice the stop-out")
            orphans = self._orphans_(db)
            if orphans: problems.append(f"{orphans} positions or orders at the broker carry this deployment's label but nothing was saved · close them or adopt them by hand")
        # The replay takes a while, so it runs only when nothing else keeps a live account from starting
        if account.get("Live") and not problems: problems += self._rehearsal_.judge(self._settings_, root)
        return problems

    def _parameters_(self, root: Path) -> dict:
        """Builds the cBot's parameters from the settings.

        Args:
            root: The folder of the code to run; reported only when it is not the repository.
        """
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
        """Halts the deployment: logs the reason, notifies Operations as critical and halts the task in the Scheduler.

        Args:
            task: The Scheduler task row.
            reason: Why it halted.
        """
        self._log_.error(lambda: f"Deployment Supervision: Halted ({task['Name']}) · {reason}")
        self._notification_.notify("Operations", Severity.Critical, f"{task['Name']} · Halted · {reason}", source=self._uid_)
        self._manager_.halt(self._uid_, reason)

    def work(self) -> None:
        """Waits for the data services, runs the pre-flight, then the cBot until the task is stopped.

        A refused pre-flight halts the deployment.

        Raises:
            LookupError: When the process does not run through a Scheduler task.
            RuntimeError: When the cBot ended while the deployment was still on.
        """
        task = self._identify_()
        account = self._broker_.account(self._settings_.account)
        root = self._root_()
        if not self._await_(): return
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
        # The cBot must not end by itself: it is a failure the Scheduler retries or halts
        raise RuntimeError(f"Run ended while the deployment was on · Exit {outcome.Code}")

def main() -> int:
    """Parses the deployment's arguments and serves it.

    Returns:
        The exit code of the service.
    """
    settings = DeploymentAPI.parser().parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log: return DeploymentServiceAPI(settings=settings).serve()

if __name__ == "__main__":
    raise SystemExit(main())