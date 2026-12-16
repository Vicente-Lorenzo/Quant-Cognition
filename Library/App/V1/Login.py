"""A generic sign-in page for V1 apps: `LoginAPI` signs in through callables, restores the identity from a cookie and gates every page.

The browser keeps only the user name and a signed token, never the password. Authentication, signing and verification are
callables passed in, so the page carries no directory, cookie convention or branding of its own.
"""
import json
from datetime import datetime
from typing import Callable

import dash
import flask
from dash import html
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate

from Library.App.V1 import AppType
from Library.App.V1.Page import PageAPI
from Library.App.V1.Component import Component, TextAPI, ButtonAPI
from Library.App.V1.Callback import ComponentID, Output, Input, State, InjectionType, clientside_callback, serverside_callback
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Typing import MISSING, Missing

class Entry(EnumerationAPI):
    """The browser store keys the sign-in reads and writes; `Gate.js` spells the session ones verbatim."""

    User = "User"
    Password = "Password"
    Verified = "Auth Verified"
    Intent = "Auth Redirect"
    Token = "Auth Token"
    Name = "Name"
    Email = "Email"
    Team = "Team"
    Office = "Office"
    Title = "Title"
    Signed = "Signed In"

class LoginAPI(PageAPI[AppType]):
    """
    A sign-in page that stores only the user and a signed token, restores the identity from a cookie and gates the app.

    Linking it registers the gate (every other page redirects to it until the session is verified or a cookie exists), the
    cookie restore and the cookie clearing on Clean & Reset; an app without a login page gets none of them.

    Args:
        app: The app.
        authenticate: `(user, password)` to a profile dict, `{}` when the directory is unreachable, or `None` when the
            credentials are rejected.
        sign: `(user)` to the token kept in the session and the cookie.
        verify: `(token)` to the user, or `None` for a rejected token; without it the identity is never restored.
        path: The page path.
        next_path: Where a sign-in goes when no known page was parked as its intent.
        title: The card title.
        subtitle: An optional line under the title.
        user_label: The user field label, also the identity's user row label.
        user_placeholder: The user field placeholder.
        password_label: The password field label.
        password_placeholder: The password field placeholder.
        cookie: The cookie holding the signed token.
        logo: Whether to show the `Images/logo.png` asset above the title, when one resolves.
    """

    # Placeholders the decorators below name at class-body time; each instance shadows them with real ids in ids()
    USER_INPUT_ID: dict | ComponentID = ComponentID()
    PASSWORD_INPUT_ID: dict | ComponentID = ComponentID()
    LOGIN_BUTTON_ID: dict | ComponentID = ComponentID()
    SHOW_PASSWORD_ID: dict | ComponentID = ComponentID()

    def __init__(self, *,
                 app: AppType,
                 authenticate: Callable[[str, str], dict | None],
                 sign: Callable[[str], str],
                 verify: Callable[[str], str | None] | Missing = MISSING,
                 path: str = "/login",
                 next_path: str = "/welcome",
                 title: str = "Sign in",
                 subtitle: str | Missing = MISSING,
                 user_label: str = "User",
                 user_placeholder: str = "User",
                 password_label: str = "Password",
                 password_placeholder: str = "Password",
                 cookie: str = "auth",
                 logo: bool = True) -> None:
        """Keeps the sign-in callables and the card's texts; the class docstring lists the arguments."""
        # Before sign-in every link leads back here through the gate, and the buttons would show a signed-out visitor the page tree
        super().__init__(
            app=app,
            path=path,
            button=title,
            description=title,
            add_backward_parent=False,
            add_backward_children=False,
            add_current_parent=False,
            add_current_children=False,
            add_forward_parent=False,
            add_forward_children=False
        )
        self._authenticate_: Callable[[str, str], dict | None] = authenticate
        self._sign_: Callable[[str], str] = sign
        self._verify_: Callable[[str], str | None] | Missing = verify
        self._next_path_: str = next_path
        self._title_: str = title
        self._subtitle_: str | Missing = subtitle
        self._user_label_: str = user_label
        self._user_placeholder_: str = user_placeholder
        self._password_label_: str = password_label
        self._password_placeholder_: str = password_placeholder
        self._cookie_: str = cookie
        self._logo_: bool = logo

    @staticmethod
    def _row_(icon: str, label: str, value) -> Component:
        """
        Builds one labeled identity row, led by a Bootstrap icon.

        Args:
            icon: The Bootstrap icon class, such as `bi-people`.
            label: The row label.
            value: The row value, text or a component.

        Returns:
            The row.
        """
        return html.Div([html.I(className=f"bi {icon} icon"), html.Span(label, className="label"), html.Span(value, className="value")], className="row")

    def _script_(self, *, path: str) -> str:
        """
        Fills a shared login script template with this page's cookie and anchor.

        Args:
            path: The script asset path.

        Returns:
            The script, with `LOGIN_COOKIE` and `LOGIN_ANCHOR` replaced by JSON string literals.
        """
        return self.app.asset(path=path, url=False).replace("LOGIN_COOKIE", json.dumps(self._cookie_)).replace("LOGIN_ANCHOR", json.dumps(self.anchor))

    def _target_(self, intent: str | None) -> str:
        """
        Decides where a successful sign-in goes.

        Args:
            intent: The browser path parked by the gate, or `None`.

        Returns:
            The intent when it names a known page, otherwise `next_path`, as a browser path.
        """
        if intent:
            _, page = self.app.locate(endpoint=self.app.endpointize(path=intent, relative=False))
            if page and page is not self: return self.app.anchorize(path=intent, relative=False)
        return self.app.anchorize(path=self._next_path_, relative=True)

    @staticmethod
    def initials(name: str) -> str:
        """
        Abbreviates a name for the identity avatar: the first letters of its first and last words.

        Args:
            name: A display name, in either `First Last` or `Last, First Middle` form.

        Words that do not start with a letter, such as a parenthesized tag, are skipped.

        Returns:
            One or two uppercase letters, or `?` for a name with no word that starts with a letter.
        """
        words = [word for word in str(name or "").replace(",", " ").split() if word[:1].isalpha()]
        if not words: return "?"
        return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()

    @staticmethod
    def remember(session: dict, profile: dict | None) -> dict:
        """
        Copies the generic profile fields into the session and stamps the sign-in time.

        Args:
            session: The session store data, updated in place.
            profile: The profile `authenticate` returned; only `Name`, `Email`, `Team`, `Office` and `Title` are kept,
                whatever their value, so a field the profile clears overwrites one left by an earlier sign-in.

        Returns:
            The session.
        """
        profile = profile or {}
        if Entry.Name.value in profile: session[Entry.Name.value] = profile[Entry.Name.value]
        if Entry.Email.value in profile: session[Entry.Email.value] = profile[Entry.Email.value]
        if Entry.Team.value in profile: session[Entry.Team.value] = profile[Entry.Team.value]
        if Entry.Office.value in profile: session[Entry.Office.value] = profile[Entry.Office.value]
        if Entry.Title.value in profile: session[Entry.Title.value] = profile[Entry.Title.value]
        session[Entry.Signed.value] = datetime.now().strftime("%Y-%m-%d %H:%M")
        return session

    def identity(self, session: dict | None) -> list[Component]:
        """
        Renders the signed-in identity card for any page.

        Args:
            session: The session store data.

        Returns:
            Nothing until the session is verified; otherwise the head (initials avatar, name or user, title) and the rows:
            the user, then the team, office, email and sign-in time, or `Profile unavailable` when no profile was kept.
        """
        session = session or {}
        user = session.get(Entry.Verified.value)
        if not user: return []
        name = session.get(Entry.Name.value) or user
        who = [html.Small("Signed in as", className="caption"), html.B(name, className="name")]
        if session.get(Entry.Title.value): who.append(html.Small(session[Entry.Title.value], className="title"))
        head = html.Div([html.Div(self.initials(name), className="avatar"), html.Div(who, className="who")], className="head")
        rows = [self._row_("bi-person-badge", self._user_label_, user)]
        if not any(session.get(entry.value) for entry in (Entry.Name, Entry.Email, Entry.Team, Entry.Office, Entry.Title)):
            rows.append(html.Div([html.I(className="bi bi-exclamation-triangle icon"), html.Span("Profile unavailable")], className="row muted"))
        if session.get(Entry.Team.value): rows.append(self._row_("bi-people", "Team", session[Entry.Team.value]))
        if session.get(Entry.Office.value): rows.append(self._row_("bi-geo-alt", "Office", session[Entry.Office.value]))
        if session.get(Entry.Email.value): rows.append(self._row_("bi-envelope", "Email", html.A(session[Entry.Email.value], href=f"mailto:{session[Entry.Email.value]}")))
        if session.get(Entry.Signed.value): rows.append(self._row_("bi-clock-history", "Signed In", session[Entry.Signed.value]))
        return [html.Div([head, *rows], className="identity")]

    def ids(self) -> None:
        """Registers the sign-in form's ids."""
        self.USER_INPUT_ID: dict = self.register(type="input", name="user")
        self.PASSWORD_INPUT_ID: dict = self.register(type="input", name="password")
        self.LOGIN_BUTTON_ID: dict = self.register(type="button", name="login")
        self.SHOW_PASSWORD_ID: dict = self.register(type="button", name="password")

    def content(self) -> list[Component]:
        """Builds the sign-in card: the logo when set and resolvable, the title, the subtitle, both fields (the password with its eye toggle) and the button."""
        card = []
        if self._logo_:
            # A deployment without a logo asset still gets a working page
            try: card.append(html.Img(src=self.app.asset(path="Images/logo.png", url=True), className="logo"))
            except RuntimeError: self._log_.debug(lambda: "Login Content: Skipped · No logo asset")
        card.append(html.H2(self._title_, className="title"))
        if self._subtitle_: card.append(html.P(self._subtitle_, className="subtitle"))
        card.append(html.Div([dbc.Label(self._user_label_), dbc.Input(id=self.USER_INPUT_ID, type="text", placeholder=self._user_placeholder_, autoComplete="username", n_submit=0)], className="field"))
        # The eye toggle sits inside the right end of the password field, where it is expected
        field = dbc.Input(id=self.PASSWORD_INPUT_ID, type="password", placeholder=self._password_placeholder_, autoComplete="current-password", n_submit=0)
        reveal = dbc.Button(html.I(className="bi bi-eye-slash"), id=self.SHOW_PASSWORD_ID, color="link", size="sm", n_clicks=0, className="reveal")
        card.append(html.Div([dbc.Label(self._password_label_), html.Div([field, reveal], className="secret")], className="field"))
        card.extend(ButtonAPI(id=self.LOGIN_BUTTON_ID, label=[TextAPI(text="Login")], background="primary", stylename="submit").build())
        return [html.Div(html.Div(card, className="card"), className="login")]

    def sidebar(self) -> list[Component]:
        """The login page has no sidebar."""
        return []

    # The global stores and location are named by string: they resolve on the app, and this module cannot import AppAPI
    @serverside_callback(
        Output("GLOBAL_LOCAL_STORAGE_ID", "data"),
        Output("GLOBAL_SESSION_STORAGE_ID", "data"),
        Output(USER_INPUT_ID, "invalid"),
        Output(PASSWORD_INPUT_ID, "invalid"),
        Output("GLOBAL_LOCATION_ID", "pathname"),
        Output(USER_INPUT_ID, "valid"),
        Output(PASSWORD_INPUT_ID, "valid"),
        Input(LOGIN_BUTTON_ID, "n_clicks"),
        Input(USER_INPUT_ID, "n_submit"),
        Input(PASSWORD_INPUT_ID, "n_submit"),
        State(USER_INPUT_ID, "value"),
        State(PASSWORD_INPUT_ID, "value"),
        State("GLOBAL_LOCAL_STORAGE_ID", "data"),
        State("GLOBAL_SESSION_STORAGE_ID", "data"),
        loading=True
    )
    def _login_callback_(self, clicks, user_submits, password_submits, user, password, local, session):
        """
        Signs in on the button or on Enter in either field.

        The local store keeps only the user (a password left by an older version is dropped); the session gets the
        verified user, the signed token and the generic profile; the browser goes to the parked intent or `next_path`.
        Both fields turn valid on success and invalid on rejection; the loading overlay covers the card meanwhile, so a
        slow directory call cannot be sent twice.
        """
        if not (clicks or user_submits or password_submits): raise PreventUpdate
        # The password is sent exactly as typed, since a space may be part of it
        user, password = (user or "").strip(), password or ""
        if not user or not password.strip():
            self.app.notify.warning("Login Failed: Missing user or password")
            raise PreventUpdate
        profile = self._authenticate_(user, password)
        if profile is None:
            self.app.notify.error("Login Failed: Rejected user or password")
            self._log_.info(lambda: "Login: Rejected · Invalid credentials")
            return dash.no_update, dash.no_update, True, True, dash.no_update, False, False
        if not profile: self.app.notify.warning("Login: Directory unreachable · limited identity")
        elif profile.get("Locked"): self.app.notify.warning("Login: Account marked as locked")
        if profile:
            # A deployment's profile hook must never block a sign-in that already succeeded
            try: self.app.sync(profile)
            except Exception as error: self._log_.warning(lambda error=error: f"Login Hook: Failed · {type(error).__name__}: {error}")
        local = dict(local or {})
        local.pop(Entry.Password.value, None)
        local[Entry.User.value] = user
        session = dict(session or {})
        intent = session.pop(Entry.Intent.value, None)
        session[Entry.Verified.value] = user
        session[Entry.Token.value] = self._sign_(user)
        self.remember(session, profile)
        self.app.notify.info("Signed in")
        self._log_.info(lambda: f"Login: Completed ({user})")
        return local, session, False, False, self._target_(intent), True, True

    @serverside_callback(
        Output(PASSWORD_INPUT_ID, "type"),
        Output(SHOW_PASSWORD_ID, "children"),
        Input(SHOW_PASSWORD_ID, "n_clicks"),
        State(PASSWORD_INPUT_ID, "type")
    )
    def _reveal_callback_(self, clicks, kind):
        """Flips the password field between hidden and shown on each click of the eye, and the eye icon with it."""
        if not clicks: raise PreventUpdate
        return ("text", html.I(className="bi bi-eye")) if kind == "password" else ("password", html.I(className="bi bi-eye-slash"))

    @serverside_callback(
        Output(USER_INPUT_ID, "value"),
        Output("GLOBAL_LOCAL_STORAGE_ID", "data"),
        State("GLOBAL_LOCATION_ID", "pathname"),
        State("GLOBAL_LOCAL_STORAGE_ID", "data"),
        on_route=InjectionType.Hidden,
        loading=True
    )
    def _autoload_callback_(self, pathname, local):
        """Fills the user field from the local store on the login page, purging a password stored by an older version."""
        if self.app.endpointize(path=pathname or "/", relative=False) != self.endpoint: raise PreventUpdate
        local = dict(local or {})
        if Entry.Password.value not in local: return local.get(Entry.User.value, dash.no_update), dash.no_update
        local.pop(Entry.Password.value)
        self._log_.info(lambda: "Login Autoload: Purged · Stored password")
        return local.get(Entry.User.value, dash.no_update), local

    @serverside_callback(
        Output("GLOBAL_SESSION_STORAGE_ID", "data"),
        Input("GLOBAL_LOCATION_ID", "pathname"),
        State("GLOBAL_SESSION_STORAGE_ID", "data"),
        on_init=InjectionType.Hidden
    )
    def _restore_callback_(self, pathname, session):
        """
        Restores the identity from the cookie when the session has none, on any page.

        A rejected token stamps `Auth Token = None`, which the gate reads as "sign in again"; a verified session, a token
        already stamped, a missing cookie or a page without `verify` leave everything alone.
        """
        if not self._verify_: raise PreventUpdate
        session = dict(session or {})
        if session.get(Entry.Verified.value): raise PreventUpdate
        if Entry.Token.value in session and session[Entry.Token.value] is None: raise PreventUpdate
        token = flask.request.cookies.get(self._cookie_) if flask.has_request_context() else None
        if not token: raise PreventUpdate
        user = self._verify_(token)
        if not user:
            session[Entry.Token.value] = None
            self._log_.info(lambda: "Login Restore: Rejected · Invalid token")
            return session
        session[Entry.Verified.value] = user
        self._log_.debug(lambda: "Login Restore: Completed")
        return session

    @clientside_callback(
        Output("GLOBAL_SESSION_STORAGE_ID", "data"),
        Input("GLOBAL_LOCATION_ID", "pathname"),
        Input("GLOBAL_SESSION_STORAGE_ID", "data"),
        State("GLOBAL_LOCATION_ID", "search"),
        on_init=InjectionType.Hidden
    )
    def _gate_callback_(self):
        """Gates every page in the browser (`Gate.js`), keeping the cookie in step with the session token."""
        return self._script_(path="Callbacks/Gate.js")

    @clientside_callback(
        on_clean_reset=InjectionType.Hidden
    )
    def _logout_callback_(self):
        """Clears the sign-in cookie on Clean & Reset (`Logout.js`)."""
        return self._script_(path="Callbacks/Logout.js")