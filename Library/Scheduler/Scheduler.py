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
        return "Scheduler"

    @staticmethod
    def _indexes_(db: PostgresDatabaseAPI) -> None:
        schema = WorkflowAPI.Schema
        db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Run_TID_StartedAt_idx"'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_TID_StartedAt_Latest_idx" ON "{schema}"."{RunAPI.Table}" ("TID", "StartedAt" DESC NULLS LAST)'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_CID_idx" ON "{schema}"."{RunAPI.Table}" ("CID")'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Run_Status_idx" ON "{schema}"."{RunAPI.Table}" ("Status")'))
        db.executeone(QueryAPI(f'DROP INDEX IF EXISTS "{schema}"."Cycle_WID_StartedAt_idx"'))
        db.executeone(QueryAPI(f'CREATE INDEX IF NOT EXISTS "Cycle_WID_StartedAt_Latest_idx" ON "{schema}"."{CycleAPI.Table}" ("WID", "StartedAt" DESC NULLS LAST)'))

    @staticmethod
    def _notify_(db: PostgresDatabaseAPI) -> None:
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
        try:
            listener = PostgresDatabaseAPI(database=self._database_)
            listener.connect()
            listener.listen(channel=self.channel())
            return listener
        except Exception as error:
            self._log_.warning(lambda error=error: f"Scheduler Listen: Failed · Due to {error} · Falling back to {self._interval_}s Polling")
            return None

    def _wait_(self) -> None:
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
        return ", ".join(f"'{name}'" for name in status)

    @staticmethod
    def _next_(schedule: str, moment: datetime, zone: Union[str, None, Missing] = MISSING) -> datetime:
        cron = croniter(schedule, utc_to_local(moment, zone))
        while (candidate := local_to_utc(cron.get_next(datetime), zone)) <= moment: continue
        return candidate

    @staticmethod
    def _previous_(schedule: str, moment: datetime, zone: Union[str, None, Missing] = MISSING) -> datetime:
        local = croniter(schedule, utc_to_local(moment, zone)).get_prev(datetime)
        return max(candidate for candidate in (local_to_utc(local, zone), local_to_utc(local.replace(fold=1), zone)) if candidate <= moment)

    @staticmethod
    def _due_(schedule: Union[str, None], last: Union[datetime, None], now: datetime, zone: Union[str, None, Missing] = MISSING) -> bool:
        if not schedule: return False
        if last is None: return True
        return SchedulerAPI._next_(schedule, last, zone) <= now

    @staticmethod
    def _timely_(schedule: Union[str, None], opened: Union[datetime, None], now: datetime, zone: Union[str, None, Missing] = MISSING) -> bool:
        if not schedule: return True
        if opened is None: return False
        return SchedulerAPI._next_(schedule, opened - timedelta(seconds=1), zone) <= now

    def _issue_(self, key: tuple) -> bool:
        clock = time.monotonic()
        last = self._issued_.get(key)
        if last is not None and clock - last < self._lease_: return False
        if len(self._issued_) > 1024: self._issued_ = {k: v for k, v in self._issued_.items() if clock - v < self._lease_}
        self._issued_[key] = clock
        return True

    def _spawn_(self, tid: str, cycle: Union[str, None] = None, retry: int = 0) -> subprocess.Popen:
        return ExecutorAPI.spawn(tid, database=self._database_, cycle=cycle, retry=retry)

    def _task_(self, db: PostgresDatabaseAPI, tid: str) -> TaskAPI:
        task = TaskAPI(UID=tid, db=db, autoload=True)
        task._db_ = None
        return task

    def _tasks_(self, db: PostgresDatabaseAPI) -> list[dict]:
        return db.records(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"Enabled" = :enabled:', parameters={"enabled": True})

    def _latest_(self, db: PostgresDatabaseAPI, tid: str) -> Union[dict, None]:
        return db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :tid:', order='"StartedAt" DESC NULLS LAST', parameters={"tid": tid})

    def _dedup_(self, db: PostgresDatabaseAPI, tid: str) -> bool:
        row = self._latest_(db, tid)
        return row is not None and row["Status"] not in RunAPI.Ended

    def _is_latest_(self, db: PostgresDatabaseAPI, row: dict) -> bool:
        condition, parameters = db.where(TID=row["TID"], CID=row["CID"])
        return db.first(schema=RunAPI.Schema, table=RunAPI.Table, columns=["UID"], condition=f'{condition} AND "StartedAt" > :started:', parameters={**(parameters or {}), "started": row["StartedAt"]}) is None

    def _retry_(self, db: PostgresDatabaseAPI, now: datetime, budget: int) -> int:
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
        frame = db.select(schema=RunAPI.Schema, table=RunAPI.Table, columns=["TID"], condition=f'"Status" IN ({self._members_(RunAPI.Busy)})', legacy=False)
        return sum(1 for tid in frame["TID"].to_list() if tid in scheduled)

    def _suspended_(self, now: datetime) -> bool:
        if self._ticked_ is not None and (now - self._ticked_).total_seconds() > 2 * self._interval_:
            self._grace_ = now + timedelta(seconds=self._lease_)
            self._log_.warning(lambda gap=now - self._ticked_: f"Scheduler Resume: Reap Deferred · Unobserved {gap.total_seconds():.0f}s · {self._lease_}s Grace")
        self._ticked_ = now
        return self._grace_ is not None and now < self._grace_

    def _reap_(self, db: PostgresDatabaseAPI, now: datetime) -> None:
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
        handle = self._services_.get(tid)
        return handle is not None and handle.poll() is None

    def _useful_(self, db: PostgresDatabaseAPI, tid: str) -> bool:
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
        if task["WID"] is None: return False
        if self._launch_ is not None and task["WID"] in self._launch_: return True
        return task["WID"] in workflows and CoordinatorAPI.held(db, workflows[task["WID"]]) is not None

    def _service_(self, db: PostgresDatabaseAPI, tasks: list[dict], now: datetime) -> None:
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
        return db.records(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"Enabled" = :enabled:', parameters={"enabled": True})

    def _cycle_(self, db: PostgresDatabaseAPI, wid: str) -> Union[dict, None]:
        return db.first(schema=CycleAPI.Schema, table=CycleAPI.Table, condition='"WID" = :wid:', order='"StartedAt" DESC NULLS LAST', parameters={"wid": wid})

    def _cycle_runs_(self, db: PostgresDatabaseAPI, cid: str) -> list[dict]:
        return db.records(schema=RunAPI.Schema, table=RunAPI.Table, condition='"CID" = :cid:', parameters={"cid": cid})

    def _record_(self, db: PostgresDatabaseAPI, cycle: dict, status: str, stopped: Union[datetime, None], by: str) -> None:
        CycleAPI(UID=cycle["UID"], WID=cycle["WID"], Kind=cycle["Kind"], Status=status, StartedAt=cycle["StartedAt"], StoppedAt=stopped, db=db).save(by=by)

    def _reset_(self, db: PostgresDatabaseAPI, cycle: dict, now: datetime) -> None:
        for run in self._cycle_runs_(db, cycle["UID"]):
            if run["Status"] not in RunAPI.Active: continue
            terminate(run["PID"])
            RunAPI.closed(run, now, Status=RunStatus.Failure.name, Duration=None, db=db).save(by="Reset")
        self._record_(db, cycle, RunStatus.Failure.name, now, "Reset")
        self._log_.warning(lambda cycle=cycle: f"Cycle Reset: Failure ({cycle['UID']}) · Due to overrun")

    def _suspend_(self, db: PostgresDatabaseAPI, tid: str, now: datetime) -> None:
        row = self._latest_(db, tid)
        if row is None or row["Status"] not in RunAPI.Busy: return
        RunAPI.closed(row, now, Status=RunStatus.Success.name, db=db).save(by="Suspend")

    def _gate_(self, db: PostgresDatabaseAPI, members: list[dict], status: dict) -> dict:
        useful = {member["UID"]: RunStatus.Success.name for member in members if Kind.parse(member["Kind"]) is Kind.Service and self._useful_(db, member["UID"])}
        return {**status, **useful}

    def _advance_(self, db: PostgresDatabaseAPI, workflow: dict, members: list[dict], edges: list, now: datetime, budget: int) -> int:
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
        # An upstream due in the same tick opens its cycle first, or its dependents would find nothing to wait for
        for workflow in CoordinatorAPI.sequenced(self._enabled_workflows_(db)):
            if budget <= 0: break
            members = [task for task in tasks if task["WID"] == workflow["UID"]]
            if not members: continue
            budget = self._advance_(db, workflow, members, CoordinatorAPI.edges(db, workflow["UID"]), now, budget)
        return budget

    def _tick_(self) -> None:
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
        self._running_ = True
        self._listener_ = self._listen_()
        self._log_.info(lambda: f"Scheduler Start: Running · Push Notifications · {self._interval_}s Fallback · {self._concurrency_} Concurrency")
        while self._running_:
            try: self._tick_()
            except Exception as error: self._log_.error(lambda error=error: f"Scheduler Tick: Failed · Due to {error}")
            self._wait_()

    def stop(self) -> None:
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