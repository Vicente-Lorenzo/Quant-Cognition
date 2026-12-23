"""The Scheduler's mutation authority: `ManagerAPI` creates, changes, runs and decides workflows, tasks, runs and alerts, checking who may."""
import uuid
from typing import Union

import psutil

from Library.Auth.Access import AccessLevel, AccessAPI
from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI
from Library.Utility.Datetime import utc_now, zones
from Library.Utility.IO import tail_text
from Library.Logging import LoggingAPI
from Library.Logging.Log import LogAPI
from Library.Utility.Runtime import terminate
from Library.Notification.Message import Severity
from Library.Notification.Notification import NotificationAPI
from Library.Scheduler.Workflow import WorkflowAPI, Kind
from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Dependency import DependencyAPI
from Library.Scheduler.Alert import AlertAPI
from Library.Scheduler.Cycle import CycleAPI
from Library.Scheduler.Run import RunAPI, RetentionLevel, RunStatus
from Library.Scheduler.Executor import ExecutorAPI
from Library.Scheduler.Coordinator import CoordinatorAPI
from Library.Database import PostgresDatabaseAPI, QueryAPI
from Library.Utility.Typing import MISSING, Missing

class ManagerAPI:
    """
    The single mutation authority of the Scheduler, shared by the CLI, the web pages and scripts.

    Every mutation takes `by`: a user's identifier is checked against the row's owner and thresholds, an unknown one is
    refused, and `MISSING` or None is a trusted framework caller. Each call opens its own connection, unless a `scope` is
    active, whose connection every call inside it shares.
    """

    def __init__(self, *, database: str) -> None:
        """
        Args:
            database: The database holding the Scheduler and `Auth` schemas.
        """
        self._database_ = database
        self._log_ = LoggingAPI(database)

    def scope(self):
        """Returns a context binding one connection to every call made inside it."""
        return PostgresDatabaseAPI.scope(database=self._database_)

    @staticmethod
    def _clean_(fields: dict) -> dict:
        """Drops the fields given as None, so they take their defaults."""
        return {key: value for key, value in fields.items() if value is not None}

    def _select_(self, model, *, order: Union[str, None] = None, limit: Union[int, None] = None, **columns) -> list[dict]:
        """
        Returns the rows of a model's table matching the column values; a `MISSING` value does not filter.

        Args:
            model: The datapoint class.
            order: The ORDER BY clause.
            limit: The most rows returned.
            **columns: Column values to match; None matches NULL.
        """
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(**columns)
            return db.records(schema=model.Schema, table=model.Table, condition=condition, order=order, limit=limit, parameters=parameters)

    def _one_(self, model, uid: str) -> Union[dict, None]:
        """Returns the row of a model's table with that identifier, or None."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=uid)
            return db.first(schema=model.Schema, table=model.Table, condition=condition, parameters=parameters)

    def _recent_(self, model, key: str) -> dict:
        """Returns, per value of a key column, the status of its latest row by start time."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            frame = db.executeone(QueryAPI(f'SELECT DISTINCT ON ("{key}") "{key}", "Status" FROM {db._target_(model.Schema, model.Table)} ORDER BY "{key}", "StartedAt" DESC NULLS LAST'), schema=model.Schema, table=model.Table).fetchall(legacy=False)
        return {row[key]: row["Status"] for row in frame.to_dicts()}

    def fingerprint(self, schema: str, *tables: str, condition: Union[str, None] = None, parameters: Union[dict, None] = None) -> str:
        """Returns a digest of the tables' content, which changes when any matching row changes; the pages poll it to know when to redraw."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            return "·".join(db.fingerprint(schema=schema, table=table, condition=condition, parameters=parameters) for table in tables)

    def _delete_(self, schema: str, table: str, condition: str, parameters: dict) -> None:
        """Deletes the rows of a table matching a condition."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            db.remove(schema=schema, table=table, condition=condition, parameters=parameters)

    def _erase_(self, model, uid: str, row: dict, fields: dict) -> None:
        """Sets to NULL the columns an update gave as None that were not empty, which a save of None would leave untouched."""
        cleared = [name for name, value in fields.items() if value is None and row.get(name) is not None]
        if not cleared: return
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            db.update(schema=model.Schema, table=model.Table, data={column: None for column in cleared}, condition='"UID" = :uid:', parameters={"uid": uid})

    def _save_(self, datapoint) -> None:
        """Saves a datapoint on the current connection, stamped by the manager."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            datapoint._db_ = db
            datapoint.save(by="Manager")
        datapoint._db_ = None

    def _spawn_(self, tid: str, cycle: Union[str, None] = None, retry: int = 0, manual: bool = False, arguments: Union[str, None] = None, auditor: Union[str, None] = None) -> None:
        """Starts a runner process for one run; a test seam."""
        ExecutorAPI.spawn(tid, database=self._database_, cycle=cycle, retry=retry, manual=manual, arguments=arguments, auditor=auditor)

    def principal(self, by) -> Union[tuple, None]:
        """
        Resolves who acts.

        Returns:
            None for a trusted framework caller (`by` missing or None), else the user's identifier and role; an unknown
            user gives (None, `Public`), which every check refuses.
        """
        if by is None or by is MISSING: return None
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=str(by))
            row = db.first(schema=UserAPI.Schema, table=UserAPI.Table, condition=condition, parameters=parameters)
        return (row["UID"], RoleAPI.coerce(row.get("Role"))) if row is not None else (None, RoleAPI.Public)

    @staticmethod
    def access(row: dict, principal: Union[tuple, None]) -> AccessLevel:
        """Returns what a principal may do with an owned row: `Edit`, `Run` or `Denied`; a trusted caller may edit anything."""
        if principal is None: return AccessLevel.Edit
        user, role = principal
        if AccessAPI.allows(row.get("EditRole"), role=role, user=user, owner=row.get("Owner")): return AccessLevel.Edit
        if AccessAPI.allows(row.get("RunRole"), role=role, user=user, owner=row.get("Owner")): return AccessLevel.Run
        return AccessLevel.Denied

    @staticmethod
    def _auditor_(principal: Union[tuple, None]) -> Union[str, None]:
        """Returns the user a principal stands for, or None for a trusted caller."""
        return principal[0] if principal is not None else None

    def _permit_(self, model, row: dict, principal: Union[tuple, None], *, edit: bool, action: str) -> None:
        """
        Checks that a principal may edit (or, when `edit` is False, run) a row.

        Raises:
            PermissionError: The principal may not.
        """
        granted = self.access(row, principal)
        if granted is AccessLevel.Edit or (granted is AccessLevel.Run and not edit): return
        raise PermissionError(f"{model.Table} {action}: Failed · {principal[0] or 'Anonymous'} may not {'edit' if edit else 'run'} {row['UID']}")

    def _owned_(self, model, fields: dict, row: Union[dict, None], principal: Union[tuple, None]) -> None:
        """
        Applies the ownership rules to the fields of a create or an update.

        A new row is owned by its creator unless an Administrator names someone else; on an existing row only the owner or an
        Administrator changes the owner.

        Raises:
            PermissionError: A signed-out user creates, someone else is named owner by a non-Administrator, or a non-owner
                transfers.
        """
        if principal is None: return
        user, role = principal
        if row is None:
            if user is None: raise PermissionError(f"{model.Table} Create: Failed · Only a signed-in user may create a {model.Table.lower()}")
            fields["Owner"] = fields.get("Owner") or user
            AccessAPI.claim(fields["Owner"], role=role, user=user)
            return
        if "Owner" not in fields or fields["Owner"] == row.get("Owner"): return
        if role is not RoleAPI.Administrator and user != row.get("Owner"): raise PermissionError(f"{model.Table} Transfer: Failed · Only the owner or an Administrator may transfer {row['UID']}")

    def _thresholds_(self, fields: dict, row: Union[dict, None], principal: Union[tuple, None]) -> None:
        """
        Validates the two thresholds of a create or an update and writes them back into the fields as role names.

        Raises:
            ValueError: The pair breaks a threshold rule.
        """
        row = row or {}
        previous = (row.get("RunRole"), row.get("EditRole"))
        run, edit = AccessAPI.validate(fields.get("RunRole", previous[0]), fields.get("EditRole", previous[1]), names=("RunRole", "EditRole"), setter=principal[1] if principal is not None else None, previous=previous)
        fields["RunRole"], fields["EditRole"] = (run.name if run is not None else None), (edit.name if edit is not None else None)

    def _member_(self, wid: Union[str, None], principal: Union[tuple, None], action: str) -> None:
        """
        Checks that a principal may edit a workflow a task joins or leaves.

        Raises:
            PermissionError: The principal may not edit it.
        """
        if principal is None or not wid: return
        row = self.workflow(wid)
        if row is not None: self._permit_(WorkflowAPI, row, principal, edit=True, action=action)

    def _governed_(self, run: Union[dict, None], principal: Union[tuple, None], *, edit: bool, action: str) -> Union[dict, None]:
        """
        Checks that a principal may act on a run, through the run's task.

        Returns:
            The task's row, or None when the run or its task is missing.

        Raises:
            PermissionError: The principal may not.
        """
        if run is None: return None
        task = self.task(run["TID"]) if run.get("TID") else None
        if task is not None: self._permit_(TaskAPI, task, principal, edit=edit, action=action)
        return task

    @staticmethod
    def _coherent_(kind, schedule: Union[str, None]) -> None:
        """
        Checks a workflow's kind against its schedule: only a `Scheduled` workflow has one, and it must.

        Raises:
            ValueError: They disagree.
        """
        parsed = Kind.parse(kind)
        if not isinstance(parsed, Kind): return
        if parsed is Kind.Scheduled and not schedule: raise ValueError("A Scheduled workflow requires a Schedule")
        if parsed is not Kind.Scheduled and schedule: raise ValueError(f"A {parsed.name} workflow cannot have a Schedule")

    def _upstream_(self, uid: str, fields: dict, principal: Union[tuple, None]) -> None:
        """
        Validates the workflow a workflow runs after; an empty value clears it.

        Raises:
            ValueError: It is the workflow itself, unknown, or would close a loop.
            PermissionError: The principal may not see it.
        """
        if "After" not in fields: return
        fields["After"] = fields["After"] or None
        after = fields["After"]
        if after is None: return
        if after == uid: raise ValueError(f"Workflow '{uid}' cannot run after itself")
        row = self.workflow(after)
        if row is None: raise ValueError(f"Unknown workflow '{after}'")
        if principal is not None and self.access(row, principal) is AccessLevel.Denied: raise PermissionError(f"Workflow After: Failed · {principal[0] or 'Anonymous'} may not see {after}")
        chain = {uid}
        while row is not None:
            if row["UID"] in chain: raise ValueError(f"Workflow '{after}' already runs after '{uid}' · a loop is refused")
            chain.add(row["UID"])
            row = self.workflow(row["After"]) if row.get("After") else None

    @staticmethod
    def _zoned_(zone: Union[str, None]) -> None:
        """
        Checks a schedule zone; empty means this machine's.

        Raises:
            ValueError: The zone is unknown.
        """
        if zone and zone not in zones(): raise ValueError(f"Unknown time zone '{zone}'")

    def _lawful_(self, task: TaskAPI) -> None:
        """
        Checks a task against its kind and workflow.

        Raises:
            ValueError: A non-scheduled task has a schedule, a manual task joins a workflow, a non-service task joins a service
                workflow, or its schedule does not fit inside its workflow's.
        """
        kind = Kind.parse(task.Kind)
        if kind is not Kind.Scheduled and task.Schedule: raise ValueError(f"A {kind.name} task cannot have a Schedule")
        if kind is Kind.Manual and task.WID: raise ValueError("A Manual task cannot join a workflow")
        if task.WID:
            row = self.workflow(task.WID)
            if row is not None and Kind.parse(row["Kind"]) is Kind.Service and kind is not Kind.Service: raise ValueError("A Service workflow only accepts Service tasks")
        self._fit_(task.WID, task.Schedule)

    def _fit_(self, wid: Union[str, None], schedule: Union[str, None]) -> None:
        """
        Checks that a member's schedule fires inside every period of its workflow's.

        Raises:
            ValueError: It does not.
        """
        if not wid or not schedule: return
        row = self.workflow(wid)
        if row is None or not row["Schedule"]: return
        if not CoordinatorAPI.fits(row["Schedule"], schedule, zone=row.get("Zone")): raise ValueError(f"Task schedule '{schedule}' does not fit inside workflow schedule '{row['Schedule']}'")

    def task(self, uid: str) -> Union[dict, None]:
        """Returns a task's row, or None."""
        return self._one_(TaskAPI, uid)

    def tasks(self, *, workflow: Union[str, None, Missing] = MISSING, enabled: Union[bool, Missing] = MISSING) -> list[dict]:
        """
        Returns task rows by identifier.

        Args:
            workflow: The workflow they belong to; None selects standalone tasks; omitted, every task.
            enabled: Only enabled (True) or disabled (False) tasks; omitted, both.
        """
        return self._select_(TaskAPI, order='"UID" ASC', WID=workflow, Enabled=MISSING if enabled is None else enabled)

    def create_task(self, *, by=MISSING, **fields) -> TaskAPI:
        """
        Creates a task, or overwrites one the principal may edit, after every ownership, threshold and coherence check.

        Args:
            by: Who acts.
            **fields: The task's fields; the unset ones take the defaults.

        Returns:
            The saved task.

        Raises:
            ValueError: A check refused the fields.
            PermissionError: The principal may not.
        """
        principal, fields = self.principal(by), {**TaskAPI.Defaults, **self._clean_(fields)}
        row = self.task(fields["UID"]) if fields.get("UID") else None
        if row is not None: self._permit_(TaskAPI, row, principal, edit=True, action="Create")
        self._owned_(TaskAPI, fields, row, principal)
        self._thresholds_(fields, row, principal)
        task = TaskAPI(**fields)
        self._lawful_(task)
        if row is None or row.get("WID") != task.WID:
            self._member_(row.get("WID") if row is not None else None, principal, "Leave")
            self._member_(task.WID, principal, "Join")
        self._save_(task)
        self._log_.info(lambda: f"Task Create: Saved ({task.UID}) · {task.Name}")
        return task

    def update_task(self, uid: str, *, by=MISSING, **fields) -> Union[TaskAPI, None]:
        """
        Changes fields of a task; a field given as None is cleared.

        Returns:
            The saved task, or None when there is no such task.

        Raises:
            ValueError: A check refused the fields.
            PermissionError: The principal may not.
        """
        row = self.task(uid)
        if row is None: return None
        principal = self.principal(by)
        self._permit_(TaskAPI, row, principal, edit=True, action="Update")
        self._owned_(TaskAPI, fields, row, principal)
        if "RunRole" in fields or "EditRole" in fields: self._thresholds_(fields, row, principal)
        task = TaskAPI.parse(row, **fields)
        self._lawful_(task)
        if row.get("WID") != task.WID:
            self._member_(row.get("WID"), principal, "Leave")
            self._member_(task.WID, principal, "Join")
        self._save_(task)
        self._erase_(TaskAPI, uid, row, fields)
        self._log_.info(lambda: f"Task Update: Saved ({uid})")
        return task

    def delete_task(self, uid: str, *, by=MISSING) -> bool:
        """
        Deletes a task with its edges and runs.

        Returns:
            False when there is no such task.

        Raises:
            PermissionError: The principal may not.
        """
        row = self.task(uid)
        if row is None: return False
        principal = self.principal(by)
        self._permit_(TaskAPI, row, principal, edit=True, action="Delete")
        self._member_(row.get("WID"), principal, "Leave")
        self._delete_(DependencyAPI.Schema, DependencyAPI.Table, '"Predecessor" = :a: OR "Successor" = :b:', {"a": uid, "b": uid})
        self._delete_(RunAPI.Schema, RunAPI.Table, '"TID" = :uid:', {"uid": uid})
        self._delete_(TaskAPI.Schema, TaskAPI.Table, '"UID" = :uid:', {"uid": uid})
        self._log_.info(lambda: f"Task Delete: Removed ({uid})")
        return True

    def enable_task(self, uid: str, *, by=MISSING) -> bool:
        """Turns a task on; returns False when there is no such task."""
        return self.update_task(uid, by=by, Enabled=True) is not None

    def disable_task(self, uid: str, *, by=MISSING) -> bool:
        """Turns a task off; returns False when there is no such task."""
        return self.update_task(uid, by=by, Enabled=False) is not None

    def halt(self, uid: str, reason: str, *, by=MISSING) -> bool:
        """
        Turns a task off and closes its live run `Halted`, or marks its last run `Halted` if that one just failed.

        A halted task stays off across reboots until someone turns it on; the status change fires its alerts.

        Args:
            uid: The task.
            reason: Why, logged.
            by: Who acts.

        Returns:
            False when there is no such task.

        Raises:
            PermissionError: The principal may not edit the task.
        """
        row = self.task(uid)
        if row is None: return False
        principal = self.principal(by)
        self._permit_(TaskAPI, row, principal, edit=True, action="Halt")
        now = utc_now()
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            db.update(schema=TaskAPI.Schema, table=TaskAPI.Table, data={"Enabled": False}, condition='"UID" = :uid:', parameters={"uid": uid})
            run = db.first(schema=RunAPI.Schema, table=RunAPI.Table, condition='"TID" = :uid:', order='"StartedAt" DESC NULLS LAST', parameters={"uid": uid})
            if run is not None and run["Status"] in RunAPI.Live: RunAPI.closed(run, now, Status=RunStatus.Halted.name, Auditor=self._auditor_(principal), db=db).save(by="Manager")
            elif run is not None and run["Status"] == RunStatus.Failure.name: db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Status": RunStatus.Halted.name}, condition='"UID" = :uid:', parameters={"uid": run["UID"]})
        self._log_.warning(lambda: f"Task Halt: Halted ({uid}) · {reason}")
        return True

    def recovered(self, task: dict) -> None:
        """Tells every audience that watches a service's failures that it runs steadily again."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            rows = db.records(schema=AlertAPI.Schema, table=AlertAPI.Table, condition='"Enabled" = TRUE AND ("TID" = :tid: OR ("TID" IS NULL AND ("WID" IS NULL OR "WID" = :wid:)))', parameters={"tid": task["UID"], "wid": task["WID"]})
        audiences = sorted({row["Audience"] for row in rows if RunStatus.Failure.name in (row["Statuses"] or "").split(",")})
        for audience in audiences: NotificationAPI(database=self._database_).notify(audience, Severity.Info, f"{task['Name']} · Recovered", source=task["UID"])

    def run_task(self, uid: str, *, wait: bool = False, arguments: Union[str, None] = None, by=MISSING) -> Union[RunAPI, None]:
        """
        Starts a task now, inside its workflow's open cycle if there is one, ignoring its gate time.

        Args:
            uid: The task.
            wait: If True, runs it in this process and returns the run; otherwise spawns a runner.
            arguments: Arguments replacing the task's own.
            by: Who acts, recorded as the run's auditor.

        Returns:
            The finished run when waiting, else None (also for a missing or service task).

        Raises:
            PermissionError: The principal may not run it.
        """
        row = self.task(uid)
        if row is None or Kind.parse(row["Kind"]) is Kind.Service: return None
        principal = self.principal(by)
        self._permit_(TaskAPI, row, principal, edit=False, action="Run")
        auditor, cid = self._auditor_(principal), None
        if row["WID"] is not None:
            cycles = self.cycles(workflow=row["WID"], limit=1)
            if cycles and cycles[0]["Status"] in RunAPI.Open: cid = cycles[0]["UID"]
        if wait: return ExecutorAPI(database=self._database_).run(TaskAPI.parse(row), cycle=cid, manual=True, arguments=arguments, auditor=auditor)
        self._spawn_(uid, cycle=cid, manual=True, arguments=arguments, auditor=auditor)
        self._log_.info(lambda: f"Task Run: Dispatched ({uid})")
        return None

    def skip(self, uid: str, *, failure: bool = False, by=MISSING) -> Union[RunAPI, None]:
        """
        Records a run of a task without executing it, as if it had ended with the chosen result.

        The result flows through the task's approval and review gates like a real one.

        Args:
            uid: The task.
            failure: If True, the skip counts as a failure.
            by: Who acts, recorded as the run's auditor.

        Returns:
            The saved run, or None for a missing or service task or a member whose workflow has no open cycle.

        Raises:
            PermissionError: The principal may not run it.
        """
        row = self.task(uid)
        if row is None or Kind.parse(row["Kind"]) is Kind.Service: return None
        principal = self.principal(by)
        self._permit_(TaskAPI, row, principal, edit=False, action="Skip")
        cid = None
        if row["WID"] is not None:
            cycles = self.cycles(workflow=row["WID"], limit=1)
            if not cycles or cycles[0]["Status"] not in RunAPI.Open: return None
            cid = cycles[0]["UID"]
        now = utc_now()
        run = RunAPI(UID=uuid.uuid4().hex, CID=cid, TID=uid, Kind=Kind.Manual.name, Retry=0, Duration=0.0, Auditor=self._auditor_(principal), StartedAt=now, StoppedAt=now)
        run.Status = RunAPI.outcome(failure=failure, approval=row["RequiresApproval"], review=row["RequiresReview"])
        self._save_(run)
        self._log_.info(lambda run=run: f"Task Skip: {RunStatus.parse(run.Status).name} ({uid})")
        return run

    def workflow(self, uid: str) -> Union[dict, None]:
        """Returns a workflow's row, or None."""
        return self._one_(WorkflowAPI, uid)

    def workflows(self, *, enabled: Union[bool, Missing] = MISSING) -> list[dict]:
        """Returns workflow rows by identifier; only enabled (True) or disabled (False) ones when asked."""
        return self._select_(WorkflowAPI, order='"UID" ASC', Enabled=MISSING if enabled is None else enabled)

    def create_workflow(self, *, by=MISSING, **fields) -> WorkflowAPI:
        """
        Creates a workflow, or overwrites one the principal may edit; with no kind given, the schedule decides it.

        Returns:
            The saved workflow.

        Raises:
            ValueError: A check refused the fields.
            PermissionError: The principal may not.
        """
        principal, fields = self.principal(by), {**WorkflowAPI.Defaults, **self._clean_(fields)}
        if not fields.get("Kind"): fields["Kind"] = Kind.Scheduled.name if fields.get("Schedule") else Kind.Manual.name
        row = self.workflow(fields["UID"]) if fields.get("UID") else None
        if row is not None: self._permit_(WorkflowAPI, row, principal, edit=True, action="Create")
        self._owned_(WorkflowAPI, fields, row, principal)
        self._thresholds_(fields, row, principal)
        self._upstream_(fields.get("UID"), fields, principal)
        workflow = WorkflowAPI(**fields)
        self._coherent_(workflow.Kind, workflow.Schedule)
        self._zoned_(workflow.Zone)
        self._save_(workflow)
        self._log_.info(lambda: f"Workflow Create: Saved ({workflow.UID}) · {workflow.Name}")
        return workflow

    def update_workflow(self, uid: str, *, by=MISSING, **fields) -> Union[WorkflowAPI, None]:
        """
        Changes fields of a workflow; a field given as None is cleared.

        Returns:
            The saved workflow, or None when there is no such workflow.

        Raises:
            ValueError: A check refused the fields, or the members no longer fit its kind or schedule.
            PermissionError: The principal may not.
        """
        row = self.workflow(uid)
        if row is None: return None
        principal = self.principal(by)
        self._permit_(WorkflowAPI, row, principal, edit=True, action="Update")
        self._owned_(WorkflowAPI, fields, row, principal)
        if "RunRole" in fields or "EditRole" in fields: self._thresholds_(fields, row, principal)
        self._upstream_(uid, fields, principal)
        workflow = WorkflowAPI.parse(row, **fields)
        self._coherent_(workflow.Kind, workflow.Schedule)
        self._zoned_(workflow.Zone)
        members = self.tasks(workflow=uid)
        if Kind.parse(workflow.Kind) is Kind.Service and any(Kind.parse(member["Kind"]) is not Kind.Service for member in members): raise ValueError("A Service workflow only accepts Service tasks")
        if workflow.Schedule:
            for member in members:
                if member["Schedule"] and not CoordinatorAPI.fits(workflow.Schedule, member["Schedule"], zone=workflow.Zone): raise ValueError(f"Task schedule '{member['Schedule']}' of '{member['UID']}' does not fit inside workflow schedule '{workflow.Schedule}'")
        self._save_(workflow)
        self._erase_(WorkflowAPI, uid, row, fields)
        self._log_.info(lambda: f"Workflow Update: Saved ({uid})")
        return workflow

    def delete_workflow(self, uid: str, *, by=MISSING) -> bool:
        """
        Deletes a workflow with its edges and cycles; its tasks become standalone and its runs lose their cycle.

        Returns:
            False when there is no such workflow.

        Raises:
            PermissionError: The principal may not.
        """
        row = self.workflow(uid)
        if row is None: return False
        self._permit_(WorkflowAPI, row, self.principal(by), edit=True, action="Delete")
        self._delete_(DependencyAPI.Schema, DependencyAPI.Table, '"WID" = :uid:', {"uid": uid})
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            db.update(schema=TaskAPI.Schema, table=TaskAPI.Table, data={"WID": None}, condition='"WID" = :uid:', parameters={"uid": uid})
            db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"CID": None}, condition=f'"CID" IN (SELECT "UID" FROM {db._target_(CycleAPI.Schema, CycleAPI.Table)} WHERE "WID" = :uid:)', parameters={"uid": uid})
        self._delete_(CycleAPI.Schema, CycleAPI.Table, '"WID" = :uid:', {"uid": uid})
        self._delete_(WorkflowAPI.Schema, WorkflowAPI.Table, '"UID" = :uid:', {"uid": uid})
        self._log_.info(lambda: f"Workflow Delete: Removed ({uid})")
        return True

    def enable_workflow(self, uid: str, *, by=MISSING) -> bool:
        """Turns a workflow on; returns False when there is no such workflow."""
        return self.update_workflow(uid, by=by, Enabled=True) is not None

    def disable_workflow(self, uid: str, *, by=MISSING) -> bool:
        """Turns a workflow off; returns False when there is no such workflow."""
        return self.update_workflow(uid, by=by, Enabled=False) is not None

    def run_workflow(self, uid: str, *, by=MISSING) -> Union[str, None]:
        """
        Opens a manual cycle of a workflow and starts its ready scheduled members.

        While its upstream has an open cycle, the cycle opens `Waiting` and nothing starts until the upstream closes.

        Returns:
            The cycle's identifier, or None when there is no such workflow.

        Raises:
            PermissionError: The principal may not run it.
        """
        row = self.workflow(uid)
        if row is None: return None
        principal = self.principal(by)
        self._permit_(WorkflowAPI, row, principal, edit=False, action="Run")
        auditor = self._auditor_(principal)
        members = self.tasks(workflow=uid, enabled=True)
        rows = {member["UID"]: member for member in members if Kind.parse(member["Kind"]) is Kind.Scheduled}
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            edges, held = CoordinatorAPI.edges(db, uid), CoordinatorAPI.held(db, row)
            cid = CycleAPI.start(db, uid, Kind.Manual.name, utc_now(), auditor or "Manager", waiting=held is not None).UID
        if held:
            self._log_.info(lambda: f"Workflow Run: Waiting ({uid}) · After {held}")
            return cid
        waits, tolerates = CoordinatorAPI.gates(rows)
        for tid in CoordinatorAPI.eligible(list(rows), edges, {}, waits=waits, tolerates=tolerates): self._spawn_(tid, cycle=cid, auditor=auditor)
        self._log_.info(lambda: f"Workflow Run: Dispatched ({uid}) · {cid}")
        return cid

    def cycle(self, uid: str) -> Union[dict, None]:
        """Returns a cycle's row, or None."""
        return self._one_(CycleAPI, uid)

    def cycles(self, *, workflow: Union[str, Missing] = MISSING, limit: Union[int, None] = None) -> list[dict]:
        """Returns cycle rows, latest first, of one workflow when given."""
        return self._select_(CycleAPI, order='"StartedAt" DESC NULLS LAST', limit=limit, WID=MISSING if workflow is None else workflow)

    def dependencies(self, uid: str) -> list[dict]:
        """Returns the edge rows of a workflow."""
        return self._select_(DependencyAPI, WID=uid)

    def link(self, uid: str, predecessor: str, successor: str, *, by=MISSING) -> Union[DependencyAPI, None]:
        """
        Adds an edge to a workflow's graph unless it would close a cycle.

        Returns:
            The edge, or None when there is no such workflow or the edge was refused.

        Raises:
            PermissionError: The principal may not edit the workflow.
        """
        row = self.workflow(uid)
        if row is None: return None
        self._permit_(WorkflowAPI, row, self.principal(by), edit=True, action="Link")
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            dependency = CoordinatorAPI.link(db, uid, predecessor, successor, by="Manager")
        if dependency is not None: self._log_.info(lambda: f"Workflow Link: Added ({uid}) · {predecessor} → {successor}")
        return dependency

    def unlink(self, uid: str, predecessor: str, successor: str, *, by=MISSING) -> bool:
        """
        Removes an edge from a workflow's graph.

        Returns:
            False when there is no such workflow.

        Raises:
            PermissionError: The principal may not edit the workflow.
        """
        row = self.workflow(uid)
        if row is None: return False
        self._permit_(WorkflowAPI, row, self.principal(by), edit=True, action="Unlink")
        self._delete_(DependencyAPI.Schema, DependencyAPI.Table, '"WID" = :uid: AND "Predecessor" = :p: AND "Successor" = :s:', {"uid": uid, "p": predecessor, "s": successor})
        self._log_.info(lambda: f"Workflow Unlink: Removed ({uid}) · {predecessor} → {successor}")
        return True

    def run(self, uid: str) -> Union[dict, None]:
        """Returns a run's row, or None."""
        return self._one_(RunAPI, uid)

    def log(self, uid: str, *, size: int = 8000) -> Union[str, None]:
        """
        Returns the tail of a run's log: the live console capture, then the run folder's complete log, then the stored record.

        Args:
            uid: The run.
            size: The most characters returned.

        Returns:
            The text, or None when the run is missing or has no log anywhere.
        """
        row = self.run(uid)
        if row is None: return None
        folder = ExecutorAPI.settle(uid)
        for name in (ExecutorAPI.console(), ExecutorAPI.record()):
            text = tail_text(folder / name, size)
            if text.strip(): return text
        record = self._one_(LogAPI, row["LID"]) if row.get("LID") else None
        return record["Content"][-size:] if record and record.get("Content") else None

    def delete_run(self, uid: str, *, by=MISSING) -> bool:
        """
        Deletes a finished run.

        Returns:
            False when there is no such run or it is still active.

        Raises:
            PermissionError: The principal may not edit its task.
        """
        row = self.run(uid)
        if row is None: return False
        if row["Status"] in RunAPI.Active: return False
        self._governed_(row, self.principal(by), edit=True, action="Delete")
        self._delete_(RunAPI.Schema, RunAPI.Table, '"UID" = :uid:', {"uid": uid})
        self._log_.info(lambda: f"Run Delete: Removed ({uid})")
        return True

    def latest(self) -> dict:
        """Returns the status of each task's latest run."""
        return self._recent_(RunAPI, "TID")

    def cycled(self) -> dict:
        """Returns the status of each workflow's latest cycle."""
        return self._recent_(CycleAPI, "WID")

    def runs(self, *, task: Union[str, Missing] = MISSING, cycle: Union[str, None, Missing] = MISSING, status: Union[str, Missing] = MISSING, limit: Union[int, None] = None) -> list[dict]:
        """Returns run rows, latest first, filtered by task, cycle and status when given."""
        return self._select_(RunAPI, order='"StartedAt" DESC NULLS LAST', limit=limit, TID=MISSING if task is None else task, CID=cycle, Status=MISSING if status is None else status)

    def running(self, uid: str) -> bool:
        """
        Tells whether a task's newest run is still running and its process alive.

        A service killed with the Scheduler keeps its `Running` row until its lease ends, so the row alone would vouch for a dead one.
        """
        newest = next(iter(self.runs(task=uid, limit=1)), None)
        return newest is not None and newest["Status"] == RunStatus.Running.name and newest["PID"] is not None and psutil.pid_exists(newest["PID"])

    def retain(self, uid: str, *, level: Union[str, RetentionLevel] = RetentionLevel.Persistent, by=MISSING) -> bool:
        """
        Sets where a run's folder is kept, and moves the folder once the run has finished.

        Returns:
            False when there is no such run.

        Raises:
            PermissionError: The principal may not run its task.
        """
        row = self.run(uid)
        if row is None: return False
        self._governed_(row, self.principal(by), edit=False, action="Retain")
        resolved = RetentionLevel.parse(level)
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            db.update(schema=RunAPI.Schema, table=RunAPI.Table, data={"Retention": resolved.name}, condition='"UID" = :uid:', parameters={"uid": uid})
        if row["Status"] not in RunAPI.Active: self._settle_(uid, resolved)
        self._log_.info(lambda: f"Retain Run: Marked {resolved.name} ({uid})")
        return True

    def _settle_(self, uid: str, level: RetentionLevel) -> None:
        """Moves a finished run's folder to the root its retention level names; a failed move is only a warning."""
        try: ExecutorAPI.relocate(uid, level is not RetentionLevel.Temporary)
        except Exception as error:
            self._log_.warning(lambda error=error: f"Retain Run: Unmoved ({uid}) · {error}")

    def retained(self) -> set:
        """Returns the identifiers of the runs kept for good."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            rows = db.records(schema=RunAPI.Schema, table=RunAPI.Table, condition='"Retention" IN (:persistent:, :favorite:)', parameters={"persistent": RetentionLevel.Persistent.name, "favorite": RetentionLevel.Favorite.name})
        return {row["UID"] for row in rows}

    def cancel(self, uid: str, *, failure: bool = False, by=MISSING) -> bool:
        """
        Kills a live run's process tree and closes the run as if it had ended with the chosen result.

        The result flows through the task's approval and review gates like a real one.

        Returns:
            False when the run is missing, not live, or has no task.

        Raises:
            PermissionError: The principal may not run its task.
        """
        row = self.run(uid)
        if row is None or row["Status"] not in RunAPI.Live: return False
        principal = self.principal(by)
        task = self._governed_(row, principal, edit=False, action="Cancel")
        if task is None: return False
        terminate(row["PID"])
        run = RunAPI.closed(row, utc_now(), Kind=Kind.Manual.name, Auditor=self._auditor_(principal), Status=RunAPI.outcome(failure=failure, approval=task["RequiresApproval"], review=task["RequiresReview"]))
        self._save_(run)
        self._log_.info(lambda run=run: f"Run Cancel: {RunStatus.parse(run.Status).name} ({uid})")
        return True

    def approve(self, uid: str, *, by=MISSING) -> bool:
        """
        Accepts a run waiting for approval or review, which ends `Success`.

        Returns:
            Whether the run was waiting for a decision.

        Raises:
            PermissionError: The principal may not run its task.
        """
        principal = self.principal(by)
        self._governed_(self.run(uid), principal, edit=False, action="Approve")
        auditor = self._auditor_(principal)
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            run = RunAPI(UID=uid, db=db, autoload=True)
            resolved = run.accept(auditor) if run.Status is not None else False
        if resolved: self._log_.info(lambda: f"Run Approve: Accepted ({uid}) · {auditor}")
        return resolved

    def alert(self, uid: str) -> Union[dict, None]:
        """Returns an alert's row, or None."""
        return self._one_(AlertAPI, uid)

    def alerts(self, *, workflow: Union[str, None, Missing] = MISSING, task: Union[str, None, Missing] = MISSING) -> list[dict]:
        """Returns alert rows by name, of one workflow or task when given."""
        return self._select_(AlertAPI, order='"Name" ASC', WID=workflow, TID=task)

    @staticmethod
    def _statuses_(value) -> str:
        """
        Normalizes a list of run statuses, given as a comma-separated string or a list.

        Returns:
            The status names, comma-separated.

        Raises:
            ValueError: None was given, or one names no status.
        """
        names = [name.strip() for name in (value.split(",") if isinstance(value, str) else value or []) if name.strip()]
        unknown = [name for name in names if not isinstance(RunStatus.parse(name), RunStatus)]
        if not names or unknown: raise ValueError(f"Alert Statuses: Refused · {', '.join(unknown) or 'None given'} · choose from {', '.join(RunStatus.names())}")
        return ",".join(RunStatus.parse(name).name for name in names)

    def _aimed_(self, fields: dict, principal: Union[tuple, None]) -> None:
        """
        Checks that a principal may watch an alert's target: edit on its task or workflow, or Administrator for every task.

        A task target clears the workflow, since the task wins.

        Raises:
            ValueError: The target is unknown.
            PermissionError: The principal may not.
        """
        if fields.get("TID"):
            row = self.task(fields["TID"])
            if row is None: raise ValueError(f"Unknown task '{fields['TID']}'")
            self._permit_(TaskAPI, row, principal, edit=True, action="Alert")
            fields["WID"] = None
        elif fields.get("WID"):
            row = self.workflow(fields["WID"])
            if row is None: raise ValueError(f"Unknown workflow '{fields['WID']}'")
            self._permit_(WorkflowAPI, row, principal, edit=True, action="Alert")
        elif principal is not None and principal[1] is not RoleAPI.Administrator: raise PermissionError("Alert Create: Failed · Only an Administrator may watch every task")

    def _checked_(self, fields: dict, principal: Union[tuple, None]) -> dict:
        """
        Validates the statuses, severity, audience and target of an alert's fields.

        Returns:
            The fields, normalized.

        Raises:
            ValueError: A field is invalid.
            PermissionError: The principal may not watch the target.
        """
        if "Statuses" in fields: fields["Statuses"] = self._statuses_(fields["Statuses"])
        if "Severity" in fields and not isinstance(Severity.parse(fields["Severity"]), Severity): raise ValueError(f"Alert Severity: Refused · {fields['Severity']} · choose from {', '.join(Severity.names())}")
        if "Audience" in fields and not str(fields["Audience"] or "").strip(): raise ValueError("Alert Audience: Refused · Name the audience its messages go to")
        self._aimed_(fields, principal)
        return fields

    def create_alert(self, *, by=MISSING, **fields) -> AlertAPI:
        """
        Creates an alert; the name, owner and identifier are filled in when not given.

        Returns:
            The saved alert.

        Raises:
            ValueError: A field is invalid.
            PermissionError: The principal may not watch the target.
        """
        principal = self.principal(by)
        fields = self._checked_({**AlertAPI.Defaults, "Statuses": None, "Audience": None, **self._clean_(fields)}, principal)
        fields["UID"] = fields.get("UID") or uuid.uuid4().hex
        fields["Name"] = fields.get("Name") or f"{fields.get('TID') or fields.get('WID') or 'Every Task'} · {fields['Statuses']}"
        fields["Owner"] = fields.get("Owner") or self._auditor_(principal)
        alert = AlertAPI(**fields)
        self._save_(alert)
        self._log_.info(lambda: f"Alert Create: Saved ({alert.UID}) · {alert.Name}")
        return alert

    def update_alert(self, uid: str, *, by=MISSING, **fields) -> Union[AlertAPI, None]:
        """
        Changes fields of an alert; a field given as None is cleared.

        Returns:
            The saved alert, or None when there is no such alert.

        Raises:
            ValueError: A field is invalid.
            PermissionError: The principal may not watch the target.
        """
        row = self.alert(uid)
        if row is None: return None
        principal = self.principal(by)
        self._aimed_(dict(row), principal)
        merged = self._checked_({**row, **fields}, principal)
        alert = AlertAPI(**{key: value for key, value in merged.items() if key not in ("UpdatedAt", "UpdatedBy")})
        self._save_(alert)
        self._erase_(AlertAPI, uid, row, merged)
        self._log_.info(lambda: f"Alert Update: Saved ({uid})")
        return alert

    def delete_alert(self, uid: str, *, by=MISSING) -> bool:
        """
        Deletes an alert.

        Returns:
            False when there is no such alert.

        Raises:
            PermissionError: The principal may not watch its target.
        """
        row = self.alert(uid)
        if row is None: return False
        self._aimed_(dict(row), self.principal(by))
        self._delete_(AlertAPI.Schema, AlertAPI.Table, '"UID" = :uid:', {"uid": uid})
        self._log_.info(lambda: f"Alert Delete: Removed ({uid})")
        return True

    def enable_alert(self, uid: str, *, by=MISSING) -> bool:
        """Turns an alert on; returns False when there is no such alert."""
        return self.update_alert(uid, by=by, Enabled=True) is not None

    def disable_alert(self, uid: str, *, by=MISSING) -> bool:
        """Turns an alert off; returns False when there is no such alert."""
        return self.update_alert(uid, by=by, Enabled=False) is not None

    def reject(self, uid: str, *, by=MISSING) -> bool:
        """
        Rejects a run waiting for approval or review, which ends `Failure`.

        Returns:
            Whether the run was waiting for a decision.

        Raises:
            PermissionError: The principal may not run its task.
        """
        principal = self.principal(by)
        self._governed_(self.run(uid), principal, edit=False, action="Reject")
        auditor = self._auditor_(principal)
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            run = RunAPI(UID=uid, db=db, autoload=True)
            resolved = run.reject(auditor) if run.Status is not None else False
        if resolved: self._log_.info(lambda: f"Run Reject: Rejected ({uid}) · {auditor}")
        return resolved