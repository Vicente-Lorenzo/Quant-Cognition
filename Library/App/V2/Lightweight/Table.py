"""
A table page of the V2 app: `TableAPI`, a refreshing page that shows rows in a Lightweight grid, with open, insert and delete buttons and optional cell editing.

A subclass supplies `_columns_` and `_rows_`, and for an editable table `_write_`, `_append_` and `_remove_`.
"""
import dash
from dash.exceptions import PreventUpdate

from Library.App.V2.Core.Callback import ComponentID, Output, Input, State, InjectionType, serverside_callback, clientside_callback
from Library.App.V2.Core.Identity import GlobalAPI
from Library.App.V2.Component.Component import ButtonAPI
from Library.Statistic.Workspace import SheetAPI, WorkspaceAPI
from Library.App.V2.Lightweight.Lightweight import LightweightTableAPI
from Library.App.V2.Page.Page import PageAPI, RefreshAPI
from Library.Utility.Typing import MISSING

class TableAPI(RefreshAPI, PageAPI):
    """
    A page that shows one table and reloads it when the data changes.

    A subclass sets these class attributes: `_ROW_KEY_`, the column that identifies a row; `_SHEET_`, the sheet and fallback title;
    `_EDITABLE_`, whether cells can be edited; `_EXTENDABLE_`, whether editable tables allow insert and delete;
    `_NAVIGABLE_`, whether rows open their detail page; and `_FILL_`, whether the grid fills the page.
    """

    TABLE_ID: ComponentID | dict = ComponentID()
    CARRIER_ID: ComponentID | dict = ComponentID()
    STATE_STORE_ID: ComponentID | dict = ComponentID()
    EDIT_STORE_ID: ComponentID | dict = ComponentID()
    ROW_INSERT_BTN: ComponentID | dict = ComponentID()
    ROW_DELETE_BTN: ComponentID | dict = ComponentID()
    OPEN_BTN: ComponentID | dict = ComponentID()

    _ROW_KEY_ = "UID"
    _SHEET_ = "Rows"
    _EDITABLE_ = False
    _EXTENDABLE_ = True
    _NAVIGABLE_ = True
    _FILL_ = True

    def ids(self) -> None:
        """Registers the grid, the payload carrier, the state and edit stores, the buttons and the refresh ids."""
        self.TABLE_ID = self.register(type="grid", name="grid")
        self.CARRIER_ID = self.register(type="script", name="payload")
        self._refresh_ids_()
        self.STATE_STORE_ID = self.register(type="store", name="state")
        self.EDIT_STORE_ID = self.register(type="store", name="edit")
        self.ROW_INSERT_BTN = self.register(type="button", name="row-insert")
        self.ROW_DELETE_BTN = self.register(type="button", name="row-delete")
        self.OPEN_BTN = self.register(type="button", name="open")

    @staticmethod
    def sheet(name: str, columns: list, rows: list, key: str = "UID", markdown=(), editable=()) -> SheetAPI:
        """
        Builds a sheet of the workspace.

        Args:
            name: The sheet name.
            columns: The column names.
            rows: The rows.
            key: The column that identifies a row.
            markdown: The columns whose cells are Markdown.
            editable: The columns whose cells can be edited.
        """
        return SheetAPI.frame(name, columns, rows, key, markdown=markdown, editable=editable)

    @staticmethod
    def selected(state) -> list:
        """
        Reads the selected row keys out of a table state.

        Args:
            state: The state store's data: a dict with `selected`, a single key or a list of keys.
        """
        if isinstance(state, dict): return list(state.get("selected") or [])
        if isinstance(state, str): return [state]
        return list(state or [])

    @classmethod
    def workspace(cls, name: str, columns: list, rows: list, *, key: str = "UID", markdown=(), base: str = None,
                  selection: dict = None, edition: dict = None, title: str = MISSING, editable=()) -> WorkspaceAPI:
        """
        Builds a workspace of one sheet.

        Args:
            name: The sheet name.
            columns: The column names.
            rows: The rows.
            key: The column that identifies a row.
            markdown: The columns whose cells are Markdown.
            base: The path a row opens below; rows do not navigate when not given.
            selection: The id of the store the selection is written to.
            edition: The id of the store the edits are written to.
            title: The workspace title; the sheet name when not given.
            editable: The columns whose cells can be edited.
        """
        return WorkspaceAPI(
            title=title or name,
            sheets=[cls.sheet(name, columns, rows, key, markdown=markdown, editable=editable)],
            outbound=selection,
            edition=edition,
            navigation={"base": base, "key": key} if base else None
        )

    @classmethod
    def table(cls, id: dict, name: str, columns: list, rows: list, *, key: str = "UID", markdown=(), base: str = None,
              carrier=MISSING, selection=MISSING, height: str = MISSING, **over) -> LightweightTableAPI:
        """
        Builds a table host around a one-sheet workspace.

        Args:
            id: The id of the host.
            name: The sheet name, which also names the workspace.
            columns: The column names.
            rows: The rows.
            key: The column that identifies a row.
            markdown: The columns whose cells are Markdown.
            base: The path a row opens below; rows do not navigate when not given.
            carrier: The id of the payload element.
            selection: The id of the store the selection is written to.
            height: A CSS maximum height, or `fill`.
            **over: Further fields of the host.
        """
        payload = cls.workspace(name, columns, rows, key=key, markdown=markdown, base=base, selection=None if selection is MISSING else selection)
        return LightweightTableAPI(id=id, carrier=carrier, selection=selection, workspace=name.lower(), payload=payload, height=height, **over)

    def _columns_(self) -> list:
        """Returns the column names; the subclass overrides it."""
        return []

    def _markdown_columns_(self) -> set:
        """Returns the columns whose cells are Markdown."""
        return set()

    def _rows_(self) -> list:
        """Returns the rows, as dicts by column."""
        return []

    def _detail_base_(self):
        """Returns the path a row opens below, or None."""
        return None

    def _actions_(self) -> list:
        """Returns extra toolbar buttons."""
        return []

    def _preface_(self) -> list:
        """Returns components shown between the toolbar and the grid."""
        return []

    def _extras_(self) -> list:
        """Returns components shown after the grid."""
        return []

    def _editable_columns_(self) -> set:
        """Returns the columns that can be edited: all but the row key when the table is editable."""
        return set(self._columns_()) - {self._ROW_KEY_} if self._EDITABLE_ else set()

    def _write_(self, key, column: str, value) -> None:
        """
        Stores a cell edit.

        Args:
            key: The row key.
            column: The column.
            value: The new value.

        Raises:
            NotImplementedError: On the base class; an editable table overrides it.
        """
        raise NotImplementedError

    def _append_(self) -> None:
        """
        Inserts a new row.

        Raises:
            NotImplementedError: On the base class; an extendable table overrides it.
        """
        raise NotImplementedError

    def _remove_(self, keys: list) -> None:
        """
        Deletes rows.

        Args:
            keys: The keys of the rows.

        Raises:
            NotImplementedError: On the base class; an extendable table overrides it.
        """
        raise NotImplementedError

    def _workspace_(self, columns: list = MISSING, rows: list = MISSING) -> WorkspaceAPI:
        """
        Builds the table's workspace.

        Args:
            columns: The columns; `_columns_()` when not given.
            rows: The rows; `_rows_()` when not given.
        """
        columns = self._columns_() if columns is MISSING else columns
        rows = self._rows_() if rows is MISSING else rows
        base = self._detail_base_() if self._NAVIGABLE_ else None
        return self.workspace(
            self._SHEET_,
            columns,
            rows,
            key=self._ROW_KEY_,
            markdown=self._markdown_columns_(),
            base=base,
            selection=self.STATE_STORE_ID,
            edition=self.EDIT_STORE_ID if self._EDITABLE_ else None,
            title=self.button or self._SHEET_,
            editable=self._editable_columns_()
        )

    def _insert_button_(self) -> ButtonAPI:
        """Builds the button that inserts a row."""
        return ButtonAPI(id=self.ROW_INSERT_BTN, label=self._icon_("bi bi-plus-lg", "Insert", tint="primary"), background="secondary", tooltip="Insert a new row")

    def _delete_button_(self) -> ButtonAPI:
        """Builds the button that deletes the selected rows."""
        return ButtonAPI(id=self.ROW_DELETE_BTN, label=self._icon_("bi bi-trash3", "Delete", tint="danger"), background="secondary", tooltip="Delete the selected rows")

    def _open_button_(self) -> ButtonAPI:
        """Builds the button that opens the selected rows."""
        return ButtonAPI(id=self.OPEN_BTN, label=self._icon_("bi bi-box-arrow-up-right", "Open"), background="secondary", tooltip="Open the selected rows · one opens here · several open in new tabs")

    def content(self) -> list:
        """Builds the toolbar and the grid, and the polling stores unless the table is editable."""
        buttons = [self._refresh_button_()]
        if self._NAVIGABLE_: buttons.append(self._open_button_())
        if self._EDITABLE_ and self._EXTENDABLE_: buttons += [self._insert_button_(), self._delete_button_()]
        grid = LightweightTableAPI(
            id=self.TABLE_ID,
            carrier=self.CARRIER_ID,
            selection=self.STATE_STORE_ID,
            edition=self.EDIT_STORE_ID if self._EDITABLE_ else MISSING,
            workspace=self.endpoint,
            # The grid is drawn empty and filled by `_reload_` on entry, so building the page reads no data
            payload=self._workspace_(rows=[]),
            stylename="lightweight-fill" if self._FILL_ else MISSING,
            height=MISSING if self._FILL_ else "60vh"
        )
        elements = [
            self.toolbar(buttons + self._actions_(), "table-toolbar"),
            *self._preface_(),
            *grid.build(),
            # Only a read-only table polls for changes
            *self._polling_(poll=not self._EDITABLE_),
        ]
        elements.extend(self._extras_())
        return elements

    @serverside_callback(
        Output(CARRIER_ID, "children"),
        Input(RefreshAPI.RELOAD_STORE_ID, "data"),
    )
    def _reload_(self, token):
        """
        Sends the reloaded rows to the grid.

        Args:
            token: The reload token.

        Raises:
            PreventUpdate: There is no token yet.
        """
        if token is None: raise PreventUpdate
        return self._workspace_().encode()

    @clientside_callback(
        Output(OPEN_BTN, "disabled"),
        Input(STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_open_(self):
        """Returns the script that enables the open button while rows are selected."""
        return self.app.asset("Callbacks/GateAny.js", url=False)

    @clientside_callback(
        Output(ROW_DELETE_BTN, "disabled"),
        Input(STATE_STORE_ID, "data"),
        on_init=InjectionType.Hidden,
    )
    def _gate_delete_(self):
        """Returns the script that enables the delete button while rows are selected."""
        return self.app.asset("Callbacks/GateAny.js", url=False)

    @clientside_callback(
        Output(GlobalAPI.GLOBAL_LOCATION_ID, "pathname"),
        Input(OPEN_BTN, "n_clicks"),
        State(STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _open_(self):
        """Returns the script that opens the selected rows."""
        return self.app.asset("Callbacks/Open.js", url=False)

    @serverside_callback(
        Output(RefreshAPI.FINGERPRINT_STORE_ID, "data"),
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(EDIT_STORE_ID, "data"),
    )
    def _edit_(self, edit):
        """
        Stores a cell edit and reports it.

        Args:
            edit: The edit the grid reported: row `uid`, `column` and `value`.

        Returns:
            The new fingerprint, or a reload token when the write failed so the grid takes the stored value back.

        Raises:
            PreventUpdate: The table is not editable or the edit has no row.
        """
        if not self._EDITABLE_ or not edit or edit.get("uid") is None: raise PreventUpdate
        if not self._trial_(lambda: self._write_(edit["uid"], edit["column"], edit["value"]), "Update Failed"): return dash.no_update, self.token()
        self.app.notify.success(f"Updated {edit['column']}", header="Saved")
        return self._fingerprint_() or dash.no_update, dash.no_update

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(ROW_INSERT_BTN, "n_clicks"),
        on_click=InjectionType.Hidden,
    )
    def _insert_(self, clicks):
        """
        Inserts a row and reloads.

        Args:
            clicks: The clicks on the insert button.
        """
        if not self._trial_(self._append_, "Insert Failed"): return dash.no_update
        self.app.notify.success("Row inserted", header="Saved")
        return self.token()

    @serverside_callback(
        Output(RefreshAPI.RELOAD_STORE_ID, "data"),
        Input(ROW_DELETE_BTN, "n_clicks"),
        State(STATE_STORE_ID, "data"),
        on_click=InjectionType.Hidden,
    )
    def _delete_(self, clicks, state):
        """
        Deletes the selected rows and reloads.

        Args:
            clicks: The clicks on the delete button.
            state: The table state, whose selection names the rows.
        """
        keys = self._selection_(state, "Select rows to delete")
        if not keys or not self._trial_(lambda: self._remove_(keys), "Delete Failed"): return dash.no_update
        self.app.notify.success(f"Deleted {len(keys)} row(s)", header="Done")
        return self.token()