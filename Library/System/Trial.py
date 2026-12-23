"""The mandates on trial: `TrialAPI` runs each of them offline, every day, on the terms of the deployment it may join, and tells what it would have made."""
from argparse import Namespace
from datetime import datetime, time
from pathlib import Path
from time import monotonic, sleep

from Library.Book.Account import AccountAPI
from Library.Book.Replay import ReplayAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI, Severity
from Library.Recovery import BrokerAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.Statistic.Label import MAXEQUITYDRAWDOWNPERC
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

    def __init__(self, *, database: str, timeout: float = 3600.0, patience: float = 1800.0) -> None:
        """
        Args:
            database: The database of the scheduler, the book and the market.
            timeout: Seconds one trial may take.
            patience: Seconds the service that stores the ticks is given to catch up.
        """
        self._database_ = database
        self._timeout_ = timeout
        self._patience_ = patience
        self._manager_ = ManagerAPI(database=database)
        self._broker_ = BrokerAPI(database=database)
        self._notification_ = NotificationAPI(database=database)
        self._log_ = LoggingAPI()

    def _listed_(self) -> list[tuple[dict, Namespace]]:
        """Lists the enabled deployments that trade a file of mandates, each task with its settings."""
        found = []
        for task in self._manager_.tasks(workflow="Trading", enabled=True):
            # Not every task of the workflow is a deployment, and the arguments of one that is may be broken, which its own start tells
            if not task["Arguments"]: continue
            try: settings = DeploymentAPI.parse(task["Arguments"])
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
            Its record, with the balance of that moment, or the first it had after it.

        Raises:
            LookupError: When the book does not mirror the account, or it never held anything since.
        """
        login = self._broker_.account(settings.account)["Login"]
        with PostgresDatabaseAPI(database=self._database_) as db:
            account = db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"Number" = :number:', parameters={"number": login})
            if account is None: raise LookupError(f"Account {BrokerAPI.masked(login)} is not in the book")
            facts = ReplayAPI.facts(db, account["UID"])
        # An account opened later that day held nothing yet when the day began
        balance = ReplayAPI.balance(facts)(moment) or next((after for stamp, _, after in sorted(facts) if stamp > moment and after > 0.0), account["Balance"])
        if not balance: raise LookupError(f"Account {BrokerAPI.masked(login)} holds nothing")
        return {**account, "Balance": balance}

    def _catch_up_(self, deadline: float) -> None:
        """
        Waits until the stored ticks are up to date, since after the machine starts everything starts together.

        Args:
            deadline: The moment, in this process's seconds, after which the trials run on what there is.
        """
        while not self._manager_.running("Data.Market") and monotonic() < deadline: sleep(10.0)

    @staticmethod
    def _told_(folder: Path, balance: float, asset: str) -> str:
        """
        Sums up a run from its exports.

        Args:
            folder: The folder of its exports.
            balance: The balance it began with.
            asset: The account's asset.

        Returns:
            What it made, what is still open counted, its largest fall, its positions and the last bar it had.
        """
        # A run that had no bar yet has no equity to export
        if not (folder / "Equity.csv").is_file(): return "No Bar Yet"
        last, worth, *_ = pl.read_csv(folder / "Equity.csv").row(-1)
        net, fall = worth - balance, next(row[-1] for row in pl.read_csv(folder / "Net.csv", infer_schema=False).iter_rows() if row[0] == MAXEQUITYDRAWDOWNPERC)
        closed, still = (set(pl.read_csv(path)[name]) if (path := folder / f"{table}.csv").is_file() else set() for table, name in (("Trades", "Position"), ("Positions", "UID")))
        return f"Net {net:+.2f} {asset} ({100.0 * net / balance:+.2f}%) · Fall {float(fall):.2f}% · {len(closed | still)} Positions · {len(still)} Open · Last Bar {last[:16].replace('T', ' ')}"

    def _try_(self, task: dict, settings: Namespace, root: Path, entry: EntryAPI) -> str:
        """
        Runs one trial from its first day to now, in place of the run before it, which stays when this one fails.

        Args:
            task: The deployment's task.
            settings: Its settings.
            root: The folder of the code it runs.
            entry: The mandate on trial.

        Returns:
            What to tell of it.
        """
        start, now = datetime.combine(entry.Trial, time()), utc_now()
        if start > now: return f"{entry.Name} begins on {entry.Trial}"
        account, folder = self._account_(settings, start), inspect_persistent(SystemAPI.RUNS, f"{task['UID']} {entry.Name}")
        fresh = folder.with_name(f"{folder.name} Next")
        remove(fresh, safe=False)
        try:
            told = self._told_(DeploymentAPI.replay(settings, root, account, start, now, fresh, description="Trial", timeout=self._timeout_, trial=entry.Name), account["Balance"], account["Asset"])
            remove(folder, safe=False)
            fresh.rename(folder)
        finally: remove(fresh)
        return f"{entry.Name} since {entry.Trial} · {told}"

    def run(self) -> str:
        """Runs every trial, tells `Operations` of each deployment's in one message, and returns the task's outcome; one that fails is told and does not stop the next."""
        count, failures, deadline = 0, 0, monotonic() + self._patience_
        for task, settings in self._listed_():
            told, failed, trials = [], 0, []
            try:
                trials = PlanAPI(settings.portfolio).Trials
                if trials:
                    root = DeploymentAPI.code(task["UID"], settings.commit)
                    DeploymentAPI.understands(root, settings.portfolio)
                    self._catch_up_(deadline)
            except Exception as error: trials, told, failed = [], [f"Failed · {error}"], 1
            for entry in trials:
                try: told.append(self._try_(task, settings, root, entry))
                except Exception as error:
                    self._log_.warning(lambda error=error, entry=entry: f"Trial Replay: Failed ({entry.Name}) · {error}")
                    told.append(f"{entry.Name} · Failed · {error}")
                    failed += 1
            if told: self._notification_.notify("Operations", Severity.Warning if failed else Severity.Info, " | ".join((f"{task['Name']} · On Trial", *told)), source="Trading.Trial")
            count, failures = count + len(trials), failures + failed
        return f"{count} Trials · {failures} Failed"

__all__ = ["TrialAPI"]