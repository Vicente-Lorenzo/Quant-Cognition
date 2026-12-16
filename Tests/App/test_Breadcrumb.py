"""Tests for the breadcrumb component: how a crumb resolves and how a trail builds."""
from Library.App.V2.Component.Breadcrumb import BreadcrumbAPI, CrumbAPI

def test_crumb_resolves_a_pair():
    """Proves a `(label, href)` pair becomes a crumb."""
    crumb = CrumbAPI.resolve(("Workflows", "/scheduler/workflows"))
    assert (crumb.label, crumb.href) == ("Workflows", "/scheduler/workflows")

def test_crumb_resolves_a_bare_label():
    """Proves a bare label becomes a crumb without a link."""
    assert CrumbAPI.resolve("Runs").href is None

def test_crumb_passes_an_instance_through():
    """Proves a crumb passes through unchanged."""
    crumb = CrumbAPI(label="Tasks", href="/t")
    assert CrumbAPI.resolve(crumb) is crumb

def test_trail_drops_missing_entries():
    """Proves a None entry is left out of the trail."""
    trail = BreadcrumbAPI(trail=[CrumbAPI(label="A"), None, ("B", "/b")]).crumbs()
    assert [entry.label for entry in trail] == ["A", "B"]

def test_build_separates_every_pair():
    """Proves a separator sits between every two crumbs."""
    built = BreadcrumbAPI(trail=[("A", "/a"), ("B", "/b"), "C"]).build()
    labels = [child.children for child in built[0].children]
    assert labels == ["A", "›", "B", "›", "C"]

def test_build_marks_the_last_crumb_current():
    """Proves the last crumb is marked current."""
    built = BreadcrumbAPI(trail=[("A", "/a"), "C"]).build()
    assert built[0].children[-1].className == "crumb crumb-current"

def test_build_never_links_the_last_crumb():
    """Proves the last crumb has no link."""
    built = BreadcrumbAPI(trail=[("A", "/a"), ("B", "/b")]).build()
    assert not hasattr(built[0].children[-1], "href")

def test_build_links_the_earlier_crumbs():
    """Proves every crumb but the last links to its page."""
    built = BreadcrumbAPI(trail=[("A", "/a"), "B"]).build()
    assert built[0].children[0].href == "/a"

def test_single_crumb_needs_no_separator():
    """Proves a one-crumb trail has no separator."""
    built = BreadcrumbAPI(trail=["Only"]).build()
    assert len(built[0].children) == 1

def test_separator_is_configurable():
    """Proves the separator can be changed."""
    built = BreadcrumbAPI(trail=["A", "B"], separator="/").build()
    assert built[0].children[1].children == "/"