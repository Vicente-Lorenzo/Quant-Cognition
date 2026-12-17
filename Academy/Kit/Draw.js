/* Drawing helpers shared by every card: vector shapes, a slider, tabs and a tooltip. */

const Draw = {

    /** Creates an HTML element with attributes and children (elements or text). */
    element(tag, attributes = {}, ...children) {
        const node = document.createElement(tag);
        for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
        node.append(...children);
        return node;
    },

    /** Adds a vector shape to a parent and returns it. `content` is the text of a text shape. */
    shape(parent, tag, attributes = {}, content = "") {
        const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
        for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
        node.textContent = content;
        parent.append(node);
        return node;
    },

    /** Creates an empty picture of the given size. `label` says what it shows, for screen readers. */
    picture(width, height, label) {
        const holder = document.createElement("div");
        return Draw.shape(holder, "svg", {"viewBox": `0 0 ${width} ${height}`, "role": "img", "aria-label": label});
    },

    /** Creates a labeled slider. `show` turns the value into text; `move` receives each new value. */
    slider({label, min, max, step, value, show, move}) {
        const input = Draw.element("input", {"type": "range", "min": min, "max": max, "step": step, "value": value});
        const output = Draw.element("output", {}, show(value));
        input.addEventListener("input", () => {
            output.textContent = show(Number(input.value));
            move(Number(input.value));
        });
        return Draw.element("label", {"class": "slider"}, label, output, input);
    },

    /** Creates a row of buttons where one is always chosen. `choose` receives the chosen position, first one included. */
    tabs(names, choose) {
        const row = Draw.element("div", {"class": "tabs"});
        const press = chosen => {
            [...row.children].forEach((button, position) => button.setAttribute("aria-pressed", position === chosen));
            choose(chosen);
        };
        names.forEach((name, position) => {
            const button = Draw.element("button", {"type": "button"}, name);
            button.addEventListener("click", () => press(position));
            row.append(button);
        });
        press(0);
        return row;
    },

    /** Shows a short text next to the pointer while it is over a node. */
    tip(node, text) {
        let box = null;
        const hide = () => { box?.remove(); box = null; };
        node.addEventListener("pointermove", event => {
            if (!box) document.body.append(box = Draw.element("div", {"class": "tip"}, text));
            box.style.left = `${Math.min(event.clientX + 14, innerWidth - 250)}px`;
            box.style.top = `${event.clientY + 16}px`;
        });
        node.addEventListener("pointerleave", hide);
        node.addEventListener("pointerdown", hide);
    }
};