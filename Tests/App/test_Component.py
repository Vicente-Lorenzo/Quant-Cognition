"""Tests for V2 components: a button's link target, the shapes a container takes its elements in, and the snapshot import and zip scripts."""
import io
import json
import base64
import shutil
import zipfile
import subprocess

import pytest
from dash import html

import Library.App.V2 as V2
from Library.App.V2 import ButtonAPI, ContainerAPI, TextAPI
from Library.Utility.Path import inspect_module

class TestButton:
    """A button's link target."""

    def test_only_an_external_link_opens_a_new_tab(self):
        """An internal link names no target, so it opens in place; an external one opens a new tab."""
        internal, external = ButtonAPI(href="/page", external=False).build()[0], ButtonAPI(href="/page", external=True).build()[0]
        assert not hasattr(internal, "target") and internal.external_link is False
        assert external.target == "_blank" and external.external_link is True

class TestContainer:
    """The shapes a container takes its elements in."""

    @pytest.mark.parametrize("elements", [[html.B("one")], (html.B("one"),), html.B("one"), TextAPI(text="one")])
    def test_every_shape_keeps_its_components(self, elements):
        """A list, a tuple, one Dash component and one wrapper all end inside the container."""
        assert len(ContainerAPI(elements=elements).build()[0].children) == 1

    def test_no_elements_is_an_empty_container(self):
        """A container given nothing, or None, is built empty."""
        assert ContainerAPI().build()[0].children == [] and ContainerAPI(elements=None).build()[0].children == []

@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_import_keeps_accented_text():
    """A snapshot is read as UTF-8, so accented and non-Latin text comes back as it was saved."""
    source = (inspect_module(V2.__file__) / "Assets" / "Callbacks" / "Import.js").read_text(encoding="utf-8").strip()
    snapshot = json.dumps({"components": [{"id": "name", "prop": "value", "value": "Conceição €"}]}, ensure_ascii=False)
    contents = "data:application/json;base64," + base64.b64encode(snapshot.encode("utf-8")).decode("ascii")
    program = f"const props = []; global.window = {{dash_clientside: {{set_props: (id, values) => props.push([id, values])}}}};\nconst script = {source};\nscript({json.dumps(contents)}, 'snapshot.json'); console.log(JSON.stringify(props));"
    result = subprocess.run(["node", "-"], input=program, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0 and json.loads(result.stdout) == [["name", {"value": "Conceição €"}]], result.stderr

@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_a_zip_keeps_accented_names():
    """The zip the browser builds is read back with its accented entry name and its content."""
    source = (inspect_module(V2.__file__) / "Assets" / "Scripts" / "Archive.js").read_text(encoding="utf-8")
    program = f"global.window = {{}};\n{source}\nwindow.Quant.archive([{{name: 'Posições.csv', body: 'Preço'}}]).arrayBuffer().then(data => console.log(Buffer.from(data).toString('base64')));"
    result = subprocess.run(["node", "-"], input=program, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result.stdout))) as archive:
        assert archive.namelist() == ["Posições.csv"] and archive.read("Posições.csv").decode("utf-8") == "Preço"