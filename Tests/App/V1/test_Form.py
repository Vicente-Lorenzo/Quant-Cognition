"""Tests for the V1 form step header."""
from types import SimpleNamespace

from Library.App.V1 import FormAPI, MarkdownAPI
from Tests.App.V1.Harness import EchoAppAPI

class FormAppAPI(EchoAppAPI):
    """The echo app with one form page whose step header has a label and a description."""

    def pages(self) -> None:
        """Links the echo page and the form."""
        super().pages()
        self.link(FormAPI(app=self, path="/form", button="Form", add_step_label="Step", add_step_description="Details"))

class TestStep:
    """An optional description under the step label."""

    def _form_(self, **kwargs) -> FormAPI:
        """Builds a form labeled "A" on a stub app."""
        # A bare stub: no app method is touched when anchor, endpoint and redirect are omitted
        return FormAPI(app=SimpleNamespace(), path="/x", add_step_label="A", **kwargs)

    def test_label_and_description(self):
        """The header is the large label followed by the smaller description."""
        label, description = self._form_(add_step_description="B").__init_step_layout__()
        assert isinstance(label, MarkdownAPI) and label.text == "A" and label.font_size == "30px"
        assert isinstance(description, MarkdownAPI) and description.text == "B" and description.font_size == "16px"

    def test_label_only(self):
        """Without a description the header is the label alone."""
        assert len(self._form_().__init_step_layout__()) == 1

    def test_step_container_is_a_column(self):
        """The app-built form opens with a column header holding the label then the description."""
        app = FormAppAPI()
        _, page = app.locate(endpoint=app.endpointize(path="/form"))
        step = page._content_[0].children[0]
        assert "step d-flex flex-column" in step.className
        assert [child.children for child in step.children] == [["Step"], ["Details"]]