/**
 * Toggles the open state of the navigation: the class app-nav-open is added to or removed from the navigation's class.
 *
 * @param {number} clicks The toggle button's click count, unused.
 * @param {string} current The navigation's current class.
 * @returns {string} The new class.
 */
(function(clicks, current) {
    var open = String(current || "").indexOf("app-nav-open") >= 0;
    return open ? "app-nav" : "app-nav app-nav-open";
})