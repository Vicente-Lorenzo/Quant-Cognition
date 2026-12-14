/**
 * Closes the global modal when its close button is clicked: the returned false is its is_open.
 */
(function(clicks) {
    if (!clicks) return window.dash_clientside.no_update;
    return false;
})