"""Tests for the V1 app shell: callback timing, the deploy version, stale callbacks, ids, hosting, prefixes, mounting and the asset overlay."""
import json
import time
import base64
import shutil
import asyncio
import subprocess

import dash
import pytest
from dash import html
from dash.exceptions import PreventUpdate

import Library.App.V1 as V1
from Library.App.V1 import AppAPI, EmailAPI, HostingAPI, HubAPI, PageAPI, StorageAPI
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

async def request(server, path: str, *, stalled: asyncio.Event = None) -> tuple[int, bytes]:
    """Sends one GET through the mounted app and returns its status and body; a stalled client takes nothing until its event is set."""
    scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"", "headers": [], "http_version": "1.1", "scheme": "http", "server": ("testserver", 80), "client": ("testclient", 1)}
    messages = []
    async def receive() -> dict:
        """Delivers the empty request body."""
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message: dict) -> None:
        """Keeps one message of the response."""
        if stalled is not None: await stalled.wait()
        messages.append(message)
    await server(scope, receive, send)
    return messages[0]["status"], b"".join(message.get("body", b"") for message in messages[1:])

def serve(app: AppAPI, path: str) -> tuple[int, bytes]:
    """Serves one GET through the mounted app, returning the status and the body."""
    return asyncio.run(request(app.mount(), path))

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
        """An emptied global store steps its browser's clean counter and logs `Empty` at Debug."""
        app = EchoAppAPI()
        app._log_ = RecorderAPI()
        app._injector_.on_clean_memory.reset()
        app._global_async_update_memory_callback_({})
        assert app._injector_.on_clean_memory.index == {None: 1} and app._log_.records == [("Debug", "Global Memory Storage: Empty")]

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
        status, body = serve(app, "/_version_")
        assert status == 200 and body.decode() == app._version_["token"]

    def test_full_mount_serves_the_full_path(self):
        """The mounted app answers under the anchor and nowhere else."""
        app = EchoAppAPI(anchor="/svc/app")
        assert serve(app, "/svc/app/_version_")[0] == 200
        assert serve(app, "/_version_")[0] == 404

    def test_stalled_downloads_never_hold_the_other_requests(self):
        """More clients than the app has threads stop reading a large file, and the next request is still answered."""
        app = EchoAppAPI()
        app.app.server.add_url_rule("/large", view_func=lambda: app.app.server.response_class(b"x" * 8192 for _ in range(64)))
        async def scenario() -> tuple[int, list]:
            """Stalls fifty downloads, asks for the version, then lets the downloads finish."""
            server, stalled = app.mount(), asyncio.Event()
            downloads = [asyncio.create_task(request(server, "/large", stalled=stalled)) for _ in range(50)]
            try:
                await asyncio.sleep(0.5)
                return (await asyncio.wait_for(request(server, "/_version_"), timeout=20))[0], downloads
            finally:
                stalled.set()
                await asyncio.gather(*downloads)
        status, downloads = asyncio.run(scenario())
        assert status == 200 and all(len(download.result()[1]) == 64 * 8192 for download in downloads)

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

class TestStyles:
    """The library rules that undo Bootstrap's own for the class names both use."""

    def test_the_tooltip_icon_is_visible(self):
        """The icon sets its opacity back, since Bootstrap's `.tooltip` is transparent."""
        assert "opacity: 1" in (LIBRARY_ASSETS / "Styles" / "tooltip.css").read_text(encoding="utf-8").split(".content .tooltip {")[1].split("}")[0]

    def test_an_identity_row_stays_on_one_line(self):
        """The row never wraps and its children keep their own width, unlike in Bootstrap's `.row`."""
        css = (LIBRARY_ASSETS / "Styles" / "login.css").read_text(encoding="utf-8")
        assert "flex-wrap: nowrap" in css.split(".identity .row {")[1].split("}")[0]
        assert "width: auto" in css.split(".identity .row > * {")[1].split("}")[0]

class FamilyAppAPI(EchoAppAPI):
    """An app whose child page is linked before its parent, which carries a callback of its own, and one page alone."""

    def pages(self) -> None:
        """Links the child first, so its missing parent starts as a placeholder."""
        self.link(PageAPI(app=self, path="/family/child", button="Child", content=html.Div("child")))
        self.link(EchoPageAPI(app=self, path="/family", button="Family"))
        self.link(PageAPI(app=self, path="/alone", button="Alone", content=html.Div("alone")))

class TestPages:
    """The page index, and what moving between pages shows and fires."""

    def _move_(self, app: AppAPI, path: str, location: dict) -> dict:
        """Runs the location callback and returns its outputs by name."""
        names = ("anchor", "location", "description", "navigation", "sidebar", "content", "enter", "reenter", "route", "leave")
        return dict(zip(names, app._global_async_update_location_callback_(path, location, {}, {}, {}, {})))

    def _fired_(self, moved: dict) -> set:
        """Returns the names of the lifecycle events a move fired."""
        return {name for name in ("enter", "reenter", "route", "leave") if moved[name] is not dash.no_update}

    def test_a_parent_linked_after_its_child_replaces_the_placeholder(self):
        """The late parent is the indexed page, keeps the child, and its callbacks are registered."""
        app = FamilyAppAPI()
        family = app._pages_["/family/"]
        assert isinstance(family, EchoPageAPI) and [child.endpoint for child in family.children] == ["/family/child/"]
        assert any("/family/" in key and '"echo"' in key for key in app.app.callback_map)

    def test_a_page_without_navigation_clears_the_previous_one(self):
        """Moving to a page that has no navigation empties the header's instead of leaving the old one."""
        app = FamilyAppAPI()
        family = self._move_(app, "/family/", {})
        assert family["navigation"]
        assert self._move_(app, "/alone/", family["location"])["navigation"] == []

    def test_a_reload_reenters_and_every_move_enters(self):
        """The same page again fires reenter; a new page, the back button and the forward button fire enter and leave."""
        app = FamilyAppAPI()
        first = self._move_(app, "/family/", {})
        assert self._fired_(first) == {"enter", "route", "leave"}
        assert self._fired_(self._move_(app, "/family/", first["location"])) == {"reenter", "route"}
        second = self._move_(app, "/alone/", first["location"])
        path, location = app._global_async_backward_location_callback_(1, second["location"])
        back = self._move_(app, path, location)
        assert path == "/family/" and self._fired_(back) == {"enter", "route", "leave"}
        path, location = app._global_async_forward_location_callback_(1, back["location"])
        forth = self._move_(app, path, location)
        assert path == "/alone/" and self._fired_(forth) == {"enter", "route", "leave"}
        assert self._fired_(self._move_(app, path, forth["location"])) == {"reenter", "route"}

class MailAppAPI(EchoAppAPI):
    """An app with one callback that writes a store and an email draft."""

    @serverside_callback(
        Output(EchoAppAPI.ECHO_ID, "clear_data"),
        Input(EchoAppAPI.ECHO_ID, "data"),
        email=True,
        loading=True
    )
    def _mail_callback_(self, data):
        """Returns its own output, then the draft."""
        return False, EmailAPI(to="desk@echo.test").trigger().dict()

class TestEmail:
    """The `email` flag."""

    def test_the_callback_writes_the_draft_it_returns_last(self):
        """The last returned value reaches the email store, beside the callback's own output."""
        app = MailAppAPI()
        key = next(key for key in app.app.callback_map if "clear_data" in key and '"email"' in key)
        spec = app.app.callback_map[key]
        outputs = [{"id": json.loads(part.rsplit(".", 1)[0]), "property": part.rsplit(".", 1)[1]} for part in key.strip(".").split("...")]
        payload = {
            "output": key,
            "outputs": outputs,
            "inputs": [{"id": json.loads(spec["inputs"][0]["id"]), "property": "data", "value": {"any": 1}}],
            "changedPropIds": [f"{spec['inputs'][0]['id']}.data"],
            "state": []
        }
        response = app.app.server.test_client().post("/_dash-update-component", json=payload)
        assert response.status_code == 200
        values = [value for props in response.get_json()["response"].values() for value in props.values()]
        assert False in values and any(isinstance(value, dict) and value.get("to") == "desk@echo.test" for value in values)

@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
class TestScripts:
    """The client-side callbacks that run without a browser, under Node."""

    def _run_(self, name: str, call: str) -> object:
        """Evaluates a callback script bound to `script`, with a stand-in Dash client, and returns the JSON `call` prints."""
        source = (LIBRARY_ASSETS / "Callbacks" / name).read_text(encoding="utf-8")
        program = f"const props = []; let reloads = 0; global.window = {{dash_clientside: {{no_update: 'no_update', set_props: (id, values) => props.push([id, values])}}, location: {{reload: () => reloads++}}}};\nconst script = {source.strip()};\nconsole.log(JSON.stringify({call}));"
        result = subprocess.run(["node", "-"], input=program, capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def test_import_keeps_accented_text(self):
        """A snapshot is read as UTF-8, so accented and non-Latin text comes back as it was saved."""
        snapshot = json.dumps({"components": [{"id": "name", "prop": "value", "value": "Conceição €"}]}, ensure_ascii=False)
        contents = "data:application/json;base64," + base64.b64encode(snapshot.encode("utf-8")).decode("ascii")
        assert self._run_("Import.js", f"(script({json.dumps(contents)}, 'snapshot.json'), props)") == [["name", {"value": "Conceição €"}]]

    def test_a_trigger_that_never_fired_blocks_the_guards(self):
        """The clean guard and the refresh stop on an empty trigger store, and run on a click or on a fired trigger."""
        guard = lambda inputs: self._run_("Clean.js", f"script({{injected_inputs: {json.dumps(inputs)}}}) ?? null")
        assert guard([None, {}]) == "no_update" and guard([1, {}]) is None and guard([None, {"index": 1}]) is None
        assert self._run_("Refresh.js", "(script(null, {}), script(null, {index: 1}), reloads)") == 1