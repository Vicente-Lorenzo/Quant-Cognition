/**
 * Writes the active tab into the address fragment, and leaves the address alone when it already holds that fragment.
 *
 * @param {string} tab The active tab.
 * @returns {string} The fragment, with its leading #, or an empty string without a tab.
 */
(function(tab) {
    var target = tab ? "#" + tab : "";
    if (window.location.hash === target) return window.dash_clientside.no_update;
    return target;
})