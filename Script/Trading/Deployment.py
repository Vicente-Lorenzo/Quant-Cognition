"""Entry point of a live deployment: a service task of the Scheduler that checks the preconditions, then runs the cBot and supervises it until the task is stopped; any failure halts the deployment and notifies Operations."""
import sys
import json
import time
import hashlib
import subprocess
from pathlib import Path
from argparse import Namespace
from threading import Thread
from typing import Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Auth.Role import RoleAPI
from Library.Book.Account import AccountAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification import NotificationAPI, Severity
from Library.Recovery import BrokerAPI, SnapshotAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.System.Automate import AutomateAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Plan import PlanAPI
from Library.System.Rehearsal import RehearsalAPI
from Library.System.System import SystemAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.IO import copy, read_json, read_yaml, remove, write_json
from Library.Utility.Path import inspect_persistent, inspect_temporary, traceback_root
from Library.Utility.Runtime import find_revision, windowless
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI

class DeploymentServiceAPI(DataServiceAPI):
    """Supervises one deployment of a strategy on a broker account.

    It refuses to start unless the pre-flight checks pass, then hands the run to `AutomateAPI` and polls whether the task was stopped or disabled.
    """

    def __init__(self, *, settings: Namespace, vault: Union[str, Missing] = MISSING, poll: float = 10.0, scan: int = 500, patience: float = 1800.0) -> None:
        """
        Args:
            settings: The parsed deployment arguments (account, strategy or file of mandates, parameters, commit, chart and timeframe).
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
        self._kind_: Union[str, None] = None
        self._judge_: Union[Thread, None] = None
        self._judged_: float = 0.0
        self._again_: float = 0.0
        self._change_: Union[Namespace, None] = None
        self._reasons_: list[str] = []
        self._told_: list[str] = []

    @staticmethod
    def path() -> str:
        """Returns the script path, relative to the repository, that the deployment tasks run."""
        return "Script/Trading/Deployment.py"

    @staticmethod
    def digest(path: Path) -> str:
        """Fingerprints a parameters file, or a file of mandates, by content, independent of its formatting.

        Args:
            path: The YAML file.

        Returns:
            The SHA-256 of its parsed content; the mandates on trial do not count.
        """
        content = read_yaml(path)
        if "Mandates" in content: content = PlanAPI.traded(content)
        return hashlib.sha256(json.dumps(content, default=str, separators=(",", ":")).encode("utf-8")).hexdigest()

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
        code = DeploymentAPI.code(self._uid_, self._settings_.commit)
        if not self._settings_.commit: return code
        # The worktree is created once and reused by later runs of the deployment
        if not (code / ".git").exists(): subprocess.run(["git", "worktree", "add", "--detach", str(code), self._settings_.commit], cwd=traceback_root(), check=True, capture_output=True, **windowless())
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

    def _behind_(self) -> list[str]:
        """Names the data services a deployment depends on that are not running yet; one is running only once it has caught up."""
        return [name for name in ("Data.Market", "Data.Book") if not self._manager_.running(name)]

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

    @staticmethod
    def _files_(portfolio: str, parameters: str) -> dict[str, Path]:
        """Finds the parameters of each mandate of a file, by its name.

        Args:
            portfolio: The file of mandates.
            parameters: The folder with the parameters of each.

        Raises:
            ValueError: When the file is refused, or a mandate has no parameters.
        """
        files = {entry.Name: Path(parameters) / f"{entry.Name}.yml" for entry in PlanAPI(portfolio).Mandates}
        missing = [name for name, path in files.items() if not path.is_file()]
        if missing: raise ValueError(f"No parameters of {' · '.join(missing)} in {parameters}")
        return files

    def _content_(self, settings: Namespace) -> dict[str, str]:
        """Fingerprints what a run is made from: its parameters, or its file of mandates and the parameters of each, by the name a run keeps each under.

        Args:
            settings: The settings that name them.

        Raises:
            ValueError: When the file of mandates is refused, or a mandate has no parameters.
        """
        if settings.portfolio is None: return {SystemAPI.PARAMETERS: self.digest(Path(settings.parameters))}
        mandates = {f"{Path(SystemAPI.PARAMETERS).stem}/{path.name}": self.digest(path) for path in self._files_(settings.portfolio, settings.parameters).values()}
        return {SystemAPI.PORTFOLIO: self.digest(Path(settings.portfolio)), **mandates}

    def _tested_(self, settings: Namespace) -> Union[dict[str, str], None]:
        """Finds a finished backtest of what a run is made from, on an account of the type it runs on.

        Looks at the newest `scan` run folders, temporary and persistent, for a backtest of the same strategy, or of the same file of mandates, whose input parameters have the same content.

        Args:
            settings: The settings of the run.

        Returns:
            The fingerprints of its parts (`SystemAPI.layouts`), which a backtest writes when it ends; `None` without one.
        """
        digests = self._content_(settings)
        folders = [folder for base in (inspect_temporary(SystemAPI.RUNS), inspect_persistent(SystemAPI.RUNS)) if base.is_dir() for folder in base.iterdir() if (folder / SystemAPI.MANIFEST).is_file()]
        for folder in sorted(folders, key=lambda folder: folder.stat().st_mtime, reverse=True)[:self._scan_]:
            manifest = read_json(folder / SystemAPI.MANIFEST)
            if manifest.get("System") != "Backtesting" or "Layouts" not in manifest or settings.strategy is not None and manifest.get("Strategy") != settings.strategy: continue
            if self._kind_ is not None and manifest.get("AccountType") != self._kind_: continue
            if all((path := folder / SystemAPI.INPUT / name).is_file() and self.digest(path) == digest for name, digest in digests.items()): return manifest["Layouts"]
        return None

    @staticmethod
    def _fixed_(settings: Namespace) -> dict:
        """Returns the arguments a running deployment never changes: all but where its files are and what a person asks of it while it runs.

        Args:
            settings: The settings to read.
        """
        return {key: value for key, value in vars(settings).items() if key not in ("portfolio", "parameters", "paused", "suspended", "run", "user")}

    def _proof_(self, settings: Namespace, root: Path) -> dict[str, Union[str, None]]:
        """Fingerprints what a start is judged by.

        Args:
            settings: The settings of the run.
            root: The folder of the code to run.

        Returns:
            `Judged`, of its arguments, its files and its code, `None` when that code is no commit; and `Traded`, of what it trades and its parameters alone.

        Raises:
            ValueError: When the file of mandates is refused, or a mandate has no parameters.
        """
        content, revision = self._content_(settings), find_revision(root)
        digest = lambda *parts: hashlib.sha256(json.dumps(parts, sort_keys=True, default=lambda value: sorted(value) if isinstance(value, frozenset) else str(value)).encode("utf-8")).hexdigest()
        return {"Judged": digest(self._fixed_(settings), content, revision["Commit"]) if revision and not revision["Modified"] else None,
                "Traded": digest(self._rehearsal_.plot(settings), {name: value for name, value in content.items() if name != SystemAPI.PORTFOLIO})}

    def _known_(self, settings: Namespace, root: Path) -> bool:
        """Tells whether the last start that passed was of exactly this, so that its backtest and its days on demo need no proof again: both may have moved on since.

        Args:
            settings: The settings of the run.
            root: The folder of the code to run.
        """
        judged = read_json(DeploymentAPI.taken(self._uid_) / "Judged.json").get("Judged")
        return judged is not None and self._proof_(settings, root)["Judged"] == judged

    def _inputs_(self, settings: Namespace, root: Path) -> list[str]:
        """Checks the files a run is made from: its parameters, or its file of mandates and the parameters of each, and that a backtest ran them.

        Args:
            settings: The settings that name them.
            root: The folder of the code to run, which must be able to read the file.

        Returns:
            The problems found.
        """
        pinned, portfolio = Path(settings.parameters), settings.portfolio
        if portfolio is None:
            if not pinned.is_file(): return [f"No parameters file at {pinned}"]
        else:
            try:
                self._content_(settings)
                DeploymentAPI.understands(root, portfolio)
            except ValueError as error: return [str(error)]
        return [] if self._known_(settings, root) or self._tested_(settings) is not None else [f"No finished backtest of these parameters{f' on a {self._kind_} account' if self._kind_ else ''} among the run folders"]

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
            try: settings = DeploymentAPI.kept(task["UID"], DeploymentAPI.parse(task["Arguments"]))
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

    def _preflight_(self, task: dict, account: dict, root: Path, settings: Namespace) -> list[str]:
        """Checks everything a safe start needs.

        A live account needs an Administrator-owned task; the cTrader CLI password must be in the vault; the parameters must exist and have been backtested; the Connector's enums must match Python's; the Market and Book services must run; deployments on one netting account must not share a ticker; the margin level must stay beyond twice the stop-out; and no unrecoverable positions or orders may exist. A live account then needs a demo of the same strategy that its offline replay agrees with (`RehearsalAPI`).

        Args:
            task: The Scheduler task row.
            account: The account record.
            root: The folder of the code to run.
            settings: The settings to start with.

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
        with PostgresDatabaseAPI(database=self._database_) as db: book = db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"Number" = :number:', parameters={"number": account.get("Login")})
        self._kind_ = (book or {}).get("AccountType")
        problems += (inputs := self._inputs_(settings, root))
        # A stale Connector build would speak different enum values than the Python side
        if not self._matched_(root): problems.append("The Connector's enums differ from Python's · run python -m Script.Setup.Enum and rebuild")
        problems += [f"{name} is not running · the tape or the account may be stale" for name in self._behind_()]
        with PostgresDatabaseAPI(database=self._database_) as db:
            if not inputs and book is not None and book.get("AccountType") == "Netted":
                tickers = set(DeploymentAPI.tickers(settings))
                for other, theirs in self._neighbors_(account):
                    try: shared = tickers & set(DeploymentAPI.tickers(theirs))
                    except ValueError as error:
                        problems.append(f"{other['Name']} may trade the same on the same netting account · {error}")
                        continue
                    if shared: problems.append(f"{other['Name']} trades {', '.join(sorted(shared))} on the same netting account")
            # Refuses to start close to a stop-out
            if book is not None and book.get("MarginLevel") and book.get("MarginStopLevel") and book["MarginLevel"] < 2.0 * book["MarginStopLevel"]: problems.append(f"Margin level {book['MarginLevel']:.0f}% within twice the stop-out")
            orphans = self._orphans_(db)
            if orphans: problems.append(f"{orphans} positions or orders at the broker carry this deployment's label but nothing was saved · close them or adopt them by hand")
        # The replay takes a while, so it runs only when nothing else keeps a live account from starting
        if account.get("Live") and not problems and not self._known_(settings, root): problems += self._rehearsal_.judge(settings, root)
        return problems

    def _parameters_(self, root: Path) -> dict:
        """Builds the cBot's parameters from the settings.

        Args:
            root: The folder of the code to run; reported only when it is not the repository.
        """
        # A file of mandates names the strategies and the products itself, and a run refuses a symbol given beside it
        if self._settings_.portfolio is not None: traded = {"Portfolio": str(Path(self._settings_.portfolio).resolve())}
        else: traded = {"Strategy": self._settings_.strategy, "SymbolText": ",".join(ticker for ticker in DeploymentAPI.tickers(self._settings_) if ticker != DeploymentAPI.chart(self._settings_)[0])}
        return {
            **traded,
            "Parameters": str(Path(self._settings_.parameters).resolve()),
            "Deployment": self._uid_,
            "Root": str(root) if root != traceback_root() else "",
            "Timeout": self._settings_.timeout,
            "Handshake": self._settings_.handshake,
            "Console": "Info",
            "File": "Info"
        }

    def _draft_(self, asked: Namespace) -> Namespace:
        """Copies a file of mandates and the parameters of each aside, so that exactly what is judged is what runs, whatever becomes of the originals meanwhile.

        Args:
            asked: The settings that name them.

        Returns:
            The settings that name the copy; the same ones for a single strategy, which runs from its own file.

        Raises:
            OSError: When a file cannot be copied, or the last copy not be removed.
            ValueError: When the file is missing or refused, or a mandate has no parameters.
        """
        folder = DeploymentAPI.taken(self._uid_).with_name("Draft")
        remove(folder, safe=False)
        if asked.portfolio is None: return asked
        if not Path(asked.portfolio).is_file(): raise ValueError(f"No file of mandates at {asked.portfolio}")
        draft = DeploymentAPI.placed(asked, folder)
        copy(Path(draft.portfolio), Path(asked.portfolio), safe=False)
        for path in self._files_(draft.portfolio, asked.parameters).values(): copy(Path(draft.parameters) / path.name, path, safe=False)
        return draft

    def _take_(self, judged: Namespace, root: Path) -> None:
        """Makes what was judged the one the deployment runs and starts from, until the next change is taken.

        Args:
            judged: The settings `_draft_` returned, or those of the copy in place, judged again.
            root: The folder of the code that runs.

        Raises:
            OSError: When it could not be put in place; what was there before is there again.
        """
        folder = DeploymentAPI.taken(self._uid_)
        draft, former = folder.with_name("Draft"), folder.with_name("Former")
        source = folder if Path(judged.parameters).parent == folder else draft
        proof, last = self._proof_(judged, root), read_json(folder / "Judged.json")
        # The days of a demo count from the last change of what it trades, or from its first run
        since = last.get("Since") if last.get("Traded", proof["Traded"]) == proof["Traded"] else utc_now().isoformat()
        write_json(source / "Judged.json", {**proof, "Since": since}, safe=False)
        if source == draft:
            remove(former, safe=False)
            if folder.exists(): folder.rename(former)
            try: draft.rename(folder)
            except OSError:
                self._restore_()
                raise
            remove(former)
        self._settings_ = judged if judged.portfolio is None else DeploymentAPI.placed(judged, folder)

    def _restore_(self) -> None:
        """Puts the last copy back when what was to replace it never arrived."""
        folder = DeploymentAPI.taken(self._uid_)
        if not folder.exists() and (former := folder.with_name("Former")).exists(): former.rename(folder)

    def _choose_(self, task: dict, account: dict, root: Path) -> list[str]:
        """Decides what a start runs, and takes it: what the deployment last took, or what the task names now when nothing is saved to go on from or that is refused.

        Args:
            task: The Scheduler task row.
            account: The account record.
            root: The folder of the code to run.

        Returns:
            Why neither may run; empty when one was taken.
        """
        self._restore_()
        problems, own = [], self._settings_ if self._latest_() is None else DeploymentAPI.kept(self._uid_, self._settings_)
        if own is not self._settings_ and not (problems := self._preflight_(task, account, root, own)): judged = own
        else:
            try:
                judged = self._draft_(self._settings_)
                refused = self._misfits_(judged) or self._preflight_(task, account, root, judged)
            except (OSError, ValueError) as error: refused = [str(error)]
            if refused: return list(dict.fromkeys(problems + refused))
        self._take_(judged, root)
        return []

    def _latest_(self) -> Union[dict, None]:
        """Reads the last snapshot of the deployment; `None` when it has none."""
        with PostgresDatabaseAPI(database=self._database_) as db: return db.first(schema=SnapshotAPI.Schema, table=SnapshotAPI.Table, condition='"Task" = :task:', order='"Sequence" DESC', parameters={"task": self._uid_})

    def _misfits_(self, settings: Namespace) -> list[str]:
        """Tells what in a file of mandates the run could not go on with from its last snapshot; the engine alone tells it of a single strategy.

        Args:
            settings: The settings that name it; the layouts of its parts are those its backtest wrote.
        """
        if settings.portfolio is None or (latest := self._latest_()) is None: return []
        layouts, mandates = self._tested_(settings), {entry.Name: entry.Product for entry in PlanAPI(settings.portfolio).Mandates}
        return DeploymentAPI.misfits(json.loads(latest["State"]), json.loads(latest["Actions"]) if latest["Actions"] else [], mandates, MISSING if layouts is None else layouts)

    def _asked_(self) -> Namespace:
        """Reads what the task names now.

        Raises:
            ValueError: When more than its files changed, which only a restart of the task judges.
        """
        with PostgresDatabaseAPI(database=self._database_) as db: asked = DeploymentAPI.load(db, self._uid_)[1]
        if asked.portfolio is None: raise ValueError("The task names no file of mandates")
        runs = self._fixed_(self._settings_)
        others = [f"--{key.replace('_', '-')}" for key, value in self._fixed_(asked).items() if value != runs[key]]
        if others: raise ValueError(f"The task has another {' · '.join(others)} · Restart it to take that")
        return asked

    def _weigh_(self, task: dict, account: dict, root: Path) -> None:
        """Judges whether what the task names now may take the place of what runs, and leaves the answer in `_change_` and `_reasons_`.

        A file of mandates or parameters that changed, where they are or because the task now names others, goes through every check of a start, a backtest of
        exactly it included, and must fit the last snapshot.

        Args:
            task: The Scheduler task row.
            account: The account record.
            root: The folder of the code that runs.
        """
        self._change_, self._reasons_ = None, []
        try:
            asked = self._asked_()
            if self._content_(asked) == self._content_(self._settings_): return
            draft = self._draft_(asked)
            # The rehearsal of a live account takes a while, so what is quick to tell comes first
            self._reasons_ = self._misfits_(draft) or self._preflight_(task, account, root, draft)
            if not self._reasons_: self._change_ = draft
        except (Exception, SystemExit) as error: self._reasons_ = [" ".join(str(error).split())]

    def _tell_(self, task: dict) -> None:
        """Tells, once, what keeps a change from being taken.

        Args:
            task: The Scheduler task row.
        """
        if self._reasons_ and self._reasons_ != self._told_:
            reason = " · ".join(self._reasons_)
            self._log_.warning(lambda: f"Deployment Supervision: Change Waiting ({task['Name']}) · {reason}")
            self._notification_.notify("Operations", Severity.Warning, f"{task['Name']} · Its change of mandates waits · {reason}", source=self._uid_)
        self._told_ = self._reasons_

    def _renewed_(self, task: dict, account: dict, root: Path) -> bool:
        """Tells whether a change of the mandates may take the place of what runs.

        It is judged beside the cBot, which is watched meanwhile, and again after a minute, or after twenty times as long as judging it took.

        Args:
            task: The Scheduler task row.
            account: The account record.
            root: The folder of the code that runs.
        """
        if self._settings_.portfolio is None: return False
        if self._judge_ is None:
            if time.monotonic() < self._again_: return False
            self._judged_, self._judge_ = time.monotonic(), Thread(target=self._weigh_, args=(task, account, root), name="Judge", daemon=True)
            self._judge_.start()
        if self._judge_.is_alive(): return False
        self._judge_ = None
        self._again_ = time.monotonic() + max(60.0, 20.0 * (time.monotonic() - self._judged_))
        self._tell_(task)
        return self._change_ is not None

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

        A refused pre-flight halts the deployment. A file of mandates runs from the deployment's own copy, and a restart goes on with the last one taken. When the
        file changes into one that may run, the cBot is stopped and started again with it, and goes on from its last snapshot as after any stop.

        Raises:
            LookupError: When the process does not run through a Scheduler task.
            RuntimeError: When the cBot ended while the deployment was still on, or the task got other arguments while it stopped for a change.
        """
        task = self._identify_()
        account = self._broker_.account(self._settings_.account)
        root = self._root_()
        if not self._await_(): return
        problems = self._choose_(task, account, root)
        if problems: return self._halt_(task, f"Pre-flight refused · {' · '.join(problems)}")
        self.ready(task["Name"])
        automate = AutomateAPI(database=self._database_, algo=root / "Sources" / "Robots" / "Connector.algo", live=bool(account.get("Live")))
        while True:
            self._change_, (symbol, timeframe) = None, DeploymentAPI.chart(self._settings_)
            self._log_.info(lambda: f"Deployment Supervision: Launching ({task['Name']}) · {'Live' if account.get('Live') else 'Demo'} {BrokerAPI.masked(account.get('Login'))}")
            outcome = automate.deploy(account=int(account["Login"]), symbol=symbol, period=timeframe.lower(), description=f"Deployment {task['Name']}", parameters=self._parameters_(root),
                                      stopping=lambda: self._stopping_() or self._renewed_(task, account, root), poll=self._poll_)
            if self._stopping_():
                self._log_.info(lambda outcome=outcome: f"Deployment Supervision: Stopped ({task['Name']}) · Exit {outcome.Code}")
                return
            # The cBot must not end by itself: it is a failure the Scheduler retries or halts
            if self._judge_ is not None or self._change_ is None: raise RuntimeError(f"Run ended while the deployment was on · Exit {outcome.Code}")
            # The next cBot reads the task's arguments, so one that changed since they were compared must be judged first
            try: self._asked_()
            except (ValueError, SystemExit) as error: raise RuntimeError(f"The task changed while its cBot stopped · {error}") from error
            # The run went on while the change was judged, and its last snapshot may no longer fit it
            try:
                self._reasons_ = self._misfits_(self._change_)
                if not self._reasons_: self._take_(self._change_, root)
            except OSError as error: self._reasons_ = [f"Its copy could not be put in place · {error}"]
            self._tell_(task)
            if self._reasons_: continue
            self._log_.info(lambda: f"Deployment Supervision: Change Taken ({task['Name']})")
            self._notification_.notify("Operations", Severity.Info, f"{task['Name']} · Restarting with its change of mandates", source=self._uid_)

def main() -> int:
    """Parses the deployment's arguments and serves it.

    Returns:
        The exit code of the service.
    """
    settings = DeploymentAPI.parse()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log: return DeploymentServiceAPI(settings=settings).serve()

if __name__ == "__main__":
    raise SystemExit(main())