"""Tests for the launchpad's matrix: how a declared grid becomes style, and that it reaches the rendered page."""
import pytest

from Library.App.V2 import LaunchpadAPI, LaunchpadPageAPI

class _FixedAPI_(LaunchpadAPI):
    """A launchpad with four columns and three rows."""

    _MATRIX_ = (4, 3)

class _ColumnsAPI_(LaunchpadAPI):
    """A launchpad with six columns and automatic rows."""

    _MATRIX_ = (6,)

def test_no_matrix_declares_no_style():
    """Proves a launchpad without a matrix declares no style."""
    assert LaunchpadAPI._matrix_() == {}

def test_the_framework_launchpad_is_automatic_by_default():
    """Proves the framework's launchpad leaves its grid automatic."""
    assert LaunchpadPageAPI._MATRIX_ == ()
    assert LaunchpadPageAPI._matrix_() == {}

def test_columns_and_rows_are_both_emitted():
    """Proves a matrix of columns and rows sets both templates."""
    assert _FixedAPI_._matrix_() == {"gridTemplateColumns": "repeat(4, minmax(0, 1fr))",
                                     "gridTemplateRows": "repeat(3, minmax(0, 1fr))"}

def test_columns_alone_leaves_rows_automatic():
    """Proves a matrix of columns alone leaves the rows automatic."""
    assert _ColumnsAPI_._matrix_() == {"gridTemplateColumns": "repeat(6, minmax(0, 1fr))"}

def test_the_matrix_reaches_the_rendered_grid():
    """Proves a declared matrix is applied to the rendered grid."""
    app = _build_()
    grid = _grid_(app._pages_["/"].content().build())
    assert grid.style == {"gridTemplateColumns": "repeat(3, minmax(0, 1fr))"}

def _build_():
    """Builds a harness app whose launchpad has three columns."""
    from Tests.App.Harness import HarnessAppAPI

    class _MatrixLaunchpadAPI_(LaunchpadPageAPI):
        """A launchpad with three columns."""

        _MATRIX_ = (3,)

    class _MatrixAppAPI_(HarnessAppAPI):
        """A harness app that uses the three-column launchpad."""

        Launchpad = _MatrixLaunchpadAPI_

    return _MatrixAppAPI_()

def _grid_(built):
    """Returns the rendered launchpad grid; the test fails when there is none."""
    found = _find_(built)
    if found is None: pytest.fail("no launchpad grid was rendered")
    return found

def _find_(node):
    """Finds the first node of a tree that has the launchpad grid class."""
    className = getattr(node, "className", None)
    if className and "app-launchpad-grid" in className: return node
    for child in _children_(node):
        found = _find_(child)
        if found is not None: return found
    return None

def _children_(node):
    """Lists a node's children as a list."""
    if isinstance(node, (list, tuple)): return list(node)
    children = getattr(node, "children", None)
    if children is None: return []
    return children if isinstance(children, list) else [children]