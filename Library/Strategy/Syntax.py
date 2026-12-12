class SweepAPI(list):

    def __init__(self, *options) -> None:
        super().__init__(options)

    def __repr__(self) -> str:
        return f"SweepAPI({', '.join(repr(option) for option in self)})"

class SyntaxAPI:

    SEPARATOR = " · "
    SEPARATORS = ("·", ";")
    LIST = ("[", "]")
    SWEEP = ("{", "}")

    @staticmethod
    def _decode_(text: str):
        part = str(text).strip()
        if part == "": return None
        for cast in (int, float):
            try: return cast(part)
            except ValueError: continue
        return part

    @classmethod
    def _split_(cls, text: str, delimiters: tuple) -> list[str]:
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
        return [cls.read(item) for item in cls._split_(body, (",",))] if body.strip() else []

    @classmethod
    def read(cls, text: str):
        part = str(text).strip()
        if len(part) >= 2 and (part[0], part[-1]) == cls.SWEEP: return SweepAPI(*cls._items_(part[1:-1]))
        if len(part) >= 2 and (part[0], part[-1]) == cls.LIST: return cls._items_(part[1:-1])
        return cls._decode_(part)

    @classmethod
    def write(cls, value) -> str:
        if value is None: return ""
        if isinstance(value, SweepAPI): return f"{cls.SWEEP[0]}{', '.join(cls.write(option) for option in value)}{cls.SWEEP[1]}"
        if isinstance(value, (list, tuple)): return f"{cls.LIST[0]}{', '.join(cls.write(item) for item in value)}{cls.LIST[1]}"
        return str(value)

    @staticmethod
    def numbered(body) -> bool:
        return isinstance(body, dict) and bool(body) and all(str(key).replace("-", "").strip().isdigit() for key in body)

    @classmethod
    def format_value(cls, value) -> str:
        if value is None: return ""
        if isinstance(value, (list, tuple)) and not isinstance(value, SweepAPI): return ", ".join(cls.write(item) for item in value)
        return cls.write(value)

    @classmethod
    def parse_value(cls, text: str) -> list:
        return [cls.read(part) for part in cls._split_(text, (",",))]

    @classmethod
    def format_slots(cls, value) -> str:
        if value is None: return ""
        if not isinstance(value, (list, tuple)) or isinstance(value, SweepAPI): return cls.write(value)
        return cls.SEPARATOR.join(cls.write(slot) for slot in value)

    @classmethod
    def parse_slots(cls, text: str) -> list:
        body = str(text).strip()
        if body == "": return []
        return [cls.read(part) for part in cls._split_(body, cls.SEPARATORS)]