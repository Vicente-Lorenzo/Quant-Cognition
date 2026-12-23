"""A deployment's settings: `DeploymentAPI` parses the arguments of a task into them, and `Transport` names how the live run talks to the platform."""
import subprocess
import sys
from argparse import ArgumentParser, Namespace
from datetime import datetime
from pathlib import Path
from typing import Union

from Library.Recovery.Snapshot import CatchUp
from Library.Scheduler.Task import TaskAPI
from Library.Strategy.Ladder import LadderAPI
from Library.Strategy.Markets import MarketsAPI
from Library.System.Limit import LimitAPI
from Library.System.Plan import PlanAPI
from Library.System.System import SystemAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.IO import read_yaml
from Library.Utility.Path import inspect_application, inspect_persistent, traceback_root
from Library.Utility.Runtime import split_arguments, windowless
from Library.Utility.Typing import MISSING, Missing

class Transport(EnumerationAPI):
    """How a deployment reaches the platform: through cTrader's command line or through its Open API."""

    Command = 0
    OpenAPI = 1

class DeploymentAPI:
    """A live deployment's settings, read from the arguments of its scheduled task."""

    @staticmethod
    def parser() -> ArgumentParser:
        """Builds the parser of a deployment's arguments.

        Returns:
            The parser, without a help option.
        """
        parser = ArgumentParser(prog="Deployment", add_help=False)
        parser.add_argument("--strategy", default=None)
        parser.add_argument("--ticker", default=None)
        parser.add_argument("--portfolio", default=None)
        parser.add_argument("--chart", default=None)
        parser.add_argument("--timeframe", default=None)
        parser.add_argument("--account", type=int, required=True)
        parser.add_argument("--parameters", required=True)
        parser.add_argument("--transport", default=Transport.Command.name, choices=Transport.names())
        parser.add_argument("--catch-up", default=CatchUp.Wait.name, choices=CatchUp.names())
        LimitAPI.declare(parser)
        parser.add_argument("--timeout", type=int, default=300)
        parser.add_argument("--handshake", type=int, default=180)
        parser.add_argument("--commit", default=None)
        parser.add_argument("--rehearsal", type=float, default=14.0)
        parser.add_argument("--paused", action="store_true")
        parser.add_argument("--suspended", default=None)
        parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
        parser.add_argument("--run", default=None)
        parser.add_argument("--user", default=None)
        return parser

    @classmethod
    def parse(cls, arguments: Union[str, Missing] = MISSING) -> Namespace:
        """Parses the argument text of a task.

        A deployment names its strategy, its securities and its timeframe, or the file of mandates that does (`--portfolio`). Beside a file, `--parameters` is the
        folder with a file for each mandate, and `--chart` and `--timeframe` only choose the chart the cBot stands on.

        Args:
            arguments: The task's arguments as one string; those of this process when missing.

        Returns:
            The settings.

        Raises:
            SystemExit: If an argument is missing, wrong, or says what the file says.
        """
        parser = cls.parser()
        settings = parser.parse_args(None if arguments is MISSING else split_arguments(arguments))
        if settings.portfolio is None:
            missing = [f"--{key}" for key in ("strategy", "ticker", "timeframe") if getattr(settings, key) is None]
            if missing: parser.error(f"the following arguments are required without --portfolio: {', '.join(missing)}")
            return settings
        beside = [f"--{key}" for key in ("strategy", "ticker") if getattr(settings, key) is not None]
        if beside: parser.error(f"{', '.join(beside)}: not allowed beside --portfolio, whose mandates name theirs")
        return settings

    @staticmethod
    def _listed_(text: Union[str, None]) -> list[str]:
        """Splits a list written on the command line on `,` or `;`, stripped and without empty entries.

        Args:
            text: The list; `None` for an empty one.
        """
        return [entry.strip() for entry in (text or "").replace(";", ",").split(",") if entry.strip()]

    @classmethod
    def suspended(cls, settings: Namespace) -> list[str]:
        """Lists the mandates a person suspends, by name.

        Args:
            settings: The parsed settings.
        """
        return cls._listed_(settings.suspended)

    @staticmethod
    def misfits(state: dict, outbox: list[dict], mandates: dict[str, str], layouts: Union[dict[str, str], Missing] = MISSING) -> list[str]:
        """Tells what keeps a run from going on from a snapshot.

        Each state goes back to the mandate of its name, which must trade the same product with the states and the memory it had; so must the portfolio. A mandate
        the snapshot does not name joins. One the run no longer has leaves only if a person had suspended it, and never while it holds something or has something
        on its way, which nobody would manage.

        Args:
            state: The state of the snapshot.
            outbox: The actions sent with it.
            mandates: The product of each mandate of the run, by name.
            layouts: The fingerprints of its parts (`SystemAPI.layouts`); not compared when missing.

        Returns:
            The reasons, none when it may.
        """
        saved, stopped = {record["Mandate"]: record["Ticker"] for record in state["Mandates"]}, state.get("Stopped", ())
        reasons = [f"{name} traded {saved[name]} and trades {ticker} now" for name, ticker in mandates.items() if saved.get(name, ticker) != ticker]
        if layouts is not MISSING:
            before = state.get("Layouts", {})
            changed = [name for name in {**before, **layouts} if name not in saved.keys() ^ mandates.keys() and before.get(name) != layouts.get(name)]
            if not before: reasons.append("The snapshot was written by older code and fits only the very same run")
            elif changed: reasons.append(f"{' · '.join(changed)} {'have' if len(changed) > 1 else 'has'} other states or memory than the saved ones")
        for record in state["Mandates"]:
            if (name := record["Mandate"]) in mandates: continue
            sent = sum(action["Mandate"] == name for action in outbox)
            held = [f"{count} {what}{'s' if count > 1 else ''}" for count, what in ((len(record["Positions"]), "position"), (len(record["Orders"]), "order"), (sent, "unanswered action")) if count]
            if held: reasons.append(f"{name} left the file and still has {' and '.join(held)}")
            elif name not in stopped: reasons.append(f"{name} left the file and was not suspended before")
        return reasons

    @classmethod
    def tickers(cls, settings: Namespace) -> list[str]:
        """Lists the securities a deployment trades.

        Args:
            settings: The parsed settings.

        Returns:
            The products of the file of mandates, each once, or the tickers of `--ticker`.

        Raises:
            ValueError: If the file of mandates is refused.
        """
        if settings.portfolio is not None: return list(dict.fromkeys(entry.Product for entry in PlanAPI(settings.portfolio).Mandates))
        return cls._listed_(settings.ticker)

    @classmethod
    def chart(cls, settings: Namespace) -> tuple[str, str]:
        """Names the chart the cBot stands on: its security, the first one traded unless another is given, and its timeframe, a minute when a file of mandates gives each its own.

        Args:
            settings: The parsed settings.

        Raises:
            ValueError: As `tickers`.
        """
        return settings.chart or cls.tickers(settings)[0], str(TimeframeAPI.normalize(settings.timeframe or "M1"))

    @classmethod
    def finest(cls, settings: Namespace) -> list[tuple[str, TimeframeAPI]]:
        """Lists the timeframe each mandate of a deployment acts on, the finest it hears of the security it trades.

        Args:
            settings: The parsed settings.

        Returns:
            The security and the timeframe of each mandate, in the run's order.

        Raises:
            ValueError: As `tickers`, or if a mandate's markets are malformed.
        """
        pinned = Path(settings.parameters)
        if settings.portfolio is None: mandates = [(ticker, ticker, settings.timeframe, {}) for ticker in cls.tickers(settings)]
        else: mandates = [(entry.Name, entry.Product, entry.Timeframe, entry.Changes) for entry in PlanAPI(settings.portfolio).Mandates]
        found = []
        for name, ticker, timeframe, changes in mandates:
            parameters = LadderAPI.merge(read_yaml(pinned / f"{name}.yml" if pinned.is_dir() else pinned), changes)
            found.append((ticker, MarketsAPI.finest(parameters.get("MarketManagement"), TimeframeAPI.normalize(timeframe), ticker)))
        return found

    @staticmethod
    def taken(uid: str) -> Path:
        """Names the folder with a deployment's own copy of its file of mandates and their parameters, laid out as the input of a run, and `Judged.json`: what its last start was judged by, and since when it trades the same.

        Args:
            uid: The task's UID.
        """
        return inspect_persistent("Deployments", uid, "Taken")

    @staticmethod
    def placed(settings: Namespace, folder: Path) -> Namespace:
        """Returns the settings of a deployment with the file of mandates and the parameters of a folder laid out as `taken`.

        Args:
            settings: The parsed settings.
            folder: The folder.
        """
        return Namespace(**{**vars(settings), "portfolio": str(folder / SystemAPI.PORTFOLIO), "parameters": str(folder / Path(SystemAPI.PARAMETERS).stem)})

    @classmethod
    def kept(cls, uid: str, settings: Namespace) -> Namespace:
        """Returns the settings a deployment runs with: those of the last file of mandates it took, whatever its task names now, or the given ones when it has taken none.

        Args:
            uid: The task's UID.
            settings: The parsed settings of the task.
        """
        folder = cls.taken(uid)
        return cls.placed(settings, folder) if settings.portfolio is not None and (folder / SystemAPI.PORTFOLIO).is_file() else settings

    @staticmethod
    def code(uid: str, commit: Union[str, None]) -> Path:
        """Names the folder a deployment's code runs from: the repository, or the copy of its commit, which its first start makes.

        Args:
            uid: The task's UID.
            commit: The commit it is pinned to, `None` for the repository as it is.

        Raises:
            LookupError: When the repository has no such commit.
        """
        if not commit: return traceback_root()
        resolved = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"], cwd=traceback_root(), capture_output=True, text=True, **windowless())
        if resolved.returncode: raise LookupError(f"Deployment Lookup: Refused · No commit {commit}")
        return inspect_persistent("Deployments", uid, resolved.stdout.strip()[:12], inspect_application())

    @staticmethod
    def understands(root: Path, portfolio: str) -> None:
        """Checks that the code a deployment runs reads its file of mandates, which may say what only a newer version knows.

        Args:
            root: The folder of that code.
            portfolio: The file.

        Raises:
            ValueError: When it is another version than this one and refuses the file.
        """
        if root == traceback_root(): return
        if not root.is_dir(): raise ValueError(f"No pinned code at {root}")
        process = subprocess.run([sys.executable, "-c", "import sys; from Library.System.Plan import PlanAPI; PlanAPI(sys.argv[1])", str(Path(portfolio).resolve())], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", **windowless())
        if process.returncode: raise ValueError(f"The pinned code cannot read the file · {(process.stderr.strip().splitlines() or ['No Reason Given'])[-1].removeprefix('ValueError: ')}")

    @classmethod
    def replay(cls, settings: Namespace, root: Path, account: dict, start: datetime, stop: datetime, folder: Path, *, description: str, timeout: float, trial: Union[str, Missing] = MISSING) -> Path:
        """Repeats a deployment, or one of its mandates on trial, offline over the stored ticks and on the terms of an account.

        Args:
            settings: The deployment's settings.
            root: The folder of the code to run.
            account: The account's record.
            start: The start of the span.
            stop: The end of the span.
            folder: The run's folder.
            description: What the run is for.
            timeout: Seconds the run may take.
            trial: A mandate on trial to run alone; its limits are its own and not the deployment's.

        Returns:
            The folder of its exports.

        Raises:
            RuntimeError: When the run fails.
        """
        terms = {"provider": account["Provider"], "account-asset": account["Asset"], "account-balance": account["Balance"], "account-type": account["AccountType"], "account-leverage": account["Leverage"],
                 "account-digits": account["AssetDigits"], "account-margin-mode": account["MarginMode"], "account-stop-out-level": account["MarginStopLevel"]}
        pinned = Path(settings.parameters).resolve()
        if settings.portfolio is not None: traded = ["--portfolio", str(Path(settings.portfolio).resolve())]
        else: traded = ["--strategy", settings.strategy, "--ticker", ",".join(cls.tickers(settings)), "--chart", cls.chart(settings)[0], "--timeframe", cls.chart(settings)[1]]
        # The backtest that pinned the parameters of the others left out a mandate on trial, which then takes its strategy's own
        if trial is MISSING or (pinned / f"{trial}.yml").is_file(): traded += ["--parameters", str(pinned)]
        command = [sys.executable, "-m", "Library.System.Main", "Backtesting", *traded, "--start", str(start), "--stop", str(stop), "--export", "--run", str(folder), "--description", description, "--console", "Error"]
        for name, value in terms.items():
            if value is not None: command += [f"--{name}", str(value)]
        # Joined to its flag, a name that begins like one is still read as a name
        command += LimitAPI.flags(settings) if trial is MISSING else [f"--trial={trial}"]
        process = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **windowless())
        if process.returncode: raise RuntimeError(f"{description} Replay: Failed · {(process.stdout + process.stderr).strip()[-400:]}")
        return folder / SystemAPI.OUTPUT / "Export"

    @classmethod
    def load(cls, db, uid: str) -> tuple[dict, Namespace]:
        """Reads a deployment's task and parses its arguments.

        Args:
            db: The database holding the scheduler's tasks.
            uid: The task's UID.

        Returns:
            The task's row and its parsed settings.

        Raises:
            LookupError: If no task has that UID.
        """
        row = db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
        if row is None: raise LookupError(f"Deployment Lookup: Refused · No task {uid}")
        return row, cls.parse(row["Arguments"])