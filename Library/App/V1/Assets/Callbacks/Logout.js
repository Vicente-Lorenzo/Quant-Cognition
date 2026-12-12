/**
 * Clears the sign-in cookie on Clean & Reset; LOGIN_COOKIE is filled by LoginAPI. The reset itself empties the stores,
 * after which the gate sends the browser to the login page.
 */
(function() {
    document.cookie = LOGIN_COOKIE + "=; path=/; max-age=0; SameSite=Lax";
})