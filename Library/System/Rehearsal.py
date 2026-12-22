"""The demo a strategy must pass before it trades a live account.

Main class: `RehearsalAPI`. A deployment that ran on a demo account is replayed offline with the parameters and the code about to go live, and every position it
opened must be one the replay opens too. A parameter or a line of code that changed since the demo shows up as a position the replay does not open.
"""
import subprocess
import sys
import uuid
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Union

from Library.Book.Account import AccountAPI
from Library.Book.Position import PositionAPI
from Library.Book.Trade import TradeAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Scheduler.Manager import ManagerAPI
from Library.System.Deployment import DeploymentAPI
from Library.System.Limit import LimitAPI
from Library.System.System import SystemAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Path import inspect_temporary

class RehearsalAPI:
    """Judges whether the demo deployments of a strategy ran long enough and did what their offline twins do."""

    def __init__(self, *, database: str, tolerance: float = 30.0, timeout: float = 3600.0) -> None:
        """
        Args:
            database: The database of the scheduler, the book and the market.
            tolerance: Seconds between the entry of a demo position and the entry of its twin; below a minute, so that two bars of the finest chart are never mixed up.
            timeout: Seconds the replay may take.
        """
        self._database_ = database
        self._tolerance_ = tolerance
        self._timeout_ = timeout
        self._manager_ = ManagerAPI(database=database)

    @staticmethod
    def _plot_(settings: Namespace) -> tuple:
        """Returns what two deployments must share to be the same strategy: its name, its securities, its chart and its timeframe.

        Args:
            settings: The parsed settings of a deployment.
        """
        tickers = DeploymentAPI.tickers(settings)
        return settings.strategy, frozenset(tickers), settings.chart or tickers[0], TimeframeAPI.normalize(settings.timeframe)

    @staticmethod
    def _start_(moment: datetime, timeframe: str) -> datetime:
        """Returns the start of the first whole bar from a moment on, which is the first one a deployment launched at that moment acts on.

        Bars longer than an hour follow the broker's day, so for them it is the moment itself: the replay then starts on a partial bar, which can only add a position.

        Args:
            moment: When the deployment was launched.
            timeframe: The chart's timeframe.
        """
        epoch, seconds = datetime(1970, 1, 1), TimeframeAPI(UID=TimeframeAPI.normalize(timeframe)).Seconds
        return moment + (epoch - moment) % timedelta(seconds=seconds) if seconds <= 3600.0 else moment

    def _spans_(self, settings: Namespace) -> list[tuple[str, datetime, datetime]]:
        """Finds the deployments of the same strategy and the span each one covers, from the launch of its first run to the end of its last.

        Args:
            settings: The settings about to go live.

        Returns:
            One `(task, start, stop)` per deployment, the longest first. Whether its account is a demo is for the book to tell.
        """
        spans = []
        for task in self._manager_.tasks(workflow="Trading"):
            runs = []
            for run in self._manager_.runs(task=task["UID"]):
                try: plot = self._plot_(DeploymentAPI.parse(run["Arguments"] or ""))
                except (Exception, SystemExit): continue
                if plot == self._plot_(settings) and run["StartedAt"] is not None: runs.append(run)
            if runs: spans.append((task["UID"], min(run["StartedAt"] for run in runs), max(run["StoppedAt"] or utc_now() for run in runs)))
        return sorted(spans, key=lambda span: span[2] - span[1], reverse=True)

    @staticmethod
    def _opened_(db, task: str, start: datetime, stop: datetime) -> tuple[Union[dict, None], list[dict]]:
        """Reads the positions a deployment opened on a demo account, whether still open or closed.

        Args:
            db: The open database.
            task: The deployment's task, which is the label of its positions.
            start: The start of the span.
            stop: The end of the span.

        Returns:
            The account's record, `None` when the deployment opened nothing on a demo account, and the positions in the order they were opened.
        """
        found = {}
        parameters = {"task": task, "start": start, "stop": stop}
        for table, key in ((TradeAPI, "Position"), (PositionAPI, "UID")):
            for row in db.records(schema=table.Schema, table=table.Table, condition='"Label" = :task: AND "EntryTimestamp" >= :start: AND "EntryTimestamp" < :stop:', parameters=parameters): found.setdefault(row[key], row)
        accounts = {uid: db.first(schema=AccountAPI.Schema, table=AccountAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid}) for uid in {row["Account"] for row in found.values()}}
        demo = {uid: account for uid, account in accounts.items() if account is not None and account["Environment"] == "Demo"}
        rows = sorted((row for row in found.values() if row["Account"] in demo), key=lambda row: row["EntryTimestamp"])
        if not rows: return None, []
        securities = {uid: db.first(schema=SecurityAPI.Schema, table=SecurityAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})["Ticker"] for uid in {row["Security"] for row in rows}}
        return {**demo[rows[0]["Account"]], "Balance": rows[0]["EntryBalance"] or demo[rows[0]["Account"]]["Balance"]}, [{"Security": securities[row["Security"]], "Direction": row["Direction"], "EntryTimestamp": row["EntryTimestamp"]} for row in rows]

    def _twin_(self, settings: Namespace, root: Path, account: dict, start: datetime, stop: datetime) -> list[dict]:
        """Replays the span offline with the parameters and the code about to go live.

        Args:
            settings: The settings about to go live.
            root: The folder of the code about to go live.
            account: The demo account's record.
            start: The start of the span.
            stop: The end of the span.

        Returns:
            The positions the replay opened.

        Raises:
            RuntimeError: When the replay fails.
        """
        folder, tickers = inspect_temporary(SystemAPI.RUNS, uuid.uuid4().hex), DeploymentAPI.tickers(settings)
        terms = {"provider": account["Provider"], "account-asset": account["Asset"], "account-balance": account["Balance"], "account-type": account["AccountType"], "account-leverage": account["Leverage"],
                 "account-digits": account["AssetDigits"], "account-margin-mode": account["MarginMode"], "account-stop-out-level": account["MarginStopLevel"]}
        command = [sys.executable, "-m", "Library.System.Main", "Backtesting", "--strategy", settings.strategy, "--ticker", ",".join(tickers), "--chart", settings.chart or tickers[0], "--timeframe", settings.timeframe,
                   "--start", str(start), "--stop", str(stop), "--parameters", str(Path(settings.parameters).resolve()), "--export", "--run", str(folder), "--description", "Rehearsal", "--console", "Error"]
        for name, value in terms.items():
            if value is not None: command += [f"--{name}", str(value)]
        command += LimitAPI.flags(settings)
        process = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self._timeout_)
        if process.returncode: raise RuntimeError(f"Rehearsal Replay: Failed · {(process.stdout + process.stderr).strip()[-400:]}")
        files = [path for path in (folder / SystemAPI.OUTPUT / "Export" / f"{name}.csv" for name in ("Trades", "Positions")) if path.is_file()]
        rows = {}
        for path in files:
            for row in pl.read_csv(path, try_parse_dates=True).to_dicts(): rows.setdefault((row["Security"], row.get("Position", row["UID"])), row)
        return [{"Security": row["Security"], "Direction": row["Direction"], "EntryTimestamp": row["EntryTimestamp"]} for row in rows.values()]

    def unmatched(self, demo: list[dict], twin: list[dict]) -> list[dict]:
        """Pairs every demo position with one the replay opened on the same security and side at the same time, each used once.

        Args:
            demo: The demo's positions.
            twin: The replay's positions.

        Returns:
            The demo's positions left without a twin.
        """
        free, missing = list(twin), []
        for position in demo:
            near = [other for other in free if (other["Security"], other["Direction"]) == (position["Security"], position["Direction"]) and abs((other["EntryTimestamp"] - position["EntryTimestamp"]).total_seconds()) <= self._tolerance_]
            if not near:
                missing.append(position)
                continue
            free.remove(min(near, key=lambda other: abs((other["EntryTimestamp"] - position["EntryTimestamp"]).total_seconds())))
        return missing

    def judge(self, settings: Namespace, root: Path) -> list[str]:
        """Judges the longest demo of a strategy.

        Args:
            settings: The settings about to go live, `rehearsal` being the days of demo they ask for.
            root: The folder of the code about to go live.

        Returns:
            The reasons it may not go live; empty when the demo was long enough and the replay opened every position it did.
        """
        with PostgresDatabaseAPI(database=self._database_) as db:
            for task, launched, stop in self._spans_(settings):
                account, demo = self._opened_(db, task, launched, stop)
                if demo: break
            else: return [f"No demo of this strategy opened a position · run it on a demo account for {settings.rehearsal:g} days first"]
        days = (stop - launched).total_seconds() / 86400.0
        if days < settings.rehearsal: return [f"{days:.1f} of {settings.rehearsal:g} days on demo ({task})"]
        missing = self.unmatched(demo, self._twin_(settings, root, account, self._start_(launched, settings.timeframe), stop))
        if not missing: return []
        first = missing[0]
        return [f"{len(missing)} of {len(demo)} demo positions were not opened by the replay ({task}) · the first is a {first['Direction']} of {first['Security']} at {first['EntryTimestamp']:%Y-%m-%d %H:%M:%S}"]