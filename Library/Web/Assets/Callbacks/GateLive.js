/**
 * Disables a button while no row of a table is live: a live status is Waiting, Initializing, Running, Terminating or Retrying.
 *
 * @param {Object|null} state The table's state, with its rows.
 * @returns {boolean} The disabled state.
 */
(function(state) {
    if (state === null || state === undefined) return window.dash_clientside.no_update;
    var rows = state.rows || [];
    return !rows.some(function(row) { return /Waiting|Initializing|Running|Terminating|Retrying/.test(String(row.Status || "")); });
})