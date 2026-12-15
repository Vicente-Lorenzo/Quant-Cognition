"""Tests for the V1 app shell: callback timing, the deploy version, stale callbacks, ids, hosting, prefixes, mounting and the asset overlay."""
import json
import time
import base64
import warnings

import dash
import pytest
from dash.exceptions import PreventUpdate
from starlette.routing import Match
from starlette.middleware.wsgi import build_environ

import Library.App.V1 as V1
from Library.App.V1 import AppAPI, HostingAPI, HubAPI, StorageAPI
from Library.App.V1.Callback import ComponentID, Output, Input, serverside_callback
from Library.Utility.Path import inspect_module
from Tests.App.V1.Harness import RecorderAPI, EchoAppAPI, EchoPageAPI, output_key

LIBRARY_ASSETS = inspect_module(V1.__file__) / "Assets"

def dispatch(app: AppAPI, key: str, value, *, headers: dict = None):
    """Posts one callback update for a single-input callback with one output or none through the Flask server."""
    spec = app.app.callback_map[key]
    # A callback without outputs is keyed by a bare hash, with no `<id>.<property>` to split
    outputs = [] if spec.get("no_output") else {"id": json.loads(key.rsplit(".", 1)[0]), "property": key.rsplit(".", 1)[1]}
    payload = {
        "output": key,
        "outputs": outputs,
        "inputs": [{"id": json.loads(spec["inputs"][0]["id"]), "property": spec["inputs"][0]["property"], "value": value}],
        "changedPropIds": [f"{spec['inputs'][0]['id']}.{spec['inputs'][0]['property']}"],
        "state": []
    }
    return app.app.server.test_client().post(f"{app.app.config.requests_pathname_prefix}_dash-update-component", json=payload, headers=headers or {})

def serve(app: AppAPI, path: str) -> tuple[str, str, bytes]:
    """Serves one GET through the real Starlette mount, returning the mount path, the status and the body."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        mount = next(route for route in app.mount().routes if type(route).__name__ == "Mount")
    scope = {"type": "http", "method": "GET", "path": path, "root_path": "", "query_string": b"", "headers": [], "http_version": "1.1", "scheme": "http", "server": ("testserver", 80), "client": ("testclient", 1)}
    match, child = mount.matches(scope)
    assert match == Match.FULL
    environ = build_environ({**scope, **child}, b"")
    status = {}
    def start(code, headers, exc_info=None):
        """Keeps the status the WSGI app starts its response with."""
        status["code"] = code
    body = b"".join(app.app.server.wsgi_app(environ, start))
    return mount.path, status["code"], body

class TestTiming:
    """Server callbacks are timed, with slow and failed runs promoted."""

    def _timed_(self, func, *, slow: float = 1.0):
        """Returns an app with a recording logger and the function wrapped by its callback timing."""
        app = EchoAppAPI(slow_callback=slow)
        app._log_ = RecorderAPI()
        return app, app._time_callback_("EchoAppAPI", "_probe_", func)

    def test_fast_callback_logs_at_debug(self):
        """A callback under the slow threshold logs at Debug only."""
        app, timed = self._timed_(lambda: 1)
        assert timed() == 1
        assert app._log_.at("Info") == [] and any(line.startswith("Callback EchoAppAPI._probe_: Completed") for line in app._log_.at("Debug"))

    def test_slow_callback_logs_at_info_with_the_requester(self, monkeypatch):
        """A callback over the slow threshold logs at Info, naming who asked for it."""
        app, timed = self._timed_(lambda: time.sleep(0.02), slow=0.01)
        monkeypatch.setattr(app, "requester", lambda: "jdoe")
        timed()
        [line] = app._log_.at("Info")
        assert line.startswith("Callback EchoAppAPI._probe_: Slow · Completed · ") and line.endswith("s · jdoe")

    def test_raising_callback_logs_at_error_and_reraises(self):
        """A failure logs its type and message at Error and still reaches the caller."""
        def fail():
            """Raises the error the log line must name."""
            raise ValueError("Boom")
        app, timed = self._timed_(fail)
        with pytest.raises(ValueError, match="Boom"): timed()
        [line] = app._log_.at("Error")
        assert line.startswith("Callback EchoAppAPI._probe_: Failed · ValueError: Boom · ")

    def test_prevent_update_is_reported_as_prevented(self):
        """`PreventUpdate` is a normal outcome: logged at Debug, never at Error, and re-raised for Dash."""
        def prevent():
            """Stops the update as a callback would."""
            raise PreventUpdate
        app, timed = self._timed_(prevent)
        with pytest.raises(PreventUpdate): timed()
        assert app._log_.at("Error") == [] and any("Prevented" in line for line in app._log_.at("Debug"))

    def test_dispatched_callback_is_timed(self):
        """A callback reached through a real Dash request is timed too."""
        app = EchoAppAPI()
        app._log_ = RecorderAPI()
        response = dispatch(app, output_key(app, '"name":"echo","page":"global"'), 5)
        assert response.status_code == 200 and '"stamp":5' in response.get_data(as_text=True)
        assert any(line.startswith("Callback EchoAppAPI._echo_callback_: Completed") for line in app._log_.at("Debug"))

class TestRequester:
    """The requester comes from the hosting."""

    def test_default_hosting_has_no_requester(self):
        """The local hosting names no requester."""
        assert EchoAppAPI().requester() == ""

    def test_hosting_subclass_reaches_the_app(self):
        """The app reports the requester its hosting names."""
        class NamedAPI(HostingAPI):
            """A hosting that always names the same user."""
            def requester(self) -> str:
                """Returns the fixed user."""
                return "jdoe"
        assert EchoAppAPI(hosting=NamedAPI()).requester() == "jdoe"

class TestVersion:
    """The deploy token, its route and the client check."""

    def test_token_is_stable_and_follows_the_callback_graph(self):
        """Two instances of one app share the token; one more callback changes it."""
        first, second = EchoAppAPI(), EchoAppAPI()
        assert len(first._version_["token"]) == 16 and first._version_["token"] == second._version_["token"]
        class MoreAPI(EchoAppAPI):
            """The echo app with one callback more."""
            MORE_ID = ComponentID()
            def ids(self) -> None:
                """Registers the extra store."""
                super().ids()
                self.MORE_ID = self.register(type="storage", name="more")
            @serverside_callback(Output(MORE_ID, "data"), Input(MORE_ID, "modified_timestamp"))
            def _more_callback_(self, stamp):
                """Writes an empty store; only its presence in the callback graph matters."""
                return {}
        assert MoreAPI()._version_["token"] != first._version_["token"]

    def test_route_serves_the_token_uncached(self):
        """The version route answers the app's token with caching forbidden."""
        app = EchoAppAPI()
        response = app.app.server.test_client().get("/_version_")
        assert response.status_code == 200 and response.get_data(as_text=True) == app._version_["token"]
        assert response.headers["Cache-Control"] == "no-store" and app._version_["url"] == "/_version_"

    def test_client_check_targets_the_version_store(self):
        """The browser check is registered on the version store and draws the reload notice."""
        app = EchoAppAPI()
        assert any('"name":"version"' in key for key in app.app.callback_map)
        assert "version-notice" in (LIBRARY_ASSETS / "Callbacks" / "Version.js").read_text(encoding="utf-8")

class TestStale:
    """Callbacks the server no longer has answer 204."""

    def test_unknown_output_gets_no_content(self):
        """A request for an output no callback has is answered 204, not 500."""
        app = EchoAppAPI()
        response = app.app.server.test_client().post("/_dash-update-component", json={"output": "gone.data", "inputs": []})
        assert response.status_code == 204

    def test_known_output_still_dispatches(self):
        """A request for a registered output runs its callback."""
        app = EchoAppAPI()
        assert dispatch(app, output_key(app, '"name":"echo","page":"global"'), 3).status_code == 200

class TestStorageLogging:
    """The global store callbacks log keys only, at Debug."""

    def test_password_never_reaches_info_nor_any_level_by_value(self):
        """A stored password is logged by key only, at Debug, whatever store holds it."""
        app = EchoAppAPI()
        app._log_ = RecorderAPI()
        for callback in (app._global_async_update_memory_callback_, app._global_async_update_session_callback_, app._global_async_update_local_callback_):
            callback({"User": "jdoe", "Password": "s3cret"})
        assert app._log_.at("Info") == []
        assert "s3cret" not in app._log_.text() and "Global Local Storage: Updated (Password · User)" in app._log_.at("Debug")

    def test_non_dict_data_is_described_by_type(self):
        """A list is described by its type and length, and no data as `Empty`."""
        assert StorageAPI.describe(["a", "b"]) == "Updated (list · 2)" and StorageAPI.describe({}) == "Empty"

    def test_empty_store_counts_a_clean(self):
        """An emptied global store steps its clean counter and logs `Empty` at Debug."""
        app = EchoAppAPI()
        app._log_ = RecorderAPI()
        before = app._injector_.on_clean_memory.index
        app._global_async_update_memory_callback_({})
        assert app._injector_.on_clean_memory.index == before + 1 and app._log_.records == [("Debug", "Global Memory Storage: Empty")]

    def test_dispatched_store_update_stays_out_of_info(self):
        """A store update sent through a real Dash request is logged by key only, at Debug."""
        app = EchoAppAPI()
        app._log_ = RecorderAPI()
        key = next(key for key, spec in app.app.callback_map.items() if spec.get("no_output") and '"name":"local"' in spec["inputs"][0]["id"])
        assert dispatch(app, key, {"Password": "s3cret"}).status_code == 204
        assert "Global Local Storage: Updated (Password)" in app._log_.at("Debug") and app._log_.at("Info") == [] and "s3cret" not in app._log_.text()

class TestStream:
    """The shared stream callback and the app's panels."""

    def test_stream_prevents_when_idle(self):
        """No new element stops the update."""
        with pytest.raises(PreventUpdate): AppAPI._global_async_stream_callback_(logs=[], elements=[], limit=10)

    def test_stream_returns_the_tail_or_a_patch(self):
        """With nothing on screen the last `limit` elements are returned, otherwise a patch."""
        assert AppAPI._global_async_stream_callback_(logs=["a", "b", "c"], elements=[], limit=2) == ["b", "c"]
        assert isinstance(AppAPI._global_async_stream_callback_(logs=["c"], elements=["a", "b"], limit=2), dash.Patch)

    def test_no_terminal_panel(self):
        """The app declares no terminal panel."""
        assert not any("TERMINAL" in name for name in vars(AppAPI))

class TestIds:
    """Extra id fields are part of the identity and sorted."""

    def test_ids_differing_in_an_extra_field_register(self):
        """Two ids that differ only in an index are distinct components."""
        app = EchoAppAPI()
        assert app.register(type="row", name="item", index=1) != app.register(type="row", name="item", index=2)

    def test_same_id_twice_raises(self):
        """Registering an identical id again is an error."""
        app = EchoAppAPI()
        app.register(type="row", name="twice", index=1)
        with pytest.raises(RuntimeError, match="Duplicate"): app.register(type="row", name="twice", index=1)

    def test_kwarg_order_does_not_change_the_id(self):
        """The extra fields are sorted, so the call order never changes the id."""
        app = EchoAppAPI()
        assert json.dumps(app.identify(type="t", name="n", a=1, b=2)) == json.dumps(app.identify(type="t", name="n", b=2, a=1))

class TestRegistration:
    """Per-context callback wiring."""

    def test_same_page_class_twice_builds_its_own_running_ids(self):
        """Two pages of one class each get `running` outputs with their own ids, not the other's."""
        class TwoAPI(EchoAppAPI):
            """An app with two instances of the echo page."""
            def pages(self) -> None:
                """Links the echo page twice, at two paths."""
                self.link(EchoPageAPI(app=self, path="/echo", button="Echo"))
                self.link(EchoPageAPI(app=self, path="/other", button="Other"))
        app = TwoAPI()
        for page in ("/echo/", "/other/"):
            [spec] = [spec for spec in app.app._callback_list if f'"name":"echo","page":"{page}"' in spec["output"]]
            assert all(f'"page":"{page}"' in key for key in spec["running"]["running"])

    def test_page_callbacks_are_optional(self):
        """Page callbacks are registered as optional and app callbacks are not."""
        app = EchoAppAPI()
        [page] = [spec for spec in app.app._callback_list if '"name":"echo","page":"/echo/"' in spec["output"]]
        [glob] = [spec for spec in app.app._callback_list if '"name":"echo","page":"global"' in spec["output"]]
        assert page["optional"] is True and not glob["optional"]

    def test_default_poll_is_two_seconds(self):
        """The notification poll runs every two seconds by default."""
        assert EchoAppAPI()._high_frequency_interval_ == 2000

class TestLocation:
    """The root route resolves to `/`."""

    def test_root_route_resolves_to_slash(self):
        """The root path comes back as `/`, never as an empty pathname."""
        app = EchoAppAPI()
        location = {"index": -1, "history": []}
        trigger = {"index": 0, "counter": 0, "total": 0}
        outputs = app._global_async_update_location_callback_("/", location, trigger, trigger, trigger, trigger)
        assert outputs[0] == "/"

class TestHosting:
    """The hosting hook and the JupyterHub adapter."""

    @pytest.fixture
    def hub(self, monkeypatch):
        """Returns a function that places the process in a hub service, a single-user server or no hub at all."""
        def place(prefix: str = "", service: str = ""):
            """Sets the hub's two variables, clearing whatever the machine running the tests has."""
            monkeypatch.delenv("JUPYTERHUB_SERVICE_PREFIX", raising=False)
            monkeypatch.delenv("JUPYTERHUB_SERVICE_NAME", raising=False)
            if prefix: monkeypatch.setenv("JUPYTERHUB_SERVICE_PREFIX", prefix)
            if service: monkeypatch.setenv("JUPYTERHUB_SERVICE_NAME", service)
        return place

    def test_default_passes_through_with_no_requester(self):
        """The local hosting returns the app's arguments unchanged, names nobody and strips nothing."""
        hosting = HostingAPI()
        assert hosting.resolve(log=RecorderAPI(), port=8050, protocol="http", domain="d", anchor="/a") == ("http", "d", "/a")
        assert hosting.requester() == "" and hosting.Stripped is False

    def test_hub_stripping_defaults(self):
        """Before the hub mode is detected, stripping is off unless the caller asks for it."""
        assert HubAPI().Stripped is False and HubAPI(stripped=True).Stripped is True

    def test_only_the_server_proxy_strips(self, hub):
        """Only a single-user server's proxy strips the prefix; a hub service and a local run do not."""
        modes = []
        for prefix, service in (("/services/report/", "report"), ("/user/jdoe/", ""), ("", "")):
            hub(prefix, service)
            hosting = HubAPI()
            hosting.resolve(log=RecorderAPI(), port=8050, protocol=None, domain=None, anchor=None)
            modes.append(hosting.Stripped)
        assert modes == [False, True, False]

    def test_explicit_stripping_overrides_the_server_mode(self, hub):
        """A stripping given by the caller survives the detection of a single-user server."""
        hub("/user/jdoe/")
        hosting = HubAPI(stripped=False)
        hosting.resolve(log=RecorderAPI(), port=8050, protocol=None, domain=None, anchor=None)
        assert hosting.Stripped is False

    def test_service_anchors_at_its_prefix(self, hub):
        """A hub service is served at its prefix, with the hosting's protocol and domain over the app's."""
        hub("/services/report/", "report")
        assert HubAPI(protocol="https", domain="hub.test").resolve(log=RecorderAPI(), port=8050, protocol="http", domain=None, anchor="/x") == ("https", "hub.test", "/services/report/")

    def test_server_anchors_at_its_proxy_route(self, hub):
        """A single-user server is served at its proxy route, which carries the port."""
        hub("/user/jdoe/")
        assert HubAPI().resolve(log=RecorderAPI(), port=8050, protocol="http", domain=None, anchor=None)[2] == "/user/jdoe/proxy/8050/"

    def test_outside_a_hub_arguments_pass_through(self, hub):
        """Outside a hub the app's arguments win, even over the hosting's own protocol."""
        hub()
        assert HubAPI(protocol="https").resolve(log=RecorderAPI(), port=8050, protocol="http", domain="d", anchor="/a") == ("http", "d", "/a")

    def test_requester_calls_the_callable_and_survives_failure(self):
        """The callable names the requester; a failing or missing one gives an empty name."""
        def fail():
            """Fails as an unreachable user lookup would."""
            raise RuntimeError("Down")
        assert HubAPI(requester=lambda: "jdoe").requester() == "jdoe" and HubAPI(requester=fail).requester() == "" and HubAPI().requester() == ""

    def test_hub_hosting_reaches_the_app(self, hub):
        """An app on a single-user server takes its Dash prefixes, protocol and domain from the hosting."""
        hub("/user/jdoe/")
        app = EchoAppAPI(port=8050, hosting=HubAPI(protocol="https", domain="hub.test"))
        assert app.app.config.requests_pathname_prefix == "/user/jdoe/proxy/8050/" and app.app.config.routes_pathname_prefix == "/"
        assert app._protocol_ == "https" and app._domain_address_ == "hub.test"

class TestPrefixes:
    """Routes follow the hosting, and the mount serves both modes."""

    def test_stripped_hosting_sets_only_the_request_prefix(self):
        """Behind a stripping proxy the browser requests under the anchor and Dash routes at `/`."""
        app = EchoAppAPI(anchor="/svc/app", hosting=HostingAPI(stripped=True))
        assert app.app.config.requests_pathname_prefix == "/svc/app/" and app.app.config.routes_pathname_prefix == "/"
        assert app._version_["url"] == "/svc/app/_version_"

    def test_full_hosting_sets_both_prefixes(self):
        """Without a stripping proxy both prefixes are the anchor."""
        app = EchoAppAPI(anchor="/svc/app")
        assert app.app.config.requests_pathname_prefix == app.app.config.routes_pathname_prefix == "/svc/app/"
        assert app._version_["url"] == "/svc/app/_version_"

    def test_library_assets_follow_the_route_prefix(self):
        """Asset URLs and the version route both sit under the anchor."""
        app = EchoAppAPI(anchor="/svc/app")
        assert app.asset(path="Images/logo.png").startswith("/svc/app/")
        assert app.app.server.test_client().get("/svc/app/_version_").status_code == 200

    def test_relativize_strips_the_app_anchor(self):
        """A path under the anchor loses it, the anchor itself gives `/` and any other path is kept."""
        app = EchoAppAPI(anchor="/svc/app")
        assert app.relativize(path="/svc/app/echo/") == "/echo" and app.relativize(path="/svc/app") == "/" and app.relativize(path="/other/x") == "/other/x"

    def test_relativize_keeps_paths_under_a_root_anchor(self):
        """With no anchor a path only loses its trailing slash, and an empty one gives `/`."""
        app = EchoAppAPI()
        assert app.relativize(path="/echo/") == "/echo" and app.relativize(path="") == "/"

    def test_stripped_mount_serves_the_stripped_path(self):
        """The mounted app answers the path as a stripping proxy forwards it, without the anchor."""
        app = EchoAppAPI(anchor="/svc/app", hosting=HostingAPI(stripped=True))
        path, status, body = serve(app, "/_version_")
        assert path == "" and status == "200 OK" and body.decode() == app._version_["token"]

    def test_full_mount_serves_the_full_path(self):
        """The mounted app answers under the anchor and nowhere else."""
        app = EchoAppAPI(anchor="/svc/app")
        assert serve(app, "/svc/app/_version_")[:2] == ("", "200 OK")
        assert serve(app, "/_version_")[1] == "404 NOT FOUND"

class TestOverride:
    """The extra asset folder sits between the application and the library."""

    @pytest.fixture
    def extra(self, tmp_path):
        """Builds an extra asset folder with a logo, a stylesheet and a favicon."""
        (tmp_path / "Images").mkdir()
        (tmp_path / "Styles").mkdir()
        (tmp_path / "Images" / "logo.png").write_bytes(b"extra-logo")
        (tmp_path / "Styles" / "brand.css").write_text("body { color: red; }", encoding="utf-8")
        (tmp_path / "favicon.ico").write_bytes(b"extra-icon")
        return tmp_path

    def test_extra_assets_win_over_the_library(self, extra):
        """An asset in the extra folder replaces the library's, as a URL, as content and over HTTP."""
        app = EchoAppAPI(assets=extra)
        assert app.asset(path="Images/logo.png") == "/_extra_/Images/logo.png"
        assert app.asset(path="Images/logo.png", url=False) == "data:image/png;base64," + base64.b64encode(b"extra-logo").decode()
        assert app.app.server.test_client().get("/_extra_/Images/logo.png").data == b"extra-logo"

    def test_library_fills_what_the_extra_folder_lacks(self, extra):
        """An asset the extra folder does not have comes from the library."""
        assert EchoAppAPI(assets=extra).asset(path="Images/404.png") == "/_library_/Images/404.png"

    def test_application_assets_win_over_the_extra_folder(self, extra, tmp_path_factory):
        """The application's own asset replaces the one in the extra folder."""
        application = tmp_path_factory.mktemp("application")
        (application / "Images").mkdir()
        (application / "Images" / "logo.png").write_bytes(b"app-logo")
        app = EchoAppAPI(assets=extra)
        app._application_assets_ = application
        assert app.asset(path="Images/logo.png") == "/_application_/Images/logo.png"

    def test_logo_and_favicon_follow_the_same_order(self, extra):
        """The page's favicon and the header's logo use the extra folder's files when it has them."""
        app = EchoAppAPI(assets=extra)
        assert '<link rel="icon" type="image/x-icon" href="/_extra_/favicon.ico">' in app.app.index_string
        assert "/_extra_/Images/logo.png" in json.dumps(app.app.layout.to_plotly_json(), default=str)

    def test_extra_stylesheets_load_after_the_library(self, extra):
        """The extra stylesheets come after the library CSS, so they win, and are absent without an extra folder."""
        index = EchoAppAPI(assets=extra).app.index_string
        assert index.index("{%css%}") < index.index('href="/_extra_/Styles/brand.css"')
        assert "_extra_" not in EchoAppAPI().app.index_string

class TestAssets:
    """The packaged framework assets."""

    def test_framework_scripts_and_styles_are_packaged(self):
        """The scripts and styles the framework relies on exist, and the app uses the system font stack."""
        for path in ("Callbacks/Version.js", "Callbacks/Gate.js", "Callbacks/Logout.js", "Scripts/Wheel.js", "Styles/tooltip.css", "Styles/login.css"):
            assert (LIBRARY_ASSETS / path).is_file(), path
        assert 'font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;' in (LIBRARY_ASSETS / "Styles" / "app.css").read_text(encoding="utf-8")

    def test_notifications_are_selectable_and_wrap(self):
        """Toast text can be selected and wraps, and the reload notice has its style."""
        css = (LIBRARY_ASSETS / "Styles" / "notification.css").read_text(encoding="utf-8")
        assert "user-select: text;" in css and "overflow-wrap: anywhere;" in css and ".version-notice" in css