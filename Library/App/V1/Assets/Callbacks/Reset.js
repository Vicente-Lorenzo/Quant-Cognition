/**
 * Fires every trigger store it is given by stepping its index and counter, as TriggerAPI.trigger() does in Python.
 *
 * Clean & Reset runs it on the three clean triggers, which empties the memory, session and local stores.
 */
(function(...states) {
    return states.map(state => {
        let t = Object.assign({}, state || {});
        t.index = (t.index || 0) + 1;
        t.counter = (t.counter || 0) + 1;
        return t;
    });
})