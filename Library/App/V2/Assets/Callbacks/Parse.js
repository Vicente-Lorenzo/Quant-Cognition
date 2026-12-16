/**
 * Parses the JSON text of a field into its value, and leaves the output as it is when the text is not valid JSON.
 *
 * @param {number} clicks The click count of the triggering button, unused.
 * @param {string} value The JSON text.
 * @returns {*} The parsed value.
 */
(function(clicks, value) {
    try {
        return JSON.parse(value);
    } catch (error) {
        return window.dash_clientside.no_update;
    }
})