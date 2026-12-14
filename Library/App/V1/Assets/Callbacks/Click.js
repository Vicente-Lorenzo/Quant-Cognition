/**
 * Guard of the on_click injection: lets the callback run only when its first input holds a click count above zero.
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
    if (!payload.original_inputs[0]) return window.dash_clientside.no_update;
})