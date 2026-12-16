/**
 * Writes each store's data as indented JSON text; a missing store becomes an empty object.
 *
 * @param {...*} states The data of each store.
 * @returns {Array} One JSON text per store.
 */
(function(...states) {
    return states.map(function(state) {
        return JSON.stringify(state === null || state === undefined ? {} : state, null, 2);
    });
})