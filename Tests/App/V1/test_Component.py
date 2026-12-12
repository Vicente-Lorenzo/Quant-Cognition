"""Tests for V1 components: tooltips, the flex default of rows and columns, and button tones."""
from dash import dcc, html

import Library.App.V1 as V1
from Library.App.V1 import TooltipAPI, RowContainerAPI, ColContainerAPI, ButtonAPI, Tone

class TestTooltip:
    """AC5: a CSS-only help icon with a markdown card."""

    def test_builds_icon_and_card_with_heading(self):
        [wrap] = TooltipAPI(content="Use `code`", heading="Hint").build()
        assert isinstance(wrap, html.Span) and wrap.className == "tooltip-wrap"
        icon, card = wrap.children
        assert icon.className == "tooltip" and icon.children == "?" and card.className == "tooltip-card"
        heading, markdown = card.children.children
        assert card.children.className == "tooltip-inner" and heading.className == "tooltip-heading" and heading.children == "Hint"
        assert isinstance(markdown, dcc.Markdown) and markdown.children == "Use `code`"

    def test_builds_without_heading(self):
        [wrap] = TooltipAPI(content="Plain").build()
        [markdown] = wrap.children[1].children.children
        assert isinstance(markdown, dcc.Markdown)

class TestFlexDefault:
    """AC8: rows and columns are flex boxes unless the caller's style says otherwise."""

    def test_bare_column_is_a_flex_column(self):
        assert ColContainerAPI().build()[0].style == {"display": "flex", "flexDirection": "column"}

    def test_bare_row_is_a_flex_row(self):
        assert RowContainerAPI().build()[0].style == {"display": "flex", "flexDirection": "row"}

    def test_unrelated_style_arguments_keep_the_default(self):
        assert ColContainerAPI(padding_top="1px").build()[0].style == {"display": "flex", "flexDirection": "column", "paddingTop": "1px"}

    def test_caller_style_wins_key_by_key(self):
        assert ColContainerAPI(style={"display": "block"}).build()[0].style == {"display": "block", "flexDirection": "column"}
        assert ColContainerAPI(hidden=True).build()[0].style == {"display": "none", "flexDirection": "column"}

    def test_nested_column_keeps_the_default(self):
        [row] = RowContainerAPI(elements=[ColContainerAPI()]).build()
        assert row.children[0].style["flexDirection"] == "column"

class TestTone:
    """AC9: add and remove presets."""

    def test_tone_is_exported_under_its_short_name(self):
        assert [tone.value for tone in Tone] == ["success", "danger"] and "Tone" in V1.__all__

    def test_add_tone_fills_the_style(self):
        [button] = ButtonAPI(tone=Tone.Add).build()
        assert button.color == "success" and button.style == {"outlineColor": "success", "outlineStyle": "solid", "outlineWidth": "1px"}

    def test_remove_tone_fills_the_style(self):
        assert ButtonAPI(tone=Tone.Remove).build()[0].color == "danger"

    def test_explicit_arguments_win_over_the_tone(self):
        [button] = ButtonAPI(tone=Tone.Add, background="white", outline_width="2px").build()
        assert button.color == "white" and button.style["outlineWidth"] == "2px"

    def test_no_tone_leaves_the_button_plain(self):
        assert not hasattr(ButtonAPI().build()[0], "style") or not ButtonAPI().build()[0].style