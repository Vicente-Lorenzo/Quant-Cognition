/**
 * Sets the disabled state of three buttons from the selected rows of a table: the edit button (one editable row), the run button
 * (a row that is not a service and not denied) and the delete button (every selected row editable).
 *
 * A row with no Access column counts as editable.
 *
 * @param {Object|null} state The table's state, with the selected rows.
 * @returns {Array} The disabled state of each button.
 */
(function(state) {
    var nu = window.dash_clientside.no_update;
    if (state === null || state === undefined) return [nu, nu, nu];
    var selected = state.rows || [];
    var editable = function(row) { return row.Access === undefined || row.Access === "Edit"; };
    var runnable = function(row) { return row.Kind !== "Service" && row.Access !== "Denied"; };
    var single = selected.length === 1 && editable(selected[0]);
    var every = selected.length > 0 && selected.every(editable);
    return [!single, !selected.some(runnable), !every];
})