/**
 * Toggles a collapsible panel on a button click, and the direction of its arrow icon when it has one.
 *
 * @param {number} clicks The button's click count.
 * @param {boolean} open Whether the panel is open.
 * @param {string} [cls] The arrow icon's class, passed only by a callback that also outputs it.
 * @returns {boolean|Array} The new open state, or the open state and the arrow class when the icon is passed.
 */
(function(clicks, open, cls) {
    if (!clicks) return window.dash_clientside.no_update;
    const newOpen = !open;
    if (cls === undefined) return newOpen;
    const newCls = newOpen ? cls.replace("down", "up") : cls.replace("up", "down");
    return [newOpen, newCls];
})