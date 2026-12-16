/**
 * Opens a row's page on a double click in a table.
 *
 * Applies to a table inside an element with the class table-nav and a data-base attribute: the row's value in the column named by data-key
 * (UID by default) is appended to that address. Exposes nothing on window.
 */
(function() {
    document.addEventListener("dblclick", function(event) {
        if (!event.target.closest || event.target.tagName === "INPUT" || event.target.tagName === "LABEL") return;
        var cell = event.target.closest("td.dash-cell");
        if (!cell) return;
        var wrapper = cell.closest(".table-nav");
        if (!wrapper) return;
        var base = wrapper.getAttribute("data-base");
        if (!base) return;
        var key = wrapper.getAttribute("data-key") || "UID";
        var target = cell.parentElement.querySelector('td.dash-cell[data-dash-column="' + key + '"]');
        if (!target) return;
        var uid = (target.textContent || "").trim();
        if (uid) window.location.assign(base.replace(/\/+$/, "") + "/" + encodeURIComponent(uid));
    });
})();