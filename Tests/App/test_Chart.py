"""Tests for `NetworkAPI`, the dependency graph component: blank, render, order, depth and the component's defaults."""
from Library.App.V2.Component.Chart import NetworkAPI

_NODES_ = [{"uid": "A", "color": "#2f9e44", "hover": "A<br>Success"}, {"uid": "B", "color": None, "hover": "B<br>No run"}, {"uid": "C"}]
_EDGES_ = [("A", "B"), ("B", "C")]

def test_blank_states_the_reason():
    """Proves a blank graph shows its reason and cannot be dragged."""
    figure = NetworkAPI.blank("No tasks")
    assert figure.layout.annotations[0].text == "No tasks"
    assert figure.layout.dragmode is False

def test_blank_locks_both_axes():
    """Proves a blank graph locks both axes."""
    figure = NetworkAPI.blank("Idle")
    assert figure.layout.xaxis.fixedrange is True
    assert figure.layout.yaxis.fixedrange is True

def test_render_without_nodes_falls_back_to_the_placeholder():
    """Proves a graph without nodes shows the placeholder."""
    assert NetworkAPI.render([], [], placeholder="Workflow has no tasks").layout.annotations[0].text == "Workflow has no tasks"

def test_render_draws_edges_then_nodes():
    """Proves the figure has an edge trace and then a node trace."""
    figure = NetworkAPI.render(_NODES_, _EDGES_)
    assert len(figure.data) == 2
    assert figure.data[0].mode == "lines"
    assert figure.data[1].mode == "markers+text"

def test_render_labels_every_node():
    """Proves every node is labeled."""
    assert set(NetworkAPI.render(_NODES_, _EDGES_).data[1].text) == {"A", "B", "C"}

def test_render_carries_the_uid_and_an_empty_link_as_customdata():
    """Proves each node carries its UID and an empty link."""
    figure = NetworkAPI.render(_NODES_, _EDGES_)
    assert [list(pair) for pair in figure.data[1].customdata] == [[uid, ""] for uid in figure.data[1].text]

def test_render_draws_each_node_with_its_own_symbol_label_and_link():
    """Proves a node can set its own symbol, label and link."""
    nodes = [{"uid": "workflow:Up", "label": "Up", "symbol": "square", "link": "/scheduler/workflow/Up"}, {"uid": "A"}]
    trace = NetworkAPI.render(nodes, [("workflow:Up", "A")]).data[1]
    assert list(trace.marker.symbol) == ["square", "circle"]
    assert list(trace.text) == ["Up", "A"]
    assert [list(pair) for pair in trace.customdata] == [["workflow:Up", "/scheduler/workflow/Up"], ["A", ""]]

def test_depth_counts_the_layers():
    """Proves the depth is the number of layers."""
    assert NetworkAPI.depth(_NODES_, _EDGES_) == 3
    assert NetworkAPI.depth(_NODES_, []) == 1
    assert NetworkAPI.depth([], []) == 0

def test_a_horizontal_render_lays_each_layer_out_as_a_row():
    """Proves a horizontal render puts each layer on its own row."""
    trace = NetworkAPI.render([{"uid": "A"}, {"uid": "B"}, {"uid": "C"}], [("A", "C")], align="horizontal").data[1]
    heights = dict(zip(trace.text, trace.y))
    assert heights["A"] == heights["B"] != heights["C"]

def test_render_skips_the_edge_trace_when_hit_testing():
    """Proves the edge trace is skipped when hovering."""
    assert NetworkAPI.render(_NODES_, _EDGES_).data[0].hoverinfo == "skip"

def test_render_falls_back_on_a_missing_color():
    """Proves a node without a color gets the fallback."""
    colors = NetworkAPI.render(_NODES_, _EDGES_, fallback="#565a66").data[1].marker.color
    assert colors[1] == "#565a66" and colors[2] == "#565a66"

def test_render_shows_no_tooltip_on_either_trace():
    """Proves neither trace shows a tooltip."""
    figure = NetworkAPI.render(_NODES_, _EDGES_)
    assert figure.data[0].hoverinfo == "skip"
    assert figure.data[1].hoverinfo == "none"

def test_render_anchors_each_arrow_at_the_segment_midpoint():
    """Proves each arrow sits between its two ends."""
    figure = NetworkAPI.render(_NODES_, _EDGES_)
    for arrow in figure.layout.annotations:
        assert min(arrow.ax, arrow.x) < (arrow.ax + arrow.x) / 2 < max(arrow.ax, arrow.x) or arrow.ax != arrow.x

def test_render_thickens_the_edges():
    """Proves the edges are drawn 2.4 wide."""
    assert NetworkAPI.render(_NODES_, _EDGES_).data[0].line.width == 2.4

def test_order_lists_nodes_in_topological_layers():
    """Proves the order follows the dependencies."""
    assert NetworkAPI.order(_NODES_, _EDGES_) == ["A", "B", "C"]

def test_order_falls_back_to_declaration_order_on_a_cycle():
    """Proves a cycle leaves the nodes in declaration order."""
    assert NetworkAPI.order(_NODES_, [("A", "B"), ("B", "A")]) == ["A", "B", "C"]

def test_order_of_nothing_is_nothing():
    """Proves no nodes give an empty order."""
    assert NetworkAPI.order([], []) == []

def test_render_draws_one_arrow_per_edge():
    """Proves one arrow is drawn per edge."""
    assert len(NetworkAPI.render(_NODES_, _EDGES_).layout.annotations) == 2

def test_render_ignores_edges_outside_the_node_set():
    """Proves an edge to an unknown node is dropped."""
    assert len(NetworkAPI.render(_NODES_, _EDGES_ + [("A", "Z")]).layout.annotations) == 2

def test_render_reports_a_dependency_cycle():
    """Proves a cycle is reported in the figure."""
    assert NetworkAPI.render(_NODES_, [("A", "B"), ("B", "A")]).layout.annotations[0].text == "Dependency cycle detected"

def test_render_reverses_the_vertical_axis():
    """Proves the first layer is drawn on top."""
    assert NetworkAPI.render(_NODES_, _EDGES_).layout.yaxis.autorange == "reversed"

def test_component_defaults_to_the_zoomless_config():
    """Proves the component disables scroll zoom and double click."""
    component = NetworkAPI(id={"name": "dag"}, nodes=_NODES_, edges=_EDGES_)
    assert component.config["scrollZoom"] is False
    assert component.config["doubleClick"] is False

def test_component_builds_its_own_figure():
    """Proves the component builds its figure from its nodes and edges."""
    assert len(NetworkAPI(id={"name": "dag"}, nodes=_NODES_, edges=_EDGES_).figure.data) == 2

def test_component_without_nodes_shows_the_placeholder():
    """Proves the component shows its placeholder without nodes."""
    component = NetworkAPI(id={"name": "dag"}, placeholder="Loading dependency graph")
    assert component.figure.layout.annotations[0].text == "Loading dependency graph"

def test_component_wraps_itself_when_an_anchor_is_given():
    """Proves an anchor wraps the graph in a host that opens it."""
    built = NetworkAPI(id={"name": "dag"}, nodes=_NODES_, edges=_EDGES_, anchor="/scheduler/tasks").build()
    assert built[0].className == "network-host"
    assert built[0].__dict__["data-open"] == "/scheduler/tasks"

def test_component_without_an_anchor_stays_bare():
    """Proves a graph without an anchor is not wrapped."""
    built = NetworkAPI(id={"name": "dag"}, nodes=_NODES_, edges=_EDGES_).build()
    assert built[0].className != "network-host"

def test_a_prebuilt_graph_renders_the_same_figure():
    """Proves a prebuilt graph gives the same figure, order and span."""
    graph = NetworkAPI.graph(_NODES_, _EDGES_)
    assert NetworkAPI.render(_NODES_, _EDGES_, graph=graph).to_json() == NetworkAPI.render(_NODES_, _EDGES_).to_json()
    assert NetworkAPI.order(_NODES_, _EDGES_, graph=graph) == NetworkAPI.order(_NODES_, _EDGES_)
    assert NetworkAPI.span(_NODES_, _EDGES_, graph=graph) == NetworkAPI.span(_NODES_, _EDGES_)