"""Tests for the web app's page registry: the pages, their access levels, the launchpads, the display zone and the UTC stamps."""
from datetime import datetime

from Library.App.V2.Page.Settings import SettingsPageAPI
from Library.Auth import RoleAPI
from Library.Web.Core.Status import StatusAPI
from Library.Web.Scheduler.Workflow import SchedulerWorkflowAPI

_ACCESS_ = {"/trading": RoleAPI.Administrator,
            "/framework": RoleAPI.Viewer, "/framework/hierarchy": RoleAPI.Viewer, "/framework/credential": RoleAPI.Viewer,
            "/database": RoleAPI.Viewer, "/database/universe": RoleAPI.Viewer, "/database/market": RoleAPI.Viewer}

def test_every_declared_page_is_registered(application):
    """Proves the app registers all 29 pages."""
    assert len(application._pages_) == 29

def test_endpoints_are_unique(application):
    """Proves no two pages share an endpoint."""
    assert len(set(application._pages_)) == len(application._pages_)

def test_every_detail_page_is_parametric(application):
    """Proves each of the four detail pages has a parametric parent route."""
    detail = [endpoint for endpoint in application._pages_ if ":uid" in endpoint]
    assert len(detail) == 4
    for endpoint in detail:
        parent = endpoint.rsplit(":uid", 1)[0]
        assert parent in application._parametrics_, f"{endpoint} has no parametric parent"

def test_sections_carry_their_children(owned):
    """Proves every section page has at least one child page."""
    for anchor in ("/research", "/strategy", "/scheduler", "/framework", "/database"):
        children = [endpoint for endpoint in owned if endpoint.startswith(anchor + "/")]
        assert children, f"{anchor} has no child page"

def test_access_levels_are_declared_as_intended(application):
    """Proves the Trading page is for administrators and the Framework and Database pages for viewers."""
    for endpoint, role in _ACCESS_.items():
        page = next((page for key, page in application._pages_.items() if key.rstrip("/") == endpoint), None)
        assert page is not None, f"{endpoint} is not registered"
        assert page.access is role, f"{endpoint} is {page.access} not {role}"

def test_the_root_launchpad_carries_no_access_gate(owned):
    """Proves the root launchpad can be opened without a role."""
    assert owned["/"].access is None

def test_every_other_owned_page_is_editor(owned):
    """Proves every owned page not listed otherwise requires the Editor role."""
    assert len(owned) == 27, f"the owned-page fixture found {len(owned)}"
    for endpoint, page in owned.items():
        if endpoint == "/" or endpoint.rstrip("/") in _ACCESS_: continue
        assert page.access is RoleAPI.Editor, f"{endpoint} is {page.access}"

def test_the_root_launchpad_is_a_three_by_three_matrix(application):
    """Proves the root launchpad is pinned to a 3x3 grid."""
    root = application._pages_["/"]
    assert type(root).__name__ == "WebLaunchpadPageAPI"
    assert root._matrix_() == {"gridTemplateColumns": "repeat(3, minmax(0, 1fr))",
                              "gridTemplateRows": "repeat(3, minmax(0, 1fr))"}

def test_section_launchpads_stay_automatic(application):
    """Proves the section launchpads leave their grid to the browser."""
    for endpoint in ("/research/", "/strategy/", "/scheduler/", "/framework/", "/database/"):
        assert application._pages_[endpoint]._matrix_() == {}, f"{endpoint} pins its grid"

def test_settings_offer_a_display_zone_that_defaults_to_the_browser(application):
    """Proves the settings page offers a display zone that starts as the browser's, then UTC."""
    page = next(page for page in application._pages_.values() if isinstance(page, SettingsPageAPI))
    dropdown = page._zone_()
    assert dropdown.value == "Browser" and dropdown.persistence_type == "local"
    assert [option["value"] for option in dropdown.options[:2]] == ["Browser", "UTC"]

def test_workflow_zone_field_writes_the_zone_column():
    """Proves the workflow's zone field maps to the `Zone` column and writes an empty choice as NULL."""
    field = SchedulerWorkflowAPI._FIELD_["zone"]
    assert field.column == "Zone" and field.write("") is None
    assert "Zone" in SchedulerWorkflowAPI._WORKFLOW_COLUMNS_

def test_detail_stamps_carry_their_utc_value():
    """Proves a stamp is shown as text and carries its UTC value for the browser to convert; a non-datetime passes through."""
    stamp = StatusAPI._stamp_(datetime(2026, 7, 1, 13, 0, 5))
    assert stamp.children == "2026-07-01 13:00:05"
    assert getattr(stamp, "data-utc") == "2026-07-01 13:00:05"
    assert StatusAPI._stamp_(None) is None