/**
 * Opens the selected rows of a table: one row opens in this tab, and every further row opens in a new tab.
 *
 * The first selected row is the one that returns the address for this tab. When the browser blocks the extra tabs, a hint is
 * added to the page and removed after eight seconds.
 *
 * @param {number} clicks The click count of the Open button, unused.
 * @param {Object} state The table's state, with the base path and the selected ids.
 * @returns {string} The address to open in this tab.
 */
(function(clicks, state) {
    var nu = window.dash_clientside.no_update;
    if (!state || !state.base || !state.selected || !state.selected.length) return nu;
    var base = String(state.base).replace(/\/+$/, "");
    var uids = state.selected;
    if (uids.length === 1) return base + "/" + encodeURIComponent(uids[0]);
    var blocked = 0;
    for (var index = 1; index < uids.length; index++) {
        var opened = window.open(base + "/" + encodeURIComponent(uids[index]), "_blank");
        if (!opened || opened.closed || typeof opened.closed === "undefined") blocked++;
    }
    if (blocked) {
        var note = document.createElement("div");
        note.className = "app-popup-hint";
        note.textContent = "Your browser blocked " + blocked + " of " + (uids.length - 1) + " extra tabs \u00b7 allow pop-ups for this site to open every selection at once";
        document.body.appendChild(note);
        setTimeout(function() { note.remove(); }, 8000);
    }
    return base + "/" + encodeURIComponent(uids[0]);
})