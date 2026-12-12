import dash.html as html
from Library.Utility.HTML import diffize, formatize, htmlize, stylize

def test_text():
    assert htmlize("hello") == "hello"

def test_number():
    assert htmlize(5) == "5"

def test_list():
    assert htmlize(["a", "b"]) == "ab"

def test_basic_component():
    div = html.Div("hi")
    assert htmlize(div) == "<div>hi</div>"

def test_component_with_props():
    div = html.Div("x", id="foo", className="bar")
    assert htmlize(div) == '<div id="foo" class="bar">x</div>'

def test_nested():
    comp = html.Div([html.H1("A"), html.P("B")])
    assert htmlize(comp) == "<div><h1>A</h1><p>B</p></div>"

def test_none_child():
    div = html.Div(None)
    assert htmlize(div) == "<div></div>"

def test_stylize():
    div = html.Div("x", id="a")
    assert stylize(div) == ' id="a"'

def test_text_is_escaped():
    assert htmlize("a<b") == "a&lt;b"
    assert htmlize(html.Div("x & <y>")) == "<div>x &amp; &lt;y&gt;</div>"

def test_style_entries_are_separated_by_one_semicolon():
    assert formatize("style", {"fontSize": "10pt", "color": "red"}) == 'style="font-size:10pt;color:red;"'

def test_bool_children_render_empty():
    assert htmlize(html.Div(True)) == "<div></div>"
    assert htmlize([False, "x"]) == "x"

def test_diff_escapes_markup():
    assert "&lt;script&gt;" in diffize("", "<script>")
    assert "<script>" not in diffize("", "<script>")

def test_diff_of_missing_texts_is_empty():
    assert diffize(None, None) == '<pre style="margin:0;"></pre>'
    assert "+ x" in diffize(None, "x")

def test_diff_marks_kept_removed_and_added_lines():
    diff = diffize("keep\nold", "keep\nnew")
    assert "<span>keep</span>" in diff
    assert '<span style="background:#f8d7da;color:#721c24">- old</span>' in diff
    assert '<span style="background:#d4edda;color:#155724">+ new</span>' in diff
    assert "? " not in diff