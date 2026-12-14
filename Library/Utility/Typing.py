"""Typing, reflection and text helpers: the `MISSING` sentinel, member lookups, casting, form values and safe formatting.

A pure-function module: every helper is stateless and free of framework vocabulary. `Missing` is the sentinel's class.
The member lookups (`has*`/`get*`) read class and instance dictionaries and slots directly, so they never run a
property getter or `__getattr__`; `mro` widens a lookup to the base classes, `slots` admits slot members.
"""
import math
from typing import Union, Final

class Missing:
    """The type of `MISSING`, the "not supplied" sentinel: falsy, so `value or default` works, and distinct from `None`."""

    def __repr__(self) -> str:
        """Returns `Missing`."""
        return "Missing"

    def __bool__(self) -> bool:
        """Returns False, so an omitted argument reads as falsy."""
        return False

# The single instance every "not supplied" default uses; compare with `is MISSING` or by truth
MISSING: Final[Missing] = Missing()

def isclass(obj: object) -> bool:
    """Tells whether an object is a class."""
    return isinstance(obj, type)

def iscallable(obj: object) -> bool:
    """Tells whether an object is callable."""
    return callable(obj)

def ismethod(obj: object) -> bool:
    """Tells whether a class-dictionary entry is a routine, unwrapping `classmethod` and `staticmethod`."""
    import inspect
    v = obj.__func__ if isinstance(obj, (classmethod, staticmethod)) else obj
    return inspect.isroutine(v)

def isproperty(obj: object) -> bool:
    """Tells whether a class-dictionary entry is a `property`."""
    return isinstance(obj, property)

def getclass(obj: object) -> type:
    """Returns the object itself when it is a class, else its type."""
    return obj if isclass(obj) else type(obj)

def getmro(obj: object) -> tuple[type, ...]:
    """Returns the method resolution order of an object's class."""
    cls = getclass(obj)
    return cls.__mro__

def getslots(cls: object, *, mro: bool) -> tuple[str, ...]:
    """Returns the slot names a class declares, without duplicates and without `__dict__`/`__weakref__`.

    Args:
        cls: A class, or an instance whose class is read.
        mro: Whether to include the slots of the base classes, nearest first.

    Returns:
        The slot names in declaration order.
    """
    cls = getclass(cls)
    classes = getmro(cls) if mro else (cls,)
    seen: set[str] = set()
    ordered: list[str] = []
    for c in classes:
        slots = c.__dict__.get("__slots__")
        if slots is None:
            continue
        # `__slots__ = "name"` declares one slot, not one per character
        names = (slots,) if isinstance(slots, str) else tuple(slots)
        for n in names:
            if isinstance(n, str) and n not in ("__dict__", "__weakref__") and n not in seen:
                seen.add(n)
                ordered.append(n)
    return tuple(ordered)

def getclasses(obj: object, *, mro: bool) -> tuple[type, ...]:
    """Returns the classes a lookup searches: the whole MRO, or only the object's class."""
    cls = getclass(obj)
    return getmro(cls) if mro else (cls,)

def hasmember(obj: object, name: str, *, mro: bool = False, slots: bool = True) -> bool:
    """Tells whether a name is defined on an object or its class, without triggering a getter.

    Args:
        obj: A class or an instance.
        name: The member name.
        mro: Whether to search the base classes too.
        slots: Whether slot members count; with False, a slot descriptor on the class does not count either.

    Returns:
        Whether the member exists; an unset slot on an instance falls through to the class lookup.
    """
    if not isclass(obj):
        d = getattr(obj, "__dict__", None)
        if isinstance(d, dict) and name in d:
            return True
        if slots:
            cls = type(obj)
            if name in getslots(cls, mro=mro):
                # A declared slot counts only once it holds a value
                try:
                    object.__getattribute__(obj, name)
                    return True
                except AttributeError:
                    pass
        obj = type(obj)
    for c in getclasses(obj, mro=mro):
        if name in c.__dict__:
            if not slots and name in getslots(c, mro=False):
                return False
            return True
    return False

def getmember(obj: object, name: str, *, mro: bool, slots: bool) -> tuple[bool, object]:
    """Reads an instance member from the instance dictionary or a set slot, never from the class.

    Args:
        obj: The instance.
        name: The member name.
        mro: Whether slots declared on base classes count.
        slots: Whether slot members are read at all.

    Returns:
        `(True, value)` when found, else `(False, None)`.
    """
    d = getattr(obj, "__dict__", None)
    if isinstance(d, dict) and name in d:
        return True, d[name]
    if slots:
        cls = type(obj)
        if name in getslots(cls, mro=mro):
            try:
                return True, object.__getattribute__(obj, name)
            except AttributeError:
                pass
    return False, None

def hasattribute(obj: object, name: str, *, mro: bool = False, slots: bool = True) -> bool:
    """Tells whether a name is a data attribute: on a class, a non-routine non-property entry; on an instance, a non-callable member.

    Args:
        obj: A class or an instance.
        name: The attribute name.
        mro: Whether to search the base classes too.
        slots: Whether slot members count.

    Returns:
        Whether the attribute exists; an instance never falls back to its class.
    """
    if isclass(obj):
        # The nearest class defining the name decides, as attribute lookup would
        for c in getclasses(obj, mro=mro):
            if name in c.__dict__:
                v = c.__dict__[name]
                if ismethod(v) or isproperty(v):
                    return False
                if not slots and name in getslots(c, mro=False):
                    return False
                return True
        return False
    found, v = getmember(obj, name, slots=slots, mro=mro)
    return found and not iscallable(v)

def getattribute(obj: object, name: str, default = None, *, mro: bool = False, slots: bool = True):
    """Returns a data attribute under the rules of `hasattribute`, or a default.

    Args:
        obj: A class or an instance.
        name: The attribute name.
        default: The value returned when the attribute is absent or is a routine, property or callable.
        mro: Whether to search the base classes too.
        slots: Whether slot members count.

    Returns:
        The attribute's raw value (a class entry is not bound), or the default.
    """
    if isclass(obj):
        for c in getclasses(obj, mro=mro):
            if name in c.__dict__:
                v = c.__dict__[name]
                if ismethod(v) or isproperty(v):
                    return default
                if not slots and name in getslots(c, mro=False):
                    return default
                return v
        return default
    found, v = getmember(obj, name, slots=slots, mro=mro)
    if not found or iscallable(v):
        return default
    return v

def hasmethod(obj: object, name: str, *, mro: bool = False, slots: bool = True) -> bool:
    """Tells whether a name is a method: a callable instance member, or a routine in a class dictionary.

    Args:
        obj: A class or an instance.
        name: The method name.
        mro: Whether to search the base classes too.
        slots: Whether slot members count.

    Returns:
        Whether the method exists.
    """
    if not isclass(obj):
        found, v = getmember(obj, name, slots=slots, mro=mro)
        if found and iscallable(v):
            return True
        obj = type(obj)
    for c in getclasses(obj, mro=mro):
        if name in c.__dict__ and ismethod(c.__dict__[name]):
            return True
    return False

def getmethod(obj: object, name: str, default = None, *, slots: bool = True, mro: bool = False):
    """Returns a method under the rules of `hasmethod`, bound to the instance when one is given.

    Args:
        obj: A class or an instance.
        name: The method name.
        default: The value returned when no method is found.
        slots: Whether slot members count.
        mro: Whether to search the base classes too.

    Returns:
        A callable instance member as stored, a class routine bound through its descriptor for an instance,
        the raw class-dictionary entry for a class, or the default.
    """
    if not isclass(obj):
        found, v = getmember(obj, name, slots=slots, mro=mro)
        if found and iscallable(v):
            return v
        inst = obj
        cls = type(obj)
        for c in getclasses(cls, mro=mro):
            if name in c.__dict__ and ismethod(c.__dict__[name]):
                member = c.__dict__[name]
                # Binding through `__get__` gives a bound method, a class-bound classmethod or the plain staticmethod function
                return member.__get__(inst, cls) if hasattr(member, "__get__") else member
        return default
    for c in getclasses(obj, mro=mro):
        if name in c.__dict__ and ismethod(c.__dict__[name]):
            return c.__dict__[name]
    return default

def hasproperty(obj: object, name: str, *, mro: bool = False) -> bool:
    """Tells whether a name is a `property` on an object's class (or its bases with `mro`)."""
    for c in getclasses(obj, mro=mro):
        if name in c.__dict__ and isproperty(c.__dict__[name]):
            return True
    return False

def getproperty(obj: object, name: str, default = None, *, mro: bool = False):
    """Returns the `property` object a name holds on an object's class, never its value, or a default."""
    for c in getclasses(obj, mro=mro):
        if name in c.__dict__ and isproperty(c.__dict__[name]):
            return c.__dict__[name]
    return default

def getvariable(value: object, scope: dict) -> Union[str, None]:
    """Returns the first name in a scope bound to exactly this object (by identity), or `None`."""
    for name, obj in scope.items():
        if obj is value:
            return name
    return None

def findvariable(value: object) -> Union[str, None]:
    """Returns the caller's name for an object, searching its locals then its globals, or `None`."""
    import inspect
    frame = inspect.currentframe()
    # Frame references are deleted on exit, so the frames do not form a reference cycle that outlives the call
    try:
        caller = frame.f_back
        name = getvariable(value, caller.f_locals)
        if name: return name
        name = getvariable(value, caller.f_globals)
        if name: return name
        return None
    finally:
        del caller
        del frame

def normalize(text: str) -> str:
    """Reduces text to its lowercase alphanumerics, for fuzzy name matching (`Long_Only` and `long only` give `longonly`)."""
    return "".join(character for character in text if character.isalnum()).lower()

def cast(cast_value, cast_type: type, cast_default):
    """Converts a value to a type, or returns a default when the conversion fails.

    Args:
        cast_value: The value.
        cast_type: The target type, also used as the converter.
        cast_default: The value returned on a `TypeError` or `ValueError`.

    Returns:
        The value itself when already of the type, the converted value, or the default.
    """
    try:
        return cast_value if isinstance(cast_value, cast_type) else cast_type(cast_value)
    except (TypeError, ValueError):
        return cast_default

def clean(value):
    """Strips a string and turns a blank one into `None`; any other value, `None` and `bool` included, passes through unchanged.

    `None` is the right sentinel here, not `MISSING`: it is the value a blank form cell persists as (SQL NULL).
    """
    if isinstance(value, str): return value.strip() or None
    return value

def as_float(value) -> Union[float, None]:
    """Reads a raw form value as a finite float.

    Args:
        value: A cell or input value: a number, a numeric string with stray spaces, a blank or anything else.

    Returns:
        The float, or `None` for a blank, a `bool`, anything `float()` refuses and a non-finite result.
    """
    value = clean(value)
    # A bool is an int to float(), but a checkbox is never a number
    if value is None or isinstance(value, bool): return None
    # OverflowError covers integers past the float range (10 ** 400)
    try: number = float(value)
    except (TypeError, ValueError, OverflowError): return None
    return number if math.isfinite(number) else None

def to_str(value) -> Union[str, None]:
    """Renders a stored value back as input-cell text, the inverse of `as_float` and `clean`.

    Args:
        value: The stored value.

    Returns:
        The text (a whole float drops its `.0`, so `3.0` gives `"3"` and `-0.0` gives `"0"`), or `None` for `None`, a `bool`, a non-finite float and blank text.
    """
    if value is None or isinstance(value, bool): return None
    if isinstance(value, float):
        # int() raises on NaN and infinity, so non-finite values are refused before it
        if not math.isfinite(value): return None
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, int): return str(value)
    return str(value).strip() or None

def contains(text: str, substrings: Union[str, tuple, list], case_sensitive: bool = False) -> bool:
    """Tells whether text contains any of the substrings, ignoring case by default.

    Args:
        text: The text searched.
        substrings: One substring or several.
        case_sensitive: Whether case must match.

    Returns:
        Whether at least one substring occurs.
    """
    if isinstance(substrings, str):
        subs: list[str] = [substrings]
    else:
        subs = list(substrings)
    if not case_sensitive:
        text = text.lower()
        subs = [s.lower() for s in subs]
    return any(sub in text for sub in subs)

def format(original: str, *args, **kwargs) -> str:
    """Formats a template in one pass, rendering a missing named field as empty text.

    Positional and named fields resolve together and `{{`/`}}` unescape exactly once; a second pass would
    re-parse the first pass's output and substitute the unescaped braces.

    Args:
        original: The template.
        *args: Positional field values (`{0}` or auto-numbered `{}`).
        **kwargs: Named field values; a name the template uses but the call omits renders as `""`.

    Returns:
        The formatted text, or `original` unchanged when no argument is given.
    """
    from string import Formatter
    from collections import defaultdict
    if not args and not kwargs: return original
    return Formatter().vformat(original, args, defaultdict(str, kwargs))