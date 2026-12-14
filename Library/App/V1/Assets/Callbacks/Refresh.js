/**
 * Reloads the browser page, on the refresh button's click or when the refresh trigger store is written.
 */
(function(clicks, trigger) {
    if (!clicks && !trigger) return window.dash_clientside.no_update;
    window.location.reload();
})