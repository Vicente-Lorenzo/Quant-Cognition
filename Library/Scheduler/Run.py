"""The `Scheduler.Run` table: `RunAPI`, the audit record of each execution, with its statuses, events and state machine."""
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing_extensions import Self
from typing import Union, ClassVar

from Library.Utility.Datetime import utc_now
from Library.Auth.User import UserAPI
from Library.Logging.Log import LogAPI
from Library.Engine.Machine import MachineAPI
from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Cycle import CycleAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Database.Dataframe import pl
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Database import DatabaseAPI, PrimaryKey, ForeignKey

class RunStatus(EnumerationAPI):
    """A run's status, in lifecycle order; rows store the name, so the numbers may change."""

    Waiting = 0
    Initializing = 1
    Running = 2
    Terminating = 3
    Approving = 4
    Reviewing = 5
    Retrying = 6
    Success = 7
    Failure = 8
    Halted = 9

class RetentionLevel(EnumerationAPI):
    """Where a finished run's folder lives: `Temporary` under the temporary root, pruned by age; the others under the persistent root, kept."""

    Temporary = 0
    Persistent = 1
    Favorite = 2

class RunEvent(EnumerationAPI):
    """The events of a run's state machine (`RunAPI.machine`)."""

    Start = 0
    Complete = 1
    RequireApproval = 2
    RequireReview = 3
    Retry = 4
    Fail = 5
    Accept = 6
    Reject = 7
    Halt = 8

@dataclass
class RunAPI(DatapointAPI):
    """
    The audit record of one execution of a task, or of a skip or cancel that stood in for one.

    Args:
        UID: The identifier, also the name of the run's folder.
        CID: The cycle it belongs to; empty for a standalone run.
        TID: The task.
        Kind: What triggered it: the daemon (`Scheduled`), a person (`Manual`) or supervision (`Service`).
        Status: Its status.
        Retention: Where its folder lives once finished.
        Arguments: The command-line arguments it ran with.
        StartedAt: When it started, in UTC.
        StoppedAt: When it ended, in UTC; empty while it is open.
        Duration: Its length in seconds.
        Heartbeat: When its runner last reported, in UTC.
        ExitCode: The child's exit code.
        Retry: The attempt, from 0.
        Memory: The peak resident memory of the child's process tree, in bytes.
        PID: The runner's process, root of the tree a cancel kills.
        Auditor: The user who started, skipped, cancelled or decided it.
        LID: Its stored log record.
        Log: The path of the console capture.
        Progress: The fraction done the child last reported.
        Stage: The stage the child last reported.
        Remaining: The seconds left the child last estimated.
    """

    Schema: ClassVar[str] = TaskAPI.Schema
    Table: ClassVar[str] = "Run"
    Enums: ClassVar[dict] = {"Status": RunStatus, "Retention": RetentionLevel}

    # The status groups: Busy (a process holds a heartbeat) within Live (work in motion) within Active (unfinished);
    # Open is what keeps a cycle open; Ended is what the daemon treats as finished, so an unknown status stays open
    Ended: ClassVar[tuple] = (RunStatus.Success.name, RunStatus.Failure.name, RunStatus.Halted.name)
    Busy: ClassVar[tuple] = (RunStatus.Waiting.name, RunStatus.Initializing.name, RunStatus.Running.name, RunStatus.Terminating.name)
    Live: ClassVar[tuple] = (*Busy, RunStatus.Retrying.name)
    Active: ClassVar[tuple] = (*Busy, RunStatus.Approving.name, RunStatus.Reviewing.name, RunStatus.Retrying.name)
    Open: ClassVar[tuple] = (*Busy, RunStatus.Approving.name, RunStatus.Reviewing.name)
    Phases: ClassVar[tuple] = (RunStatus.Initializing.name, RunStatus.Running.name, RunStatus.Terminating.name)

    UID: Union[str, None] = None
    CID: Union[str, None] = None
    TID: Union[str, None] = None
    Kind: Union[str, None] = None
    Status: Union[str, RunStatus, None] = None
    Retention: Union[str, RetentionLevel, None] = None
    Arguments: Union[str, None] = None
    StartedAt: Union[datetime, None] = None
    StoppedAt: Union[datetime, None] = None
    Duration: Union[float, None] = None
    Heartbeat: Union[datetime, None] = None
    ExitCode: Union[int, None] = None
    Retry: Union[int, None] = None
    Memory: Union[int, None] = None
    PID: Union[int, None] = None
    Auditor: Union[str, None] = None
    LID: Union[str, None] = None
    Log: Union[str, None] = None
    Progress: Union[float, None] = None
    Stage: Union[str, None] = None
    Remaining: Union[float, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.CID: ForeignKey(pl.String, reference=CycleAPI.reference()),
            self.ID.TID: ForeignKey(pl.String, reference=TaskAPI.reference()),
            self.ID.Kind: pl.String(),
            self.ID.Status: pl.String(),
            self.ID.Retention: pl.String(),
            self.ID.Arguments: pl.String(),
            self.ID.StartedAt: pl.Datetime(),
            self.ID.StoppedAt: pl.Datetime(),
            self.ID.Duration: pl.Float64(),
            self.ID.Heartbeat: pl.Datetime(),
            self.ID.ExitCode: pl.Int64(),
            self.ID.Retry: pl.Int64(),
            self.ID.Memory: pl.Int64(),
            self.ID.PID: pl.Int64(),
            self.ID.Auditor: ForeignKey(pl.String, reference=UserAPI.reference()),
            self.ID.LID: ForeignKey(pl.String, reference=LogAPI.reference("ON DELETE SET NULL")),
            self.ID.Log: pl.String(),
            self.ID.Progress: pl.Float64(),
            self.ID.Stage: pl.String(),
            self.ID.Remaining: pl.Float64(),
            **super().Structure
        }

    def _resolve_(self, event: RunEvent, by: str) -> bool:
        """
        Decides a run waiting for approval or review and saves it, stamped with who decided.

        Args:
            event: `Accept` or `Reject`.
            by: The deciding user.

        Returns:
            False when the run was not waiting for a decision.
        """
        # The machine is replayed up to the waiting state, so the outcome comes from the same transitions as a live run
        if self.Status not in (RunStatus.Approving.name, RunStatus.Reviewing.name): return False
        machine = RunAPI.machine()
        machine.perform(RunEvent.Start, None)
        machine.perform(RunEvent.RequireApproval if self.Status == RunStatus.Approving.name else RunEvent.RequireReview, None)
        machine.perform(event, None)
        self.Status, self.Auditor, self.StoppedAt = machine.At.Name, by, self.StoppedAt or utc_now()
        self.save(by=by)
        return True

    def accept(self, by: str = "User") -> bool:
        """Accepts a waiting run: an approved one, or a reviewed failure salvaged, ends `Success`; returns whether it was waiting."""
        return self._resolve_(RunEvent.Accept, by)

    def reject(self, by: str = "User") -> bool:
        """Rejects a waiting run, which ends `Failure`; returns whether it was waiting."""
        return self._resolve_(RunEvent.Reject, by)

    @staticmethod
    def machine() -> MachineAPI:
        """Builds a fresh run state machine, at `Waiting`."""
        machine = MachineAPI(Name="Run", Events=len(RunEvent))
        waiting = machine.state(name="Waiting")
        running = machine.state(name="Running")
        approving = machine.state(name="Approving")
        reviewing = machine.state(name="Reviewing")
        retrying = machine.state(name="Retrying", end=True)
        success = machine.state(name="Success", end=True)
        failure = machine.state(name="Failure", end=True)
        halted = machine.state(name="Halted", end=True)
        waiting.on(event=RunEvent.Start, to=running, reason="Started")
        running.on(event=RunEvent.Complete, to=success, reason="Completed")
        running.on(event=RunEvent.RequireApproval, to=approving, reason="Awaiting Approval")
        running.on(event=RunEvent.RequireReview, to=reviewing, reason="Awaiting Review")
        running.on(event=RunEvent.Retry, to=retrying, reason="Retrying")
        running.on(event=RunEvent.Fail, to=failure, reason="Failed")
        running.on(event=RunEvent.Halt, to=halted, reason="Halted")
        approving.on(event=RunEvent.Accept, to=success, reason="Approved")
        approving.on(event=RunEvent.Reject, to=failure, reason="Rejected")
        reviewing.on(event=RunEvent.Accept, to=success, reason="Salvaged")
        reviewing.on(event=RunEvent.Reject, to=failure, reason="Confirmed Failure")
        return machine

    @staticmethod
    def outcome(*, failure: bool, approval: bool, review: bool, retriable: bool = False) -> str:
        """
        Returns the status a finished run closes with.

        Args:
            failure: Whether it failed.
            approval: Whether a passing run waits for approval.
            review: Whether a failed run waits for review.
            retriable: Whether a failure is retried; wins over review.

        Returns:
            `Success`, `Approving`, `Retrying`, `Reviewing` or `Failure`.
        """
        machine = RunAPI.machine()
        machine.perform(RunEvent.Start, None)
        if not failure: machine.perform(RunEvent.RequireApproval if approval else RunEvent.Complete, None)
        elif retriable: machine.perform(RunEvent.Retry, None)
        else: machine.perform(RunEvent.RequireReview if review else RunEvent.Fail, None)
        return machine.At.Name

    @classmethod
    def closed(cls, row: dict, now: datetime, **overrides) -> Self:
        """
        Builds the closing of an open run row: its identity kept, stopped at `now` with the duration to it.

        Args:
            row: The open run's row.
            now: When it stopped, in UTC.
            **overrides: Fields set on top, such as `Status`, `Auditor` or `db`.

        Returns:
            The run, not yet saved.
        """
        fields = {
            "UID": row["UID"],
            "CID": row["CID"],
            "TID": row["TID"],
            "Kind": row["Kind"],
            "ExitCode": row["ExitCode"],
            "Retry": row["Retry"],
            "PID": row["PID"],
            "Log": row["Log"],
            "StartedAt": row["StartedAt"],
            "StoppedAt": now,
            "Duration": (now - row["StartedAt"]).total_seconds() if row["StartedAt"] else None,
            "Heartbeat": row["Heartbeat"]
        }
        return cls(**{**fields, **overrides})

    @classmethod
    def prune(cls, db: DatabaseAPI, days: int) -> tuple[int, int]:
        """
        Deletes the finished runs older than the horizon, never a kept one, then the cycles left without runs.

        A run whose retention is `Persistent` or `Favorite` is kept for good, and an open run (no `StoppedAt`) is never
        touched, so only the history of temporary runs goes.

        Args:
            db: An open database handle.
            days: The horizon in days; zero or less deletes nothing.

        Returns:
            The number of runs and of cycles deleted.
        """
        if days <= 0: return 0, 0
        # Stamps are naive UTC, so the horizon is too
        horizon = utc_now() - timedelta(days=days)
        runs = db.clone(schema=cls.Schema, table=cls.Table)
        runs.remove(condition='"StoppedAt" < :horizon: AND ("Retention" IS NULL OR "Retention" = :temporary:)', parameters={"horizon": horizon, "temporary": RetentionLevel.Temporary.name})
        runs.commit()
        removed = runs.rowcount
        cycles = db.clone(schema=CycleAPI.Schema, table=CycleAPI.Table)
        cycles.remove(condition=f'"StoppedAt" < :horizon: AND NOT EXISTS (SELECT 1 FROM "{cls.Schema}"."{cls.Table}" AS run WHERE run."CID" = "{CycleAPI.Table}"."UID")', parameters={"horizon": horizon})
        cycles.commit()
        return removed, cycles.rowcount