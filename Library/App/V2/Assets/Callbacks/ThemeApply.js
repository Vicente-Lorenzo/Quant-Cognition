/**
 * Applies the stored theme to the document through the data-bs-theme attribute and returns the toggle's icon class.
 *
 * The system theme follows the browser's color scheme: one listener, added the first time and kept in window.__themeListener, updates the
 * attribute when the scheme changes while the mode is system. The current mode is kept in window.__themeMode for that listener.
 *
 * @param {string} theme The stored theme: light, dark or system.
 * @returns {string} The icon class.
 */
(function(theme) {
    var mode = theme || "system";
    window.__themeMode = mode;
    var media = window.matchMedia("(prefers-color-scheme: dark)");
    var dark = (mode === "dark") || (mode === "system" && media.matches);
    document.documentElement.setAttribute("data-bs-theme", dark ? "dark" : "light");
    if (!window.__themeListener) {
        window.__themeListener = true;
        media.addEventListener("change", function(event) {
            if (window.__themeMode === "system") document.documentElement.setAttribute("data-bs-theme", event.matches ? "dark" : "light");
        });
    }
    return mode === "system" ? "bi bi-circle-half" : (dark ? "bi bi-moon-stars" : "bi bi-sun");
})