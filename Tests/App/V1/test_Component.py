"""Tests for V1 components: tooltips, the flex default of rows and columns, button tones and links, container elements and store descriptions."""
import pytest
from dash import dcc, html

import Library.App.V1 as V1
from Library.App.V1 import TooltipAPI, TextAPI, ContainerAPI, RowContainerAPI, ColContainerAPI, ButtonAPI, StorageAPI, Tone

class TestTooltip:
    """A CSS-only help icon with a markdown card."""

    def test_builds_icon_and_card_with_heading(self):
        """The tooltip is a "?" icon followed by a card with the heading and the markdown content."""
        [wrap] = TooltipAPI(content="Use `code`", heading="Hint").build()
        assert isinstance(wrap, html.Span) and wrap.className == "tooltip-wrap"
        icon, card = wrap.children
        assert icon.className == "tooltip" and icon.children == "?" and card.className == "tooltip-card"
        heading, markdown = card.children.children
        assert card.children.className == "tooltip-inner" and heading.className == "tooltip-heading" and heading.children == "Hint"
        assert isinstance(markdown, dcc.Markdown) and markdown.children == "Use `code`"

    def test_builds_without_heading(self):
        """Without a heading the card holds only the markdown."""
        [wrap] = TooltipAPI(content="Plain").build()
        [markdown] = wrap.children[1].children.children
        assert isinstance(markdown, dcc.Markdown)

class TestFlexDefault:
    """Rows and columns are flex boxes unless the caller's style says otherwise."""

    def test_bare_column_is_a_flex_column(self):
        """A column with no argument lays out as a flex column."""
        assert ColContainerAPI().build()[0].style == {"display": "flex", "flexDirection": "column"}

    def test_bare_row_is_a_flex_row(self):
        """A row with no argument lays out as a flex row."""
        assert RowContainerAPI().build()[0].style == {"display": "flex", "flexDirection": "row"}

    def test_unrelated_style_arguments_keep_the_default(self):
        """A style argument such as a padding adds to the flex default instead of replacing it."""
        assert ColContainerAPI(padding_top="1px").build()[0].style == {"display": "flex", "flexDirection": "column", "paddingTop": "1px"}

    def test_caller_style_wins_key_by_key(self):
        """A given `display`, from the style or from `hidden`, replaces only that key of the default."""
        assert ColContainerAPI(style={"display": "block"}).build()[0].style == {"display": "block", "flexDirection": "column"}
        assert ColContainerAPI(hidden=True).build()[0].style == {"display": "none", "flexDirection": "column"}

    def test_nested_column_keeps_the_default(self):
        """The style a row hands down to its children leaves a nested column's flex default in place."""
        [row] = RowContainerAPI(elements=[ColContainerAPI()]).build()
        assert row.children[0].style["flexDirection"] == "column"

class TestTone:
    """Add and remove presets."""

    def test_tone_is_exported_under_its_short_name(self):
        """The package exports `Tone`, whose two presets are the Bootstrap success and danger colors."""
        assert [tone.value for tone in Tone] == ["success", "danger"] and "Tone" in V1.__all__

    def test_add_tone_fills_the_style(self):
        """The add preset sets the success color and a 1px solid outline of the same color."""
        [button] = ButtonAPI(tone=Tone.Add).build()
        assert button.color == "success" and button.style == {"outlineColor": "success", "outlineStyle": "solid", "outlineWidth": "1px"}

    def test_remove_tone_fills_the_style(self):
        """The remove preset sets the danger color."""
        assert ButtonAPI(tone=Tone.Remove).build()[0].color == "danger"

    def test_explicit_arguments_win_over_the_tone(self):
        """A background or an outline width given by the caller overrides the preset's."""
        [button] = ButtonAPI(tone=Tone.Add, background="white", outline_width="2px").build()
        assert button.color == "white" and button.style["outlineWidth"] == "2px"

    def test_no_tone_leaves_the_button_plain(self):
        """A button with no tone gets no inline style."""
        assert not hasattr(ButtonAPI().build()[0], "style") or not ButtonAPI().build()[0].style

class TestDescribe:
    """Store data is described for the log without revealing any value."""

    def test_dict_lists_sorted_keys_only(self):
        """A dict is described by its sorted keys; no value appears."""
        assert StorageAPI.describe({"b": "secret", "a": 1}) == "Updated (a · b)"

    def test_other_values_list_type_and_size(self):
        """A sized value gives its type and length, any other value its type alone."""
        assert StorageAPI.describe(["secret", "value"]) == "Updated (list · 2)"
        assert StorageAPI.describe("secret") == "Updated (str · 6)"
        assert StorageAPI.describe(("a", "b")) == "Updated (tuple · 2)"
        assert StorageAPI.describe(5) == "Updated (int)"

    def test_empty_values(self):
        """No data and an empty dict are both `Empty`."""
        assert StorageAPI.describe(None) == "Empty" and StorageAPI.describe({}) == "Empty"

class TestButton:
    """A button's link target and its trigger stores."""

    def test_only_an_external_link_opens_a_new_tab(self):
        """An internal link names no target, so it opens in place; an external one opens a new tab."""
        internal = ButtonAPI(href="/page", external=False).build()[0]
        external = ButtonAPI(href="/page", external=True).build()[0]
        assert not hasattr(internal, "target") and internal.external_link is False
        assert external.target == "_blank" and external.external_link is True

    def test_a_trigger_store_starts_empty(self):
        """A store made from an id holds nothing until the first trigger, which is what the guards test."""
        stores = ButtonAPI(asyncer={"name": "asyncer"}, syncer={"name": "syncer"}).build()[1:]
        assert [store.data for store in stores] == [{}, {}]

class TestContainer:
    """The shapes a container takes its elements in."""

    @pytest.mark.parametrize("elements", [[html.B("one")], (html.B("one"),), html.B("one"), TextAPI(text="one")])
    def test_every_shape_keeps_its_components(self, elements):
        """A list, a tuple, one Dash component and one wrapper all end inside the container."""
        assert len(ContainerAPI(elements=elements).build()[0].children) == 1

    def test_none_is_an_empty_container(self):
        """No elements build an empty container."""
        assert ContainerAPI(elements=None).build()[0].children == []