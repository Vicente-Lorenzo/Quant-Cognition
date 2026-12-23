"""The mandates on trial: `TrialAPI` runs each of them offline, every day, on the terms of the deployment it may join, and tells what it would have made."""
from argparse import Namespace
from datetime import datetime, time
from pathlib import Path

from Library.Book.Account import AccountAPI
from Library.Book.Replay import ReplayAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI, Severity
from Library.Recovery import BrokerAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Plan import EntryAPI, PlanAPI
from Library.System.System import SystemAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.IO import remove
from Library.Utility.Path import inspect_persistent

class TrialAPI:
    """
    Runs the mandates on trial of every deployment over the ticks stored since the first day of their trial.

    A trial trades nothing. It is the backtest of that mandate alone, with the code its deployment runs and on the balance its account had that day, so every
    day's figures replace those of the day before, and anyone can repeat them with `Backtesting --portfolio FILE --trial NAME`.
    """

    def __init__(self, *, database: str, timeout: float = 3600.0) -> None:
        """
        Args:
            database: The database of the scheduler, the book and the market.
            timeout: Seconds one trial may take.
        """
        self._database_ = database
        self._timeout_ = timeout
        self._manager_ = ManagerAPI(database=database)
        self._broker_ = BrokerAPI(database=database)
        self._notification_ = NotificationAPI(database=database)
        self._log_ = LoggingAPI()

    def _listed_(self) -> list[tuple[dict, Namespace]]:
        """Lists the enabled deployments that trade a file of mandates, each task with its settings."""
        found = []
        for task in self._manager_.tasks(workflow="Trading", enabled=True):
            # Not every task of the workflow is a deployment, and the arguments of one that is may be broken, which its own start tells
            try: settings = DeploymentAPI.parse(task["Arguments"] or "")
            except (Exception, SystemExit): continue
            if settings.portfolio is not None: found.append((task, settings))
        return found

    def _account_(self, settings: Namespace, moment: datetime) -> dict:
        """
        Reads the account of a deployment as it was at a moment.

        Args:
            settings: The deployment's settings.
            moment: The moment.

        Returns:
            Its record, with the balance of that moment.

        Raises:
            LookupError: When the book does not mirror the account.
        """
        login = self._broker_.account(settings.account)["Login"]
        with PostgresDatabaseAPI(database=self._database_) as db:
            account = db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"Number" = :number:', parameters={"number": login})
            if account is None: raise LookupError(f"Account {BrokerAPI.masked(login)} is not in the book")
            balance = ReplayAPI.balance(ReplayAPI.facts(db, account["UID"]))(moment)
        return {**account, "Balance": balance if balance is not None else account["Balance"]}

    @staticmethod
    def _told_(folder: Path, balance: float, asset: str) -> str:
        """
        Sums up a run from its exports.

        Args:
            folder: The folder of its exports.
            balance: The balance it began with.
            asset: The account's asset.

        Returns:
            What it made, what is still open counted, its largest fall, and its positions.
        """
        # A run that had no bar yet has no equity to export
        if not (folder / "Equity.csv").is_file(): return "No Bar Yet"
        worth = pl.concat([pl.Series([balance]), pl.read_csv(folder / "Equity.csv")[:, 1].cast(pl.Float64)])
        net, fall = worth[-1] - balance, (1.0 - worth / worth.cum_max()).max()
        closed, still = (set(pl.read_csv(path)[name]) if (path := folder / f"{table}.csv").is_file() else set() for table, name in (("Trades", "Position"), ("Positions", "UID")))
        return f"Net {net:+.2f} {asset} ({100.0 * net / balance:+.2f}%) · Fall {100.0 * fall:.2f}% · {len(closed | still)} Positions · {len(still)} Open"

    def _try_(self, task: dict, settings: Namespace, entry: EntryAPI) -> str:
        """
        Runs one trial from its first day to now, in the folder of the run before it.

        Args:
            task: The deployment's task.
            settings: Its settings.
            entry: The mandate on trial.

        Returns:
            What to tell of it.
        """
        start, now = datetime.combine(entry.Trial, time()), utc_now()
        if start > now: return f"{entry.Name} begins on {entry.Trial}"
        account, folder = self._account_(settings, start), inspect_persistent(SystemAPI.RUNS, f"{task['UID']} {entry.Name}")
        remove(folder, safe=False)
        exports = DeploymentAPI.replay(settings, DeploymentAPI.code(task["UID"], settings.commit), account, start, now, folder, description="Trial", timeout=self._timeout_, trial=entry.Name)
        return f"{entry.Name} since {entry.Trial} · {self._told_(exports, account['Balance'], account['Asset'])}"

    def run(self) -> str:
        """Runs every trial, tells `Operations` of each deployment's in one message, and returns the task's outcome; one that fails is told and does not stop the next."""
        count, failures = 0, 0
        for task, settings in self._listed_():
            told, failed = [], 0
            try: trials = PlanAPI(settings.portfolio).Trials
            except ValueError as error: trials, told, failed = [], [f"Failed · {error}"], 1
            for entry in trials:
                try: told.append(self._try_(task, settings, entry))
                except Exception as error:
                    self._log_.warning(lambda error=error, entry=entry: f"Trial Replay: Failed ({entry.Name}) · {error}")
                    told.append(f"{entry.Name} · Failed · {error}")
                    failed += 1
            if told: self._notification_.notify("Operations", Severity.Warning if failed else Severity.Info, " | ".join((f"{task['Name']} · On Trial", *told)), source="Trading.Trial")
            count, failures = count + len(trials), failures + failed
        return f"{count} Trials · {failures} Failed"

__all__ = ["TrialAPI"]