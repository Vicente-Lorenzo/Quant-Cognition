"""Tests for `Library.Utility.Enumeration`: member lookup by normalized and near-miss names, and `parse`."""
import pytest

from Library.Utility.Enumeration import EnumerationAPI

class Color(EnumerationAPI):
    """A two-member enumeration whose names need normalizing (`DarkRed`)."""

    DarkRed = 1
    Blue = 2

def test_a_member_is_found_by_its_normalized_name():
    """Case, spaces and underscores do not matter."""
    assert Color("dark_red") is Color.DarkRed
    assert Color("DARK RED") is Color.DarkRed

def test_a_near_miss_is_found_and_a_distant_one_refused():
    """A one-letter typo still finds the member; a name too far from every member raises."""
    assert Color("darkredd") is Color.DarkRed
    with pytest.raises(ValueError):
        Color("Blu")

def test_parse_accepts_names_values_and_members():
    """A name, a value or a member gives the member; unknown text comes back as is, and `None` stays `None`."""
    assert Color.parse("Blue") is Color.Blue
    assert Color.parse(2) is Color.Blue
    assert Color.parse(Color.Blue) is Color.Blue
    assert Color.parse("Nope") == "Nope"
    assert Color.parse(None) is None

class Side(EnumerationAPI):
    """An enumeration whose values are strings different from its names."""

    Buy = "B"
    Sell = "S"

def test_parse_reads_a_string_value_as_its_member():
    """A member's string value gives the member, an exact name still wins, and a loose spelling is never accepted."""
    assert Side.parse("B") is Side.Buy
    assert Side.parse("Sell") is Side.Sell
    assert Side.parse("sel") == "sel"