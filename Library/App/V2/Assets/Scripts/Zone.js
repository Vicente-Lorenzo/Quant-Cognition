/**
 * Shows the timestamps of the page in the zone chosen in the settings.
 *
 * Any element with a data-utc attribute holds a UTC time as text (yyyy-mm-dd hh:mm:ss) and is rewritten in the zone named by the data-zone
 * attribute of the document (Browser by default; ZoneApply.js sets it). Exposes window.AppZone with pattern, format, epoch, zone and
 * refresh; Lightweight.js uses it for its time axes.
 */
(function () {
    "use strict";
    var pattern = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
    var formatters = {};
    var fields = {year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"};

    /** Returns the name of the active zone. */
    var zone = function () {
        return document.documentElement.getAttribute("data-zone") || "Browser";
    };

    /**
     * Returns the formatter of a zone, created once and kept; an unknown zone name falls back to UTC.
     *
     * @param {string} name A time zone name, or Browser for the browser's own.
     * @returns {Intl.DateTimeFormat}
     */
    var formatter = function (name) {
        if (formatters[name]) return formatters[name];
        var options = Object.assign({}, fields);
        if (name !== "Browser") options.timeZone = name;
        try { formatters[name] = new Intl.DateTimeFormat("en-CA", options); }
        catch (error) { formatters[name] = new Intl.DateTimeFormat("en-CA", Object.assign({}, fields, {timeZone: "UTC"})); }
        return formatters[name];
    };

    /**
     * Splits a moment into its year, month, day, hour, minute and second in the active zone.
     *
     * @param {Date} moment
     * @returns {Object}
     */
    var parts = function (moment) {
        var values = {};
        formatter(zone()).formatToParts(moment).forEach(function (part) { values[part.type] = part.value; });
        return values;
    };

    /**
     * Same as parts for a time given in seconds since the epoch.
     *
     * @param {number} seconds
     * @returns {Object}
     */
    var epoch = function (seconds) {
        return parts(new Date(seconds * 1000));
    };

    /**
     * Converts a UTC time text to the active zone; a text of another shape is returned as it is.
     *
     * @param {string} text
     * @returns {string}
     */
    var format = function (text) {
        if (typeof text !== "string" || !pattern.test(text)) return text;
        var moment = new Date(text.replace(" ", "T") + "Z");
        if (isNaN(moment.getTime())) return text;
        var values = parts(moment);
        return values.year + "-" + values.month + "-" + values.day + " " + values.hour + ":" + values.minute + ":" + values.second;
    };

    /**
     * Sets the text of a node, reusing its text node when it has only that one.
     *
     * @param {Element} node
     * @param {string} text
     */
    var write = function (node, text) {
        var child = node.firstChild;
        if (child && child === node.lastChild && child.nodeType === 3) child.nodeValue = text;
        else node.textContent = text;
    };

    /**
     * Rewrites an element that has data-utc: its text and, when it has one, its title.
     *
     * @param {Element} node
     */
    var stamp = function (node) {
        if (!node || node.nodeType !== 1 || !node.hasAttribute("data-utc")) return;
        var text = format(node.getAttribute("data-utc"));
        if (node.textContent !== text) write(node, text);
        if (node.hasAttribute("title") && node.getAttribute("title") !== text) node.setAttribute("title", text);
    };

    /**
     * Rewrites an element and every element with data-utc inside it.
     *
     * @param {Element} root
     */
    var apply = function (root) {
        if (!root || root.nodeType !== 1) return;
        stamp(root);
        var nodes = root.querySelectorAll("[data-utc]");
        for (var index = 0; index < nodes.length; index++) stamp(nodes[index]);
    };

    window.AppZone = {pattern: pattern, format: format, epoch: epoch, zone: zone, refresh: function () { apply(document.body); }};

    /** Rewrites the page now and whenever its elements, texts or data-utc attributes change. */
    var observe = function () {
        new MutationObserver(function (mutations) {
            mutations.forEach(function (mutation) {
                // Text and attribute changes reach the element that owns the data-utc, so it is rewritten again
                if (mutation.type === "characterData") stamp(mutation.target.parentElement);
                else if (mutation.type === "attributes") stamp(mutation.target);
                else { stamp(mutation.target); mutation.addedNodes.forEach(apply); }
            });
        }).observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["data-utc"]});
        apply(document.body);
    };

    if (document.body) observe();
    else document.addEventListener("DOMContentLoaded", observe);
})();