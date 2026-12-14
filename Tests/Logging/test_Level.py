"""Tests for `VerboseLevel`: its members, verbosity order, the stdlib severity mapping and resolution."""
import pytest

from Library.Logging import VerboseLevel

def test_members_and_values():
    """The enum holds exactly the seven levels, valued 0 to 6 in verbosity order."""
    assert [(level.name, level.value) for level in VerboseLevel] == [
        ("Silent", 0), ("Exception", 1), ("Error", 2), ("Warning", 3),
        ("Alert", 4), ("Info", 5), ("Debug", 6)]

def test_ordering_is_verbosity_ascending():
    """Values grow with verbosity, so `Debug` is the largest."""
    assert VerboseLevel.Silent.value < VerboseLevel.Exception.value < VerboseLevel.Error.value
    assert VerboseLevel.Error.value < VerboseLevel.Warning.value < VerboseLevel.Alert.value
    assert VerboseLevel.Alert.value < VerboseLevel.Info.value < VerboseLevel.Debug.value

def test_standard_mapping_is_severity_descending():
    """Every level maps to its stdlib `logging` number, `Alert` sitting between Info and Warning."""
    assert VerboseLevel.Debug.Standard == 10
    assert VerboseLevel.Info.Standard == 20
    assert VerboseLevel.Alert.Standard == 25
    assert VerboseLevel.Warning.Standard == 30
    assert VerboseLevel.Error.Standard == 40
    assert VerboseLevel.Exception.Standard == 50
    assert VerboseLevel.Silent.Standard == 60

def test_standard_is_inverse_of_verbosity():
    """Sorting by verbosity sorts the stdlib numbers in reverse."""
    levels = [level for level in VerboseLevel]
    assert [level.Standard for level in sorted(levels, key=lambda item: item.value)] == sorted([level.Standard for level in levels], reverse=True)

@pytest.mark.parametrize("value,expected", [
    (0, VerboseLevel.Debug), (10, VerboseLevel.Debug), (15, VerboseLevel.Debug),
    (20, VerboseLevel.Info), (24, VerboseLevel.Info), (25, VerboseLevel.Alert),
    (29, VerboseLevel.Alert), (30, VerboseLevel.Warning), (39, VerboseLevel.Warning),
    (40, VerboseLevel.Error), (49, VerboseLevel.Error), (50, VerboseLevel.Exception),
    (59, VerboseLevel.Exception), (60, VerboseLevel.Silent), (999, VerboseLevel.Silent)])
def test_standard_resolution_ladder(value, expected):
    """Any stdlib number resolves to the highest level whose threshold it reaches."""
    assert VerboseLevel.standard(value) is expected

def test_resolve_accepts_enum():
    """`resolve` returns a member unchanged."""
    assert VerboseLevel.resolve(VerboseLevel.Info) is VerboseLevel.Info

def test_resolve_accepts_name():
    """`resolve` accepts a member name."""
    assert VerboseLevel.resolve("Warning") is VerboseLevel.Warning

def test_resolve_accepts_standard_integer():
    """`resolve` reads an integer as a stdlib number, not a verbosity value."""
    assert VerboseLevel.resolve(30) is VerboseLevel.Warning

def test_resolve_rejects_unknown_name():
    """An unknown name raises `KeyError`."""
    with pytest.raises(KeyError):
        VerboseLevel.resolve("Verbose")

def test_resolve_rejects_bool():
    """A bool raises `TypeError` although it is an int subclass."""
    with pytest.raises(TypeError):
        VerboseLevel.resolve(True)

def test_resolve_rejects_unsupported_type():
    """Any other type raises `TypeError`."""
    with pytest.raises(TypeError):
        VerboseLevel.resolve(3.5)