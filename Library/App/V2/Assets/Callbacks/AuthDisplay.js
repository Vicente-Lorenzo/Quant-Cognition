/**
 * Shows the sign-in state on the settings page: the icon and the Sign In or Sign Out label.
 *
 * @param {Object|null} user The user store's data.
 * @returns {Array} The icon class and the label.
 */
(function(user) {
    var authed = !!(user && user.name);
    return authed ? ["bi bi-box-arrow-right", "Sign Out"] : ["bi bi-box-arrow-in-right", "Sign In"];
})