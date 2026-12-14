"""Tests for `Library.Utility.Typing`: looking up members, attributes, methods and properties without triggering them, plus value conversion and text formatting.

Two switches recur in the lookups: `mro` also searches the base classes (off by default) and `slots` counts members
declared in `__slots__` (on by default). Each test defines the small classes it inspects.
"""
from dataclasses import dataclass
from Library.Utility.Typing import (
    cast,
    clean,
    as_float,
    to_str,
    format,
    contains,
    hasmember,
    hasmethod,
    getmethod,
    hasproperty,
    getproperty,
    hasattribute,
    getattribute
)

def test_hasmember():
    """`hasmember` finds members of the instance and its own class, and inherited ones only with `mro`."""
    class Base:
        """A base class with an attribute, a method and a property."""

        y = 2

        def f(self):
            """A method to inherit."""
            return 1

        @property
        def p(self):
            """A property to inherit."""
            return 10
    class Child(Base):
        """A subclass with one attribute of its own."""

        z = 3
    c = Child()
    c.x = 1
    assert hasmember(c, "x") is True
    assert hasmember(c, "z") is True
    assert hasmember(c, "f", mro=False) is False
    assert hasmember(c, "f", mro=True) is True
    assert hasmember(c, "p", mro=True) is True

def test_hasmember_slots():
    """A slot counts as a member of both the instance and the class, and of neither with `slots=False`."""
    class S:
        """A class storing its one attribute in a slot."""

        __slots__ = ("x",)

        def __init__(self):
            """Fills the slot."""
            self.x = 5
    s = S()
    assert hasmember(s, "x", slots=True) is True
    assert hasmember(s, "x", slots=False) is False
    assert hasmember(S, "x", slots=True) is True
    assert hasmember(S, "x", slots=False) is False

def test_attribute():
    """An attribute set in the constructor belongs to the instance; the class reports it absent and reads it as None."""
    class A:
        """A class with one instance attribute."""

        def __init__(self):
            """Sets the instance attribute."""
            self.x = 1
    a = A()
    assert hasattribute(a, "x") is True
    assert getattribute(a, "x") == 1
    assert hasattribute(A, "x") is False
    assert getattribute(A, "x") is None

def test_attribute_mro():
    """An inherited class attribute is found only with `mro`."""
    class Base:
        """A base class with one attribute."""

        y = 2
    class Child(Base):
        """A subclass that adds nothing."""

        pass
    assert hasattribute(Child, "y", mro=False) is False
    assert hasattribute(Child, "y", mro=True) is True
    assert getattribute(Child, "y", mro=True) == 2

def test_method():
    """Instance, static and class methods count as methods, never as attributes."""
    class A:
        """A class with one attribute and one method of each kind."""

        z = 3

        def f(self):
            """An instance method."""
            return 1

        @staticmethod
        def s():
            """A static method."""
            return 2

        @classmethod
        def c(cls):
            """A class method."""
            return 3
    assert hasattribute(A, "z") is True
    assert hasattribute(A, "f") is False
    assert hasattribute(A, "s") is False
    assert hasattribute(A, "c") is False
    assert hasmethod(A, "f") is True
    assert hasmethod(A, "s") is True
    assert hasmethod(A, "c") is True

def test_method_binding():
    """`getmethod` on an instance returns each kind of method ready to call without passing `self` or `cls`."""
    class A:
        """A class with one method of each kind."""

        def f(self):
            """An instance method."""
            return 10

        @classmethod
        def c(cls):
            """A class method returning the name of the class it is bound to."""
            return cls.__name__

        @staticmethod
        def s():
            """A static method."""
            return 7
    a = A()
    mf = getmethod(a, "f")
    assert callable(mf) is True
    assert mf() == 10
    mc = getmethod(a, "c")
    assert callable(mc) is True
    assert mc() == "A"
    ms = getmethod(a, "s")
    assert callable(ms) is True
    assert ms() == 7

def test_property():
    """A property is neither an attribute nor a method, and `getproperty` returns the property object, not its value."""
    class A:
        """A class with one property."""

        @property
        def p(self):
            """The property under test."""
            return 10
    a = A()
    assert hasattribute(A, "p") is False
    assert hasmethod(A, "p") is False
    assert hasproperty(A, "p") is True
    assert hasproperty(a, "p") is True
    assert isinstance(getproperty(A, "p"), property) is True
    assert isinstance(getproperty(a, "p"), property) is True

def test_slots():
    """A slot reads as an attribute, and is absent (None when read) with `slots=False`."""
    class S:
        """A class storing its one attribute in a slot."""

        __slots__ = ("x",)

        def __init__(self):
            """Fills the slot."""
            self.x = 5
    s = S()
    assert hasattribute(s, "x", slots=True) is True
    assert getattribute(s, "x", slots=True) == 5
    assert hasattribute(s, "x", slots=False) is False
    assert getattribute(s, "x", slots=False) is None
    assert hasattribute(S, "x", slots=True) is True
    assert hasattribute(S, "x", slots=False) is False

def test_slots_mro():
    """A slot declared on a base class is found only with `mro`, even though the instance holds a value in it."""
    class Base:
        """A base class with one slot."""

        __slots__ = ("b",)

        def __init__(self):
            """Fills the base slot."""
            self.b = 1
    class Child(Base):
        """A subclass with a slot of its own."""

        __slots__ = ("c",)

        def __init__(self):
            """Fills both slots."""
            super().__init__()
            self.c = 2
    ch = Child()
    assert hasattribute(ch, "b", slots=True, mro=False) is False
    assert hasattribute(ch, "c", slots=True, mro=False) is True
    assert hasattribute(ch, "b", slots=True, mro=True) is True
    assert hasattribute(ch, "c", slots=True, mro=True) is True

def test_callable_method():
    """A function stored on an instance counts as a method, not as an attribute."""
    class A:
        """An empty class."""

        pass
    a = A()
    a.fun = lambda: 123
    assert hasattribute(a, "fun") is False
    assert hasmethod(a, "fun") is True
    assert getmethod(a, "fun")() == 123

def test_dataclass_slots():
    """The slots a dataclass generates behave like slots written by hand."""
    @dataclass(slots=True)
    class D:
        """A slotted dataclass with one field."""

        x: int
    d = D(7)
    assert hasattribute(d, "x", slots=True) is True
    assert getattribute(d, "x", slots=True) == 7
    assert hasattribute(d, "x", slots=False) is False
    assert getattribute(d, "x", slots=False) is None
    assert hasattribute(D, "x", slots=True) is True
    assert hasattribute(D, "x", slots=False) is False

def test_cast():
    """`cast` converts a value, keeps one already of the type, and returns the default when the conversion fails."""
    assert cast("123", int, 0) == 123
    assert cast(123, int, 0) == 123
    assert cast("nope", int, 0) == 0
    assert cast(None, int, 0) == 0

def test_contains():
    """`contains` ignores case unless told otherwise, and one match among several substrings is enough."""
    assert contains("Hello World", "world") is True
    assert contains("Hello World", "WORLD") is True
    assert contains("Hello World", "WORLD", case_sensitive=True) is False
    assert contains("Hello World", ("bye", "world")) is True
    assert contains("Hello World", ["bye", "mars"]) is False

def test_clean_strips_text_and_nulls_blanks():
    """`clean` strips text, turns blank text into None and leaves other values alone, 0 and False included."""
    assert clean(None) is None and clean("") is None and clean("   ") is None
    assert clean(" x ") == "x"
    assert clean(5) == 5 and clean(0) == 0 and clean(False) is False

def test_as_float_parses_numbers_and_refuses_the_rest():
    """`as_float` reads numbers and numeric text, and returns None for anything else."""
    assert as_float("1.5") == 1.5 and as_float(" 2 ") == 2.0 and as_float(3) == 3.0
    for value in ("abc", "  ", None, [1]):
        assert as_float(value) is None

def test_as_float_refuses_non_finite_values():
    """NaN, infinities and an integer too large for a float all read as None."""
    for value in ("nan", "inf", float("-inf"), 10 ** 400):
        assert as_float(value) is None

def test_to_str_renders_cell_text():
    """`to_str` drops the `.0` of whole floats and the sign of negative zero, strips text and returns None for blanks."""
    assert to_str(3.0) == "3" and to_str(2.5) == "2.5" and to_str(-0.0) == "0" and to_str(7) == "7"
    assert to_str(" x ") == "x"
    assert to_str("  ") is None and to_str(None) is None

def test_to_str_refuses_non_finite_values():
    """NaN and infinities have no cell text and render as None."""
    for value in (float("nan"), float("inf"), float("-inf")):
        assert to_str(value) is None

def test_bool_is_refused_in_both_directions():
    """A boolean is neither read as a number nor rendered as text, although Python counts it as an integer."""
    for value in (True, False):
        assert as_float(value) is None and to_str(value) is None

def test_format_resolves_positional_and_named_fields_together():
    """Positional and named fields fill in one call, doubled braces become literal ones and a missing name is empty."""
    assert format("Hi {0} {name}", "a", name="b") == "Hi a b"
    assert format("Hi {0} {name} {{lit}} {missing}", "a", name="b") == "Hi a b {lit} "

def test_format_unescapes_literal_braces_once():
    """`{{x}}` becomes the literal `{x}` and is not then filled as a field, whichever kinds of argument are given."""
    assert format("{{x}} {0}", "a") == "{x} a"
    assert format("{{x}} {name}", name="b") == "{x} b"
    assert format("{{x}} {0} {name}", "a", name="b") == "{x} a b"

def test_format_renders_a_missing_name_empty_and_numbers_positions():
    """A missing name renders empty, bare `{}` fields fill in order, and a call without arguments returns the template unchanged."""
    assert format("[{missing}]", name="b") == "[]"
    assert format("{} {}", "a", "b") == "a b"
    assert format("{untouched}") == "{untouched}"