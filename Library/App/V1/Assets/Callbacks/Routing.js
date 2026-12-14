/**
 * Carries out the navigation written to the routing store (RoutingAPI): in the app, by a full load or in a new tab.
 *
 * @param {Object} nav The request: href, external (new tab) and refresh (full load).
 */
(function(nav) {
    if (!nav) return window.dash_clientside.no_update;
    const { href, external, refresh } = nav;
    // pushState fires no event of its own, so popstate is sent by hand for dcc.Location to notice the new path
    if (!external && !refresh) {
        window.history.pushState({}, "", href);
        window.dispatchEvent(new PopStateEvent("popstate"));
        return;
    }
    const target = external ? "_blank" : "_self";
    const features = external ? "noopener,noreferrer" : "";
    window.open(href, target, features);
})