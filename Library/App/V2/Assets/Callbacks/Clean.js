/**
 * @param {Object} payload
 * @param {Array} payload.injected_inputs
 * @param {Array} payload.injected_states
 * @param {Array} payload.original_inputs
 * @param {Array} payload.original_states
 */
(function(payload) {
    const trigger = payload.injected_inputs[1];
    // An empty object, which JavaScript takes as true, is a trigger that never fired
    if (!payload.injected_inputs[0] && (!trigger || Object.keys(trigger).length === 0)) return window.dash_clientside.no_update;
})