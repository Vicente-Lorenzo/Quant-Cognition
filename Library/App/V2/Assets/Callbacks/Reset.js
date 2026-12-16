/**
 * Steps every clean trigger and reloads the page 300 ms later.
 *
 * Each trigger's index and counter grow by one, so the callbacks listening to the triggers fire even when nothing else changed.
 *
 * @param {...Object} states The current value of each trigger store.
 * @returns {Array} The stepped triggers.
 */
(function(...states) {
    var triggers = states.map(function(state) {
        var t = Object.assign({}, state || {});
        t.index = (t.index || 0) + 1;
        t.counter = (t.counter || 0) + 1;
        return t;
    });
    setTimeout(function() { window.location.reload(); }, 300);
    return triggers;
})