/**
 * Cell editor of the strategy parameter grid.
 *
 * A click on a cell of an element with the class grid-host opens an editor: a text or number field for a plain value, and for an optimization
 * cell one slot per parameter, each in the Auto, Range or List mode. An edit is kept in a pending map keyed by the cell's address and
 * published to the Dash store named by the host's data-store attribute, whose data holds every pending edit. Exposes window.QuantGrid.reset
 * to forget the pending edits. Built by Web/Strategy/Strategy.py.
 */
(function () {
    "use strict";

    // A cell value is its slots joined by SEPARATOR
    var SEPARATOR = " · ";
    // The delimiters accepted between the slots of a value
    var SEPARATORS = ["·", ";"];
    // split ignores a delimiter inside brackets or braces: [ ] holds a list and { } holds a set of options
    var LIST = ["[", "]"];
    var SWEEP = ["{", "}"];
    // Range text: from..to with an optional :step, and a dash is taken as the dots
    var RANGE = /^\s*(-?\d+(?:\.\d+)?)\s*(?:\.\.|-)\s*(-?\d+(?:\.\d+)?)\s*(?::\s*(\d+(?:\.\d+)?)\s*)?$/;
    var MODES = ["Auto", "Range", "List"];

    // The edits not yet saved, by cell address
    var pending = {};

    /**
     * Builds the key that identifies a cell in the pending edits from its data attributes.
     *
     * @param {Element} cell
     * @returns {string}
     */
    var address = function (cell) {
        return [cell.dataset.strategy, cell.dataset.scope, cell.dataset.kind, cell.dataset.section,
                cell.dataset.stage || "", cell.dataset.name || ""].join("|");
    };

    /**
     * Publishes the pending edits to the host's data store.
     *
     * @param {Element} host The grid-host element, or null.
     */
    var publish = function (host) {
        var store = host && host.getAttribute("data-store");
        if (!store || !window.dash_clientside || !window.dash_clientside.set_props) return;
        try { window.dash_clientside.set_props(JSON.parse(store), {data: Object.assign({}, pending)}); } catch (error) {}
    };

    /**
     * Tells whether a text is a number.
     *
     * @param {string} text
     * @returns {boolean}
     */
    var numeric = function (text) {
        return text !== "" && !isNaN(Number(text));
    };

    /**
     * Splits a text at the delimiters that sit outside brackets and braces.
     *
     * @param {string} text
     * @param {Array<string>} delimiters
     * @returns {Array<string>}
     */
    var split = function (text, delimiters) {
        var parts = [], current = "", depth = 0;
        (text || "").split("").forEach(function (character) {
            if (character === LIST[0] || character === SWEEP[0]) depth += 1;
            else if (character === LIST[1] || character === SWEEP[1]) depth -= 1;
            if (depth === 0 && delimiters.indexOf(character) >= 0) { parts.push(current); current = ""; }
            else current += character;
        });
        parts.push(current);
        return parts;
    };

    /**
     * Lists the options of a slot: the comma-separated items inside braces, or the slot itself as the only option.
     *
     * @param {string} slot
     * @returns {Array<string>}
     */
    var options = function (slot) {
        var text = (slot || "").trim();
        if (text.length >= 2 && text[0] === SWEEP[0] && text[text.length - 1] === SWEEP[1]) text = text.slice(1, -1);
        else return text === "" ? [] : [text];
        return split(text, [","]).map(function (option) { return option.trim(); }).filter(function (option) { return option !== ""; });
    };

    /**
     * Writes the chosen options back as a slot: several in braces, one alone, none as an empty text.
     *
     * @param {Array<string>} chosen
     * @returns {string}
     */
    var sweep = function (chosen) {
        if (chosen.length > 1) return SWEEP[0] + chosen.join(", ") + SWEEP[1];
        return chosen.length ? chosen[0] : "";
    };

    /**
     * Tells the mode of a slot: Auto, Range when it matches the range pattern, otherwise List.
     *
     * @param {string} slot
     * @returns {string}
     */
    var kindOf = function (slot) {
        var text = (slot || "").trim();
        if (text.toLowerCase() === "auto") return "Auto";
        if (RANGE.test(text)) return "Range";
        return "List";
    };

    /**
     * Creates an element, with an optional class, parent and text.
     *
     * @param {string} tag
     * @param {string} [className]
     * @param {Element} [parent]
     * @param {string} [text]
     * @returns {Element}
     */
    var element = function (tag, className, parent, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        if (parent) parent.appendChild(node);
        return node;
    };

    /**
     * Creates a chip for an option, with a kill button that removes it and updates the cell.
     *
     * @param {string} text
     * @param {Element} cell
     * @param {Element} editor
     * @returns {Element}
     */
    var token = function (text, cell, editor) {
        var chip = element("span", "grid-chip", null, text);
        var kill = element("i", "grid-chip-kill", chip, "×");
        kill.onclick = function (event) {
            event.stopPropagation();
            chip.remove();
            harvest(cell, editor);
        };
        return chip;
    };

    /**
     * Counts the values of a range, from the first to the last in steps.
     *
     * @returns {string} For example 5 values, or an empty text when the range is not valid.
     */
    var counted = function (from, to, step) {
        var span = Number(to) - Number(from), stride = Number(step);
        if (!isFinite(span) || !isFinite(stride) || stride <= 0 || span < 0) return "";
        return String(Math.floor(span / stride + 1e-9) + 1) + " values";
    };

    /**
     * Draws the List mode of a slot: a chip per option and a plus chip that opens a field for a new option.
     *
     * @param {Element} group The slot's element.
     * @param {string} slot The slot's text.
     * @param {Element} cell
     * @param {Element} editor
     */
    var listSlot = function (group, slot, cell, editor) {
        var body = element("span", "grid-slot-body", group);
        options(slot).forEach(function (option) { body.appendChild(token(option, cell, editor)); });
        var add = element("span", "grid-chip grid-chip-add", body, "+");
        add.onclick = function (event) {
            event.stopPropagation();
            if (body.querySelector(".grid-chip-input")) return;
            var entry = element("input", "grid-chip-input", null);
            entry.placeholder = "value";
            body.insertBefore(entry, add);
            entry.focus();
            /**
             * Closes the new-option field of a list slot, keeping its value as a chip when asked to (Enter or leaving the field; Escape drops it).
             *
             * @param {boolean} keep
             */
            var settle = function (keep) {
                entry.onblur = null;
                var value = entry.value.trim();
                entry.remove();
                if (!keep || value === "") return;
                body.insertBefore(token(value, cell, editor), add);
                harvest(cell, editor);
            };
            entry.onblur = function () { settle(true); };
            entry.onkeydown = function (stroke) {
                stroke.stopPropagation();
                if (stroke.key === "Enter") { stroke.preventDefault(); settle(true); }
                if (stroke.key === "Escape") { stroke.preventDefault(); settle(false); }
            };
        };
    };

    /**
     * Draws the Range mode of a slot: the fields From, To and Step and the count of values.
     *
     * The body keeps a __read__ method that gives the slot's text, and harvest uses it.
     *
     * @param {Element} group The slot's element.
     * @param {string} slot The slot's text.
     * @param {Element} cell
     * @param {Element} editor
     */
    var rangeSlot = function (group, slot, cell, editor) {
        var found = RANGE.exec(slot || "") || [null, "", "", ""];
        var body = element("span", "grid-slot-body grid-range", group);
        var tally = element("span", "grid-range-count", null);
        var fields = {};
        [["from", "From", found[1]], ["to", "To", found[2]], ["step", "Step", found[3] || "1"]].forEach(function (spec) {
            var field = element("label", "grid-range-field", body);
            element("span", "grid-range-label", field, spec[1]);
            var input = element("input", "grid-range-input", field);
            input.type = "number";
            input.step = "any";
            input.value = spec[2];
            input.onclick = function (event) { event.stopPropagation(); };
            input.oninput = function () {
                tally.textContent = counted(fields.from.value, fields.to.value, fields.step.value);
                harvest(cell, editor);
            };
            input.onkeydown = function (stroke) { stroke.stopPropagation(); };
            fields[spec[0]] = input;
        });
        body.appendChild(tally);
        tally.textContent = counted(fields.from.value, fields.to.value, fields.step.value);
        body.__read__ = function () {
            var from = fields.from.value.trim(), to = fields.to.value.trim(), step = fields.step.value.trim();
            if (from === "" || to === "") return "";
            return from + ".." + to + ":" + (step === "" ? "1" : step);
        };
    };

    /**
     * Draws the Auto mode of a slot, which has no value to edit.
     *
     * @param {Element} group
     * @param {Element} cell
     */
    var autoSlot = function (group, cell) {
        var body = element("span", "grid-slot-body grid-auto", group);
        element("span", "grid-chip grid-chip-auto", body, "Auto");
        element("span", "grid-auto-note", body, "uses the indicator's declared ladder");
        body.__read__ = function () { return "Auto"; };
    };

    /**
     * Replaces the body of a slot with the editor of its current mode.
     *
     * @param {Element} group
     * @param {string} slot
     * @param {Element} cell
     * @param {Element} editor
     */
    var slotEditor = function (group, slot, cell, editor) {
        var mode = group.dataset.mode;
        [...group.querySelectorAll(".grid-slot-body")].forEach(function (node) { node.remove(); });
        if (mode === "Range") rangeSlot(group, slot, cell, editor);
        else if (mode === "Auto") autoSlot(group, cell);
        else listSlot(group, slot, cell, editor);
    };

    /**
     * Draws the editor of an optimization cell: one slot per parameter, each with its mode picker.
     *
     * @param {Element} cell
     * @param {Element} editor
     */
    var chips = function (cell, editor) {
        editor.innerHTML = "";
        (cell.dataset.value || "").split(SEPARATOR).forEach(function (slot) {
            var group = element("span", "grid-slot", editor);
            group.dataset.mode = kindOf(slot);
            var picker = element("span", "grid-modes", group);
            MODES.forEach(function (mode) {
                var pick = element("span", "grid-mode" + (group.dataset.mode === mode ? " grid-mode-on" : ""), picker, mode);
                pick.onclick = function (event) {
                    event.stopPropagation();
                    group.dataset.mode = mode;
                    [...picker.children].forEach(function (node) { node.classList.toggle("grid-mode-on", node === pick); });
                    // A mode that differs from the slot's own starts from an empty value, since the old text would not read in the new mode
                    slotEditor(group, mode === kindOf(slot) ? slot : "", cell, editor);
                    harvest(cell, editor);
                };
            });
            slotEditor(group, slot, cell, editor);
        });
    };

    /**
     * Reads every slot of the editor back into the cell's value and marks the cell as edited.
     *
     * @param {Element} cell
     * @param {Element} editor
     */
    var harvest = function (cell, editor) {
        var slots = [];
        editor.querySelectorAll(".grid-slot").forEach(function (group) {
            var body = group.querySelector(".grid-slot-body");
            if (body && body.__read__) { slots.push(body.__read__()); return; }
            var chosen = [];
            group.querySelectorAll(".grid-chip:not(.grid-chip-add)").forEach(function (chip) {
                chosen.push(chip.firstChild.textContent.trim());
            });
            slots.push(sweep(chosen));
        });
        var text = slots.filter(function (slot) { return slot !== ""; }).join(SEPARATOR);
        cell.dataset.value = text;
        mark(cell, text);
    };

    /**
     * Records an edit of a cell as pending, marks the cell and publishes the edits.
     *
     * @param {Element} cell
     * @param {string} text
     */
    var mark = function (cell, text) {
        pending[address(cell)] = text;
        cell.classList.add("grid-cell-pending");
        var dot = cell.querySelector(".grid-dot");
        if (dot) dot.className = "grid-dot cell-here";
        publish(cell.closest(".grid-host"));
    };

    /**
     * Opens the field of a plain cell, a number field when its value is a number.
     *
     * @param {Element} cell
     * @param {Element} editor
     */
    var scalar = function (cell, editor) {
        var input = element("input", "grid-input", editor);
        input.type = numeric(cell.dataset.value) ? "number" : "text";
        if (input.type === "number") input.step = "any";
        input.value = cell.dataset.value || "";
        input.focus();
        input.select();
        /**
         * Closes the field, keeping its value when asked to (Enter or leaving the field) and restoring the previous one on Escape.
         *
         * @param {boolean} keep
         */
        var settle = function (keep) {
            input.onblur = null;
            if (!keep) { close(cell, cell.dataset.value || ""); return; }
            var text = input.value.trim();
            cell.dataset.value = text;
            close(cell, text);
            mark(cell, text);
        };
        input.onblur = function () { settle(true); };
        input.onkeydown = function (event) {
            if (event.key === "Enter") { event.preventDefault(); settle(true); }
            if (event.key === "Escape") { event.preventDefault(); settle(false); }
        };
    };

    /**
     * Draws the value of a cell: a dash when empty, the text as it is for a plain cell, and a pill per option, range or Auto for an
     * optimization cell.
     *
     * @param {Element} host The element that holds the value.
     * @param {string} text
     * @param {Element} cell
     */
    var paint = function (host, text, cell) {
        host.innerHTML = "";
        if (!text) { host.textContent = "—"; return; }
        if (cell.dataset.kind !== "Optimization") { host.textContent = text; return; }
        split(text, SEPARATORS).forEach(function (slot, index) {
            if (index) element("span", "grid-slot-sep", host, "·");
            options(slot).forEach(function (option) {
                if (option.toLowerCase() === "auto") { element("span", "grid-pill grid-pill-auto", host, "Auto"); return; }
                var found = RANGE.exec(option);
                if (found) {
                    element("span", "grid-pill grid-pill-range", host,
                            found[1] + " → " + found[2] + (found[3] ? " · " + found[3] : ""));
                    return;
                }
                element("span", "grid-pill", host, option);
            });
        });
    };

    /**
     * Closes the editor of a cell and shows its value again.
     *
     * @param {Element} cell
     * @param {string} text The text to show.
     */
    var close = function (cell, text) {
        cell.classList.remove("grid-cell-editing");
        var editor = cell.querySelector(".grid-editor");
        if (editor) editor.remove();
        var value = cell.querySelector(".grid-value");
        if (value) { paint(value, text, cell); value.style.display = ""; }
    };

    /**
     * Opens the editor of a cell, after closing the one that is open.
     *
     * @param {Element} cell
     */
    var open = function (cell) {
        if (cell.classList.contains("grid-cell-editing")) return;
        [...document.querySelectorAll(".grid-cell-editing")].forEach(function (other) {
            close(other, other.dataset.value || "");
        });
        cell.classList.add("grid-cell-editing");
        var value = cell.querySelector(".grid-value");
        if (value) value.style.display = "none";
        var editor = element("span", "grid-editor", cell);
        if (cell.dataset.kind === "Optimization") chips(cell, editor);
        else scalar(cell, editor);
    };

    /**
     * Folds or unfolds a band, a section (the rows up to the next section) or a column.
     *
     * @param {Element} node The element clicked.
     * @param {string} kind band, section or column.
     */
    var fold = function (node, kind) {
        if (kind === "band") node.closest(".grid-band").classList.toggle("grid-folded");
        else if (kind === "section") {
            var folded = node.classList.toggle("grid-folded");
            var cursor = node.nextElementSibling;
            while (cursor && !cursor.classList.contains("grid-section")) {
                cursor.style.display = folded ? "none" : "";
                cursor = cursor.nextElementSibling;
            }
        } else if (kind === "column") {
            var column = node.dataset.column;
            var host = node.closest(".grid");
            var hidden = node.classList.toggle("grid-folded");
            host.querySelectorAll('[data-column="' + column + '"]').forEach(function (cell) {
                cell.classList.toggle("grid-column-folded", hidden);
            });
        }
    };

    /**
     * Listens to the clicks of a host once: a fold control folds, and a cell opens its editor unless the cell is void or its column is folded.
     *
     * @param {Element} host
     */
    var wire = function (host) {
        // The marker kept on the host makes a rescan of the page skip a host that is already wired
        if (host.__wired__) return;
        host.__wired__ = true;
        host.addEventListener("click", function (event) {
            var folder = event.target.closest("[data-fold]");
            if (folder) { fold(folder, folder.dataset.fold); return; }
            var cell = event.target.closest(".grid-cell");
            if (!cell || cell.classList.contains("grid-column-folded")) return;
            if (cell.classList.contains("grid-cell-void")) return;
            open(cell);
        });
    };

    /** Wires every grid host of the page. */
    var scan = function () {
        document.querySelectorAll(".grid-host").forEach(wire);
    };

    // Dash draws the grid after the page loads, so the page is scanned again on every change
    var observer = new MutationObserver(scan);
    var start = function () {
        scan();
        observer.observe(document.body, {childList: true, subtree: true});
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
    else start();

    window.QuantGrid = {reset: function () { pending = {}; }};
})();