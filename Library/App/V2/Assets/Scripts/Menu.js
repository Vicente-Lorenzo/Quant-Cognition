/**
 * Fits the header to the window width by dropping it through the stages tight, lean and compact, and closes the open navigation.
 *
 * Compact is the stage in which the navigation collapses behind the toggle button (Callbacks/Menu.js opens it). Built by Core/Shell.py;
 * exposes nothing on window.
 */
(function () {
    "use strict";

    // Spare width kept free so the header never fits exactly
    var SLACK = 24;
    // From least to most compact: each stage that is still needed adds the next class
    var STAGES = ["app-header-tight", "app-header-lean", "app-header-compact"];

    /**
     * Closes the navigation when it is open.
     *
     * @param {Element} nav
     */
    var close = function (nav) {
        if (nav && String(nav.className).indexOf("app-nav-open") >= 0) nav.className = "app-nav";
    };

    /**
     * Picks the least compact header stage in which the brand, the menu and the navigation fit in the header, and closes the navigation
     * unless it was already compact and stays so.
     */
    var measure = function () {
        var header = document.querySelector(".app-header");
        var nav = header && header.querySelector(".app-nav");
        var inner = nav && nav.querySelector(".app-nav-inner");
        if (!header || !inner) return;
        var brand = header.querySelector(".app-brand");
        var menu = header.querySelector(".app-menu");
        var toggle = header.querySelector(".app-nav-toggle");
        var was = header.classList.contains("app-header-compact");
        // All stages are removed first so the width is measured on the full header
        STAGES.forEach(function (stage) { header.classList.remove(stage); });
        /** Tells whether the brand, the menu and the navigation fit in the header at its current stage. */
        var fits = function () {
            return (brand ? brand.getBoundingClientRect().width : 0)
                 + (menu ? menu.getBoundingClientRect().width : 0)
                 + inner.scrollWidth + SLACK <= header.clientWidth;
        };
        for (var index = 0; index < STAGES.length && !fits(); index++) header.classList.add(STAGES[index]);
        if (!header.classList.contains("app-header-compact") || !was) close(nav);
    };

    /** Measures on the next animation frame, once per frame however many changes arrive. */
    var schedule = function () {
        cancelAnimationFrame(schedule.frame);
        schedule.frame = requestAnimationFrame(measure);
    };

    /** Measures now and again on resize, rotation and page changes, and closes the navigation on any click outside its toggle. */
    var observe = function () {
        schedule();
        window.addEventListener("resize", schedule);
        window.addEventListener("orientationchange", schedule);
        new MutationObserver(schedule).observe(document.body, {childList: true, subtree: true});
        // The capture phase sees the click before any handler that stops it
        document.addEventListener("click", function (event) {
            var nav = document.querySelector(".app-nav-open");
            if (!nav) return;
            if (event.target.closest && event.target.closest(".app-nav-toggle")) return;
            close(nav);
        }, true);
    };

    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", observe);
    else observe();
})();