/**
 * Restores a snapshot written by Export.js: sets every listed property on the component with its id.
 *
 * A file that cannot be read is reported on the browser console and changes nothing.
 *
 * @param {string} contents The uploaded file as a data URI, the base64 payload after its first comma.
 * @param {string} filename The uploaded file's name, for the error message.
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