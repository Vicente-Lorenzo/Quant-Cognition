"""Chart components for the V1 app: one component per plotting library and `ChartAPI`, which picks the right one.

`PlotlyAPI` renders a `dcc.Graph`; `MatplotlibAPI` embeds a PNG data URI in an image; `BokehAPI`, `AltairAPI` and
`PanelAPI` embed standalone HTML in an iframe; `HoloviewsAPI` renders through Bokeh. `ChartAPI` dispatches on the
module of the figure's type, so callers hand it any figure and never import the plotting library here.
"""
import io
import base64
from dash import dcc
from typing import Union, Any
from dataclasses import dataclass, field

from Library.App.V1.Component import ComponentAPI, Component, ImageAPI, IframeAPI

@dataclass(kw_only=True)
class PlotlyAPI(ComponentAPI):
    """A Plotly figure (or figure dict) rendered as a `dcc.Graph`, responsive by default."""

    classname: Union[str, None] = field(default="plotly")
    builder: type[Component] = field(default=dcc.Graph)

    figure: Any = field(default=None)
    config: dict = field(default=None)
    responsive: Union[bool, str] = field(default=True)

    def arguments(self) -> dict:
        """Returns the base arguments plus the figure, config and responsive flag, each only when set."""
        kwargs = super().arguments()
        if self.figure is not None: kwargs.update(figure=self.figure)
        if self.config is not None: kwargs.update(config=self.config)
        if self.responsive is not None: kwargs.update(responsive=self.responsive)
        return kwargs

@dataclass(kw_only=True)
class MatplotlibAPI(ImageAPI):
    """A Matplotlib or Seaborn figure rendered once to a transparent PNG and embedded as a data URI."""

    classname: Union[str, None] = field(default="matplotlib")

    figure: Any = field(default=None)

    def generate(self) -> str:
        """
        Renders the figure to a base64 PNG data URI.

        Returns:
            The data URI, or an empty string when there is no figure or it cannot be saved.
        """
        if self.figure is None: return ""
        fig = self.figure
        # An axes array (plt.subplots) or an axes / Seaborn grid is reduced to the figure that owns it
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
        """Returns the image arguments, rendering the figure into `src` on first use unless a source was given."""
        if self.src is None:
            self.src = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class BokehAPI(IframeAPI):
    """A Bokeh figure rendered as a standalone HTML page in an iframe, with Bokeh's scripts loaded from its CDN."""

    classname: Union[str, None] = field(default="bokeh")

    figure: Any = field(default=None)

    def generate(self) -> str:
        """Returns the figure as standalone HTML, or an empty string when there is no figure."""
        if self.figure is None: return ""
        # Imported here so Bokeh is only required by apps that actually draw Bokeh figures
        from bokeh.embed import file_html
        from bokeh.resources import CDN
        return file_html(self.figure, CDN, "Bokeh Plot")

    def arguments(self) -> dict:
        """Returns the iframe arguments, rendering the figure into `srcdoc` on first use unless one was given."""
        if self.srcdoc is None:
            self.srcdoc = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class AltairAPI(IframeAPI):
    """An Altair chart rendered as standalone HTML in an iframe, stretched to fill it."""

    classname: Union[str, None] = field(default="altair")

    figure: Any = field(default=None)

    def generate(self) -> str:
        """Returns the chart as HTML with a full-size, unpadded style injected, or an empty string when there is no chart."""
        if self.figure is None: return ""
        html = self.figure.to_html()
        # Altair sizes the chart to its own defaults; the style makes the page and the chart fill the iframe instead
        style = "<style>html, body, #vis { width: 100%; height: 100%; margin: 0; padding: 0; overflow: hidden; }</style>"
        return html.replace("<head>", f"<head>\n{style}") if "<head>" in html else f"{style}\n{html}"

    def arguments(self) -> dict:
        """Returns the iframe arguments, rendering the chart into `srcdoc` on first use unless one was given."""
        if self.srcdoc is None:
            self.srcdoc = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class PanelAPI(IframeAPI):
    """A Panel object saved as standalone HTML and shown in an iframe."""

    classname: Union[str, None] = field(default="panel")

    figure: Any = field(default=None)

    def generate(self) -> str:
        """Returns the object saved as HTML, or an empty string when there is none."""
        if self.figure is None: return ""
        buf = io.StringIO()
        self.figure.save(buf)
        return buf.getvalue()

    def arguments(self) -> dict:
        """Returns the iframe arguments, rendering the object into `srcdoc` on first use unless one was given."""
        if self.srcdoc is None:
            self.srcdoc = self.generate()
        return super().arguments()

@dataclass(kw_only=True)
class HoloviewsAPI(ComponentAPI):
    """A HoloViews object rendered to its backend figure and built through `ChartAPI`, keeping the Plotly config."""

    classname: Union[str, None] = field(default="holoviews")

    figure: Any = field(default=None)
    config: dict = field(default=None)

    def build(self) -> list[Component]:
        """
        Renders the holoviews figure and builds it through `ChartAPI`.

        Returns:
            The built chart, or an empty container when no figure is set.
        """
        if self.figure is None: return super().build()
        import holoviews as hv
        rendered = hv.render(self.figure)
        # config is passed explicitly and classname is already composed, so neither may travel in kwargs as well
        kwargs = {k: v for k, v in self.__dict__.items() if k not in ["element", "builder", "figure", "config", "classname"]}
        return ChartAPI(figure=rendered, config=self.config, **kwargs).build()

@dataclass(kw_only=True)
class ChartAPI(ComponentAPI):
    """Any supported figure, built through the component of the library that produced it."""

    classname: Union[str, None] = field(default="chart")

    figure: Any = field(default=None)
    config: dict = field(default=None)

    def build(self) -> list[Component]:
        """
        Builds the figure through the component matching its library, detected from the module of its type.

        No figure, a figure dict or an unknown object without a `figure` attribute falls back to Plotly; an unknown
        object with a `figure` attribute is treated as Matplotlib.

        Returns:
            The built components.
        """
        fig = self.figure
        fig_module = type(fig).__module__ if fig is not None else ""
        # The specific component sets its own classname and builder, and only Plotly and HoloViews take a config
        kwargs = {k: v for k, v in self.__dict__.items() if k not in ["element", "builder", "classname", "config"]}
        if fig is None or "plotly" in fig_module or isinstance(fig, dict):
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