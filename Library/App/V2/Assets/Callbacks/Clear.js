/**
 * Empties a store: the result is always a new empty object, so the callbacks listening to the store fire even when it was
 * already empty.
 *
 * @returns {Object}
 */
(function() {
    return {};
})