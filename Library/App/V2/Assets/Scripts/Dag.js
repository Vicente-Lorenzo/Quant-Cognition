/**
 * Opens the node behind a double click on a network graph.
 *
 * Applies to every element with a data-open attribute that holds a Plotly graph (Component/Chart.py writes the attribute). Exposes nothing
 * on window.
 */
(function () {
    "use strict";

    // Two clicks on the same node within this many milliseconds count as a double click
    var DELAY = 450;

    /**
     * Goes to the page of a node: the host's data-open address followed by the node's id.
     *
     * @param {Element} host
     * @param {string} uid
     */
    var open = function (host, uid) {
        window.location.assign(String(host.getAttribute("data-open")).replace(/\/+$/, "") + "/" + encodeURIComponent(uid));
    };

    /**
     * Listens to the clicks of a Plotly graph once, and opens a node on its second click: the link the point carries, else the node page.
     *
     * @param {Element} host The element with data-open.
     * @param {Object} plot The Plotly graph element.
     */
    var wire = function (host, plot) {
        // The marker kept on the plot makes a rescan of the page skip a graph that is already wired
        if (plot._dag || typeof plot.on !== "function") return;
        plot._dag = {uid: null, stamp: 0};
        plot.on("plotly_click", function (event) {
            var point = (event.points || [])[0];
            var data = point ? point.customdata : null;
            var name = Array.isArray(data) ? data[0] : (data || (point ? point.text : null));
            var link = Array.isArray(data) && data[1] ? String(data[1]) : null;
            var uid = name ? String(name) : null;
            if (!uid) return;
            var now = performance.now();
            if (plot._dag.uid === uid && now - plot._dag.stamp < DELAY) return link ? window.location.assign(link) : open(host, uid);
            plot._dag = {uid: uid, stamp: now};
        });
    };

    /** Wires every Plotly graph found inside an element with data-open. */
    var sweep = function () {
        var hosts = document.querySelectorAll("[data-open]");
        for (var index = 0; index < hosts.length; index++) {
            var plot = hosts[index].querySelector(".js-plotly-plot");
            if (plot) wire(hosts[index], plot);
        }
    };

    /** Wires the graphs now and again whenever the page changes, because Dash draws them after the page loads. */
    var observe = function () {
        sweep();
        new MutationObserver(sweep).observe(document.body, {childList: true, subtree: true});
    };

    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", observe);
    else observe();
})();