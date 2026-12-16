/**
 * Guard of the on_clean_* injections: lets the callback run only on a clean button's click or with its trigger store set.
 *
 * Returning no_update cancels the whole callback; returning nothing lets it run.
 *
 * @param {Object} payload
 * @param {Array} payload.injected_inputs
 * @param {Array} payload.injected_states
 * @param {Array} payload.original_inputs
 * @param {Array} payload.original_states
 */
(function(payload) {
    const trigger = payload.injected_inputs[1];
    // A trigger store starts as an empty object, which JavaScript takes as true
    if (!payload.injected_inputs[0] && (!trigger || Object.keys(trigger).length === 0)) return window.dash_clientside.no_update;
})