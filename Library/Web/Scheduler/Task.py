"""The task pages: `SchedulerTaskPageAPI` (the grid at `/scheduler/task`) and `SchedulerTaskDetailPageAPI` (one task with its runs), over the shared `SchedulerTaskAPI`.

`SchedulerTaskAPI` declares the task's form fields, the path picker and the Skip intervention.
"""
from pathlib import Path

import dash
from dash import html
from dash.exceptions import PreventUpdate

from Library.App.V2 import GlobalAPI, FieldAPI, RefreshAPI, TableAPI, ComponentID, Output, Input, State, InjectionType, serverside_callback, clientside_callback, SwitchAPI, ButtonAPI, StorageAPI
from Library.Scheduler import TaskAPI, TaskType, Kind
from Library.Utility.Path import traceback_root
from Library.Web.Scheduler.Base import SchedulerBaseAPI, SchedulerGridDetailAPI
from Library.Web.Scheduler.Entity import SchedulerEntityAPI, SchedulerEntityPageAPI

class SchedulerTaskAPI(SchedulerEntityAPI):
    """
    What the task grid and the task detail page share: the form fields, the path helpers and Skip.

    Attributes:
        F_BROWSE: The Browse button.
        F_UPLOAD: The upload behind Browse, used to read the chosen file's name.
        SKIP_BTN: The Skip button.
        F_FAILURE: The switch that makes Skip record Failure.
    """

    _entity_ = "task"

    _FIELDS_ = (
        FieldAPI(name="uid", label="UID", identity=True, placeholder="unique-task-id", help="Unique identifier of the task · immutable once created"),
        FieldAPI(name="name", required=True, help="Human-readable display name shown across the app"),
        FieldAPI(name="owner", required=True, default=lambda page: page.app.actor(), help="Account that owns the task · its runs use this account's credentials · only the owner or an Administrator may hand it over"),
        FieldAPI(name="runrole", label="Run Role", column="RunRole", control="select", group="access", default="", options=SchedulerEntityAPI._THRESHOLDS_, help="Lowest role that may run, skip, cancel and resolve it · Owner keeps it to the owner · never above your own role"),
        FieldAPI(name="editrole", label="Edit Role", column="EditRole", control="select", group="access", default="", options=SchedulerEntityAPI._THRESHOLDS_, help="Lowest role that may change, enable and delete it · never below Run Role · anyone who can change a task can make it use its owner's credentials"),
        FieldAPI(name="type", control="select", group="kind", default=TaskAPI.Defaults["Type"], options=FieldAPI.choices(TaskType.names()), help="Artifact interpreter · Batch runs a Windows batch file · Shell runs a shell command · Python runs a Python script"),
        FieldAPI(name="kind", control="select", group="kind", default=TaskAPI.Defaults["Kind"], options=FieldAPI.choices(Kind.names()), help="Execution style · Manual runs only on demand · Scheduled runs to completion when triggered · Service is kept always-on and respawned if it dies"),
        FieldAPI(name="path", required=True, placeholder="Script/Example.py", wrapper="scheduler-path-row", suffix=lambda page: page._browse_(), help="Artifact the runner executes · stored absolute unless Relative is on"),
        FieldAPI(name="schedule", label="Schedule (cron)", column="Schedule", placeholder="0 22 * * 1-5", wrapper="scheduler-cron-row", suffix=lambda page: [page._cron_(page.F_CRON)], help="Cron expression · inside a workflow it is the earliest-start gate within each cycle · standalone it triggers the task directly"),
        FieldAPI(name="workflow", column="WID", control="select", default="", options=[{"label": "(none)", "value": ""}], decode=lambda row: row.get("WID") or "", help="Optional membership · the task then runs inside the workflow cycles honoring its dependencies"),
        FieldAPI(name="description", control="textarea", help="Free text shown on the task detail page"),
        FieldAPI(name="maxretry", label="Max Retry", column="MaxRetry", control="number", group="retry", default=TaskAPI.Defaults["MaxRetry"], minimum=0, step=1, help="Extra attempts after a crash · for a Service 0 means respawn forever while a positive value halts it after that many consecutive short-lived crashes"),
        FieldAPI(name="retrydelay", label="Retry Delay (s)", column="RetryDelay", control="number", group="retry", default=TaskAPI.Defaults["RetryDelay"], minimum=0, step=1, help="Seconds to wait before the next retry attempt or service respawn · doubled with every crash in a row of a service, up to five minutes"),
        FieldAPI(name="approval", label="Requires Approval", column="RequiresApproval", control="switch", group="gates", default=TaskAPI.Defaults["RequiresApproval"], help="A successful run pauses as Approving until a moderator accepts or rejects it · downstream tasks wait meanwhile"),
        FieldAPI(name="review", label="Requires Review", column="RequiresReview", control="switch", group="gates", default=TaskAPI.Defaults["RequiresReview"], help="A crashed run pauses as Reviewing until a moderator resolves it instead of failing outright"),
        FieldAPI(name="waits", control="switch", group="rules", default=TaskAPI.Defaults["Waits"], help="On: wait for every predecessor to finish before starting · Off: start at the gate time even if predecessors are still running"),
        FieldAPI(name="tolerates", control="switch", group="rules", default=TaskAPI.Defaults["Tolerates"], help="On: accept any predecessor outcome including Failure · Off: demand Success from every predecessor"),
        FieldAPI(name="relative", control="switch", stored=False, rendered=False, default=False, decode=lambda row: bool(row.get("Path")) and not Path(row.get("Path")).is_absolute()),
    )
    _FIELD_ = FieldAPI.index(_FIELDS_)

    F_BROWSE: ComponentID | dict = ComponentID()
    F_UPLOAD: ComponentID | dict = ComponentID()
    SKIP_BTN: ComponentID | dict = ComponentID()
    F_FAILURE: ComponentID | dict = ComponentID()

    def _task_ids_(self) -> None:
        """Registers the field ids, the picker and the Skip controls."""
        self._field_ids_()
        self.F_BROWSE = self.register(type="button", name="browse")
        self.F_UPLOAD = self.register(type="upload", name="browse")
        self.SKIP_BTN = self.register(type="button", name="skip")
        self.F_FAILURE = self.register(type="field", name="failure")

    def _fetch_(self, uid):
        """Reads the stored task."""
        return self._manager_.task(uid)

    def _lineage_(self, row: dict | None) -> list:
        """Returns the breadcrumb trail above the task: its workflow when it has one."""
        return self._task_trail_(row)

    def _intervention_buttons_(self) -> list:
        """Returns the Skip button and its As Failure switch."""
        return [
            ButtonAPI(id=self.SKIP_BTN, label=self._icon_("bi bi-skip-forward", "Skip", tint="warning"), background="secondary", tooltip="Record a result for the selected tasks without executing them · uses the As Failure switch"),
            SwitchAPI(id=self.F_FAILURE, label="As Failure", value=False, classname="app-switch", tooltip="Outcome recorded by Skip · off records Success · on records Failure", placement="top"),
        ]

    @classmethod
    def _relative_(cls, path: str) -> str:
        """
        Makes a path relative to the project root.

        Args:
            path: The path.

        Returns:
            The relative POSIX path, or the path unchanged when it lies outside the root.
        """
        try:
            return Path(path).resolve().relative_to(traceback_root()).as_posix()
        except ValueError:
            return str(Path(path))

    @staticmethod
    def _format_(path: Path, relative) -> str:
        """
        Formats a path for the field.

        Args:
            path: The path.
            relative: Whether to store it relative to the project root.
        """
        return SchedulerTaskAPI._relative_(str(path)) if relative else str(path)

    @staticmethod
    def _locate_(filename: str) -> Path | None:
        """
        Finds a file by name inside the project.

        Args:
            filename: The file name the browser reports (browsers never reveal the full path).

        Returns:
            The match with the fewest path parts, searching `Script`, `Setup`, `Library` and `Sources` in that order and then the root; None when not found.
        """
        root = traceback_root()
        for folder in ("Script", "Setup", "Library", "Sources"):
            base = root / folder
            if not base.is_dir(): continue
            matches = [match for match in base.rglob(filename) if "__pycache__" not in match.parts]
            if matches: return min(matches, key=lambda match: len(match.parts))
        direct = root / filename
        return direct if direct.is_file() else None

    def _browse_(self) -> list:
        """Returns the Browse button and the Relative switch shown beside the path field."""
        return [*ButtonAPI(id=self.F_BROWSE, upload=self.F_UPLOAD, label=self._icon_("bi bi-folder2-open", "Browse"), background="secondary", tooltip="Pick the artifact with the system file dialog").build(),
                *SwitchAPI(id=self._FIELD_["relative"].bind(self), label="Relative", value=False, classname="app-switch", tooltip="Store the path relative to the project root · off keeps the full absolute path", placement="top").build()]

    @serverside_callback(
        Output(_FIELD_["workflow"].id, "options"),
        on_enter=InjectionType.Hidden,
    )
    def _options_(self):
        """Fills the workflow selector with the stored workflows when the page opens."""
        return self._FIELD_["workflow"].options + FieldAPI.choices([workflow["UID"] for workflow in self._manager_.workflows()])

    @serverside_callback(
        Output(_FIELD_["path"].id, "value"),
        Input(F_UPLOAD, "filename"),
        State(_FIELD_["relative"].id, "value"),
    )
    def _pick_(self, filename, relative):
        """
        Fills the path field from the file the user picked.

        Args:
            filename: The picked file's name.
            relative: Whether the path is stored relative.

        Raises:
            PreventUpdate: When nothing was picked.
        """
        if not filename: raise PreventUpdate
        found = self._locate_(filename)
        if found is None:
            self.app.notify.warning(f"'{filename}' was not found inside the project · type its path manually", header="Not Located")
            return dash.no_update
        return self._format_(found, relative)

    @serverside_callback(
        Output(_FIELD_["path"].id, "value"),
        Input(_FIELD_["relative"].id, "value"),
        State(_FIELD_["path"].id, "value"),
    )
    def _convert_(self, relative, path):
        """
        Rewrites the path field when the Relative switch changes.

        Args:
            relative: Whether the path should now be relative.
            path: The current path.

        Raises:
            PreventUpdate: When the field is empty.
        """
        if not path: raise PreventUpdate
        chosen = Path(path) if Path(path).is_absolute() else traceback_root() / path
        return self._format_(chosen, relative)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(SKIP_BTN, "n_clicks"),
        State(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        State(F_FAILURE, "value"),
        on_click=InjectionType.Hidden,
    )
    def _skip_(self, clicks, target, failure):
        """
        Records a result for the selected tasks without running them.

        Args:
            clicks: The click count, unused.
            target: The selected UIDs.
            failure: Whether to record Failure rather than Success.
        """
        return self._intervene_("task", "skip", target, failure, "No selected task is skippable · a workflow member needs an open cycle")

    _new_, _edit_, _save_ = SchedulerEntityAPI.entity_callbacks(_FIELDS_)

class SchedulerTaskPageAPI(SchedulerTaskAPI, SchedulerEntityPageAPI, TableAPI):
    """
    The task grid page; Skip follows the grid's selection, which only this page has.
    """

    @clientside_callback(
        Output(SchedulerTaskAPI.SKIP_BTN, "disabled"),
        Input(TableAPI.STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_skip_(self):
        """Enables Skip only when a selected task can be skipped (`Callbacks/GateSkip.js`)."""
        return self.app.asset("Callbacks/GateSkip.js", url=False)

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/scheduler/task`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/scheduler/task", button="Task", icon="bi bi-list-check", description="Create, schedule and monitor tasks")

    def ids(self) -> None:
        """Registers the grid's ids, then the entity's and the task's."""
        super().ids()
        self._entity_ids_()
        self._task_ids_()

    def _columns_(self) -> list:
        """Returns the grid columns."""
        return self._TASK_COLUMNS_

    def _rows_(self) -> list:
        """Returns one row per task, with its latest run status and the user's access."""
        latest = self._manager_.latest()
        principal = self._manager_.principal(self.app.actor())
        return [self._task_row_(task, latest.get(task.get("UID")), principal) for task in self._manager_.tasks()]

    def _fingerprint_(self):
        """Returns the digest of the task table, so the poll reloads only when it changed."""
        return self._manager_.fingerprint("Scheduler", "Task")

    def _actions_(self) -> list:
        """Returns the lifecycle buttons and the Skip controls."""
        return self._lifecycle_buttons_() + self._intervention_buttons_()

class SchedulerTaskDetailPageAPI(SchedulerTaskAPI, SchedulerGridDetailAPI):
    """The `/scheduler/task/:uid` page: the task's fields, its lifecycle actions and its latest 50 runs."""

    def __init__(self, *, app) -> None:
        """
        Registers the parametric page under `/scheduler/task/:uid`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/scheduler/task/:uid", button="Task", icon="bi bi-list-check", parametric=True)

    def ids(self) -> None:
        """Registers the entity, task, detail and runs ids."""
        self._entity_ids_()
        self._task_ids_()
        self._detail_ids_()
        self._grid_ids_("runs", "run")

    def content(self) -> list:
        """Returns the breadcrumb, the toolbar, the field list, the runs grid, the legend and the dialog."""
        return [
            html.Div(id=self.BREADCRUMB_ID),
            self.toolbar([self._refresh_button_()] + self._lifecycle_buttons_(insert=False) + self._intervention_buttons_()),
            html.Div(id=self.FIELDS_ID),
            *self._grid_(self.SUB_TABLE_ID, self.SUB_CARRIER_ID, "Runs", self._TASK_RUN_COLUMNS_, "/scheduler/run", self.SUB_STATE_STORE_ID, height="40vh"),
            self.toolbar([ButtonAPI(id=self.SUB_OPEN_BTN, label=self._icon_("bi bi-box-arrow-up-right", "Open Run"), background="secondary", tooltip="Open the selected runs · one opens here · several open in new tabs")], "table-bar"),
            self._legend_(),
            self._modal_(),
            StorageAPI(id=self.MODE_STORE_ID, data={}),
            *self._hidden_(),
        ]

    @serverside_callback(
        Output(SchedulerBaseAPI.BREADCRUMB_ID, "children"),
        Output(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        Output(SchedulerBaseAPI.FIELDS_ID, "children"),
        Output(SchedulerGridDetailAPI.SUB_CARRIER_ID, "children"),
        Input(RefreshAPI.RELOAD_STORE_ID, "data"),
        State(GlobalAPI.GLOBAL_LOCATION_ID, "pathname"),
    )
    def _populate_(self, token, pathname):
        """
        Fills the page for the task named in the URL.

        Args:
            token: The reload token.
            pathname: The URL path.

        Returns:
            The breadcrumb, the target UIDs, the field list and the runs payload; a `Task not found` list and no runs when the task is gone.

        Raises:
            PreventUpdate: When the URL names no task.
        """
        uid = self.capture(pathname)
        if uid is None: raise PreventUpdate
        task = self._manager_.task(uid)
        if task is None:
            return self._breadcrumb_(uid, None), [uid], self._details_([("Status", "Task not found")]), self._payload_("Runs", self._TASK_RUN_COLUMNS_, [], "/scheduler/run", self.SUB_STATE_STORE_ID).encode()
        pairs = self._pairs_(task, self._FIELDS_, [("Enabled", task.get("Enabled"))])
        runs = [self._run_row_(run) for run in self._manager_.runs(task=uid, limit=50)]
        return self._breadcrumb_(uid, task), [uid], self._details_(pairs), self._payload_("Runs", self._TASK_RUN_COLUMNS_, runs, "/scheduler/run", self.SUB_STATE_STORE_ID).encode()