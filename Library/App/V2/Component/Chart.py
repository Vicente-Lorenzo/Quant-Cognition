"""Figure components for the V2 app: `PlotlyAPI`, `NetworkAPI` for dependency graphs, wrappers for Matplotlib, Bokeh, Altair, Panel and HoloViews figures, and `ChartAPI`, which picks the wrapper from the figure's library."""
import io
import base64
from typing import Any
from dash import dcc, html
from dataclasses import dataclass

from Library.App.V2.Component.Component import ComponentAPI, Component, ImageAPI, IframeAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class PlotlyAPI(ComponentAPI):
    """A Plotly figure in a responsive graph."""

    classname: str = "plotly"
    builder: type[Component] = dcc.Graph

    figure: Any = ComponentAPI.prop()
    config: dict = ComponentAPI.prop()
    responsive: bool | str = ComponentAPI.prop(default=True)

@dataclass(kw_only=True)
class NetworkAPI(PlotlyAPI):
    """
    A directed acyclic graph drawn as layers of nodes joined by arrows.

    Attributes:
        nodes: The nodes as dicts with a `uid` and optionally `label`, `color`, `symbol` and `link`.
        edges: The arrows as (predecessor, successor) pairs of node uids.
        tint: The color of lines, arrows and text.
        fallback: The color of nodes that have none.
        placeholder: The text shown when there are no nodes.
        anchor: The page path a click on a node opens; the graph is not wrapped when unset.
    """

    classname: str = "network"

    nodes: list = MISSING
    edges: list = MISSING
    tint: str = "#868993"
    fallback: str = "#565a66"
    placeholder: str = "No nodes"
    anchor: str = MISSING

    _CONFIG_ = {"displayModeBar": False, "displaylogo": False, "scrollZoom": False, "doubleClick": False}
    _AXIS_ = {"visible": False, "fixedrange": True}
    _ARROW_ = 0.42
    _HEAD_ = 0.60

    @classmethod
    def layout(cls, figure, tint: str, reversed: bool = False):
        """
        Applies the shared look: no axes, legend, margins or dragging, on a transparent background.

        Args:
            figure: The figure.
            tint: The font color.
            reversed: Whether the vertical axis runs top down, so the first layer is on top.

        Returns:
            The figure.
        """
        vertical = {**cls._AXIS_, "autorange": "reversed"} if reversed else cls._AXIS_
        figure.update_layout(
            showlegend=False,
            margin={"l": 8, "r": 8, "t": 8, "b": 8},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            dragmode=False,
            xaxis=cls._AXIS_,
            yaxis=vertical,
            font={"color": tint}
        )
        return figure

    @classmethod
    def blank(cls, text: str, tint: str = "#868993"):
        """
        Builds an empty figure with a centered message.

        Args:
            text: The message.
            tint: The message color.
        """
        import plotly.graph_objects as go
        figure = go.Figure()
        figure.update_layout(annotations=[{"text": text, "showarrow": False, "xref": "paper", "yref": "paper", "x": 0.5, "y": 0.5, "font": {"color": tint, "size": 13}}])
        return cls.layout(figure, tint)

    @staticmethod
    def graph(nodes: list, edges: list):
        """
        Builds the graph with each node's layer: its topological generation.

        Args:
            nodes: The nodes.
            edges: The arrows; those naming an unknown node are dropped.

        Returns:
            The graph, or None when it has a cycle.
        """
        import networkx as nx
        keys = [node["uid"] for node in nodes]
        graph = nx.DiGraph()
        graph.add_nodes_from(keys)
        graph.add_edges_from([(predecessor, successor) for predecessor, successor in edges if predecessor in keys and successor in keys])
        if not nx.is_directed_acyclic_graph(graph): return None
        for layer, members in enumerate(nx.topological_generations(graph)):
            for node in members: graph.nodes[node]["layer"] = layer
        return graph

    @classmethod
    def depth(cls, nodes: list, edges: list, graph=MISSING) -> int:
        """
        Counts the layers of the graph.

        Args:
            nodes: The nodes.
            edges: The arrows.
            graph: The graph, when already built.

        Returns:
            The layer count; 1 when there is a cycle and 0 when there are no nodes.
        """
        if graph is MISSING: graph = cls.graph(nodes, edges) if nodes else None
        if graph is None: return 1 if nodes else 0
        return 1 + max((graph.nodes[node]["layer"] for node in graph.nodes()), default=0)

    @classmethod
    def span(cls, nodes: list, edges: list, graph=MISSING) -> int:
        """
        Counts the nodes of the widest layer.

        Args:
            nodes: The nodes.
            edges: The arrows.
            graph: The graph, when already built.

        Returns:
            The widest layer; the node count when there is a cycle.
        """
        if graph is MISSING: graph = cls.graph(nodes, edges) if nodes else None
        if graph is None: return len(nodes)
        layers = {}
        for node in graph.nodes(): layers.setdefault(graph.nodes[node]["layer"], 0)
        for node in graph.nodes(): layers[graph.nodes[node]["layer"]] += 1
        return max(layers.values(), default=0)

    @classmethod
    def order(cls, nodes: list, edges: list, graph=MISSING) -> list:
        """
        Lists the node uids by layer, then by uid.

        Args:
            nodes: The nodes.
            edges: The arrows.
            graph: The graph, when already built.

        Returns:
            The uids; in the given order when there is a cycle.
        """
        if graph is MISSING: graph = cls.graph(nodes, edges) if nodes else None
        if graph is None: return [node["uid"] for node in nodes]
        return sorted(graph.nodes(), key=lambda node: (graph.nodes[node]["layer"], node))

    @staticmethod
    def stacked(graph) -> dict:
        """
        Places the nodes for a left-to-right layout: each connected group in its own column span, largest first.

        Args:
            graph: The graph with each node's layer.

        Returns:
            The (x, y) position of each node; within a layer the order follows the mean position of the parents.
        """
        import networkx as nx
        position, offset = {}, 0
        for members in sorted(nx.weakly_connected_components(graph), key=lambda members: (-len(members), min(members))):
            layers = {}
            for node in sorted(members, key=lambda node: graph.nodes[node]["layer"]): layers.setdefault(graph.nodes[node]["layer"], []).append(node)
            width = max(len(row) for row in layers.values())
            for layer in sorted(layers):
                row = sorted(layers[layer], key=lambda node: (sum(position[parent][0] for parent in graph.predecessors(node)) / max(1, graph.in_degree(node)), node))
                for index, node in enumerate(row): position[node] = (offset + (width - len(row)) / 2 + index, float(layer))
            offset += width
        return position

    @classmethod
    def render(cls, nodes: list, edges: list, tint: str = "#868993", fallback: str = "#565a66", placeholder: str = "No nodes", graph=MISSING, align: str = "vertical"):
        """
        Draws the graph.

        Args:
            nodes: The nodes.
            edges: The arrows.
            tint: The color of lines, arrows and text.
            fallback: The color of nodes that have none.
            placeholder: The text shown when there are no nodes.
            graph: The graph, when already built.
            align: `vertical` stacks the layers top down, `horizontal` runs them left to right.

        Returns:
            The figure; a message instead when there are no nodes or the graph has a cycle.
        """
        import networkx as nx
        import plotly.graph_objects as go
        if not nodes: return cls.blank(placeholder, tint)
        if graph is MISSING: graph = cls.graph(nodes, edges)
        if graph is None: return cls.blank("Dependency cycle detected", tint)
        position = cls.stacked(graph) if align == "horizontal" else nx.multipartite_layout(graph, subset_key="layer")
        ordered = list(graph.nodes())
        catalog = {node["uid"]: node for node in nodes}
        horizontal, vertical, arrows = [], [], []
        for predecessor, successor in graph.edges():
            ax, ay = position[predecessor]
            bx, by = position[successor]
            horizontal += [ax, bx, None]
            vertical += [ay, by, None]
            arrows.append({"ax": ax + (bx - ax) * cls._ARROW_, "ay": ay + (by - ay) * cls._ARROW_,
                           "x": ax + (bx - ax) * cls._HEAD_, "y": ay + (by - ay) * cls._HEAD_,
                           "xref": "x", "yref": "y", "axref": "x", "ayref": "y", "showarrow": True,
                           "arrowhead": 2, "arrowsize": 1.2, "arrowwidth": 2.4, "arrowcolor": tint})
        figure = go.Figure()
        figure.add_trace(go.Scatter(x=horizontal, y=vertical, mode="lines", hoverinfo="skip", line={"color": tint, "width": 2.4, "shape": "spline"}))
        figure.add_trace(go.Scatter(x=[position[node][0] for node in ordered], y=[position[node][1] for node in ordered],
                                    mode="markers+text", customdata=[[node, catalog[node].get("link") or ""] for node in ordered], hoverinfo="none",
                                    marker={"size": 26, "color": [catalog[node].get("color") or fallback for node in ordered],
                                            "line": {"width": 0}, "symbol": [catalog[node].get("symbol") or "circle" for node in ordered], "opacity": 1},
                                    text=[catalog[node].get("label") or node for node in ordered], textposition="middle right" if align == "horizontal" else "bottom center",
                                    textfont={"color": tint, "size": 11.5, "family": "inherit"}))
        figure.update_layout(annotations=arrows)
        return cls.layout(figure, tint, reversed=True)

    def __post_init__(self):
        """Defaults the config, and the figure from the nodes and edges."""
        super().__post_init__()
        if self.config is MISSING: self.config = self._CONFIG_
        if self.figure is MISSING:
            self.figure = self.render(self.nodes or [], self.edges or [], self.tint, self.fallback, self.placeholder) if self.nodes is not MISSING else self.blank(self.placeholder, self.tint)

    def build(self) -> list[Component]:
        """Builds the graph, wrapped in a host that carries the page path a click on a node opens when `anchor` is set."""
        graph = super().build()
        if self.anchor is MISSING: return graph
        return [html.Div(graph, className="network-host", **{"data-open": self.anchor})]

@dataclass(kw_only=True)
class MatplotlibAPI(ImageAPI):
    """A Matplotlib figure rendered to a PNG data URI."""

    classname: str = "matplotlib"

    figure: Any = MISSING

    def generate(self) -> str:
        """
        Renders the figure to a PNG.

        Returns:
            The data URI; empty when there is no figure or it cannot be saved.
        """
        if self.figure is MISSING: return ""
        fig = self.figure
        if hasattr(fig, "flat"): fig = fig.flat[0]
        if hasattr(fig, "figure"): fig = fig.figure
        if hasattr(fig, "savefig"):
            buf = io.BytesIO()
            fig.savefig(buf, format="png", bbox_inches="tight", transparent=True)
            buf.seek(0)
            encoded = base64.b64encode(buf.read()).decode("utf-8")
            return f"data:image/png;base64,{encoded}"
        return ""

    def arguments(self) -> dict:
        """Collects the keyword arguments, rendering the figure into the source unless one is given."""
        if self.src is MISSING: self.src = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class _EmbedAPI_(IframeAPI):
    """The base of the figures rendered to a standalone HTML page inside an iframe."""

    figure: Any = MISSING

    def generate(self) -> str:
        """Renders the figure to the page; empty in the base class."""
        return ""

    def arguments(self) -> dict:
        """Collects the keyword arguments, rendering the figure into the page unless one is given."""
        if self.srcdoc is MISSING: self.srcdoc = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class BokehAPI(_EmbedAPI_):
    """A Bokeh figure."""

    classname: str = "bokeh"

    def generate(self) -> str:
        """Renders the figure to a page that loads Bokeh from its CDN."""
        if self.figure is MISSING: return ""
        from bokeh.embed import file_html
        from bokeh.resources import CDN
        return file_html(self.figure, CDN, "Bokeh Plot")

@dataclass(kw_only=True)
class AltairAPI(_EmbedAPI_):
    """An Altair chart."""

    classname: str = "altair"

    def generate(self) -> str:
        """Renders the chart to a page that fills the frame."""
        if self.figure is MISSING: return ""
        html = self.figure.to_html()
        style = "<style>html, body, #vis { width: 100%; height: 100%; margin: 0; padding: 0; overflow: hidden; }</style>"
        return html.replace("<head>", f"<head>\n{style}") if "<head>" in html else f"{style}\n{html}"

@dataclass(kw_only=True)
class PanelAPI(_EmbedAPI_):
    """A Panel object."""

    classname: str = "panel"

    def generate(self) -> str:
        """Renders the object to a page."""
        if self.figure is MISSING: return ""
        buf = io.StringIO()
        self.figure.save(buf)
        return buf.getvalue()

@dataclass(kw_only=True)
class HoloviewsAPI(ComponentAPI):
    """A HoloViews object, rendered to the figure of its backend and shown as a chart."""

    classname: str = "holoviews"

    figure: Any = MISSING
    config: dict = MISSING

    def build(self) -> list[Component]:
        """Renders the object with HoloViews, then builds it through `ChartAPI`."""
        if self.figure is MISSING: return super().build()
        import holoviews as hv
        rendered = hv.render(self.figure)
        # The rendered figure replaces this component, so its other fields carry over to the chart
        kwargs = {k: v for k, v in self.__dict__.items() if k not in ["element", "builder", "classname", "figure", "config"]}
        return ChartAPI(figure=rendered, config=self.config, **kwargs).build()

@dataclass(kw_only=True)
class ChartAPI(ComponentAPI):
    """A figure of any supported library: picks the component that matches the figure's module."""

    classname: str = "chart"

    figure: Any = MISSING
    config: dict = MISSING

    def build(self) -> list[Component]:
        """Builds the figure with the wrapper of its library; Plotly for a dict, an unset figure or an unknown type."""
        fig = self.figure
        fig_module = type(fig).__module__ if fig is not MISSING else ""
        # Every field but the class names and the config is handed to the wrapper that matches the figure
        kwargs = {k: v for k, v in self.__dict__.items() if k not in ["element", "builder", "classname", "config"]}
        if fig is MISSING or "plotly" in fig_module or isinstance(fig, dict):
            return PlotlyAPI(config=self.config, **kwargs).build()
        elif "matplotlib" in fig_module or "seaborn" in fig_module:
            return MatplotlibAPI(**kwargs).build()
        elif "bokeh" in fig_module:
            return BokehAPI(**kwargs).build()
        elif "altair" in fig_module:
            return AltairAPI(**kwargs).build()
        elif "panel" in fig_module:
            return PanelAPI(**kwargs).build()
        elif "holoviews" in fig_module:
            return HoloviewsAPI(config=self.config, **kwargs).build()
        else:
            if hasattr(fig, "figure"):
                return MatplotlibAPI(**kwargs).build()
            return PlotlyAPI(config=self.config, **kwargs).build()