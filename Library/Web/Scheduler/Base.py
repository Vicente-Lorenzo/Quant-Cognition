"""The Scheduler pages' bases: `SchedulerBaseAPI` (rows, interventions, breadcrumbs and DAG helpers), `SchedulerSelectionAPI`, `SchedulerDetailAPI` and `SchedulerGridDetailAPI`.

Everything here reads and changes the Scheduler through `ManagerAPI`; the pages never touch its tables directly, and every change carries the signed-in user, who the manager checks.
"""
import dash

from Library.App.V2 import GlobalAPI, CrumbAPI, BreadcrumbAPI, RefreshAPI, TableAPI, WorkspaceAPI, ComponentID, Output, Input, State, InjectionType, clientside_callback, StorageAPI, NetworkAPI, ControlType
from Library.Auth import AccessAPI
from Library.Web.Core.Managed import ManagedPageAPI
from Library.Utility.Typing import MISSING

class SchedulerBaseAPI(ManagedPageAPI):
    """
    The shared base of the Scheduler pages: column sets, row builders, interventions and the breadcrumb and graph helpers.

    Attributes:
        TARGET_STORE_ID: The store that holds the UIDs a toolbar action applies to.
        BREADCRUMB_ID: The breadcrumb container of a detail page.
        FIELDS_ID: The field list container of a detail page.
    """

    TARGET_STORE_ID: ComponentID | dict = ComponentID()
    BREADCRUMB_ID: ComponentID | dict = ComponentID()
    FIELDS_ID: ComponentID | dict = ComponentID()

    _WORKFLOW_COLUMNS_ = ["Status", "UID", "Name", "Owner", "Run", "Edit", "Access", "Enabled", "Kind", "Waits", "Schedule", "Zone", "After"]
    _TASK_COLUMNS_ = ["Status", "UID", "Name", "Owner", "Run", "Edit", "Access", "Type", "Kind", "Enabled", "Waits", "Tolerates", "Schedule", "WID", "MaxRetry"]
    _MEMBER_COLUMNS_ = ["Status", "UID", "Name", "Type", "Kind", "Enabled"]
    _RUN_COLUMNS_ = ["Status", "UID", "CID", "TID", "Kind", "Retry", "StartedAt", "StoppedAt", "Duration", "ExitCode", "PID", "Auditor"]
    _TASK_RUN_COLUMNS_ = ["Status", "UID", "Kind", "Retry", "StartedAt", "StoppedAt", "Duration", "ExitCode", "PID", "Auditor"]
    _CYCLE_COLUMNS_ = ["Status", "UID", "Kind", "StartedAt", "StoppedAt"]

    @classmethod
    def _payload_(cls, name: str, columns: list, rows: list, base: str = None, outbound: dict = None) -> WorkspaceAPI:
        """
        Builds a grid's workspace.

        Args:
            name: The sheet name.
            columns: The columns.
            rows: The rows.
            base: The route a double click opens a row under, or None.
            outbound: The store that receives the selection, or None.
        """
        return TableAPI.workspace(name, columns, rows, markdown=cls._MARKDOWN_COLUMNS_, base=base, selection=outbound)

    @classmethod
    def _grid_(cls, id: dict, carrier: dict, name: str, columns: list, base: str = None, outbound: dict = None, height: str = MISSING) -> list:
        """
        Builds an empty grid whose rows arrive later through its carrier.

        Args:
            id: The grid id.
            carrier: The id of the element that carries the payload.
            name: The sheet name.
            columns: The columns.
            base: The route a row opens under, or None.
            outbound: The store that receives the selection, or None.
            height: The grid height, or the default.
        """
        return TableAPI.table(id, name, columns, [], markdown=cls._MARKDOWN_COLUMNS_, base=base, carrier=carrier, selection=outbound if outbound else MISSING, height=height).build()

    @staticmethod
    def _verb_(verb: str) -> str:
        """Returns a manager verb in the past tense, for the confirmation message."""
        return {"run": "dispatched", "enable": "enabled", "disable": "disabled", "delete": "deleted", "skip": "skipped", "cancel": "canceled"}[verb]

    def _intervene_(self, entity: str, verb: str, uids, failure, blocked: str):
        """
        Applies a manager intervention to each selected run or task and tells the user how many it reached.

        Args:
            entity: The entity name, for messages.
            verb: The manager method (`skip` or `cancel`, for instance).
            uids: The selection.
            failure: Whether the outcome recorded is Failure rather than Success.
            blocked: The warning to show when none of them could be acted on.

        Returns:
            A new reload token, or no update when nothing was done.
        """
        uids = self._selection_(uids, f"Select a {entity} first")
        if not uids: return dash.no_update
        by, action = self.app.actor(), getattr(self._manager_, verb)
        return self._tally_(uids, lambda uid: action(uid, failure=bool(failure), by=by), f"{entity}(s) {self._verb_(verb)} as {'Failure' if failure else 'Success'}", blocked)

    def _apply_(self, entity: str, verb: str, uids):
        """
        Applies a lifecycle verb (`run`, `enable`, `disable` or `delete`) to each selected entity, collecting the failure of the last one that failed.

        Args:
            entity: `workflow` or `task`.
            verb: The verb.
            uids: The selection.

        Returns:
            A new reload token, or no update when nothing succeeded.
        """
        uids = self._selection_(uids, f"Select a {entity} first")
        if not uids: return dash.no_update
        done, error = [], None
        for uid in uids:
            try:
                getattr(self._manager_, f"{verb}_{entity}")(uid, by=self.app.actor())
                done.append(uid)
            except Exception as reason:
                error = str(reason)
        if error: self.app.notify.error(error, header="Action Failed")
        if not done: return dash.no_update
        detail = f"{entity.capitalize()} '{done[0]}'" if len(done) == 1 else f"{len(done)} {entity}s"
        self.app.notify.success(f"{detail} {self._verb_(verb)}", header="Done")
        return RefreshAPI.token()

    def _guarded_(self, row: dict, entity: dict, principal) -> dict:
        """
        Adds the access columns to a row.

        Args:
            row: The row, updated in place.
            entity: The stored entity.
            principal: The user the access is evaluated for.

        Returns:
            The row with the run and edit roles and the user's own access level.
        """
        row["Run"], row["Edit"] = AccessAPI.label(entity.get("RunRole")), AccessAPI.label(entity.get("EditRole"))
        row["Access"] = self._manager_.access(entity, principal).name
        return row

    def _task_row_(self, task: dict, status, principal=None) -> dict:
        """
        Builds a task grid row.

        Args:
            task: The stored task.
            status: The task's latest run status.
            principal: The user the access is evaluated for.
        """
        row = {column: task.get(column) for column in self._TASK_COLUMNS_}
        row["Status"] = self._led_(status)
        row["Waits"] = task.get("Waits") is not False
        row["Tolerates"] = task.get("Tolerates") is not False
        return self._guarded_(row, task, principal)

    def _run_row_(self, run: dict) -> dict:
        """
        Builds a run grid row; the duration is rounded to centiseconds and the counters shown as text.

        Args:
            run: The stored run.
        """
        row = {}
        for column in self._RUN_COLUMNS_:
            value = run.get(column)
            if column == "Duration" and isinstance(value, (int, float)): value = round(value, 2)
            elif column in ("PID", "ExitCode", "Retry") and value is not None: value = str(value)
            row[column] = value
        row["Status"] = self._led_(run.get("Status"))
        return row

    def _workflow_row_(self, workflow: dict, status=None, principal=None) -> dict:
        """
        Builds a workflow grid row.

        Args:
            workflow: The stored workflow.
            status: The status of its latest cycle.
            principal: The user the access is evaluated for.
        """
        row = {column: workflow.get(column) for column in self._WORKFLOW_COLUMNS_}
        row["Status"] = self._led_(status)
        row["Waits"] = workflow.get("Waits") is not False
        return self._guarded_(row, workflow, principal)

    def _cycle_row_(self, cycle: dict) -> dict:
        """
        Builds a cycle grid row.

        Args:
            cycle: The stored cycle.
        """
        row = {column: cycle.get(column) for column in self._CYCLE_COLUMNS_}
        row["Status"] = self._led_(cycle.get("Status"))
        return row

    def capture(self, pathname: str):
        """
        Reads the UID a detail page was opened for.

        Args:
            pathname: The URL path.

        Returns:
            The first segment below the parent page, or None.
        """
        parts = self.segments(pathname)
        return parts[0] if parts else None

    def _shown_(self, entry, row: dict):
        """
        Reads a field of a stored row for display.

        Args:
            entry: The field.
            row: The stored row.

        Returns:
            The value; the label of the option for a select.
        """
        value = entry.read(row, self)
        if entry.control is not ControlType.Select: return value
        return next((option["label"] for option in entry.choose(self, row) if option["value"] == value), value)

    def _pairs_(self, row: dict, fields, extra: list = None) -> list:
        """
        Builds the label and value pairs of a detail page.

        Args:
            row: The stored row.
            fields: The page's fields; the identity and the fields that are not stored are left out.
            extra: Further pairs placed before the update time.
        """
        pairs = [(entry.label, self._shown_(entry, row)) for entry in fields if not entry.identity and entry.stored]
        return pairs + (extra or []) + [("Updated", self._stamp_(row.get("UpdatedAt")))]

    def _label_(self, row: dict, uid: str) -> str:
        """Returns the row's name, or the UID when it has none."""
        return (row or {}).get("Name") or uid

    def _task_trail_(self, task: dict | None) -> list:
        """
        Builds the breadcrumb trail down to a task.

        Args:
            task: The stored task, or None.

        Returns:
            Workflow, the task's workflow when it has one, and Task.
        """
        workflow = self._manager_.workflow(task["WID"]) if task and task.get("WID") else None
        trail = [CrumbAPI(label="Workflow", href="/scheduler/workflow")]
        if workflow: trail.append(CrumbAPI(label=self._label_(workflow, task["WID"]), href=f"/scheduler/workflow/{task['WID']}"))
        return trail + [CrumbAPI(label="Task", href="/scheduler/task")]

    def _lineage_(self, row: dict | None) -> list:
        """Returns the breadcrumb trail above the entity; a workflow page starts at Workflow."""
        return [CrumbAPI(label="Workflow", href="/scheduler/workflow")]

    def _breadcrumb_(self, uid: str, row: dict | None) -> list:
        """
        Builds a detail page's breadcrumb.

        Args:
            uid: The entity UID.
            row: The stored row, or None when it is gone.
        """
        return BreadcrumbAPI(trail=self._lineage_(row) + [CrumbAPI(label=self._crumb_(uid, row))]).build()

    def _crumb_(self, uid: str, row: dict | None) -> str:
        """Returns the last crumb's text; the UID unless a subclass names the entity."""
        return uid

    @staticmethod
    def _empty_figure_(text: str):
        """Returns a blank graph that shows a message."""
        return NetworkAPI.blank(text)

    def _nodes_(self, members: list, latest: dict) -> list:
        """
        Builds the graph nodes of a workflow's tasks, colored by their latest run status.

        Args:
            members: The tasks.
            latest: The latest run status by task UID.
        """
        return [{"uid": task["UID"], "label": task["Name"] or task["UID"], "color": self._STATUS_COLOR_.get(latest.get(task["UID"]))} for task in members]

    def _edges_(self, wid: str) -> list:
        """Returns the `(predecessor, successor)` dependencies of a workflow."""
        return [(row["Predecessor"], row["Successor"]) for row in self._manager_.dependencies(wid)]

    def _sequenced_(self, members: list, latest: dict, edges: list) -> list:
        """
        Orders tasks as the graph lays them out, so the grid and the graph agree.

        Args:
            members: The tasks.
            latest: The latest run status by task UID.
            edges: The dependencies.
        """
        order = NetworkAPI.order(self._nodes_(members, latest), edges)
        rank = {uid: index for index, uid in enumerate(order)}
        return sorted(members, key=lambda task: rank.get(task["UID"], len(rank)))

    @staticmethod
    def _figure_(nodes: list, edges: list, graph):
        """
        Renders a workflow's graph.

        Args:
            nodes: The graph nodes.
            edges: The dependencies.
            graph: The graph built from them, or None.
        """
        return NetworkAPI.render(nodes, edges, placeholder="Workflow has no tasks", graph=graph)

    @staticmethod
    def _height_(widest: int = 0) -> dict:
        """
        Sizes a graph by its widest layer.

        Args:
            widest: The number of nodes in the widest layer.

        Returns:
            The style, at least 200 px high.
        """
        return {"height": f"{max(200, 80 + widest * 78)}px"}

    def _canvas_(self, nodes: list, edges: list, graph) -> dict:
        """
        Sizes a graph's canvas for its nodes and edges.

        Args:
            nodes: The graph nodes.
            edges: The dependencies.
            graph: The graph built from them, or None.
        """
        return self._height_(NetworkAPI.span(nodes, edges, graph=graph))

class SchedulerSelectionAPI:
    """The grid pages' selection: a row opens its detail page, and the selected UIDs flow into the target store."""

    def _detail_base_(self):
        """Returns the route a selected row opens under: the page's own."""
        return self.anchor

    @clientside_callback(
        Output(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        Input(TableAPI.STATE_STORE_ID, "data"),
    )
    def _target_sync_(self):
        """Copies the grid's selection into the target store the toolbar actions read (`Callbacks/Select.js`)."""
        return self.app.asset("Callbacks/Select.js", url=False)

class SchedulerDetailAPI(SchedulerBaseAPI, RefreshAPI):
    """The base of a detail page: a breadcrumb, a field list and a polling refresh."""

    def _detail_ids_(self) -> None:
        """Registers the refresh, breadcrumb and fields ids."""
        self._refresh_ids_()
        self.BREADCRUMB_ID = self.register(type="div", name="breadcrumb")
        self.FIELDS_ID = self.register(type="div", name="fields")

    def _hidden_(self) -> list:
        """Returns the hidden target store and the polling elements."""
        return [StorageAPI(id=self.TARGET_STORE_ID, data=None), *self._polling_()]

class SchedulerGridDetailAPI(SchedulerDetailAPI):
    """
    A detail page that also lists related rows (the runs of a task, the tasks and cycles of a workflow) in a sub-grid.

    Attributes:
        SUB_TABLE_ID: The sub-grid.
        SUB_CARRIER_ID: The element that carries the sub-grid's payload.
        SUB_STATE_STORE_ID: The store that receives the sub-grid's selection.
        SUB_OPEN_BTN: The button that opens the selected sub-rows.
    """

    SUB_TABLE_ID: ComponentID | dict = ComponentID()
    SUB_CARRIER_ID: ComponentID | dict = ComponentID()
    SUB_STATE_STORE_ID: ComponentID | dict = ComponentID()
    SUB_OPEN_BTN: ComponentID | dict = ComponentID()

    def _grid_ids_(self, rows: str, row: str) -> None:
        """
        Registers the sub-grid's ids.

        Args:
            rows: The plural noun naming the sub-grid.
            row: The singular noun naming its open button.
        """
        self.SUB_TABLE_ID = self.register(type="grid", name=rows)
        self.SUB_CARRIER_ID = self.register(type="script", name=f"{rows}-payload")
        self.SUB_STATE_STORE_ID = self.register(type="store", name=f"{rows}-state")
        self.SUB_OPEN_BTN = self.register(type="button", name=f"{row}-open")

    @clientside_callback(
        Output(GlobalAPI.GLOBAL_LOCATION_ID, "pathname"),
        Input(SUB_OPEN_BTN, "n_clicks"),
        State(SUB_STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _subopen_(self):
        """Opens the selected sub-rows in the browser (`Callbacks/Open.js`)."""
        return self.app.asset("Callbacks/Open.js", url=False)