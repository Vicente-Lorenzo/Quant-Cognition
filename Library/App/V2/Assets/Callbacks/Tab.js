/**
 * Returns the tab named by the address fragment, without its #, and leaves the output as it is when there is no fragment.
 *
 * @returns {string}
 */
(function() {
    var hash = window.location.hash;
    if (hash) return hash.replace(/^#/, "");
    return window.dash_clientside.no_update;
})