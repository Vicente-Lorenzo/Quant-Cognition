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