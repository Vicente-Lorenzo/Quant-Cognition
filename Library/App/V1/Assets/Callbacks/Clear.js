/**
 * Empties a store: the result is always a new empty object, so the callbacks listening to the store fire even when it was
 * already empty, which is how Clean & Reset learns that the store was cleaned.
 */
(function() {
    return {};
})