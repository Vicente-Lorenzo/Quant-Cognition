/**
 * Disables a button while no selected row can be run: a service or a denied row cannot.
 *
 * @param {Object|null} state The table's state, with the selected rows.
 * @returns {boolean} The disabled state.
 */
(function(state) {
    if (state === null || state === undefined) return window.dash_clientside.no_update;
    return !(state.rows || []).some(function(row) { return row.Kind !== "Service" && row.Access !== "Denied"; });
})