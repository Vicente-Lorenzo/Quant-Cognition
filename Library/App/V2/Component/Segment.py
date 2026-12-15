"""Segmented choices for the V2 app: `ChoiceAPI` describes one choice and `SegmentAPI` is the page mixin that builds the buttons, ids and state for a row of them."""
from dash import html
from typing import Any
from dataclasses import dataclass

from Library.App.V2.Component.Component import ButtonAPI, ContainerAPI, IconAPI, TextAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class ChoiceAPI:
    """
    One choice of a segment.

    Attributes:
        value: The key of the choice.
        label: The text of the button.
        icon: The icon class of the button.
        tint: The color of the choice.
        tooltip: The tooltip text.
        state: The value a row's column holds when the choice is on; the choice's value when not given.
    """

    value: str
    label: str
    icon: str = None
    tint: str = None
    tooltip: str = None
    state: Any = MISSING

    def __post_init__(self) -> None:
        """Defaults the state to the value."""
        if self.state is MISSING: self.state = self.value

class SegmentAPI:
    """
    A row of choice buttons for a page, driven by the rows selected in a table.

    A page lists its choices in `_CHOICES_`, registers the ids with `_segment_ids_` and puts `_segment_()` in its layout.
    """

    _CHOICES_: tuple = ()

    def _segment_(self, gate=None) -> ContainerAPI:
        """
        Builds the row of buttons, all disabled until a selection enables them.

        Args:
            gate: Unused.
        """
        buttons = []
        for choice in self._CHOICES_:
            label = [IconAPI(icon=choice.icon)] if choice.icon else []
            label.append(TextAPI(text=choice.label))
            buttons.append(ButtonAPI(id=getattr(self, self._segment_attribute_(choice)), label=label, background="secondary", classname="app-segment-choice", tooltip=choice.tooltip, disabled=True))
        return ContainerAPI(builder=html.Div, basename="", classname="app-segment", elements=buttons)

    @staticmethod
    def _segment_attribute_(choice: ChoiceAPI) -> str:
        """
        Names the page attribute that holds the id of a choice's button.

        Args:
            choice: The choice.
        """
        return f"{choice.value.upper()}_SEGMENT"

    def _segment_ids_(self) -> None:
        """Registers the id of each choice's button on the page."""
        for choice in self._CHOICES_:
            setattr(self, self._segment_attribute_(choice), self.register(type="segment", name=choice.value.lower()))

    def _segment_choice_(self, trigger) -> str:
        """
        Finds the choice a button click belongs to.

        Args:
            trigger: The id of the clicked button.

        Returns:
            The choice's value, or None for an unknown button.
        """
        for choice in self._CHOICES_:
            if trigger == getattr(self, self._segment_attribute_(choice)): return choice.value
        return None

    def _segment_state_(self, state, column: str) -> tuple[list, list]:
        """
        Derives the buttons' state from the selected rows.

        Args:
            state: The table state, whose `rows` are the selected rows.
            column: The column that holds the choice's state.

        Returns:
            The disabled and the active flags of each button: all disabled without a selection, and the button on that every selected row agrees with active.
        """
        rows = list((state or {}).get("rows") or [])
        marked = [row.get(column) for row in rows]
        uniform = marked[0] if marked and all(value == marked[0] for value in marked) else MISSING
        disabled = [not rows for _ in self._CHOICES_]
        active = [uniform is not MISSING and choice.state == uniform for choice in self._CHOICES_]
        return disabled, active