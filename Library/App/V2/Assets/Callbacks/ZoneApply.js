/**
 * Applies the stored zone to the document through the data-zone attribute, refreshes the zone's displays (AppZone) and returns the zone.
 *
 * No stored zone counts as Browser.
 *
 * @param {string} zone The stored zone.
 * @returns {string} The zone in use.
 */
(function(zone) {
    var active = zone || "Browser";
    document.documentElement.setAttribute("data-zone", active);
    if (window.AppZone) window.AppZone.refresh();
    return active;
})