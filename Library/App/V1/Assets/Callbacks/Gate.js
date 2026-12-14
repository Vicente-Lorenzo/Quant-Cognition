/**
 * Gates every page behind the sign-in; LOGIN_COOKIE and LOGIN_ANCHOR are filled by LoginAPI.
 *
 * A session token is written into the cookie, so other tabs and apps under the same sign-in restore the identity. On the
 * login page a "?intent=" is parked in the session. A token stamped null (rejected on restore) clears the cookie and goes
 * to the login page; a verified session or an existing cookie passes; anything else clears the cookie and goes to the
 * login page with the current path as its intent.
 */
(function(pathname, session, search) {
    const noUpdate = window.dash_clientside.no_update;
    const cookie = LOGIN_COOKIE;
    const login = LOGIN_ANCHOR.replace(/\/+$/, "");
    // Every path is compared without its trailing slash; the app's own prefix comes from the config Dash embeds in the page
    const config = JSON.parse(document.getElementById("_dash-config").textContent);
    const base = (config.requests_pathname_prefix || "/").replace(/\/+$/, "");
    const path = (pathname || "/").replace(/\/+$/, "");
    // Read before the session's token is written below, so it tells only of a cookie that was already there
    const stored = document.cookie.split("; ").some(function(part) { return part.startsWith(cookie + "="); });
    const clear = function() { document.cookie = cookie + "=; path=/; max-age=0; SameSite=Lax"; };
    session = session || {};
    const token = session["Auth Token"];
    if (token) document.cookie = cookie + "=" + encodeURIComponent(token) + "; path=/; SameSite=Lax";
    if (path === login) {
        const intent = new URLSearchParams(search || "").get("intent");
        if (!intent || session["Auth Redirect"] === intent) return noUpdate;
        return Object.assign({}, session, {"Auth Redirect": intent});
    }
    if (token === null) {
        clear();
        window.location.replace(login + "/");
        return noUpdate;
    }
    if (session["Auth Verified"] || stored) return noUpdate;
    clear();
    // The app's root is no useful intent: without one the sign-in goes to its default page
    window.location.replace(path === base ? login + "/" : login + "/?intent=" + encodeURIComponent(pathname));
    return noUpdate;
})