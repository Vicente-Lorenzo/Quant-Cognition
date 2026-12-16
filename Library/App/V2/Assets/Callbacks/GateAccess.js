/**
 * Sets the disabled state of four buttons from the selected rows of a table: the first two need exactly one row with Edit access,
 * the third needs every selected row to have it, the fourth needs exactly one selected row.
 *
 * @param {Object|null} state The table's state, with the selected rows.
 * @returns {Array} The disabled state of each button.
 */
(function(state) {
    var nu = window.dash_clientside.no_update;
    if (state === null || state === undefined) return [nu, nu, nu, nu];
    var selected = state.rows || [];
    var editable = function(row) { return row.Access === "Edit"; };
    var single = selected.length === 1 && editable(selected[0]);
    var every = selected.length > 0 && selected.every(editable);
    return [!single, !single, !every, selected.length !== 1];
})