/**
 * Sets the disabled state of three buttons from the selected runs: the first two need a run waiting for approval (Approving or
 * Reviewing), the third needs a live run (Waiting, Initializing, Running, Terminating or Retrying).
 *
 * @param {Object|null} state The table's state, with the selected rows.
 * @returns {Array} The disabled state of each button.
 */
(function(state) {
    var nu = window.dash_clientside.no_update;
    if (state === null || state === undefined) return [nu, nu, nu];
    var selected = state.rows || [];
    var status = function(row) { return String(row.Status || ""); };
    var gated = selected.some(function(row) { return /Approving|Reviewing/.test(status(row)); });
    var live = selected.some(function(row) { return /Waiting|Initializing|Running|Terminating|Retrying/.test(status(row)); });
    return [!gated, !gated, !live];
})