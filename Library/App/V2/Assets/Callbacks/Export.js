/**
 * Downloads a snapshot of the page: a JSON file with the id, the property and the value of every portable component that has a value.
 *
 * The components are read from the callback's states, so the Python side decides which properties are portable.
 *
 * @param {number} clicks The button's click count.
 * @param {string} pathname The page's path, kept in the file and used in its name.
 * @returns {Object} The download: content, filename and type.
 */
(function(clicks, pathname) {
    if (!clicks) return window.dash_clientside.no_update;
    const context = window.dash_clientside.callback_context;
    const states = context.states_list;
    const components = [];
    states.forEach((group) => {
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
    const safe = endpoint.replace(/^\/+|\/+$/g, '').replace(/\//g, '-') || 'root';
    return {
        content: JSON.stringify(payload, null, 2),
        filename: `snapshot-${safe}.json`,
        type: "application/json"
    };
})