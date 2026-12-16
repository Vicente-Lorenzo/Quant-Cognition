"""The Scheduler CLI: `python -m Library.Scheduler.Main --database <name> [--user UID] <workflow|task|alert|cycle|run|serve> <action>`."""
import sys
from pathlib import Path
from dataclasses import fields
from argparse import ArgumentParser, Namespace, SUPPRESS

# Run as a file, the project root must be importable before the package imports below
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from Library.Auth.Access import AccessAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification.Message import Severity
from Library.Utility.Command import CommandAPI
from Library.Utility.Typing import MISSING
from Library.Scheduler.Workflow import Kind, WorkflowAPI
from Library.Scheduler.Task import TaskAPI, TaskType
from Library.Scheduler.Dependency import DependencyAPI
from Library.Scheduler.Alert import AlertAPI
from Library.Scheduler.Cycle import CycleAPI
from Library.Scheduler.Run import RunAPI, RetentionLevel, RunStatus
from Library.Scheduler.Manager import ManagerAPI
from Library.Scheduler.Scheduler import SchedulerAPI

class SchedulerCommandAPI(CommandAPI):
    """The Scheduler CLI: every action goes through `ManagerAPI` as the user given by `--user`; `serve` runs the daemon."""

    def __init__(self) -> None:
        """Names the CLI and maps a refused input or a denied permission to a refusal (exit code 1)."""
        super().__init__(name="Scheduler", refusals=(ValueError, PermissionError))

    @staticmethod
    def _dest_(name: str) -> str:
        """Returns the argparse destination of a field: `MaxRetry` → `max_retry`, an all-capitals name lowercased (`UID` → `uid`)."""
        if name.isupper(): return name.lower()
        return "".join(f"_{char.lower()}" if index and char.isupper() else char.lower() for index, char in enumerate(name))

    @staticmethod
    def _thresholds_(parser: ArgumentParser, default) -> None:
        """Declares `--run-role` and `--edit-role` with the given default (`SUPPRESS` on update, so an absent flag changes nothing)."""
        parser.add_argument("--run-role", default=default, choices=AccessAPI.choices())
        parser.add_argument("--edit-role", default=default, choices=AccessAPI.choices())

    @classmethod
    def _fields_(cls, args: Namespace, model: type) -> dict:
        """Returns the model's fields the parsed arguments carry, by field name; a suppressed flag is absent."""
        return {field.name: getattr(args, cls._dest_(field.name)) for field in fields(model) if not field.name.startswith("_") and hasattr(args, cls._dest_(field.name))}

    @classmethod
    def _listed_(cls, rows: list, model: type) -> None:
        """Prints rows as a table of the model's narrow columns, plus `Access` when the rows carry it."""
        wide = ("Description", "Path", "Memory", "PID", "Auditor", "Log", "Heartbeat", "UpdatedAt", "UpdatedBy")
        columns = [field.name for field in fields(model) if not field.name.startswith("_") and field.name not in wide] + (["Access"] if rows and "Access" in rows[0] else [])
        cls.table(rows, columns)

    @staticmethod
    def _annotated_(manager: ManagerAPI, rows: list, by) -> list:
        """Adds to each row the access level the user has on it."""
        principal = manager.principal(by)
        return [{**row, "Access": manager.access(row, principal).name} for row in rows]

    def _workflow_(self, manager: ManagerAPI, args: Namespace) -> None:
        """Runs a workflow action and prints its outcome."""
        by = args.user
        match args.action:
            case "create":
                print(f"Workflow '{manager.create_workflow(by=by, Enabled=not args.disabled, Waits=not args.no_waits, **self._fields_(args, WorkflowAPI)).UID}' created")
            case "update": print(f"Workflow '{args.uid}' updated" if manager.update_workflow(args.uid, by=by, **self._fields_(args, WorkflowAPI)) else f"Workflow '{args.uid}' not found")
            case "delete": print(f"Workflow '{args.uid}' deleted" if manager.delete_workflow(args.uid, by=by) else f"Workflow '{args.uid}' not found")
            case "enable": print(f"Workflow '{args.uid}' enabled" if manager.enable_workflow(args.uid, by=by) else f"Workflow '{args.uid}' not found")
            case "disable": print(f"Workflow '{args.uid}' disabled" if manager.disable_workflow(args.uid, by=by) else f"Workflow '{args.uid}' not found")
            case "run":
                cycle = manager.run_workflow(args.uid, by=by)
                print(f"Workflow '{args.uid}' dispatched · {cycle}" if cycle else f"Workflow '{args.uid}' not found")
            case "link": print("Linked" if manager.link(args.uid, args.predecessor, args.successor, by=by) else "Rejected · Would create a cycle")
            case "unlink": print("Unlinked" if manager.unlink(args.uid, args.predecessor, args.successor, by=by) else f"Workflow '{args.uid}' not found")
            case "show":
                self.detail(manager.workflow(args.uid))
                self._listed_(manager.tasks(workflow=args.uid), TaskAPI)
                self._listed_(manager.dependencies(args.uid), DependencyAPI)
                self._listed_(manager.cycles(workflow=args.uid, limit=10), CycleAPI)
            case "list": self._listed_(self._annotated_(manager, manager.workflows(enabled=True if args.enabled else MISSING), by), WorkflowAPI)

    def _task_(self, manager: ManagerAPI, args: Namespace) -> None:
        """Runs a task action and prints its outcome."""
        by = args.user
        match args.action:
            case "create": print(f"Task '{manager.create_task(by=by, Enabled=not args.disabled, RequiresApproval=args.approval, RequiresReview=args.review, Waits=not args.no_waits, Tolerates=not args.no_tolerates, **self._fields_(args, TaskAPI)).UID}' created")
            case "update": print(f"Task '{args.uid}' updated" if manager.update_task(args.uid, by=by, **self._fields_(args, TaskAPI)) else f"Task '{args.uid}' not found")
            case "delete": print(f"Task '{args.uid}' deleted" if manager.delete_task(args.uid, by=by) else f"Task '{args.uid}' not found")
            case "enable": print(f"Task '{args.uid}' enabled" if manager.enable_task(args.uid, by=by) else f"Task '{args.uid}' not found")
            case "disable": print(f"Task '{args.uid}' disabled" if manager.disable_task(args.uid, by=by) else f"Task '{args.uid}' not found")
            case "halt": print(f"Task '{args.uid}' halted" if manager.halt(args.uid, args.reason, by=by) else f"Task '{args.uid}' not found")
            case "run":
                if manager.task(args.uid) is None: print(f"Task '{args.uid}' not found")
                else:
                    result = manager.run_task(args.uid, wait=args.wait, arguments=args.arguments, by=by)
                    print(f"Run '{result.UID}' finished · {RunStatus.parse(result.Status).name}" if result else f"Task '{args.uid}' dispatched")
            case "skip":
                run = manager.skip(args.uid, failure=args.failure, by=by)
                print(f"Task '{args.uid}' skipped · {RunStatus.parse(run.Status).name}" if run else f"Task '{args.uid}' not skippable · No open cycle")
            case "show": self.detail(manager.task(args.uid))
            case "list": self._listed_(self._annotated_(manager, manager.tasks(workflow=args.workflow, enabled=True if args.enabled else MISSING), by), TaskAPI)

    def _alert_(self, manager: ManagerAPI, args: Namespace) -> None:
        """Runs an alert action and prints its outcome."""
        by = args.user
        match args.action:
            case "create": print(f"Alert '{manager.create_alert(by=by, Enabled=not args.disabled, **self._fields_(args, AlertAPI)).UID}' created")
            case "update": print(f"Alert '{args.uid}' updated" if manager.update_alert(args.uid, by=by, **self._fields_(args, AlertAPI)) else f"Alert '{args.uid}' not found")
            case "delete": print(f"Alert '{args.uid}' deleted" if manager.delete_alert(args.uid, by=by) else f"Alert '{args.uid}' not found")
            case "enable": print(f"Alert '{args.uid}' enabled" if manager.enable_alert(args.uid, by=by) else f"Alert '{args.uid}' not found")
            case "disable": print(f"Alert '{args.uid}' disabled" if manager.disable_alert(args.uid, by=by) else f"Alert '{args.uid}' not found")
            case "list": self._listed_(manager.alerts(workflow=args.workflow, task=args.task), AlertAPI)

    def _cycle_(self, manager: ManagerAPI, args: Namespace) -> None:
        """Shows or lists cycles."""
        match args.action:
            case "show":
                self.detail(manager.cycle(args.uid))
                self._listed_(manager.runs(cycle=args.uid), RunAPI)
            case "list": self._listed_(manager.cycles(workflow=args.workflow, limit=args.limit), CycleAPI)

    def _run_(self, manager: ManagerAPI, args: Namespace) -> None:
        """Runs a run action and prints its outcome."""
        by = args.user
        match args.action:
            case "show": self.detail(manager.run(args.uid))
            case "approve": print(f"Run '{args.uid}' approved" if manager.approve(args.uid, by=by) else f"Run '{args.uid}' not awaiting approval")
            case "reject": print(f"Run '{args.uid}' rejected" if manager.reject(args.uid, by=by) else f"Run '{args.uid}' not awaiting review")
            case "cancel": print(f"Run '{args.uid}' cancelled" if manager.cancel(args.uid, failure=args.failure, by=by) else f"Run '{args.uid}' not live")
            case "retain": print(f"Run '{args.uid}' marked {args.level}" if manager.retain(args.uid, level=args.level, by=by) else f"Run '{args.uid}' not found")
            case "delete": print(f"Run '{args.uid}' deleted" if manager.delete_run(args.uid, by=by) else f"Run '{args.uid}' not found or still active")
            case "list": self._listed_(manager.runs(task=args.task, cycle=args.cycle, status=args.status, limit=args.limit), RunAPI)

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the database, the two sink levels, the acting user and one subcommand per resource and action."""
        parser.add_argument("--database", required=True)
        parser.add_argument("--console", default=VerboseLevel.Info.name, choices=VerboseLevel.names())
        parser.add_argument("--file", default=VerboseLevel.Debug.name, choices=VerboseLevel.names())
        parser.add_argument("--user", default=MISSING)
        resource = parser.add_subparsers(dest="resource", required=True)
        workflow = resource.add_parser("workflow").add_subparsers(dest="action", required=True)
        create = workflow.add_parser("create")
        create.add_argument("--uid", required=True)
        create.add_argument("--name", required=True)
        create.add_argument("--owner", default=None)
        self._thresholds_(create, None)
        create.add_argument("--schedule", default=None)
        create.add_argument("--kind", default=None, choices=Kind.names())
        create.add_argument("--zone", default=None)
        create.add_argument("--after", default=None)
        create.add_argument("--description", default=None)
        create.add_argument("--disabled", action="store_true")
        create.add_argument("--no-waits", action="store_true")
        update = workflow.add_parser("update")
        update.add_argument("--uid", required=True)
        update.add_argument("--name", default=SUPPRESS)
        update.add_argument("--owner", default=SUPPRESS)
        self._thresholds_(update, SUPPRESS)
        update.add_argument("--description", default=SUPPRESS)
        update.add_argument("--schedule", default=SUPPRESS)
        update.add_argument("--zone", default=SUPPRESS)
        update.add_argument("--after", default=SUPPRESS)
        for action in ("delete", "show", "enable", "disable", "run"):
            workflow.add_parser(action).add_argument("--uid", required=True)
        workflow.add_parser("list").add_argument("--enabled", action="store_true")
        for action in ("link", "unlink"):
            edge = workflow.add_parser(action)
            edge.add_argument("--uid", required=True)
            edge.add_argument("--predecessor", required=True)
            edge.add_argument("--successor", required=True)
        task = resource.add_parser("task").add_subparsers(dest="action", required=True)
        create = task.add_parser("create")
        create.add_argument("--uid", required=True)
        create.add_argument("--name", required=True)
        create.add_argument("--owner", default=None)
        self._thresholds_(create, None)
        create.add_argument("--type", required=True, choices=TaskType.names())
        create.add_argument("--kind", default=None, choices=Kind.names())
        create.add_argument("--path", required=True)
        create.add_argument("--schedule", default=None)
        create.add_argument("--workflow", dest="wid", default=None)
        create.add_argument("--description", default=None)
        create.add_argument("--max-retry", type=int, default=None)
        create.add_argument("--retry-delay", type=int, default=None)
        create.add_argument("--approval", action="store_true")
        create.add_argument("--review", action="store_true")
        create.add_argument("--disabled", action="store_true")
        create.add_argument("--no-waits", action="store_true")
        create.add_argument("--no-tolerates", action="store_true")
        update = task.add_parser("update")
        update.add_argument("--uid", required=True)
        update.add_argument("--name", default=SUPPRESS)
        update.add_argument("--owner", default=SUPPRESS)
        self._thresholds_(update, SUPPRESS)
        update.add_argument("--workflow", dest="wid", default=SUPPRESS)
        update.add_argument("--description", default=SUPPRESS)
        update.add_argument("--type", default=SUPPRESS, choices=TaskType.names())
        update.add_argument("--kind", default=SUPPRESS, choices=Kind.names())
        update.add_argument("--path", default=SUPPRESS)
        update.add_argument("--schedule", default=SUPPRESS)
        update.add_argument("--max-retry", type=int, default=SUPPRESS)
        update.add_argument("--retry-delay", type=int, default=SUPPRESS)
        for action in ("delete", "show", "enable", "disable"):
            task.add_parser(action).add_argument("--uid", required=True)
        stop = task.add_parser("halt")
        stop.add_argument("--uid", required=True)
        stop.add_argument("--reason", default="Halted by hand")
        execute = task.add_parser("run")
        execute.add_argument("--uid", required=True)
        execute.add_argument("--wait", action="store_true")
        execute.add_argument("--arguments", default=None)
        override = task.add_parser("skip")
        override.add_argument("--uid", required=True)
        override.add_argument("--failure", action="store_true")
        listing = task.add_parser("list")
        listing.add_argument("--workflow", default=MISSING)
        listing.add_argument("--enabled", action="store_true")
        alert = resource.add_parser("alert").add_subparsers(dest="action", required=True)
        create = alert.add_parser("create")
        create.add_argument("--uid", default=None)
        create.add_argument("--name", default=None)
        create.add_argument("--workflow", dest="wid", default=None, help="Every task of this workflow · leave out --workflow and --task for every task")
        create.add_argument("--task", dest="tid", default=None)
        create.add_argument("--statuses", required=True, help=f"Run statuses separated by , · {', '.join(RunStatus.names())}")
        create.add_argument("--audience", required=True)
        create.add_argument("--severity", default=Severity.Warning.name, choices=Severity.names())
        create.add_argument("--disabled", action="store_true")
        update = alert.add_parser("update")
        update.add_argument("--uid", required=True)
        update.add_argument("--name", default=SUPPRESS)
        update.add_argument("--statuses", default=SUPPRESS)
        update.add_argument("--audience", default=SUPPRESS)
        update.add_argument("--severity", default=SUPPRESS, choices=Severity.names())
        for action in ("delete", "enable", "disable"):
            alert.add_parser(action).add_argument("--uid", required=True)
        listing = alert.add_parser("list")
        listing.add_argument("--workflow", default=MISSING)
        listing.add_argument("--task", default=MISSING)
        cycle = resource.add_parser("cycle").add_subparsers(dest="action", required=True)
        cycle.add_parser("show").add_argument("--uid", required=True)
        listing = cycle.add_parser("list")
        listing.add_argument("--workflow", default=MISSING)
        listing.add_argument("--limit", type=int, default=50)
        run = resource.add_parser("run").add_subparsers(dest="action", required=True)
        run.add_parser("show").add_argument("--uid", required=True)
        for action in ("approve", "reject", "delete"):
            run.add_parser(action).add_argument("--uid", required=True)
        halt = run.add_parser("cancel")
        halt.add_argument("--uid", required=True)
        halt.add_argument("--failure", action="store_true")
        keep = run.add_parser("retain")
        keep.add_argument("--uid", required=True)
        keep.add_argument("--level", default=RetentionLevel.Persistent.name, choices=RetentionLevel.names())
        listing = run.add_parser("list")
        listing.add_argument("--task", default=MISSING)
        listing.add_argument("--cycle", default=MISSING)
        listing.add_argument("--status", default=MISSING)
        listing.add_argument("--limit", type=int, default=50)
        resource.add_parser("serve")

    def run(self, args: Namespace) -> int:
        """
        Sets the sink levels, then serves the daemon or runs the action.

        Raises:
            ValueError: The manager refused the input.
            PermissionError: The user may not do it.
        """
        log = LoggingAPI("Management")
        log.console.set_level(VerboseLevel[args.console])
        log.file.set_level(VerboseLevel[args.file])
        if args.resource == "serve":
            SchedulerAPI(database=args.database).start()
            return 0
        manager = ManagerAPI(database=args.database)
        match args.resource:
            case "workflow": self._workflow_(manager, args)
            case "task": self._task_(manager, args)
            case "alert": self._alert_(manager, args)
            case "cycle": self._cycle_(manager, args)
            case "run": self._run_(manager, args)
        return 0

if __name__ == "__main__":
    raise SystemExit(SchedulerCommandAPI().main())