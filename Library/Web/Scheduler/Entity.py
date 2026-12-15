"""The shared base of the workflow and task pages: `SchedulerEntityAPI` carries the lifecycle buttons, the insert and edit dialog and the Run, Enable, Disable and Delete callbacks.

`SchedulerEntityPageAPI` adds the grid page's selection gates. A subclass supplies the entity name and its `FieldAPI` tuple.
"""
import dash
from dash import html
from dash.exceptions import PreventUpdate

from Library.App.V2 import FieldAPI, RefreshAPI, TableAPI, ComponentID, Output, Input, State, InjectionType, serverside_callback, clientside_callback, modal_callbacks, ButtonAPI, ModalAPI, ChoiceAPI, SegmentAPI, StorageAPI
from Library.Auth import AccessLevel, AccessAPI
from Library.Web.Scheduler.Base import SchedulerBaseAPI, SchedulerSelectionAPI

class SchedulerEntityAPI(SegmentAPI, SchedulerBaseAPI):
    """
    What a workflow or a task page needs to create, edit, run, enable and delete its entity.

    Attributes:
        _entity_: The entity name, `workflow` or `task`.
        _FIELDS_: The fields of the dialog.
        _FIELD_: The fields by name.
    """

    _CHOICES_ = (
        ChoiceAPI(value="Enabled", label="Enabled", icon="bi bi-check-circle", state="Yes", tooltip="Let the daemon schedule the selected rows"),
        ChoiceAPI(value="Disabled", label="Disabled", icon="bi bi-x-circle", state="No", tooltip="Hold the selected rows back · the daemon skips them"),
    )

    _THRESHOLDS_ = [{"label": AccessAPI.label(None), "value": ""}] + FieldAPI.choices(AccessAPI.roles())

    _entity_ = ""
    _FIELDS_: tuple = ()
    _FIELD_: dict = {}

    F_SCHEDULE: ComponentID | dict = ComponentID()
    F_CRON: ComponentID | dict = ComponentID()
    MODE_STORE_ID: ComponentID | dict = ComponentID()
    MODAL_ID: ComponentID | dict = ComponentID()
    MODAL_TITLE_ID: ComponentID | dict = ComponentID()
    INSERT_BTN: ComponentID | dict = ComponentID()
    EDIT_BTN: ComponentID | dict = ComponentID()
    RUN_BTN: ComponentID | dict = ComponentID()
    ENABLED_SEGMENT: ComponentID | dict = ComponentID()
    DISABLED_SEGMENT: ComponentID | dict = ComponentID()
    DELETE_BTN: ComponentID | dict = ComponentID()
    DISCARD_BTN: ComponentID | dict = ComponentID()
    SAVE_BTN: ComponentID | dict = ComponentID()
    F_UNSCHEDULE: ComponentID | dict = ComponentID()

    def _entity_ids_(self) -> None:
        """Registers the target and mode stores, the dialog, the lifecycle buttons and the cron link."""
        self.TARGET_STORE_ID = self.register(type="store", name="target")
        self.MODE_STORE_ID = self.register(type="store", name="mode")
        self.MODAL_ID = self.register(type="modal", name=self._entity_)
        self.MODAL_TITLE_ID = self.register(type="text", name=f"{self._entity_}-title")
        self.INSERT_BTN = self.register(type="button", name="insert")
        self.EDIT_BTN = self.register(type="button", name="edit")
        self.RUN_BTN = self.register(type="button", name="run")
        self._segment_ids_()
        self.DELETE_BTN = self.register(type="button", name="delete")
        self.DISCARD_BTN = self.register(type="button", name="discard")
        self.SAVE_BTN = self.register(type="button", name="save")
        self.F_UNSCHEDULE = self.register(type="button", name="unschedule")
        self.F_CRON = self.register(type="link", name="cron")

    def _lifecycle_buttons_(self, insert: bool = True) -> list:
        """
        Builds the lifecycle toolbar: Insert, Edit, Run, the enable segment and Delete.

        Args:
            insert: Whether to include Insert; a detail page does not.
        """
        entity = self._entity_
        buttons = []
        if insert: buttons.append(ButtonAPI(id=self.INSERT_BTN, label=self._icon_("bi bi-plus-lg", "Insert", tint="primary"), background="secondary", tooltip=f"Create a new {entity}"))
        buttons.append(ButtonAPI(id=self.EDIT_BTN, label=self._icon_("bi bi-pencil", "Edit"), background="secondary", tooltip=f"Edit the selected {entity}"))
        buttons.append(ButtonAPI(id=self.RUN_BTN, label=self._icon_("bi bi-play-fill", "Run", tint="success"), background="secondary", tooltip=f"Run the selected {entity} now"))
        buttons.append(self._segment_())
        buttons.append(ButtonAPI(id=self.DELETE_BTN, label=self._icon_("bi bi-trash3", "Delete", tint="danger"), background="secondary", tooltip=f"Delete the selected {entity} permanently"))
        return buttons

    @classmethod
    def _outputs_(cls, fields) -> list:
        """
        Lists the outputs that open the dialog: its state, title, every field value, the identity field's disabled flag and the options of the dynamic fields.

        Args:
            fields: The entity's fields.
        """
        identity = next(entry for entry in fields if entry.identity)
        return [Output(SchedulerEntityAPI.MODAL_ID, "is_open"), Output(SchedulerEntityAPI.MODE_STORE_ID, "data"),
                Output(SchedulerEntityAPI.MODAL_TITLE_ID, "children"), *[Output(entry.id, "value") for entry in fields],
                Output(identity.id, "disabled"), *[Output(entry.id, "options") for entry in fields if entry.dynamic]]

    @classmethod
    def _states_(cls, fields) -> list:
        """
        Lists the dialog's field values as callback states.

        Args:
            fields: The entity's fields.
        """
        return [State(entry.id, "value") for entry in fields]

    def _field_ids_(self) -> None:
        """Registers one id per field of the dialog."""
        for entry in self._FIELDS_: setattr(self, entry.attribute, self.register(type="field", name=entry.name))

    def _crumb_(self, uid: str, row: dict | None) -> str:
        """Returns the last crumb's text: the entity's name, or its UID."""
        return self._label_(row, uid)

    def _modal_(self) -> ModalAPI:
        """Returns the insert and edit dialog."""
        entity = self._entity_.capitalize()
        return ModalAPI(
            id=self.MODAL_ID,
            size="lg",
            centered=True,
            scrollable=True,
            open=False,
            header=[html.Span(f"Insert {entity}", id=self.MODAL_TITLE_ID, className="modal-title")],
            body=self._form_(self._FIELDS_),
            footer=self._footer_()
        )

    def _blank_(self) -> tuple:
        """Returns the values that open the dialog empty, in create mode, with the identity field editable."""
        return (True, {"mode": "create", "uid": None}, f"Insert {self._entity_.capitalize()}",
                *[entry.initial(self) for entry in self._FIELDS_], False, *[entry.choose(self) for entry in self._FIELDS_ if entry.dynamic])

    def _prefill_(self, target) -> tuple:
        """
        Returns the values that open the dialog on the selected entity, in update mode, with the identity field locked.

        Args:
            target: The selected UIDs.

        Returns:
            The dialog values; no update, after a warning, unless exactly one stored entity is selected.
        """
        uid = target[0] if target and len(target) == 1 else None
        row = self._fetch_(uid) if uid else None
        if row is None:
            self.app.notify.warning(f"Select a single {self._entity_} to edit", header="Selection")
            return (dash.no_update,) * (len(self._FIELDS_) + 4 + sum(entry.dynamic for entry in self._FIELDS_))
        return (True, {"mode": "update", "uid": row.get("UID")}, f"Edit {self._entity_.capitalize()}",
                *[entry.read(row, self) for entry in self._FIELDS_], True, *[entry.choose(self, row) for entry in self._FIELDS_ if entry.dynamic])

    def _submit_(self, mode, values) -> tuple:
        """
        Creates or updates the entity from the dialog's values.

        Args:
            mode: The store that says whether the dialog creates or updates, and which entity.
            values: The field values, in field order.

        Returns:
            Whether the dialog stays open and a new reload token; no update after a notification for a missing field, a missing UID or a refusal.
        """
        entity = self._entity_.capitalize()
        requirement = FieldAPI.requirement(self._FIELDS_, values)
        if requirement:
            self.app.notify.error(requirement, header=f"Invalid {entity}")
            return dash.no_update, dash.no_update
        identity = next(value for entry, value in zip(self._FIELDS_, values) if entry.identity)
        update = bool(mode and mode.get("mode") == "update")
        if not update and not identity:
            self.app.notify.error("UID is required", header=f"Invalid {entity}")
            return dash.no_update, dash.no_update
        def save():
            """Writes the entity through the manager, as the signed-in user."""
            fields = FieldAPI.payload(self._FIELDS_, values)
            if update: getattr(self._manager_, f"update_{self._entity_}")(mode["uid"], by=self.app.actor(), **fields)
            else: getattr(self._manager_, f"create_{self._entity_}")(UID=identity, Enabled=True, by=self.app.actor(), **fields)
        if not self._trial_(save, "Save Failed"): return dash.no_update, dash.no_update
        self.app.notify.success(f"{entity} '{mode['uid'] if update else identity}' {'updated' if update else 'created'}", header="Saved")
        return False, RefreshAPI.token()

    def _cron_(self, link: dict) -> html.Div:
        """
        Builds the helper under the cron field: a link to validate the expression and a button to clear it.

        Args:
            link: The id of the link, whose address follows the field's value.
        """
        return html.Div([
            html.A([html.I(className="bi bi-box-arrow-up-right"), html.Span("Validate on crontab.guru")], id=link, href="https://crontab.guru/", target="_blank", className="scheduler-cron"),
            *ButtonAPI(id=self.F_UNSCHEDULE, size="sm", label=self._icon_("bi bi-eraser", "Clear"), background="secondary", tooltip="Remove the schedule · no cron means on-demand only").build(),
        ], className="scheduler-cron-actions")

    def _footer_(self) -> list:
        """Returns the dialog's Cancel and Apply buttons."""
        return [
            *ButtonAPI(id=self.DISCARD_BTN, label=self._icon_("bi bi-x-lg", "Cancel", tint="danger"), background="secondary", tooltip="Close without saving changes").build(),
            *ButtonAPI(id=self.SAVE_BTN, label=self._icon_("bi bi-check-lg", "Apply", tint="success"), background="secondary", tooltip=f"Save the {self._entity_}").build(),
        ]

    (_discard_,) = modal_callbacks(MODAL_ID, closer=DISCARD_BTN)

    @clientside_callback(
        Output(F_SCHEDULE, "value"),
        Input(F_UNSCHEDULE, "n_clicks"),
        on_click=InjectionType.Hidden,
    )
    def _unschedule_(self):
        """Clears the schedule field (`Callbacks/Blank.js`)."""
        return self.app.asset("Callbacks/Blank.js", url=False)

    @clientside_callback(
        Output(F_CRON, "href"),
        Input(F_SCHEDULE, "value"),
    )
    def _cron_link_(self):
        """Points the validation link at the expression typed in the schedule field (`Callbacks/Cron.js`)."""
        return self.app.asset("Callbacks/Cron.js", url=False)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(RUN_BTN, "n_clicks"),
        State(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _run_(self, clicks, target):
        """
        Runs the selected entities now.

        Args:
            clicks: The click count, unused.
            target: The selected UIDs.
        """
        return self._apply_(self._entity_, "run", target)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(ENABLED_SEGMENT, "n_clicks"),
        Input(DISABLED_SEGMENT, "n_clicks"),
        State(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _toggle_(self, enabled, disabled, target):
        """
        Enables or disables the selected entities, as the clicked segment says.

        Args:
            enabled: The Enabled click count, unused.
            disabled: The Disabled click count, unused.
            target: The selected UIDs.

        Raises:
            PreventUpdate: When the trigger is not one of the two segments.
        """
        choice = self._segment_choice_(dash.ctx.triggered_id)
        if choice is None: raise PreventUpdate
        return self._apply_(self._entity_, "enable" if choice == "Enabled" else "disable", target)

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(DELETE_BTN, "n_clicks"),
        State(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _delete_(self, clicks, target):
        """
        Deletes the selected entities.

        Args:
            clicks: The click count, unused.
            target: The selected UIDs.
        """
        return self._apply_(self._entity_, "delete", target)

    @staticmethod
    def entity_callbacks(fields: tuple) -> tuple:
        """
        Builds the three dialog callbacks for a set of fields: open empty, open on the selection and save.

        Args:
            fields: The entity's fields; they shape the callback's outputs and states, which must exist when the class body runs.

        Returns:
            The `new`, `edit` and `save` callbacks, to be bound in the class body.
        """
        @serverside_callback(
            *SchedulerEntityAPI._outputs_(fields),
            Input(SchedulerEntityAPI.INSERT_BTN, "n_clicks"),
            on_click=InjectionType.Hidden,
        )
        def _new_(self, clicks):
            """
            Opens the dialog empty.

            Args:
                clicks: The click count, unused.
            """
            return self._blank_()
        @serverside_callback(
            *SchedulerEntityAPI._outputs_(fields),
            Input(SchedulerEntityAPI.EDIT_BTN, "n_clicks"),
            State(SchedulerBaseAPI.TARGET_STORE_ID, "data"),
            on_click=InjectionType.Hidden,
        )
        def _edit_(self, clicks, target):
            """
            Opens the dialog on the selected entity.

            Args:
                clicks: The click count, unused.
                target: The selected UIDs.
            """
            return self._prefill_(target)
        @serverside_callback(
            Output(SchedulerEntityAPI.MODAL_ID, "is_open"),
            Output(RefreshAPI.RELOAD_STORE_ID, "data"),
            Input(SchedulerEntityAPI.SAVE_BTN, "n_clicks"),
            State(SchedulerEntityAPI.MODE_STORE_ID, "data"),
            *SchedulerEntityAPI._states_(fields),
            on_click=InjectionType.Hidden,
        )
        def _save_(self, clicks, mode, *values):
            """
            Saves the dialog.

            Args:
                clicks: The click count, unused.
                mode: The create or update mode.
                *values: The field values.
            """
            return self._submit_(mode, values)
        return _new_, _edit_, _save_

class SchedulerEntityPageAPI(SchedulerSelectionAPI):
    """
    The grid page of a scheduler entity: the toolbar buttons and the enable segment follow the grid's selection.

    The gates live here rather than on SchedulerEntityAPI because they read the grid's selection store, which only the
    grid page has; on a detail page they would bind to a component that never exists.
    """

    @clientside_callback(
        Output(SchedulerEntityAPI.EDIT_BTN, "disabled"),
        Output(SchedulerEntityAPI.RUN_BTN, "disabled"),
        Output(SchedulerEntityAPI.DELETE_BTN, "disabled"),
        Input(TableAPI.STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_(self):
        """Enables Edit, Run and Delete only for a selection the user may act on (`Callbacks/Gate.js`)."""
        return self.app.asset("Callbacks/Gate.js", url=False)

    @serverside_callback(
        Output(SchedulerEntityAPI.ENABLED_SEGMENT, "disabled"),
        Output(SchedulerEntityAPI.DISABLED_SEGMENT, "disabled"),
        Output(SchedulerEntityAPI.ENABLED_SEGMENT, "active"),
        Output(SchedulerEntityAPI.DISABLED_SEGMENT, "active"),
        Input(TableAPI.STATE_STORE_ID, "data"),
    )
    def _gate_segment_(self, state):
        """
        Mirrors the selection's Enabled state on the segment, disabled when any selected row is not editable.

        Args:
            state: The grid's selection store.

        Returns:
            The two segments' disabled flags, then their active flags.
        """
        disabled, active = self._segment_state_(state, "Enabled")
        if any(row.get("Access", AccessLevel.Edit.name) != AccessLevel.Edit.name for row in (state or {}).get("rows") or []): disabled = [True for _ in disabled]
        return (*disabled, *active)

    def _extras_(self) -> list:
        """Returns the status legend, the dialog and the stores of the selection."""
        return [self._legend_(), self._modal_(), StorageAPI(id=self.MODE_STORE_ID, data={}), StorageAPI(id=self.TARGET_STORE_ID, data=None)]