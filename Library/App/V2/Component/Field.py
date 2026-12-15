"""Form fields of the V2 app: `FieldAPI` describes one field once and serves its control, its value in a row, its stored value and its command-line flag; `ControlType` lists the controls."""
from typing import Any, Callable
from dataclasses import dataclass, field

from Library.App.V2.Core.Callback import ComponentID
from Library.App.V2.Component.Component import Component, InputAPI, SelectAPI, SwitchAPI, TextareaAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Runtime import join_arguments, split_arguments

class ControlType(EnumerationAPI):
    """The kinds of control a field is shown with."""

    Text = "text"
    Number = "number"
    Select = "select"
    Switch = "switch"
    Textarea = "textarea"

@dataclass(kw_only=True, eq=False)
class FieldAPI:
    """
    One field of a form, described once.

    Attributes:
        name: The key of the field; the page holds its id under `F_<NAME>`.
        label: The caption; the name in title case when not given.
        column: The key in rows and payloads; the label without spaces when not given.
        control: The control, as a member or its value.
        help: The tooltip text.
        placeholder: The text of an empty input.
        options: The choices of a select: a list, or a callable of the page and a row.
        default: The initial value, or a callable of the page.
        minimum: The least number an input accepts.
        step: The step of a number input.
        flag: The command-line flag; `--name` with dashes when not given.
        identity: Whether the field identifies the row, so it is not written back.
        required: Whether an empty value is refused.
        stored: Whether the value is part of the payload.
        rendered: Whether the field is shown in the form.
        group: A name shared by neighbors that go in one row.
        wrapper: The CSS class of the box that holds the control and its suffix.
        suffix: A callable of the page that returns the components after the control.
        decode: Replaces the reading of a row.
        encode: Replaces the writing of a value.
    """

    name: str
    label: str = None
    column: str = None
    control: ControlType | str = ControlType.Text
    help: str = None
    placeholder: str = None
    options: list | Callable = field(default_factory=list)
    default: Any = None
    minimum: int | float = None
    step: int | float = None
    flag: str = None
    identity: bool = False
    required: bool = False
    stored: bool = True
    rendered: bool = True
    group: str = None
    wrapper: str = None
    suffix: Callable = None
    decode: Callable = None
    encode: Callable = None

    def __post_init__(self):
        """Normalizes the control and derives the attribute, id, flag, label and column that were not given."""
        self.control = self.control if isinstance(self.control, ControlType) else ControlType(self.control)
        self.attribute = f"F_{self.name.upper()}"
        self.id = ComponentID()
        self.id.name = self.attribute
        if self.flag is None: self.flag = "--" + self.name.replace("_", "-")
        if self.label is None: self.label = self.name.replace("_", " ").title()
        if self.column is None: self.column = self.label.replace(" ", "")

    @property
    def switched(self) -> bool:
        """Tells whether the field is a switch."""
        return self.control is ControlType.Switch

    @property
    def dynamic(self) -> bool:
        """Tells whether the options come from a callable."""
        return self.control is ControlType.Select and callable(self.options)

    def bind(self, page) -> dict:
        """
        Finds the id of the field's control on a page.

        Args:
            page: The page.
        """
        return getattr(page, self.attribute)

    def initial(self, page):
        """
        Returns the initial value.

        Args:
            page: The page, passed to a callable default.
        """
        return self.default(page) if callable(self.default) else self.default

    def choose(self, page, row: dict = None) -> list:
        """
        Returns the choices.

        Args:
            page: The page, passed to a callable.
            row: The row being edited, passed to a callable.
        """
        return self.options(page, row) if callable(self.options) else self.options

    def build(self, page, **over) -> list[Component]:
        """
        Builds the field's control.

        Args:
            page: The page that owns the field.
            **over: Properties given to the control.
        """
        identifier = self.bind(page)
        value = self.initial(page)
        if self.control is ControlType.Select:
            return SelectAPI(id=identifier, options=self.choose(page), value=value, **over).build()
        if self.control is ControlType.Switch:
            return SwitchAPI(id=identifier, label=self.label, value=value, **over).build()
        if self.control is ControlType.Textarea:
            return TextareaAPI(id=identifier, value=value, **over).build()
        return InputAPI(id=identifier, type=self.control.value, placeholder=self.placeholder, value=value, min=self.minimum, step=self.step, **over).build()

    def read(self, row: dict, page=None):
        """
        Reads the field's value out of a row.

        Args:
            row: The row, by column.
            page: The page, for the default.

        Returns:
            The decoded value; for a switch a bool, true unless the row says False when the default is on; the default for a missing value.
        """
        if self.decode: return self.decode(row)
        value = row.get(self.column)
        if self.switched: return value is not False if self.initial(page) else bool(value)
        return self.initial(page) if value is None else value

    def write(self, value):
        """
        Turns a control's value into the stored one: a bool for a switch, 0 for an empty number and None for an empty text.

        Args:
            value: The control's value.
        """
        if self.encode: return self.encode(value)
        if self.switched: return bool(value)
        if self.control is ControlType.Number: return value or 0
        return value or None

    def argument(self, value) -> list:
        """
        Turns a control's value into command-line tokens.

        Args:
            value: The control's value.

        Returns:
            The flag for a switch that is on; the flag and the value for a value; nothing for an empty one.
        """
        if self.switched: return [self.flag] if value else []
        if value is None or value == "": return []
        return [self.flag, str(value)]

    @staticmethod
    def command(fields, values, *leading) -> str:
        """
        Builds a command line.

        Args:
            fields: The fields, in the order of the values.
            values: The control values.
            *leading: The tokens that come first.
        """
        parts = list(leading)
        for entry, value in zip(fields, values): parts += entry.argument(value)
        return join_arguments(parts)

    @staticmethod
    def parse(fields, arguments) -> dict:
        """
        Reads a command line back into values by label.

        Args:
            fields: The fields.
            arguments: The command line.

        Returns:
            The value of each flag found: `Yes` for a switch, empty for a flag with no value; unknown tokens are skipped.
        """
        flags = {entry.flag: entry for entry in fields}
        parsed, tokens, index = {}, split_arguments(arguments), 0
        while index < len(tokens):
            entry = flags.get(tokens[index])
            if entry is None:
                index += 1
                continue
            if entry.switched:
                parsed[entry.label or entry.name] = "Yes"
                index += 1
                continue
            value = tokens[index + 1] if index + 1 < len(tokens) else ""
            parsed[entry.label or entry.name] = "" if value in flags else value
            index += 2 if value not in flags else 1
        return parsed

    @staticmethod
    def index(fields) -> dict:
        """Maps the fields by name."""
        return {entry.name: entry for entry in fields}

    @staticmethod
    def payload(fields, values) -> dict:
        """
        Builds the stored values of a form.

        Args:
            fields: The fields, in the order of the values.
            values: The control values.

        Returns:
            The stored values by column, without the fields that are not stored or that identify the row.
        """
        return {entry.column: entry.write(value) for entry, value in zip(fields, values) if entry.stored and not entry.identity}

    @staticmethod
    def choices(values) -> list[dict]:
        """Turns plain values into select options."""
        return [{"label": value, "value": value} for value in values]

    @staticmethod
    def missing(fields, values) -> list:
        """
        Lists the required fields that are empty.

        Args:
            fields: The fields, in the order of the values.
            values: The control values.

        Returns:
            The labels.
        """
        return [entry.label for entry, value in zip(fields, values) if entry.required and not value]

    @classmethod
    def requirement(cls, fields, values) -> str:
        """
        Builds the message for the required fields that are empty.

        Args:
            fields: The fields, in the order of the values.
            values: The control values.

        Returns:
            The message, empty when nothing is missing.
        """
        missing = cls.missing(fields, values)
        if not missing: return ""
        names = missing[0] if len(missing) == 1 else f"{', '.join(missing[:-1])} and {missing[-1]}"
        return f"{names} {'is' if len(missing) == 1 else 'are'} required"