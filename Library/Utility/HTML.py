"""HTML rendering helpers: Dash components to markup (`htmlize`), a line-level text diff (`diffize`), and `HtmlAPI`, a file template rendered as HTML.

A pure-function module plus `HtmlAPI`; the output is for static HTML bodies such as notification emails.
"""
import html
import difflib
from typing import Union
from pathlib import Path

from Library.Utility.Typing import format
from Library.Utility.File import FileAPI
from Library.Utility.Path import PathAPI

def formatize(name: str, value: object) -> str:
    """Renders one component property as an HTML attribute.

    Args:
        name: The Dash property name; `className` becomes `class`.
        value: The value; a `style` dict becomes CSS text with kebab-case keys, a `bool` a bare flag attribute.

    Returns:
        The attribute (`name="escaped value"`), the bare name for True, or `""` for False.
    """
    if name == "className":
        name = "class"
    if name == "style" and isinstance(value, dict):
        css_parts = []
        for k, v in value.items():
            css_key = (
                k.replace("_", "-")
                .replace(" ", "-")
                .replace(".", "-")
                .replace("--", "-")
            )
            css_key = "".join(
                ["-" + c.lower() if c.isupper() else c for c in css_key]
            ).lstrip("-")
            css_parts.append(f"{css_key}:{v};")
        # Each entry already ends with its own ";"
        value = "".join(css_parts)
    if isinstance(value, bool):
        return name if value else ""
    escaped = html.escape(str(value), quote=True)
    return f'{name}="{escaped}"'

def stylize(component) -> str:
    """Renders every set property of a component except its children as an attribute string, led by a space when not empty."""
    parts: list[str] = []
    for prop in component._prop_names:
        if prop == "children": continue
        value = getattr(component, prop, None)
        if value is None: continue
        html_key = prop.replace("_", "-")
        attr_str = formatize(html_key, value)
        if attr_str: parts.append(attr_str)
    return "" if not parts else " " + " ".join(parts)

def htmlize(node) -> str:
    """Renders a Dash component tree as HTML.

    Text is escaped as Dash itself renders string children, so a log line or an error message never becomes markup;
    a template that needs markup builds components instead. `None` and `bool` children render as nothing.

    Args:
        node: A component, a text or number, `None`, a `bool`, or a list or tuple of them.

    Returns:
        The HTML.

    Raises:
        TypeError: The node is none of the supported types.
    """
    # Dash is imported on use, so the module loads where Dash is not installed
    from dash.development.base_component import Component
    # bool is an int, so it is matched before the numbers
    if node is None or isinstance(node, bool):
        return ""
    if isinstance(node, (str, int, float)):
        return html.escape(str(node), quote=False)
    if isinstance(node, (list, tuple)):
        return "".join(htmlize(child) for child in node)
    if isinstance(node, Component):
        tag = node.__class__.__name__.lower()
        attributes = stylize(node)
        # A void element has no content and no closing tag: HTML reads a stray `</br>` as a second line break
        if tag in ("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"): return f"<{tag}{attributes}>"
        children = htmlize(node.children)
        return f"<{tag}{attributes}>{children}</{tag}>"
    raise TypeError(f"Unsupported type for htmlize(): {type(node)}")

def diffize(old: str | None, new: str | None) -> str:
    """Renders a line-level diff of two texts as one escaped `<pre>` block.

    Added lines get a green background, removed lines a red one, kept lines none; `ndiff`'s `?` hint lines are dropped.

    Args:
        old: The previous text; `None` reads as empty.
        new: The current text; `None` reads as empty.

    Returns:
        The HTML.
    """
    parts = []
    for line in difflib.ndiff((old or "").splitlines(), (new or "").splitlines()):
        if line.startswith("+ "): parts.append(f'<span style="background:#d4edda;color:#155724">+ {html.escape(line[2:])}</span>')
        elif line.startswith("- "): parts.append(f'<span style="background:#f8d7da;color:#721c24">- {html.escape(line[2:])}</span>')
        elif line.startswith("  "): parts.append(f"<span>{html.escape(line[2:])}</span>")
    return '<pre style="margin:0;">' + "\n".join(parts) + "</pre>"

class HtmlAPI(FileAPI):
    """A text file rendered as HTML, one `Div` per line and a `Br` per blank line, then filled like a template.

    Template text is escaped like any text child, so markup in the file renders literally; values substituted by a
    call are inserted unescaped and are the caller's to escape.
    """

    def __init__(self, data: Union[str, Path, PathAPI], **kwargs):
        """Reads the file and renders it once; `kwargs` are the properties of every line's `Div`.

        Args:
            data: The template text, or a file (a `Path` or a `PathAPI`) to read it from.
            **kwargs: The properties of every line's `Div`.
        """
        # Dash's `html` shadows the standard module only inside this method
        from dash import html
        super().__init__(data)
        self._html_ = htmlize([html.Br() if not line else html.Div(children=line, **kwargs) for line in self._data_.split("\n")])

    def __call__(self, *args, **kwargs) -> str:
        """Fills the rendered template's fields (see `Typing.format`)."""
        return format(self._html_, *args, **kwargs)

    def __str__(self) -> str:
        """Returns the rendered template, fields unfilled."""
        return self._html_

    def __repr__(self) -> str:
        """Returns the rendered template's representation."""
        return repr(self._html_)