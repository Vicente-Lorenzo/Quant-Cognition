import re

import pytest

import Library.App.V2 as V2
from Library.System.Space import SpaceAPI
from Library.Strategy.Range import RangeAPI
from Library.Strategy.Syntax import SyntaxAPI
from Library.Utility.Path import inspect_module

_GRID_ = inspect_module(V2.__file__) / "Assets" / "Scripts" / "Grid.js"

def _grid_() -> str:
    if not _GRID_.is_file(): pytest.skip("Grid.js not present")
    return _GRID_.read_text(encoding="utf-8")

def _literal_(pattern: str) -> str:
    found = re.search(pattern, _grid_())
    assert found is not None, f"Grid.js no longer declares {pattern}"
    return found.group(1)

def test_range_grammar_matches_the_engine():
    assert _literal_(r"var RANGE = /(.*)/;") == RangeAPI.PATTERN.pattern

def test_separator_matches_the_engine():
    assert _literal_(r'var SEPARATOR = "(.*)";') == SyntaxAPI.SEPARATOR

def test_slot_separators_match_the_engine():
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var SEPARATORS = \[(.*)\];"))) == SyntaxAPI.SEPARATORS

def test_list_and_sweep_brackets_match_the_engine():
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var LIST = \[(.*)\];"))) == SyntaxAPI.LIST
    assert tuple(re.findall(r'"([^"]*)"', _literal_(r"var SWEEP = \[(.*)\];"))) == SyntaxAPI.SWEEP

def test_auto_marker_matches_the_engine():
    assert _literal_(r'var MODES = \["([^"]*)"') == SpaceAPI.AUTOMATIC

def test_declared_modes_are_the_three_editor_kinds():
    assert re.findall(r'"([^"]*)"', _literal_(r"var MODES = \[(.*)\];")) == [SpaceAPI.AUTOMATIC, "Range", "List"]

def test_a_tooltip_never_takes_the_click_meant_for_a_control():
    styles = (inspect_module(V2.__file__) / "Assets" / "Styles" / "app.css").read_text(encoding="utf-8")
    assert ".tooltip { pointer-events: none; }" in styles