/**
 * Applies an uploaded snapshot: sets each property the file names on its component.
 *
 * The upload comes as a data URL; its base64 part is decoded as UTF-8 JSON. A file that cannot be parsed is logged to the console
 * and nothing is applied.
 *
 * @param {string} contents The upload's data URL.
 * @param {string} filename The uploaded file's name, used in the error message.
 */
(function(contents, filename) {
    if (!contents) return window.dash_clientside.no_update;
    try {
        const parts = contents.split(',', 2);
        const b64 = parts.length > 1 ? parts[1] : parts[0];
        // atob yields one character per byte, so the bytes are decoded as the UTF-8 text they are
        const json = new TextDecoder().decode(Uint8Array.from(atob(b64), character => character.charCodeAt(0)));
        const payload = JSON.parse(json);
        const components = payload.components || [];
        components.forEach(item => {
            if (item.id && item.prop && item.value !== undefined) {
                window.dash_clientside.set_props(item.id, {[item.prop]: item.value});
            }
        });
    } catch (e) {
        console.error("Import Snapshot: Failed to Parse", filename, e);
    }
})