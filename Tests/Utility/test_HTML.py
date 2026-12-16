"""Tests for `Library.Utility.HTML`: rendering Dash components to HTML text, escaping, style attributes and line diffs."""
import pytest

from Library.Utility.HTML import diffize, formatize, htmlize, stylize

# Dash is an optional extra: without it the module skips instead of failing collection
html = pytest.importorskip("dash.html")

def test_text():
    """Plain text renders as itself."""
    assert htmlize("hello") == "hello"

def test_number():
    """A number renders as its string form."""
    assert htmlize(5) == "5"

def test_list():
    """A list renders as its items concatenated."""
    assert htmlize(["a", "b"]) == "ab"

def test_basic_component():
    """A component renders as its lowercase tag around its child."""
    div = html.Div("hi")
    assert htmlize(div) == "<div>hi</div>"

def test_component_with_props():
    """Props render as attributes, with `className` written as `class`."""
    div = html.Div("x", id="foo", className="bar")
    assert htmlize(div) == '<div id="foo" class="bar">x</div>'

def test_nested():
    """Child components render recursively in order."""
    comp = html.Div([html.H1("A"), html.P("B")])
    assert htmlize(comp) == "<div><h1>A</h1><p>B</p></div>"

def test_none_child():
    """A None child renders as an empty element."""
    div = html.Div(None)
    assert htmlize(div) == "<div></div>"

def test_stylize():
    """`stylize` renders only the attribute string, with a leading space."""
    div = html.Div("x", id="a")
    assert stylize(div) == ' id="a"'

def test_text_is_escaped():
    """Markup characters in text are escaped, bare and inside components."""
    assert htmlize("a<b") == "a&lt;b"
    assert htmlize(html.Div("x & <y>")) == "<div>x &amp; &lt;y&gt;</div>"

def test_style_entries_are_separated_by_one_semicolon():
    """A style dict renders with kebab-case keys, each entry closed by exactly one semicolon."""
    assert formatize("style", {"fontSize": "10pt", "color": "red"}) == 'style="font-size:10pt;color:red;"'

def test_bool_children_render_empty():
    """Boolean children render as nothing, as they do in Dash."""
    assert htmlize(html.Div(True)) == "<div></div>"
    assert htmlize([False, "x"]) == "x"

def test_diff_escapes_markup():
    """A diff escapes markup in the compared texts, so no raw tag reaches the page."""
    assert "&lt;script&gt;" in diffize("", "<script>")
    assert "<script>" not in diffize("", "<script>")

def test_diff_of_missing_texts_is_empty():
    """None compares as empty text: two Nones give an empty block and None to text shows an addition."""
    assert diffize(None, None) == '<pre style="margin:0;"></pre>'
    assert "+ x" in diffize(None, "x")

def test_diff_marks_kept_removed_and_added_lines():
    """Kept lines are plain, removed lines red and added lines green, and difflib's `?` hint lines are dropped."""
    diff = diffize("keep\nold", "keep\nnew")
    assert "<span>keep</span>" in diff
    assert '<span style="background:#f8d7da;color:#721c24">- old</span>' in diff
    assert '<span style="background:#d4edda;color:#155724">+ new</span>' in diff
    assert "? " not in diff

def test_a_void_element_has_no_closing_tag():
    """A line break and a rule render as one tag each, since HTML reads `</br>` as a second break."""
    assert htmlize(html.Br()) == "<br>"
    assert htmlize(html.Div(["a", html.Br(), "b", html.Hr(className="rule")])) == '<div>a<br>b<hr class="rule"></div>'
    assert htmlize(html.Img(src="logo.png")) == '<img src="logo.png">'