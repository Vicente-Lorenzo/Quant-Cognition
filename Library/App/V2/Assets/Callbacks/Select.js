/**
 * Returns the selected ids of a table's state, or an empty list when there is no state.
 *
 * @param {Object|null} state The table's state.
 * @returns {Array}
 */
(function(state) {
    if (!state) return [];
    return state.selected || [];
})