/**
 * Shows the signed-in user in the account menu: the icon, the name, and the sign in or sign out icon and label.
 *
 * An empty user or one with no name is a guest; the icon class carries the role (Editor when the user has none, Public when signed out).
 *
 * @param {Object|null} user The user store's data.
 * @returns {Array} The account icon class, the user label, the login icon class and the login label.
 */
(function(user) {
    var authed = !!(user && user.name);
    var role = (authed ? (user.role || "Editor") : "Public").toLowerCase();
    var icon = authed ? "bi bi-person-check-fill" : "bi bi-person";
    return [
        icon + " app-account-icon app-account-" + role,
        authed ? user.name : "Guest",
        authed ? "bi bi-box-arrow-right" : "bi bi-box-arrow-in-right",
        authed ? "Sign Out" : "Sign In"
    ];
})