"""Tests for `Parameter`: attribute and item access to nested settings, and persistence of every change to the YAML document."""
import pytest

from Library.Utility.Parameter import Parameter

# YAML is an optional extra: without it the module skips instead of failing collection
yaml = pytest.importorskip("yaml")

@pytest.fixture
def document(tmp_path):
    """Returns the path of a fresh YAML document the parameters persist to."""
    return tmp_path / "Backtesting.yml"

def test_values_are_reachable_by_attribute_and_by_item(document):
    """A nested value reads the same through attributes and through item access."""
    parameter = Parameter({"MoneyManagement": {"RiskPercentage": [1.0]}}, document)
    assert parameter.MoneyManagement.RiskPercentage == [1.0]
    assert parameter["MoneyManagement"]["RiskPercentage"] == [1.0]

def test_a_missing_key_is_none_rather_than_an_error(document):
    """An absent key reads as None at any depth instead of raising."""
    parameter = Parameter({"MoneyManagement": {}}, document)
    assert parameter.Absent is None
    assert parameter.MoneyManagement.Absent is None

def test_nested_dictionaries_are_wrapped_eagerly(document):
    """Every nested dictionary is itself a `Parameter`, down to the leaves."""
    parameter = Parameter({"Outer": {"Inner": {"Leaf": 1}}}, document)
    assert isinstance(parameter.Outer, Parameter)
    assert isinstance(parameter.Outer.Inner, Parameter)
    assert parameter.Outer.Inner.Leaf == 1

def test_assignment_persists_to_the_document(document):
    """Assigning a value writes it to the YAML document straight away."""
    parameter = Parameter({"MoneyManagement": {"RiskPercentage": [1.0]}}, document)
    parameter.MoneyManagement.RiskPercentage = [2.0]
    assert yaml.safe_load(document.read_text(encoding="utf-8"))["MoneyManagement"]["RiskPercentage"] == [2.0]

def test_a_nested_assignment_bubbles_to_the_root(document):
    """An assignment two levels down updates the root's data and the saved document."""
    parameter = Parameter({"Outer": {"Inner": {"Leaf": 1}}}, document)
    parameter.Outer.Inner.Leaf = 9
    assert parameter.data["Outer"]["Inner"]["Leaf"] == 9
    assert yaml.safe_load(document.read_text(encoding="utf-8"))["Outer"]["Inner"]["Leaf"] == 9

def test_deleting_a_key_removes_it(document):
    """Deleting an attribute removes that key and leaves the others."""
    parameter = Parameter({"A": 1, "B": 2}, document)
    del parameter.A
    assert parameter.A is None and parameter.B == 2

def test_a_clone_is_independent(document):
    """A clone is a deep copy: changing its nested data leaves the original untouched."""
    parameter = Parameter({"Outer": {"Leaf": 1}}, document)
    clone = parameter.clone()
    clone.data["Outer"]["Leaf"] = 9
    assert parameter.data["Outer"]["Leaf"] == 1

def test_mapping_helpers_expose_the_underlying_data(document):
    """`keys`, `values` and `items` behave as on the underlying dictionary."""
    parameter = Parameter({"A": 1, "B": 2}, document)
    assert sorted(parameter.keys()) == ["A", "B"]
    assert sorted(parameter.values()) == [1, 2]
    assert dict(parameter.items()) == {"A": 1, "B": 2}

def test_saving_keeps_the_key_order_because_order_can_be_load_bearing(document):
    """Saving keeps keys in their original order rather than sorting them."""
    parameter = Parameter({"TechnicalManagement": {"Zeta": [1], "Alpha": [2]}}, document)
    parameter.TechnicalManagement.Zeta = [3]
    assert list(yaml.safe_load(document.read_text(encoding="utf-8"))["TechnicalManagement"]) == ["Zeta", "Alpha"]

@pytest.mark.parametrize("key", ["data", "path", "parent", "parent_key", "_cache_"])
def test_item_assignment_writes_a_key_named_like_a_node_field(document, key):
    """A key that shares its name with one of the node's own fields is stored and saved by item assignment, and the node keeps working."""
    parameter = Parameter({"Name": "Run"}, document)
    parameter[key] = "Value"
    assert parameter[key] == "Value" and parameter.Name == "Run"
    assert yaml.safe_load(document.read_text(encoding="utf-8")) == {"Name": "Run", key: "Value"}