"""Tests for the router the app inherits: anchors, endpoints, lookup, parametric fallback, redirects and the route callback."""
import dash
import pytest

from Library.App.V2 import AppAPI, ButtonAPI, RouterAPI
from Tests.App.Harness import HarnessAppAPI, HarnessPageAPI, build

@pytest.fixture(scope="module")
def app():
    """Returns the harness app, built once."""
    return build()

def test_app_inherits_the_router():
    """Proves the app class is a router."""
    assert issubclass(AppAPI, RouterAPI)

def test_resolve_anchors_an_absolute_endpoint(app):
    """Proves an absolute path resolves to its endpoint with a trailing separator."""
    assert app.resolve(path="/alpha", relative=False, footer=True) == "/alpha/"

def test_resolve_omits_the_footer_when_asked(app):
    """Proves the trailing separator can be left out."""
    assert app.resolve(path="/alpha", relative=False, footer=False) == "/alpha"

def test_anchorize_never_trails_a_separator(app):
    """Proves an anchor has no trailing separator."""
    assert not app.anchorize(path="/alpha", relative=False).endswith("/")

def test_endpointize_always_trails_a_separator(app):
    """Proves an endpoint always has a trailing separator."""
    assert app.endpointize(path="/alpha", relative=False).endswith("/")

def test_locate_finds_a_registered_page(app):
    """Proves a registered endpoint finds its page."""
    endpoint, page = app.locate(endpoint=app.endpointize(path="/alpha", relative=True))
    assert page is not None and page.button == "Alpha"

def test_locate_misses_an_unregistered_path(app):
    """Proves an unknown endpoint finds no page."""
    endpoint, page = app.locate(endpoint="/nowhere/")
    assert page is None and endpoint == "/nowhere/"

def test_locate_falls_back_to_a_parametric_page(app):
    """Proves a path below a parametric page finds that page."""
    endpoint, page = app.locate(endpoint=app.endpointize(path="/alpha/abc123", relative=True))
    assert page is not None and page.button == "Alpha Detail"

def test_parametric_page_is_flagged_parametric(app):
    """Proves a parametric page is flagged as such."""
    _, page = app.locate(endpoint=app.endpointize(path="/alpha/abc123", relative=True))
    assert page._parametric_ is True

def test_parametric_registry_holds_the_anchor(app):
    """Proves the parametric registry holds the page's anchor."""
    assert any("alpha" in key for key in app._parametrics_)

def test_an_exact_match_wins_over_the_parametric_fallback(app):
    """Proves an exact page is preferred over a parametric one."""
    _, page = app.locate(endpoint=app.endpointize(path="/alpha", relative=True))
    assert page.button == "Alpha"

def test_redirect_follows_a_declared_target(app):
    """Proves a redirected page resolves to its target."""
    endpoint, page = app.redirect(endpoint=app.endpointize(path="/gamma", relative=True))
    assert page is not None and page.button == "Alpha"

def test_redirect_leaves_a_plain_page_alone(app):
    """Proves a page without a redirect resolves to itself."""
    endpoint, page = app.redirect(endpoint=app.endpointize(path="/beta", relative=True))
    assert page.button == "Beta"

def test_redirect_of_an_unknown_path_yields_no_page(app):
    """Proves an unknown path gives no page."""
    _, page = app.redirect(endpoint="/nowhere/")
    assert page is None

def test_route_callback_paints_a_known_page(app):
    """Proves the route callback returns the page's ten outputs."""
    result = app._global_async_update_location_callback_(app.endpointize(path="/alpha", relative=True), None, None, None, None, None)
    assert isinstance(result, tuple) and len(result) == 10

def test_route_callback_builds_the_navigation(app):
    """Proves the route callback builds the navigation."""
    result = app._global_async_update_location_callback_(app.endpointize(path="/beta", relative=True), None, None, None, None, None)
    assert result[2] is not None

def test_route_callback_survives_an_unknown_path(app):
    """Proves an unknown path still gives a full answer."""
    result = app._global_async_update_location_callback_("/nowhere/", None, None, None, None, None)
    assert isinstance(result, tuple) and len(result) == 10

def test_route_callback_survives_a_missing_pathname(app):
    """Proves a missing path still gives an answer."""
    assert isinstance(app._global_async_update_location_callback_(None, None, None, None, None, None), tuple)

def test_route_callback_renders_a_parametric_page(app):
    """Proves a parametric page renders through the route callback."""
    result = app._global_async_update_location_callback_(app.endpointize(path="/alpha/xyz", relative=True), None, None, None, None, None)
    assert isinstance(result, tuple) and len(result) == 10

def test_route_callback_is_declared_a_callback():
    """Proves the route callback is registered as a callback."""
    assert getattr(RouterAPI._global_async_update_location_callback_, "callback", False) is True

def test_index_registers_a_page_under_an_endpoint(app):
    """Proves a page can be indexed under another endpoint."""
    page = app.locate(endpoint=app.endpointize(path="/beta", relative=True))[1]
    app.index(endpoint="/spare/", page=page)
    assert app.locate(endpoint="/spare/")[1] is page

class FamilyAppAPI(HarnessAppAPI):
    """An app whose child page is linked before its parent."""

    def pages(self) -> None:
        """Links the child first, so its missing parent starts as a placeholder."""
        self.link(HarnessPageAPI(app=self, path="/family/child", button="Child"))
        self.link(HarnessPageAPI(app=self, path="/family", button="Family"))

def test_a_parent_linked_after_its_child_replaces_the_placeholder():
    """Proves the late parent is the indexed page and keeps the child."""
    family = FamilyAppAPI()
    _, page = family.locate(endpoint=family.endpointize(path="/family", relative=True))
    assert isinstance(page, HarnessPageAPI) and [child.button for child in page.children] == ["Child"]

def test_the_login_page_clears_the_navigation(app):
    """Proves moving to the login page, which has no navigation, empties the bar instead of leaving the last page's links."""
    route = lambda path, routing: app._global_async_update_location_callback_(path, routing, {}, {}, {}, {})
    _, routing, navigation, *_ = route("/alpha", {})
    assert navigation
    _, _, navigation, *_ = route("/login", routing)
    assert navigation == []

def test_a_trigger_store_starts_empty():
    """Proves a trigger store holds nothing until it first fires, in a button and in the shell."""
    assert not getattr(ButtonAPI(asyncer={"name": "asyncer"}).build()[1], "data", None)
    stores = [item for item in build().app.layout._traverse() if isinstance(item, dash.dcc.Store) and item.id["type"] == "asyncer"]
    assert stores and not any(getattr(store, "data", None) for store in stores)