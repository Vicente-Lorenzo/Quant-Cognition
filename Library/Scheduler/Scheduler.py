"""The Scheduler daemon: `SchedulerAPI`, which opens cycles, starts runs, supervises services and reaps dead runs, and `migrate`, which provisions its tables and triggers."""
import time
import subprocess
import networkx as nx
from datetime import datetime, timedelta
from typing import Union

from croniter import croniter

from Library.Utility.Datetime import local_to_utc, utc_now, utc_to_local
from Library.Logging import LoggingAPI
from Library.Logging.Log import LogAPI
from Library.Notification import MessageAPI, NotificationAPI
from Library.Utility.Runtime import terminate
from Library.Scheduler.Workflow import WorkflowAPI, Kind
from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Cycle import CycleAPI
from Library.Scheduler.Dependency import DependencyAPI
from Library.Scheduler.Run import RunAPI, RunStatus
from Library.Scheduler.Alert import AlertAPI
from Library.Scheduler.Executor import ExecutorAPI
from Library.Scheduler.Coordinator import CoordinatorAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.Database import PostgresDatabaseAPI, QueryAPI
from Library.Utility.Typing import MISSING, Missing

class SchedulerAPI:
    """
    The Scheduler daemon: each tick reaps dead runs, supervises services, retries crashes and advances workflows.

    A tick runs when a change to the Scheduler tables wakes it (`LISTEN`/`NOTIFY` on `channel()`), or after `interval`
    seconds at the latest; it spawns one runner process per run and never runs a task itself.
    """

    def __init__(self, *, database: str, interval: int = 30, concurrency: int = 4, lease: int = 90, retire: int = 60, backoff: int = 300, settle: int = 300) -> None:
        """
        Builds the daemon for the scheduler of one database.

        Args:
            database: The database holding the Scheduler schema.
            interval: Seconds between two ticks when no change wakes the daemon.
            concurrency: The most scheduled runs alive at once.
            lease: Seconds without a heartbeat after which a run counts as dead, and the life under which a service counts as crashed.
            retire: Seconds a service turned off keeps running.
            backoff: The longest wait in seconds between two starts of a crashing service.
            settle: Seconds a restarted service must run before it counts as recovered.
        """
        self._database_ = database
        self._interval_ = interval
        self._concurrency_ = concurrency
        self._lease_ = lease
        self._retire_ = retire
        self._backoff_ = backoff
        self._settle_ = settle
        self._services_ = {}
        self._retiring_ = {}
        self._spawns_ = {}
        self._crashes_ = {}
        self._settled_ = set()
        self._issued_ = {}
        self._running_ = False
        self._started_ = utc_now()
        self._ticked_ = None
        self._grace_ = None
        self._launch_ = None
        self._listener_ = None
        self._log_ = LoggingAPI(database)

    @staticmethod
    def channel() -> str:
        """Returns the `LISTEN`/`NOTIFY` channel the Scheduler tables' triggers wake the daemon on."""
        return "Scheduler"

    @staticmethod
    def _indexes_(db: PostgresDatabaseAPI) -> None:
        """Creates the indexes behind the latest-row lookups on runs and cycles, dropping the ones they replace."""
        schema = WorkflowAPI.Schema
        db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Run_TID_StartedAt_idx"'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_TID_StartedAt_Latest_idx" ON "{schema}"."{RunAPI.Table}" ("TID", "StartedAt" DESC NULLS LAST)'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_CID_idx" ON "{schema}"."{RunAPI.Table}" ("CID")'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_Status_idx" ON "{schema}"."{RunAPI.Table}" ("Status")'))
        db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Cycle_WID_StartedAt_idx"'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Cycle_WID_StartedAt_Latest_idx" ON "{schema}"."{CycleAPI.Table}" ("WID", "StartedAt" DESC NULLS LAST)'))

    @staticmethod
    def _notify_(db: PostgresDatabaseAPI) -> None:
        """Creates the triggers that wake the daemon: any change to workflows, tasks or edges, and an inserted, deleted or re-statused cycle or run, so heartbeats stay silent."""
        schema, channel = WorkflowAPI.Schema, SchedulerAPI.channel()
        db.executeone(QueryAPI(f'CREATE OR REPLACE FUNCTION "{schema}"."Notify"() RETURNS TRIGGER AS $$ BEGIN PERFORM pg_notify(\'{channel}\', \'\'); RETURN NULL; END $$ LANGUAGE plpgsql'))
        for table in (WorkflowAPI.Table, TaskAPI.Table, DependencyAPI.Table):
            db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Notify" ON "{schema}"."{table}"'))
            db.executeone(QueryAPI(f'CREATE TRIGGER "Notify" AFTER INSERT OR UPDATE OR DELETE ON "{schema}"."{table}" FOR EACH STATEMENT EXECUTE FUNCTION "{schema}"."Notify"()'))
        for table in (CycleAPI.Table, RunAPI.Table):
            db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Notify" ON "{schema}"."{table}"'))
            db.executeone(QueryAPI(f'CREATE TRIGGER "Notify" AFTER INSERT OR DELETE ON "{schema}"."{table}" FOR EACH STATEMENT EXECUTE FUNCTION "{schema}"."Notify"()'))
            db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "NotifyStatus" ON "{schema}"."{table}"'))
            db.executeone(QueryAPI(f'CREATE TRIGGER "NotifyStatus" AFTER UPDATE ON "{schema}"."{table}" FOR EACH ROW WHEN (OLD."Status" IS DISTINCT FROM NEW."Status") EXECUTE FUNCTION "{schema}"."Notify"()'))

    @staticmethod
    def _alert_(db: PostgresDatabaseAPI) -> None:
        """Creates the trigger that turns a run's status into the messages its alerts ask for; a service that keeps failing is announced once, until it has run steadily again."""
        schema, message = WorkflowAPI.Schema, f'"{MessageAPI.Schema}"."{MessageAPI.Table}"'
        alert, task, now = f'"{schema}"."{AlertAPI.Table}"', f'"{schema}"."{TaskAPI.Table}"', "timezone('UTC', clock_timestamp())"
        text = 'concat_ws(\' · \', coalesce(t."Name", NEW."TID"), NEW."Status", CASE WHEN NEW."ExitCode" IS NOT NULL THEN \'Exit \' || NEW."ExitCode" END)'
        rank = 'CASE a."Severity" WHEN \'Critical\' THEN 2 WHEN \'Warning\' THEN 1 ELSE 0 END'
        matched = 'a."Enabled" AND NEW."Status" = ANY(string_to_array(a."Statuses", \',\')) AND (a."TID" = NEW."TID" OR (a."TID" IS NULL AND (a."WID" IS NULL OR a."WID" = t."WID")))'
        previous = f'SELECT r."Status" FROM "{schema}"."{RunAPI.Table}" r WHERE r."TID" = NEW."TID" AND r."UID" <> NEW."UID" AND r."StartedAt" <= NEW."StartedAt" ORDER BY r."StartedAt" DESC NULLS LAST LIMIT 1'
        repeated = f'NEW."Kind" = \'{Kind.Service.name}\' AND NEW."Status" = \'{RunStatus.Failure.name}\' AND COALESCE(NEW."StoppedAt" - NEW."StartedAt" < interval \'5 minutes\', FALSE) AND COALESCE(({previous}) = \'{RunStatus.Failure.name}\', FALSE)'
        body = (f'IF {repeated} THEN RETURN NULL; END IF; '
                f'INSERT INTO {message} ("UID", "Audience", "Severity", "Text", "Source", "CreatedAt", "Status", "UpdatedAt", "UpdatedBy") '
                f'SELECT DISTINCT ON (a."Audience") replace(CAST(gen_random_uuid() AS text), \'-\', \'\'), a."Audience", a."Severity", {text}, NEW."UID", {now}, \'Pending\', {now}, \'Scheduler\' '
                f'FROM {alert} a LEFT JOIN {task} t ON t."UID" = NEW."TID" WHERE {matched} ORDER BY a."Audience", {rank} DESC; '
                f'IF FOUND THEN PERFORM pg_notify(\'{NotificationAPI.channel()}\', \'\'); END IF;')
        db.executeone(QueryAPI(f'CREATE OR REPLACE FUNCTION "{schema}"."Alert"() RETURNS TRIGGER AS $$ BEGIN BEGIN {body} EXCEPTION WHEN OTHERS THEN RAISE WARNING \'Alert Failed · %\', SQLERRM; END; RETURN NULL; END $$ LANGUAGE plpgsql'))
        db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "Alert" ON "{schema}"."{RunAPI.Table}"'))
        db.executeone(QueryAPI(f'CREATE TRIGGER "Alert" AFTER INSERT ON "{schema}"."{RunAPI.Table}" FOR EACH ROW EXECUTE FUNCTION "{schema}"."Alert"()'))
        db.executeone(QueryAPI(f'DROP TRIGGER IF EXISTS "AlertStatus" ON "{schema}"."{RunAPI.Table}"'))
        db.executeone(QueryAPI(f'CREATE TRIGGER "AlertStatus" AFTER UPDATE OF "Status" ON "{schema}"."{RunAPI.Table}" FOR EACH ROW WHEN (OLD."Status" IS DISTINCT FROM NEW."Status") EXECUTE FUNCTION "{schema}"."Alert"()'))

    @staticmethod
    def migrate(db: PostgresDatabaseAPI) -> None:
        """
        Creates or migrates everything the Scheduler needs in a database: the log table, the notification tables, the six Scheduler tables, their indexes and triggers; safe to repeat.

        The `Auth` schema must be migrated first (`AuthAPI.migrate`), since owners and auditors reference its users.
        """
        db.create(schema=LogAPI.Schema)
        LogAPI(db=db, migrate=True)
        NotificationAPI.migrate(db)
        db.create(schema=WorkflowAPI.Schema)
        WorkflowAPI(db=db, migrate=True)
        TaskAPI(db=db, migrate=True)
        DependencyAPI(db=db, migrate=True)
        CycleAPI(db=db, migrate=True)
        RunAPI(db=db, migrate=True)
        AlertAPI(db=db, migrate=True)
        SchedulerAPI._indexes_(db)
        SchedulerAPI._notify_(db)
        SchedulerAPI._alert_(db)

    def _listen_(self) -> Union[PostgresDatabaseAPI, None]:
        """Opens the connection that listens on the channel; None when it fails, which falls back to polling."""
        try:
            listener = PostgresDatabaseAPI(database=self._database_)
            listener.connect()
            listener.listen(channel=self.channel())
            return listener
        except Exception as error:
            self._log_.warning(lambda error=error: f"Scheduler Listen: Failed · Due to {error} · Falling back to {self._interval_}s Polling")
            return None

    def _wait_(self) -> None:
        """Waits for a notification or the interval; a lost listener is dropped and reopened after one plain interval."""
        if self._listener_ is None:
            time.sleep(self._interval_)
            self._listener_ = self._listen_()
            return
        try:
            self._listener_.wait(timeout=self._interval_)
        except Exception:
            self._listener_ = None

    @staticmethod
    def _members_(status: tuple) -> str:
        """Returns statuses as an SQL list of literals."""
        return ", ".join(f"'{name}'" for name in status)

    @staticmethod
    def _next_(schedule: str, moment: datetime, zone: Union[str, None, Missing] = MISSING) -> datetime:
        """
        Returns the first firing of a cron schedule strictly after a moment.

        The schedule is read in the zone's wall-clock time; both stamps are naive UTC. Advancing until the UTC candidate is
        later handles the hour repeated when clocks go back.
        """
        cron = croniter(schedule, utc_to_local(moment, zone))
        while (candidate := local_to_utc(cron.get_next(datetime), zone)) <= moment: continue
        return candidate

    @staticmethod
    def _previous_(schedule: str, moment: datetime, zone: Union[str, None, Missing] = MISSING) -> datetime:
        """Returns the latest firing of a cron schedule at or before a moment, trying both readings of a repeated hour."""
        local = croniter(schedule, utc_to_local(moment, zone)).get_prev(datetime)
        return max(candidate for candidate in (local_to_utc(local, zone), local_to_utc(local.replace(fold=1), zone)) if candidate <= moment)

    @staticmethod
    def _due_(schedule: Union[str, None], last: Union[datetime, None], now: datetime, zone: Union[str, None, Missing] = MISSING) -> bool:
        """Tells whether a schedule has fired since its last firing; never without a schedule, at once when it never fired."""
        if not schedule: return False
        if last is None: return True
        return SchedulerAPI._next_(schedule, last, zone) <= now

    @staticmethod
    def _timely_(schedule: Union[str, None], opened: Union[datetime, None], now: datetime, zone: Union[str, None, Missing] = MISSING) -> bool:
        """Tells whether a member's gate time has passed in a cycle opened at a moment; at once without a schedule, never without a cycle."""
        if not schedule: return True
        if opened is None: return False
        return SchedulerAPI._next_(schedule, opened - timedelta(seconds=1), zone) <= now

    def _issue_(self, key: tuple) -> bool:
        """
        Tells whether a spawn of a key (cycle, task, attempt) may go out, and records it.

        The same key is not spawned again within a lease, which covers the gap before the runner writes its row.
        """
        clock = time.monotonic()
        last = self._issued_.get(key)
        if last is not None and clock - last < self._lease_: return False
        if len(self._issued_) > 1024: self._issued_ = {k: v for k, v in self._issued_.items() if clock - v < self._lease_}
        self._issued_[key] = clock
        return True

    def _spawn_(self, tid: str, cycle: Union[str, None] = None, retry: int = 0) -> subprocess.Popen:
        """Starts a runner for one run; a test seam."""
        return ExecutorAPI.spawn(tid, database=self._database_, cycle=cycle, retry=retry)

    def _task_(self, db: PostgresDatabaseAPI, tid: str) -> TaskAPI:
        """Reads a task and detaches it from the connection."""
        task = TaskAPI(UID=tid, db=db, autoload=True)
        task._db_ = None
        return task

    def _tasks_(self, db: PostgresDatabaseAPI) -> list[dict]:
        """Returns the enabled task rows."""
        return db.records(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"Enabled" = :enabled:', parameters={"enabled": True})

    def _latest_(self, db: PostgresDatabaseAPI, tid: str) -> Union[dict, None]:
        """Returns a task's latest run row by start time, or None."""
        return db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', parameters={"tid": tid})

    def _dedup_(self, db: PostgresDatabaseAPI, tid: str) -> bool:
        """Tells whether a task's latest run has not ended, so it must not start again."""
        row = self._latest_(db, tid)
        return row is not None and row["Status"] not in RunAPI.Ended

    def _is_latest_(self, db: PostgresDatabaseAPI, row: dict) -> bool:
        """Tells whether no later attempt of the same task in the same cycle exists."""
        condition, parameters = db.where(TID=row["TID"], CID=row["CID"])
        return db.first(schema=RunAPI.Schema, table=RunAPI.Table, columns=["UID"], condition=f'{condition} AND "StartedAt" > :started:', parameters={**(parameters or {}), "started": row["StartedAt"]}) is None

    def _retry_(self, db: PostgresDatabaseAPI, now: datetime, budget: int) -> int:
        """
        Spawns the next attempt of every retrying run whose delay has passed.

        Args:
            db: The open connection.
            now: The tick's time, naive UTC.
            budget: How many runs may still be spawned.

        Returns:
            The budget left.
        """
        for row in db.records(schema=RunAPI.Schema, table=RunAPI.Table, condition='"Status" = :retrying:', parameters={"retrying": RunStatus.Retrying.name}):
            if budget <= 0: break
            if not self._is_latest_(db, row): continue
            task = self._task_(db, row["TID"])
            if row["StoppedAt"] is None or row["StoppedAt"] + timedelta(seconds=task.RetryDelay or 0) > now: continue
            retry = (row["Retry"] or 0) + 1
            if not self._issue_((row["CID"], row["TID"], retry)): continue
            self._spawn_(row["TID"], cycle=row["CID"], retry=retry)
            budget -= 1
            self._log_.info(lambda row=row, retry=retry: f"Run Retry: Dispatched ({row['TID']}) · Retry {retry}")
        return budget

    def _busy_(self, db: PostgresDatabaseAPI, scheduled: set) -> int:
        """Counts the busy runs of scheduled tasks, which use the concurrency budget."""
        frame = db.select(schema=RunAPI.Schema, table=RunAPI.Table, columns=["TID"], condition=f'"Status" IN ({self._members_(RunAPI.Busy)})', legacy=False)
        return sum(1 for tid in frame["TID"].to_list() if tid in scheduled)

    def _suspended_(self, now: datetime) -> bool:
        """
        Tells whether reaping must wait, after a gap in the daemon's own ticks.

        A gap of more than two intervals (a sleeping machine, a database outage) is time the daemon could not observe; reaping is
        deferred one lease, so every live runner can beat again first.
        """
        if self._ticked_ is not None and (now - self._ticked_).total_seconds() > 2 * self._interval_:
            self._grace_ = now + timedelta(seconds=self._lease_)
            self._log_.warning(lambda gap=now - self._ticked_: f"Scheduler Resume: Reap Deferred · Unobserved {gap.total_seconds():.0f}s · {self._lease_}s Grace")
        self._ticked_ = now
        return self._grace_ is not None and now < self._grace_

    def _reap_(self, db: PostgresDatabaseAPI, now: datetime) -> None:
        """
        Closes every busy run whose heartbeat is older than the lease.

        A service silent since before this daemon started went down with the previous one and closes `Success`; anything else
        closes as a failure, through retry and review. Every reaped run stops at its last heartbeat.
        """
        stale = now - timedelta(seconds=self._lease_)
        for row in db.records(schema=RunAPI.Schema, table=RunAPI.Table, condition=f'"Status" IN ({self._members_(RunAPI.Busy)}) AND "Heartbeat" < :stale:', parameters={"stale": stale}):
            # A service silent since before this daemon started went down with the previous one (a reboot, a logoff), not on its own
            if Kind.parse(row["Kind"]) is Kind.Service and row["Heartbeat"] < self._started_:
                RunAPI.closed(row, row["Heartbeat"], Status=RunStatus.Success.name, db=db).save(by="Restart")
                self._log_.info(lambda row=row: f"Run Reap: Stopped ({row['TID']}) · Went down with the previous Scheduler")
                continue
            task = self._task_(db, row["TID"])
            status = RunAPI.outcome(failure=True, approval=task.RequiresApproval, review=task.RequiresReview, retriable=(row["Retry"] or 0) < (task.MaxRetry or 0))
            # The last heartbeat is when the run was last alive; the reaping moment would count the hours the machine was off
            run = RunAPI.closed(row, row["Heartbeat"], Status=status, db=db)
            run.save(by="Reaper")
            self._log_.warning(lambda row=row, run=run: f"Run Reap: {RunStatus.parse(run.Status).name} ({row['UID']}) · Due to stale heartbeat")

    def _alive_(self, tid: str) -> bool:
        """Tells whether the daemon's process for a service is still running."""
        handle = self._services_.get(tid)
        return handle is not None and handle.poll() is None

    def _useful_(self, db: PostgresDatabaseAPI, tid: str) -> bool:
        """Tells whether a service is alive and its latest run is `Running`, the point at which its successors may start."""
        if not self._alive_(tid): return False
        row = self._latest_(db, tid)
        return row is not None and row["Status"] == RunStatus.Running.name

    def _delay_(self, task: dict) -> float:
        """Returns the seconds to wait before the next start of a service: its retry delay, doubled with every crash in a row up to the backoff."""
        delay, crashes = task["RetryDelay"] or 0, self._crashes_.get(task["UID"], 0)
        return max(delay, min(delay * 2 ** min(max(crashes - 1, 0), 16), self._backoff_))

    def _recover_(self, db: PostgresDatabaseAPI, task: dict, lived: float) -> None:
        """
        Reports a service that runs steadily again after a failure, once per start.

        Args:
            db: The open connection.
            task: The service's row.
            lived: Seconds since the daemon started it.
        """
        uid = task["UID"]
        if uid in self._settled_ or lived < self._settle_ or not self._useful_(db, uid): return
        self._settled_.add(uid)
        runs = db.records(schema=RunAPI.Schema, table=RunAPI.Table, columns=["Status"], condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', limit=2, parameters={"tid": uid})
        if len(runs) < 2 or runs[1]["Status"] != RunStatus.Failure.name: return
        self._log_.info(lambda: f"Service Recover: Running ({task['Name']}) · Steady for {self._settle_}s")
        ManagerAPI(database=self._database_).recovered(task)

    def _ready_(self, db: PostgresDatabaseAPI, task: dict, kinds: dict, edges: dict) -> bool:
        """
        Tells whether a service's predecessors let it start.

        A service predecessor must be useful; a scheduled one must have ended, either since this daemon started or inside the
        workflow's latest cycle.

        Args:
            db: The open connection.
            task: The service's row.
            kinds: Each task's kind.
            edges: The edges per workflow, filled as read.
        """
        if task["WID"] is None or task.get("Waits") is False: return True
        if task["WID"] not in edges: edges[task["WID"]] = CoordinatorAPI.edges(db, task["WID"])
        for predecessor, successor in edges[task["WID"]]:
            if successor != task["UID"]: continue
            if kinds.get(predecessor) is Kind.Service:
                if not self._useful_(db, predecessor): return False
            elif kinds.get(predecessor) is Kind.Scheduled:
                row = self._latest_(db, predecessor)
                if row is None or row["StartedAt"] is None or row["Status"] not in RunAPI.Ended: return False
                if row["StartedAt"] < self._started_ and (row["CID"] is None or row["CID"] != (self._cycle_(db, task["WID"]) or {}).get("UID")): return False
        return True

    def _awaited_(self, db: PostgresDatabaseAPI, task: dict, kinds: dict, edges: dict) -> Union[str, None]:
        """
        Returns the scheduled ancestor a service waits for in its workflow's open cycle, or None.

        An ancestor is awaited while it has not run in that cycle or is still live; one awaiting approval or review releases the
        service.
        """
        if task["WID"] is None: return None
        cycle = self._cycle_(db, task["WID"])
        if cycle is None or cycle["Status"] not in RunAPI.Open: return None
        if task["WID"] not in edges: edges[task["WID"]] = CoordinatorAPI.edges(db, task["WID"])
        graph = CoordinatorAPI.graph([task["UID"]], edges[task["WID"]])
        status = {run["TID"]: run["Status"] for run in sorted(self._cycle_runs_(db, cycle["UID"]), key=lambda run: (run["StartedAt"] or datetime.min, run["Retry"] or 0))}
        for ancestor in sorted(nx.ancestors(graph, task["UID"])):
            if kinds.get(ancestor) is Kind.Scheduled and (status.get(ancestor) is None or status[ancestor] in RunAPI.Live): return ancestor
        return None

    def _held_(self, db: PostgresDatabaseAPI, task: dict, workflows: dict) -> bool:
        """Tells whether a service must stay down: its workflow is still to be boot-launched, or its upstream workflow has an open cycle."""
        if task["WID"] is None: return False
        if self._launch_ is not None and task["WID"] in self._launch_: return True
        return task["WID"] in workflows and CoordinatorAPI.held(db, workflows[task["WID"]]) is not None

    def _service_(self, db: PostgresDatabaseAPI, tasks: list[dict], now: datetime) -> None:
        """
        Supervises every service: stops one whose ancestors run, restarts a dead one after its back-off, halts one past its crash limit and retires one turned off.

        Args:
            db: The open connection.
            tasks: The enabled task rows.
            now: The tick's time, naive UTC.
        """
        kinds = {task["UID"]: Kind.parse(task["Kind"]) for task in tasks}
        workflows = {row["UID"]: row for row in self._enabled_workflows_(db)}
        edges, clock = {}, time.monotonic()
        for task in tasks:
            uid = task["UID"]
            if kinds[uid] is not Kind.Service: continue
            running = self._alive_(uid)
            awaited = self._awaited_(db, task, kinds, edges)
            if awaited is not None:
                if running:
                    terminate(self._services_[uid].pid)
                    self._suspend_(db, uid, now)
                    self._log_.info(lambda task=task, awaited=awaited: f"Service Suspend: Stopped ({task['Name']}) · Awaiting {awaited}")
                self._services_.pop(uid, None)
                continue
            if running:
                self._recover_(db, task, clock - self._spawns_.get(uid, clock))
                continue
            if uid in self._services_:
                lived = clock - self._spawns_.get(uid, clock)
                self._crashes_[uid] = 0 if lived >= self._lease_ else self._crashes_.get(uid, 0) + 1
                self._services_.pop(uid, None)
            cap = task["MaxRetry"] or 0
            if cap and self._crashes_.get(uid, 0) > cap:
                self._log_.error(lambda task=task, cap=cap: f"Service Halt: Halted ({task['Name']}) · Crashed {cap + 1} Times In A Row")
                ManagerAPI(database=self._database_).halt(uid, f"Crashed {cap + 1} times in a row")
                continue
            if uid in self._spawns_ and clock - self._spawns_[uid] < self._delay_(task): continue
            if self._held_(db, task, workflows) or not self._ready_(db, task, kinds, edges): continue
            self._services_[uid] = self._spawn_(uid)
            self._spawns_[uid] = clock
            self._settled_.discard(uid)
            self._log_.info(lambda task=task: f"Service Supervise: Spawned ({task['Name']}) · {task['Path']}")
        enabled = {task["UID"] for task in tasks}
        for uid in list(self._crashes_):
            if uid not in enabled:
                self._crashes_.pop(uid, None)
                self._spawns_.pop(uid, None)
        self._retire_services_(db, enabled, now, clock)

    def _retire_services_(self, db: PostgresDatabaseAPI, enabled: set, now: datetime, clock: float) -> None:
        """Stops the services no longer enabled once they have run `retire` seconds past it, closing their runs `Success`."""
        for uid in [uid for uid in self._services_ if uid not in enabled]:
            if not self._alive_(uid):
                self._services_.pop(uid, None)
                self._retiring_.pop(uid, None)
                continue
            if clock - self._retiring_.setdefault(uid, clock) < self._retire_: continue
            terminate(self._services_.pop(uid).pid)
            self._retiring_.pop(uid, None)
            self._suspend_(db, uid, now)
            self._log_.info(lambda uid=uid: f"Service Retire: Stopped ({uid}) · Turned Off")

    def _schedule_(self, db: PostgresDatabaseAPI, tasks: list[dict], now: datetime, budget: int) -> int:
        """
        Spawns every standalone scheduled task whose schedule fired and whose last run has ended.

        Returns:
            The budget left.
        """
        for task in tasks:
            if budget <= 0: break
            if task["WID"] is not None: continue
            if Kind.parse(task["Kind"]) is not Kind.Scheduled: continue
            if self._dedup_(db, task["UID"]): continue
            row = self._latest_(db, task["UID"])
            if not self._due_(task["Schedule"], row["StartedAt"] if row else None, now): continue
            if not self._issue_((None, task["UID"], 0)): continue
            self._spawn_(task["UID"])
            budget -= 1
            self._log_.info(lambda task=task: f"Task Schedule: Triggered ({task['Name']}) · {task['Schedule']}")
        return budget

    def _enabled_workflows_(self, db: PostgresDatabaseAPI) -> list[dict]:
        """Returns the enabled workflow rows."""
        return db.records(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"Enabled" = :enabled:', parameters={"enabled": True})

    def _cycle_(self, db: PostgresDatabaseAPI, wid: str) -> Union[dict, None]:
        """Returns a workflow's latest cycle row by start time, or None."""
        return db.first(schema=CycleAPI.Schema, table=CycleAPI.Table, condition='"WID" = :wid:', order='"StartedAt" DESC NULLS LAST', parameters={"wid": wid})

    def _cycle_runs_(self, db: PostgresDatabaseAPI, cid: str) -> list[dict]:
        """Returns every run row of a cycle."""
        return db.records(schema=RunAPI.Schema, table=RunAPI.Table, condition='"CID" = :cid:', parameters={"cid": cid})

    def _record_(self, db: PostgresDatabaseAPI, cycle: dict, status: str, stopped: Union[datetime, None], by: str) -> None:
        """Saves a cycle's status and stop time."""
        CycleAPI(UID=cycle["UID"], WID=cycle["WID"], Kind=cycle["Kind"], Status=status, StartedAt=cycle["StartedAt"], StoppedAt=stopped, db=db).save(by=by)

    def _reset_(self, db: PostgresDatabaseAPI, cycle: dict, now: datetime) -> None:
        """Fails a cycle that overran a workflow that does not wait: kills its active runs and closes them and the cycle `Failure`."""
        for run in self._cycle_runs_(db, cycle["UID"]):
            if run["Status"] not in RunAPI.Active: continue
            terminate(run["PID"])
            RunAPI.closed(run, now, Status=RunStatus.Failure.name, Duration=None, db=db).save(by="Reset")
        self._record_(db, cycle, RunStatus.Failure.name, now, "Reset")
        self._log_.warning(lambda cycle=cycle: f"Cycle Reset: Failure ({cycle['UID']}) · Due to overrun")

    def _suspend_(self, db: PostgresDatabaseAPI, tid: str, now: datetime) -> None:
        """Closes a service's busy latest run `Success`, stamped `Suspend`: the daemon stopped it, it did not fail."""
        row = self._latest_(db, tid)
        if row is None or row["Status"] not in RunAPI.Busy: return
        RunAPI.closed(row, now, Status=RunStatus.Success.name, db=db).save(by="Suspend")

    def _gate_(self, db: PostgresDatabaseAPI, members: list[dict], status: dict) -> dict:
        """Adds to the statuses a `Success` for every member service that is useful, so its successors may start."""
        useful = {member["UID"]: RunStatus.Success.name for member in members if Kind.parse(member["Kind"]) is Kind.Service and self._useful_(db, member["UID"])}
        return {**status, **useful}

    def _advance_(self, db: PostgresDatabaseAPI, workflow: dict, members: list[dict], edges: list, now: datetime, budget: int) -> int:
        """
        Advances one workflow: keeps a service workflow's resident cycle, moves an open cycle on, or opens a due one.

        An open cycle starts its ready members, mirrors their gates as `Approving` or `Reviewing`, and closes once nothing is
        left to run; a due cycle of a workflow that does not wait resets the open one. A cycle opened behind a running upstream
        waits.

        Args:
            db: The open connection.
            workflow: The workflow's row.
            members: Its enabled task rows.
            edges: Its graph's edges.
            now: The tick's time, naive UTC.
            budget: How many runs may still be spawned.

        Returns:
            The budget left.
        """
        launch = self._launch_ is not None and workflow["UID"] in self._launch_
        kind = Kind.parse(workflow["Kind"])
        if not isinstance(kind, Kind): kind = Kind.Scheduled if workflow["Schedule"] else Kind.Manual
        cycle = self._cycle_(db, workflow["UID"])
        opened = cycle is not None and cycle["Status"] in RunAPI.Open
        held = CoordinatorAPI.held(db, workflow)
        if kind is Kind.Service:
            if launch: self._launch_.discard(workflow["UID"])
            state = (RunStatus.Waiting if held else RunStatus.Running).name
            if not opened:
                CycleAPI.start(db, workflow["UID"], Kind.Service.name, utc_now(), "Scheduler", waiting=held is not None)
                self._log_.info(lambda workflow=workflow, state=state: f"Cycle Open: {state} ({workflow['Name']}) · Resident")
            elif cycle["Status"] != state: self._record_(db, cycle, state, None, "Scheduler")
            return budget
        tids = [member["UID"] for member in members]
        rows = {member["UID"]: member for member in members if Kind.parse(member["Kind"]) is Kind.Scheduled}
        if kind is Kind.Manual and launch:
            self._launch_.discard(workflow["UID"])
            launch = False
        if not rows:
            if launch: self._launch_.discard(workflow["UID"])
            return budget
        waits, tolerates = CoordinatorAPI.gates(rows)
        due = launch or (kind is Kind.Scheduled and self._due_(workflow["Schedule"], cycle["StartedAt"] if cycle else None, now, workflow.get("Zone")))
        if opened and due and workflow["Waits"] is False:
            self._reset_(db, cycle, now)
            opened = False
        if opened:
            if launch: self._launch_.discard(workflow["UID"])
            if cycle["Status"] == RunStatus.Waiting.name:
                if held: return budget
                self._record_(db, cycle, RunStatus.Running.name, None, "Scheduler")
                cycle = {**cycle, "Status": RunStatus.Running.name}
                self._log_.info(lambda workflow=workflow: f"Cycle Waiting: Released ({workflow['Name']}) · Upstream Finished")
            runs = sorted(self._cycle_runs_(db, cycle["UID"]), key=lambda run: (run["StartedAt"] or datetime.min, run["Retry"] or 0))
            status = {run["TID"]: run["Status"] for run in runs}
            pending = any(state not in RunAPI.Ended for state in status.values())
            manual = Kind.parse(cycle["Kind"]) is Kind.Manual
            timely = {uid: manual or self._timely_(row["Schedule"], cycle["StartedAt"], now, workflow.get("Zone")) for uid, row in rows.items()}
            ready = [tid for tid in CoordinatorAPI.eligible(tids, edges, self._gate_(db, members, status), waits=waits, tolerates=tolerates) if tid in rows and timely[tid]]
            waiting = any(status.get(uid) is None and not timely[uid] for uid in rows)
            dispatched = 0
            for tid in ready:
                if budget <= 0: break
                if not self._issue_((cycle["UID"], tid, 0)): continue
                self._spawn_(tid, cycle=cycle["UID"])
                budget -= 1
                dispatched += 1
                self._log_.info(lambda workflow=workflow, tid=tid: f"Cycle Advance: Triggered ({workflow['Name']}) · {tid}")
            if not pending and not dispatched and not ready and not waiting:
                final = RunStatus.Success.name if all(status.get(uid) == RunStatus.Success.name for uid in rows) else RunStatus.Failure.name
                self._record_(db, cycle, final, now, "Scheduler")
                self._log_.info(lambda workflow=workflow, final=final: f"Cycle Close: {final} ({workflow['Name']})")
                return budget
            state = RunStatus.Reviewing.name if RunStatus.Reviewing.name in status.values() else RunStatus.Approving.name if RunStatus.Approving.name in status.values() else RunStatus.Running.name
            if state != cycle["Status"]: self._record_(db, cycle, state, None, "Scheduler")
            return budget
        if due:
            if launch: self._launch_.discard(workflow["UID"])
            start = self._previous_(workflow["Schedule"], now, workflow.get("Zone")) if workflow["Schedule"] and not launch else now
            if cycle is not None and cycle["StartedAt"] is not None and start <= cycle["StartedAt"]: start = now
            fresh = CycleAPI.start(db, workflow["UID"], Kind.Scheduled.name, start, "Scheduler", waiting=held is not None)
            if held:
                self._log_.info(lambda workflow=workflow, held=held: f"Cycle Open: Waiting ({workflow['Name']}) · After {held}")
                return budget
            self._log_.info(lambda workflow=workflow: f"Cycle Open: Running ({workflow['Name']})")
            for tid in CoordinatorAPI.eligible(tids, edges, {}, waits=waits, tolerates=tolerates):
                if tid not in rows: continue
                if not self._timely_(rows[tid]["Schedule"], start, now, workflow.get("Zone")): continue
                if budget <= 0: break
                if not self._issue_((fresh.UID, tid, 0)): continue
                self._spawn_(tid, cycle=fresh.UID)
                budget -= 1
                self._log_.info(lambda workflow=workflow, tid=tid: f"Cycle Launch: Started ({workflow['Name']}) · {tid}")
        return budget

    def _launchable_(self, db: PostgresDatabaseAPI, tasks: list[dict]) -> set:
        """Returns the workflows to boot-launch: every workflow with a member service, and every upstream of those."""
        upstream = {row["UID"]: row["After"] for row in self._enabled_workflows_(db)}
        launch = {task["WID"] for task in tasks if task["WID"] is not None and Kind.parse(task["Kind"]) is Kind.Service}
        frontier = list(launch)
        while frontier:
            after = upstream.get(frontier.pop())
            if after in upstream and after not in launch:
                launch.add(after)
                frontier.append(after)
        return launch

    def _workflows_(self, db: PostgresDatabaseAPI, tasks: list[dict], now: datetime, budget: int) -> int:
        """Advances every enabled workflow that has members, upstreams first."""
        # An upstream due in the same tick opens its cycle first, or its dependents would find nothing to wait for
        for workflow in CoordinatorAPI.sequenced(self._enabled_workflows_(db)):
            if budget <= 0: break
            members = [task for task in tasks if task["WID"] == workflow["UID"]]
            if not members: continue
            budget = self._advance_(db, workflow, members, CoordinatorAPI.edges(db, workflow["UID"]), now, budget)
        return budget

    def _tick_(self) -> None:
        """Runs one tick on one connection: reap, supervise services, retry, schedule standalone tasks, advance workflows."""
        now = utc_now()
        with PostgresDatabaseAPI(database=self._database_) as db:
            if not self._suspended_(now): self._reap_(db, now)
            tasks = self._tasks_(db)
            if self._launch_ is None: self._launch_ = self._launchable_(db, tasks)
            self._service_(db, tasks, now)
            scheduled = {task["UID"] for task in tasks if Kind.parse(task["Kind"]) is Kind.Scheduled}
            budget = self._concurrency_ - self._busy_(db, scheduled)
            budget = self._retry_(db, now, budget)
            budget = self._schedule_(db, tasks, now, budget)
            self._workflows_(db, tasks, now, budget)

    def start(self) -> None:
        """Runs the daemon until `stop`; a failed tick is logged and the next one runs."""
        self._running_ = True
        self._listener_ = self._listen_()
        self._log_.info(lambda: f"Scheduler Start: Running · Push Notifications · {self._interval_}s Fallback · {self._concurrency_} Concurrency")
        while self._running_:
            try: self._tick_()
            except Exception as error: self._log_.error(lambda error=error: f"Scheduler Tick: Failed · Due to {error}")
            self._wait_()

    def stop(self) -> None:
        """Stops the loop, terminates the services it runs and closes their runs `Success`, and drops the listener."""
        self._running_ = False
        stopped = [uid for uid, handle in self._services_.items() if handle is not None and handle.poll() is None]
        for uid in stopped: terminate(self._services_[uid].pid)
        self._services_.clear()
        if stopped:
            try:
                with PostgresDatabaseAPI(database=self._database_) as db:
                    for uid in stopped: self._suspend_(db, uid, utc_now())
            except Exception as error:
                self._log_.warning(lambda error=error: f"Scheduler Stop: Suspend Failed · Due to {error}")
        if self._listener_ is not None:
            try: self._listener_.disconnect()
            except Exception: pass
            self._listener_ = None
        self._log_.info(lambda: "Scheduler Stop: Halted · Services Terminated")