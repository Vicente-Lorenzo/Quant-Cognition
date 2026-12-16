/**
 * Builds the address of the comparison page for the selected rows: the page's base path and the selected ids joined by +.
 *
 * Fewer than two selected rows leave the address as it is.
 *
 * @param {number} clicks The click count of the Compare button, unused.
 * @param {Object} state The table's state, with the base path and the selected ids.
 * @returns {string} The address.
 */
(function(clicks, state) {
    var nu = window.dash_clientside.no_update;
    if (!state || !state.base || !state.selected || state.selected.length < 2) return nu;
    var base = String(state.base).replace(/\/+$/, "");
    return base + "/" + state.selected.join("+");
})