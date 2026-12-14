/**
 * Keeps a long form scrollable while the content loading overlay covers it.
 *
 * The overlay takes pointer events so clicks stay blocked during a callback, which also swallows the wheel; this listener
 * runs in the capture phase and scrolls the form wrapper under the pointer by the wheel delta instead.
 */
(function() {
    window.addEventListener("wheel", function(event) {
        const overlay = document.querySelector(".content .component.loading");
        if (!overlay || window.getComputedStyle(overlay).display === "none") return;
        const wrappers = document.querySelectorAll(".content .form .wrapper");
        for (const wrapper of wrappers) {
            const box = wrapper.getBoundingClientRect();
            if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) continue;
            // A wheel delta is in pixels, lines (mode 1, about 33 pixels each) or pages (mode 2), depending on the device
            const scale = event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? window.innerHeight : 1;
            wrapper.scrollBy(event.deltaX * scale, event.deltaY * scale);
            event.preventDefault();
            return;
        }
    }, {capture: true, passive: false});
})();