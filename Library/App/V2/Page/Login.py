"""The login page of the V2 app: `LoginPageAPI`, the credentials form, a guest link for public apps and the access request button."""
from dash import dcc, html

from Library.App.V2.Component.Component import Component, InputAPI, ButtonAPI
from Library.App.V2.Page.Page import PageAPI

class LoginPageAPI(PageAPI):
    """The sign-in form; the app's callbacks authenticate the credentials and send the access request."""

    def __init__(self, *, app) -> None:
        """
        Args:
            app: The app.
        """
        super().__init__(app=app, path="/login", description="Sign in to continue", add_backward_parent=False, add_backward_children=False, add_current_parent=False, add_current_children=False, add_forward_parent=False, add_forward_children=False)

    def content(self) -> Component:
        """Builds the card with the form, the guest link of a public app and the request button of an app with a contact."""
        app = self.app
        children = [
            html.Img(src=app.asset("Images/logo.png"), className="app-login-logo"),
            html.H1(app._name_, className="app-login-title"),
            html.P("Enter your credentials to continue", className="app-login-subtitle"),
            html.Form([
                *InputAPI(id=app.GLOBAL_LOGINPAGE_USER_ID, placeholder="Username", type="text", name="username", autocomplete="username", classname="app-login-input").build(),
                *InputAPI(id=app.GLOBAL_LOGINPAGE_PASS_ID, placeholder="Password", type="password", name="password", autocomplete="current-password", submits=0, classname="app-login-input").build(),
                *ButtonAPI(id=app.GLOBAL_LOGINPAGE_SUBMIT_ID, background="primary", clicks=0, type="button", classname="app-login-submit", label=self._icon_("bi bi-box-arrow-in-right", "Sign In")).build(),
            ], className="app-login-form"),
        ]
        if not app._private_():
            children.append(dcc.Link([html.I(className="bi bi-person-badge"), html.Span("Continue as Guest")], href=app._endpoint_, className="app-login-guest"))
        if app._contact_:
            children.append(html.Div([
                html.Span("Need an account?", className="app-login-hint"),
                *ButtonAPI(id=app.GLOBAL_LOGINPAGE_SIGNUP_ID, background="link", clicks=0, type="button", classname="app-login-signup", label=self._icon_("bi bi-person-plus", "Request Access")).build(),
            ], className="app-login-signup-row"))
        return html.Div(html.Div(children, className="app-login-card"), className="app-login-page")