"""Tests for the V2 app's assets: the grid script agrees with the engine's syntax, tooltips never take clicks, and a deployment's asset folder brands the app."""
import re

import pytest

import Library.App.V1 as V1
import Library.App.V2 as V2
from Library.System.Space import SpaceAPI
from Library.Strategy.Range import RangeAPI
from Library.Strategy.Syntax import SyntaxAPI
from Library.Utility.Path import inspect_module
from Tests.App.Harness import HarnessAppAPI

_GRID_ = inspect_module(V2.__file__) / "Assets" / "Scripts" / "Grid.js"

def _grid_() -> str:
    """Reads `Grid.js`, skipping the test when the script is absent."""
    if not _GRID_.is_file(): pytest.skip("Grid.js not present")
    return _GRID_.read_text(encoding="utf-8")

def _literal_(pattern: str) -> str:
    """
    Reads a literal the grid script declares.

    Args:
        pattern: A regular expression with one group around the literal.

    Returns:
        The captured text; the test fails when the script no longer declares it.
    """
    found = re.search(pattern, _grid_())
    assert found is not None, f"Grid.js no longer declares {pattern}"
    return found.group(1)

def test_range_grammar_matches_the_engine():
    """Proves the script's range pattern equals the engine's."""
    assert _literal_(r"var RANGE = /(.*)/;") == RangeAPI.PATTERN.pattern

def test_separator_matches_the_engine():
    """Proves the script's separator equals the engine's."""
    assert _literal_(r'var SEPARATOR = "(.*)";') == SyntaxAPI.SEPARATOR

def test_slot_separators_match_the_engine():
    """Proves the script's slot separators equal the engine's."""
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var SEPARATORS = \[(.*)\];"))) == SyntaxAPI.SEPARATORS

def test_list_and_sweep_brackets_match_the_engine():
    """Proves the script's list and sweep brackets equal the engine's."""
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var LIST = \[(.*)\];"))) == SyntaxAPI.LIST
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var SWEEP = \[(.*)\];"))) == SyntaxAPI.SWEEP

def test_auto_marker_matches_the_engine():
    """Proves the script's automatic marker equals the engine's."""
    assert _literal_(r'var MODES = \["([^"]*)"') == SpaceAPI.AUTOMATIC

def test_declared_modes_are_the_three_editor_kinds():
    """Proves the editor offers the automatic, range and list modes."""
    assert re.findall(r'"([^"]*)"', _literal_(r"var MODES = \[(.*)\];")) == [SpaceAPI.AUTOMATIC, "Range", "List"]

def test_a_tooltip_never_takes_the_click_meant_for_a_control():
    """Proves the stylesheet keeps tooltips from capturing pointer events."""
    styles = (inspect_module(V2.__file__) / "Assets" / "Styles" / "app.css").read_text(encoding="utf-8")
    assert ".tooltip { pointer-events: none; }" in styles

@pytest.fixture
def brand(tmp_path):
    """A deployment's asset folder: a logo, a favicon and a stylesheet of its own."""
    (tmp_path / "Images").mkdir()
    (tmp_path / "Images" / "logo.png").write_bytes(b"logo")
    (tmp_path / "favicon.ico").write_bytes(b"icon")
    (tmp_path / "brand.css").write_text(".brand { }", encoding="utf-8")
    return tmp_path

def test_a_deployment_brands_the_app_through_its_own_asset_folder(brand):
    """The logo, the favicon and the stylesheet come from the given folder, and the files are really served."""
    app = HarnessAppAPI(assets=brand)
    assert app.asset("Images/logo.png") == "/_extra/Images/logo.png"
    assert 'href="/_extra/favicon.ico"' in app.app.index_string
    assert "/_extra/brand.css" in app.app.config.external_stylesheets
    assert app.app.server.test_client().get("/_extra/Images/logo.png").data == b"logo"

def test_an_asset_the_deployment_lacks_comes_from_the_library(brand):
    """The deployment's folder replaces single files, never the whole library folder."""
    assert HarnessAppAPI(assets=brand).asset("Styles/app.css").startswith("/assets/")

def test_an_app_without_a_brand_shows_the_neutral_one():
    """With no folder given nothing is layered, and both packaged generations ship the same neutral files."""
    app = HarnessAppAPI()
    assert app.asset("Images/logo.png").startswith("/assets/")
    assert "_extra" not in app.app.index_string
    neutral = inspect_module(V1.__file__) / "Assets"
    for name in ("Images/logo.png", "favicon.ico"):
        assert (app.Assets / name).read_bytes() == (neutral / name).read_bytes()