/**
 * Shows the current theme on the settings page: the icon and the capitalized name.
 *
 * @param {string} theme The stored theme.
 * @returns {Array} The icon class and the label.
 */
(function(theme) {
    var mode = theme || "system";
    var icon = mode === "system" ? "bi bi-circle-half" : (mode === "dark" ? "bi bi-moon-stars" : "bi bi-sun");
    var label = mode.charAt(0).toUpperCase() + mode.slice(1);
    return [icon, label];
})