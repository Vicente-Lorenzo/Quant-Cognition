"""The text syntax of parameter values: lists in square brackets, sweeps in braces, slots joined by a separator.

Main classes: `SweepAPI` (a set of options to try) and `SyntaxAPI` (reading and writing the syntax).
"""
class SweepAPI(list):
    """
    A list of alternative values a parameter takes in an optimization sweep.

    Kept as its own type so a sweep is told apart from an ordinary list.
    """

    def __init__(self, *options) -> None:
        """
        Creates the sweep from its options.

        Args:
            *options: The values the sweep covers.
        """
        super().__init__(options)

    def __repr__(self) -> str:
        """Returns the sweep written as `SweepAPI(option, ...)`."""
        return f"SweepAPI({', '.join(repr(option) for option in self)})"

class SyntaxAPI:
    """
    Reads and writes parameter values as text.

    `SEPARATOR` joins slots when writing, `SEPARATORS` are the delimiters accepted when reading, and `LIST` and `SWEEP` are the bracket pairs.
    """

    SEPARATOR = " · "
    SEPARATORS = ("·", ";")
    LIST = ("[", "]")
    SWEEP = ("{", "}")

    @staticmethod
    def _decode_(text: str):
        """
        Decodes one scalar.

        Args:
            text: The text of the value.

        Returns:
            An int, else a float, else the stripped text; None when the text is empty.
        """
        part = str(text).strip()
        if part == "": return None
        for cast in (int, float):
            try: return cast(part)
            except ValueError: continue
        return part

    @classmethod
    def _split_(cls, text: str, delimiters: tuple) -> list[str]:
        """
        Splits text on delimiters that sit outside every bracket.

        Args:
            text: The text to split.
            delimiters: The characters to split on.

        Returns:
            The parts, delimiters excluded.
        """
        parts, current, depth = [], [], 0
        for character in str(text):
            if character in (cls.LIST[0], cls.SWEEP[0]): depth += 1
            elif character in (cls.LIST[1], cls.SWEEP[1]): depth -= 1
            if depth == 0 and character in delimiters:
                parts.append("".join(current))
                current = []
            else: current.append(character)
        parts.append("".join(current))
        return parts

    @classmethod
    def _items_(cls, body: str) -> list:
        """
        Decodes the comma-separated items of a bracket body.

        Args:
            body: The text between the brackets.

        Returns:
            The decoded items, empty for a blank body.
        """
        return [cls.read(item) for item in cls._split_(body, (",",))] if body.strip() else []

    @classmethod
    def read(cls, text: str):
        """
        Reads a value from text.

        Args:
            text: A scalar, a `[list]` or a `{sweep}`.

        Returns:
            A `SweepAPI` for braces, a list for brackets, otherwise the decoded scalar.
        """
        part = str(text).strip()
        if len(part) >= 2 and (part[0], part[-1]) == cls.SWEEP: return SweepAPI(*cls._items_(part[1:-1]))
        if len(part) >= 2 and (part[0], part[-1]) == cls.LIST: return cls._items_(part[1:-1])
        return cls._decode_(part)

    @classmethod
    def write(cls, value) -> str:
        """
        Writes a value as text, the inverse of `read`.

        Args:
            value: A scalar, list, tuple, sweep or None.

        Returns:
            The text; empty for None.
        """
        if value is None: return ""
        if isinstance(value, SweepAPI): return f"{cls.SWEEP[0]}{', '.join(cls.write(option) for option in value)}{cls.SWEEP[1]}"
        if isinstance(value, (list, tuple)): return f"{cls.LIST[0]}{', '.join(cls.write(item) for item in value)}{cls.LIST[1]}"
        return str(value)

    @staticmethod
    def numbered(body) -> bool:
        """
        Tells whether a mapping is numbered, that is non-empty with only integer keys.

        Args:
            body: The value to test.

        Returns:
            True for a dictionary whose keys all read as integers.
        """
        return isinstance(body, dict) and bool(body) and all(str(key).replace("-", "").strip().isdigit() for key in body)

    @classmethod
    def format_value(cls, value) -> str:
        """
        Writes a value for a single editable cell, a list as comma-separated items.

        Args:
            value: The value to write.

        Returns:
            The text; empty for None.
        """
        if value is None: return ""
        if isinstance(value, (list, tuple)) and not isinstance(value, SweepAPI): return ", ".join(cls.write(item) for item in value)
        return cls.write(value)

    @classmethod
    def parse_value(cls, text: str) -> list:
        """
        Reads the comma-separated values of a cell.

        Args:
            text: The cell text.

        Returns:
            One decoded value per part.
        """
        return [cls.read(part) for part in cls._split_(text, (",",))]

    @classmethod
    def format_slots(cls, value) -> str:
        """
        Writes a list of slots joined by the house separator.

        Args:
            value: A list or tuple of slots, or any single value.

        Returns:
            The text; empty for None, and a non-list written as is.
        """
        if value is None: return ""
        if not isinstance(value, (list, tuple)) or isinstance(value, SweepAPI): return cls.write(value)
        return cls.SEPARATOR.join(cls.write(slot) for slot in value)

    @classmethod
    def parse_slots(cls, text: str) -> list:
        """
        Reads slots separated by the house separators.

        Args:
            text: The slots text.

        Returns:
            One decoded value per slot; empty for blank text.
        """
        body = str(text).strip()
        if body == "": return []
        return [cls.read(part) for part in cls._split_(body, cls.SEPARATORS)]