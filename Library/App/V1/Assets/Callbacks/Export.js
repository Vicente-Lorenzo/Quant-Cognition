/**
 * Downloads a JSON snapshot of the page: the id, property and value of every component whose id is marked portable.
 *
 * The components come from pattern-matching states, one per portable property, so their number is not known in advance and
 * they are read from the callback context rather than from the arguments. Import.js restores the file.
 *
 * @param {number} clicks The export button's click count.
 * @param {string} pathname The browser path, kept in the snapshot and used in the file name.
 */
(function(clicks, pathname) {
    if (!clicks) return window.dash_clientside.no_update;
    const context = window.dash_clientside.callback_context;
    const states = context.states_list;
    const components = [];
    states.forEach((group) => {
        // A pattern-matching state is an array of components; the pathname state is a single object and is skipped
        if (!Array.isArray(group)) return;
        group.forEach((item) => {
            if (item.value !== undefined && item.value !== null) {
                components.push({
                    id: item.id,
                    prop: item.property,
                    value: item.value
                });
            }
        });
    });
    const endpoint = pathname;
    const payload = { page: endpoint, components: components };
    // "/reports/daily/" becomes "reports-daily", since a slash is not allowed in a file name
    const safe = endpoint.replace(/^\/+|\/+$/g, '').replace(/\//g, '-') || 'root';
    return {
        content: JSON.stringify(payload, null, 2),
        filename: `snapshot-${safe}.json`,
        type: "application/json"
    };
})