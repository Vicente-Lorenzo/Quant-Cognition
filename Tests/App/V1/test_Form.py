"""Tests for the V1 form step header."""
from types import SimpleNamespace

from Library.App.V1 import FormAPI, MarkdownAPI

class TestStep:
    """AC6: an optional description under the step label."""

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