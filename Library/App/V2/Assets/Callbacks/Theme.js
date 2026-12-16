/**
 * Moves the theme to the next one of light, dark and system, in that order and back to the first; no stored theme counts as system.
 *
 * @param {number} clicks The click count of the toggle, unused.
 * @param {string} theme The stored theme.
 * @returns {string} The next theme.
 */
(function(clicks, theme) {
    var order = ["light", "dark", "system"];
    var index = order.indexOf(theme || "system");
    return order[(index + 1) % order.length];
})