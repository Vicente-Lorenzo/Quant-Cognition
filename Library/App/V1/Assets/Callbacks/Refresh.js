/**
 * Reloads the browser page, on the refresh button's click or when the refresh trigger store is written.
 */
(function(clicks, trigger) {
    // A trigger store starts as an empty object, which JavaScript takes as true
    if (!clicks && (!trigger || Object.keys(trigger).length === 0)) return window.dash_clientside.no_update;
    window.location.reload();
})