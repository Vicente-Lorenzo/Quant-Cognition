"""Tests for the generic V1 sign-in page: sign-in, autoload, restore, identity and the gate."""
import json

import dash
import pytest
from dash import html
from dash.exceptions import PreventUpdate

import Library.App.V1 as V1
from Library.App.V1 import AppAPI, PageAPI, LoginAPI, InjectionType
from Library.App.V1.Login import Entry
from Library.Utility.Path import inspect_module
from Tests.App.V1.Harness import RecorderAPI

ASSETS = inspect_module(V1.__file__) / "Assets"

class RegistryAPI:
    """Fakes a directory: `jdoe` signs in with `pw`, `nobody` finds it unreachable, `locked` is locked; tokens are `signed:<user>`."""

    PROFILES = {"jdoe": {"Name": "Doe, Jane Mary", "Email": "jdoe@example.test", "Team": "Quant", "Title": "Analyst", "Extra": "x"}, "nobody": {}, "locked": {"Name": "Locked User", "Locked": True}}

    @staticmethod
    def authenticate(user: str, password: str) -> dict | None:
        """Returns the user's profile for the right password, `None` otherwise."""
        return RegistryAPI.PROFILES.get(user) if password == "pw" else None

    @staticmethod
    def sign(user: str) -> str:
        """Signs a user."""
        return f"signed:{user}"

    @staticmethod
    def verify(token: str) -> str | None:
        """Verifies a token."""
        return token.split(":", 1)[1] if token.startswith("signed:") else None

class WelcomePageAPI(PageAPI):
    """A plain page."""

    def content(self) -> list:
        """Shows a fixed line."""
        return [html.Div("welcome")]

class GatedAppAPI(AppAPI):
    """Links a welcome page, a reports page and the login page."""

    def __init__(self, login: bool = True, verify: bool = True, **kwargs) -> None:
        self._login_kwargs_ = dict(authenticate=RegistryAPI.authenticate, sign=RegistryAPI.sign, **({"verify": RegistryAPI.verify} if verify else {}), **kwargs)
        self._with_login_ = login
        self.synced: list = []
        super().__init__(name="Gated", port=8196)

    def pages(self) -> None:
        """Links the pages."""
        self.link(WelcomePageAPI(app=self, path="/welcome", button="Welcome"))
        self.link(WelcomePageAPI(app=self, path="/reports", button="Reports"))
        if self._with_login_: self.link(LoginAPI(app=self, **self._login_kwargs_))

    def sync(self, profile: dict) -> None:
        """Records the profile hook."""
        self.synced.append(profile)

def build(**kwargs) -> tuple[GatedAppAPI, LoginAPI]:
    """Builds the gated app and returns its login page, with toasts and logs recorded."""
    app = GatedAppAPI(**kwargs)
    page = app._pages_["/login/"]
    page._log_ = RecorderAPI()
    return app, page

def toasts(app: AppAPI) -> list[str]:
    """Drains the toast messages raised outside a request."""
    return [toast.children[0] if isinstance(toast.children, list) else toast.children for toast in app.notify.stream()]

class TestLogin:
    """Sign-in outcomes."""

    def test_success_keeps_only_the_user_and_a_signed_token(self):
        app, page = build()
        local, session, user_invalid, password_invalid, target = page._login_callback_(1, 0, 0, " jdoe ", "pw", {}, {})
        assert local == {"User": "jdoe"} and session["Auth Verified"] == "jdoe" and session["Auth Token"] == "signed:jdoe"
        assert "pw" not in json.dumps([local, session]) and target == "/welcome" and (user_invalid, password_invalid) == (False, False)
        assert toasts(app) == ["Signed in"] and app.synced == [RegistryAPI.PROFILES["jdoe"]]

    def test_password_left_by_an_older_version_is_dropped(self):
        _, page = build()
        assert "Password" not in page._login_callback_(1, 0, 0, "jdoe", "pw", {"User": "old", "Password": "pw"}, {})[0]

    def test_rejected_credentials_mark_the_fields(self):
        app, page = build()
        assert page._login_callback_(1, 0, 0, "jdoe", "bad", {}, {}) == (dash.no_update, dash.no_update, True, True, dash.no_update)
        assert toasts(app) == ["Login Failed: Rejected user or password"]

    def test_missing_password_and_missing_trigger_prevent(self):
        app, page = build()
        with pytest.raises(PreventUpdate): page._login_callback_(1, 0, 0, "jdoe", " ", {}, {})
        assert toasts(app) == ["Login Failed: Missing user or password"]
        with pytest.raises(PreventUpdate): page._login_callback_(0, 0, 0, "jdoe", "pw", {}, {})

    def test_enter_in_a_field_signs_in(self):
        _, page = build()
        assert page._login_callback_(None, 0, 1, "jdoe", "pw", {}, {})[1]["Auth Verified"] == "jdoe"

    def test_unreachable_directory_gives_a_limited_identity(self):
        app, page = build()
        session = page._login_callback_(1, 0, 0, "nobody", "pw", {}, {})[1]
        assert session["Auth Verified"] == "nobody" and "Name" not in session and app.synced == []
        assert toasts(app) == ["Login: Directory unreachable · limited identity", "Signed in"]

    def test_locked_account_warns(self):
        app, page = build()
        page._login_callback_(1, 0, 0, "locked", "pw", {}, {})
        assert "Login: Account marked as locked" in toasts(app)

    def test_parked_intent_wins_and_unknown_falls_back(self):
        _, page = build()
        assert page._login_callback_(1, 0, 0, "jdoe", "pw", {}, {"Auth Redirect": "/reports"})[4] == "/reports"
        result = page._login_callback_(1, 0, 0, "jdoe", "pw", {}, {"Auth Redirect": "/nowhere"})
        assert result[4] == "/welcome" and "Auth Redirect" not in result[1]

    def test_failing_profile_hook_never_blocks(self):
        app, page = build()
        def fail(profile): raise RuntimeError("Down")
        app.sync = fail
        assert page._login_callback_(1, 0, 0, "jdoe", "pw", {}, {})[1]["Auth Verified"] == "jdoe"
        assert page._log_.at("Warning") == ["Login Hook: Failed · RuntimeError: Down"]

class TestFields:
    """Autoload, the password toggle and the labels."""

    def test_autoload_fills_the_user_and_purges_a_password(self):
        _, page = build()
        assert page._autoload_callback_("/login", {"User": "jdoe"}) == ("jdoe", dash.no_update)
        assert page._autoload_callback_("/login/", {"User": "jdoe", "Password": "pw"}) == ("jdoe", {"User": "jdoe"})
        assert page._log_.at("Info") == ["Login Autoload: Purged · Stored password"] and "pw" not in page._log_.text()
        with pytest.raises(PreventUpdate): page._autoload_callback_("/welcome", {"User": "jdoe"})

    def test_password_toggle(self):
        _, page = build()
        assert page._reveal_callback_(True) == "text" and page._reveal_callback_(False) == "password"

    def test_labels_come_from_the_arguments(self):
        _, page = build(user_label="Login Name", password_label="Secret", title="Welcome", subtitle="Use your account")
        rendered = json.dumps(page._content_[0].to_plotly_json(), default=str)
        for label in ("Login Name", "Secret", "Welcome", "Use your account"): assert label in rendered

class TestRestore:
    """Restoring the identity from the cookie."""

    def _restore_(self, page, session, cookie: str | None = "signed:jdoe"):
        headers = {"Cookie": f"auth={cookie}"} if cookie else {}
        with page.app.app.server.test_request_context(headers=headers):
            return page._restore_callback_("/welcome", session)

    def test_cookie_token_restores_the_identity(self):
        _, page = build()
        assert self._restore_(page, {})["Auth Verified"] == "jdoe"

    def test_rejected_token_is_stamped_for_the_gate(self):
        _, page = build()
        assert self._restore_(page, {}, "forged")["Auth Token"] is None
        assert page._log_.at("Info") == ["Login Restore: Rejected · Invalid token"]

    def test_verified_session_and_stamped_token_are_left_alone(self):
        _, page = build()
        with pytest.raises(PreventUpdate): self._restore_(page, {"Auth Verified": "jdoe"})
        with pytest.raises(PreventUpdate): self._restore_(page, {"Auth Token": None})

    def test_missing_cookie_prevents(self):
        _, page = build()
        with pytest.raises(PreventUpdate): self._restore_(page, {}, None)

    def test_without_verify_nothing_is_restored(self):
        _, page = build(verify=False)
        with pytest.raises(PreventUpdate): self._restore_(page, {})

class TestIdentity:
    """The identity card and the profile fields."""

    def test_nobody_signed_in(self):
        _, page = build()
        assert page.identity({}) == [] and page.identity(None) == []

    def test_signed_in_card(self):
        _, page = build()
        session = page._login_callback_(1, 0, 0, "jdoe", "pw", {}, {})[1]
        rendered = json.dumps(page.identity(session)[0].to_plotly_json(), default=str)
        for text in ("DM", "Signed in as", "Doe, Jane Mary", "Analyst", "Quant", "mailto:jdoe@example.test"): assert text in rendered
        assert "Profile unavailable" not in rendered

    def test_restored_identity_shows_the_user(self):
        _, page = build(user_label="Login Name")
        rendered = json.dumps(page.identity({"Auth Verified": "jdoe"})[0].to_plotly_json(), default=str)
        assert "jdoe" in rendered and "Profile unavailable" in rendered and "Login Name" in rendered

    def test_remember_keeps_only_the_generic_fields_present(self):
        session = LoginAPI.remember({}, RegistryAPI.PROFILES["jdoe"])
        assert set(session) == {"Name", "Email", "Team", "Title", "Signed In"} and len(session["Signed In"]) == 16

    def test_initials(self):
        assert LoginAPI.initials("Doe, Jane Mary") == "DM" and LoginAPI.initials("Jane") == "J" and LoginAPI.initials("") == "?"

    def test_session_keys_match_the_gate(self):
        gate = (ASSETS / "Callbacks" / "Gate.js").read_text(encoding="utf-8")
        for entry in (Entry.Verified, Entry.Intent, Entry.Token): assert f'"{entry.value}"' in gate

class TestGate:
    """The gate, the logout and the reset."""

    def _scripts_(self, app: AppAPI) -> list[str]:
        return [script for script in app.app._inline_scripts]

    def _resets_(self, app: AppAPI) -> int:
        contexts = [app, *app._pages_.values()]
        return len({(id(context), name) for context in contexts for cls in type(context).__mro__ for name, func in vars(cls).items() if getattr(func, "js", False) and InjectionType.coerce(getattr(func, "on_clean_reset", False)) is not InjectionType.Disabled})

    def test_gate_and_logout_are_rendered_with_the_login_cookie(self):
        app, _ = build(cookie="session_auth")
        scripts = "\n".join(self._scripts_(app))
        assert 'const cookie = "session_auth";' in scripts and '"session_auth" + "=; path=/; max-age=0' in scripts and "const login = \"/login\"" in scripts

    def test_shared_scripts_carry_no_cookie_name(self):
        for name in ("Gate.js", "Logout.js"):
            script = (ASSETS / "Callbacks" / name).read_text(encoding="utf-8")
            assert "LOGIN_COOKIE" in script and '"auth"' not in script

    def test_reset_script_holds_no_cookie(self):
        assert "cookie" not in (ASSETS / "Callbacks" / "Reset.js").read_text(encoding="utf-8")

    def test_reset_clears_the_cookie_only_with_a_login_page(self):
        assert self._resets_(build()[0]) == 2 and self._resets_(GatedAppAPI(login=False)) == 1

    def test_login_page_is_registered(self):
        app, page = build()
        assert isinstance(page, LoginAPI) and page.anchor == "/login" and any("Gate" in script or "Auth Token" in script for script in self._scripts_(app))