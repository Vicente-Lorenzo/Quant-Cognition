/**
 * Disables a button while no row is selected.
 *
 * @param {Object|null} state The table's state, with the selected ids.
 * @returns {boolean} The disabled state.
 */
(function(state) {
    if (state === null || state === undefined) return window.dash_clientside.no_update;
    return !(state.selected && state.selected.length);
})