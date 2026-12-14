/**
 * Offers a reload when the server runs another version of the app than the one this tab was opened with.
 *
 * It asks the server for its version token on every route and medium interval tick and compares it with the one stored at
 * page load. The notice is drawn once per page load (window.versionNotice) and outside Dash, whose callbacks may be the
 * very thing that no longer matches. A failed request is ignored: the next tick asks again.
 *
 * @param {string} pathname The browser path, only a trigger.
 * @param {number} ticks The interval count, only a trigger.
 * @param {Object} version The stored token and the url that serves the current one.
 */
(function(pathname, ticks, version) {
    if (!version || !version.token || window.versionNotice) return window.dash_clientside.no_update;
    fetch(version.url, {cache: "no-store"}).then(function(response) {
        return response.ok ? response.text() : null;
    }).then(function(token) {
        if (!token || token === version.token || window.versionNotice) return;
        window.versionNotice = true;
        const notice = document.createElement("div");
        notice.className = "version-notice";
        notice.textContent = "A new version of the app is deployed · Click here to reload";
        notice.onclick = function() { window.location.reload(); };
        document.body.appendChild(notice);
    }).catch(function() {});
    return window.dash_clientside.no_update;
})