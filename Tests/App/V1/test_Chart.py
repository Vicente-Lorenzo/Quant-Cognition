"""Tests for V1 charts: holoviews figures keep their Plotly config."""
import sys
import types

import pytest
from dash import dcc

from Library.App.V1 import ChartAPI, HoloviewsAPI

class FigureAPI:
    """A stand-in holoviews element: only its module name matters to `ChartAPI`."""

FigureAPI.__module__ = "holoviews.element.chart"

@pytest.fixture
def holoviews(monkeypatch):
    """Installs a fake holoviews whose `render` returns a Plotly figure dict."""
    module = types.ModuleType("holoviews")
    module.render = lambda figure: {"data": [{"type": "scatter", "x": [1], "y": [2]}], "layout": {}}
    monkeypatch.setitem(sys.modules, "holoviews", module)
    return module

class TestHoloviews:
    """`config` travels exactly once and reaches the graph."""

    def test_holoviews_build_carries_the_config(self, holoviews):
        """A `HoloviewsAPI` chart builds a Plotly graph with the given config and the rendered figure."""
        [graph] = HoloviewsAPI(figure=object(), config={"displaylogo": False}).build()
        assert isinstance(graph, dcc.Graph) and graph.config == {"displaylogo": False}
        assert graph.figure["data"][0]["type"] == "scatter"

    def test_empty_figure_builds_a_container(self):
        """With no figure the chart builds one empty container instead of importing holoviews."""
        assert len(HoloviewsAPI().build()) == 1

    def test_chart_forwards_the_config_to_holoviews(self, holoviews):
        """A `ChartAPI` given a holoviews figure keeps the config through the dispatch."""
        [graph] = ChartAPI(figure=FigureAPI(), config={"displaylogo": False}).build()
        assert isinstance(graph, dcc.Graph) and graph.config == {"displaylogo": False}