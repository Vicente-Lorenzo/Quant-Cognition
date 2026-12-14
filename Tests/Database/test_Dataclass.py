"""Tests of `DataclassAPI`: construction, column metadata and export to plain data."""
import pytest
from typing import Union
from dataclasses import dataclass, InitVar
from enum import Enum
from Library.Database.Dataclass import DataclassAPI

class TestEnum(Enum):
    """An enumeration to export by member name."""

    A = 1
    B = 2

@dataclass(kw_only=True)
class NestedClass(DataclassAPI):
    """A record held by another one."""

    name: str

@dataclass(kw_only=True)
class ParentClass(DataclassAPI):
    """A record with every kind of member: a field, an enum, a nested record, an InitVar and a property."""

    value: int
    enum_val: TestEnum
    nested: NestedClass
    init_val: InitVar[int]

    def __post_init__(self, init_val):
        """Keeps the InitVar under a private name."""
        self._init_val = init_val

    @property
    def computed(self):
        """Returns a derived value; a plain property, not exported by default."""
        return self.value * 2

def test_dataclass_initialization():
    """A record takes its UID and fields by keyword."""
    obj = ParentClass(UID=100, value=10, enum_val=TestEnum.A, nested=NestedClass(name="Test"), init_val=5)
    assert obj.UID == 100
    assert obj.value == 10

def test_datameta_api_attributes():
    """`ID` names fields and properties, a nested field by the field holding it, and rejects an unknown name."""
    assert ParentClass.ID.UID == "UID"
    assert ParentClass.ID.value == "value"
    assert ParentClass.ID.nested.name == "nested"
    assert ParentClass.ID.computed == "computed"
    with pytest.raises(AttributeError):
        _ = ParentClass.ID.does_not_exist

def test_dataclass_parse():
    """A single attribute exports as its value, its enum name or its record's UID."""
    nested = NestedClass(UID="n1", name="Nested")
    obj = ParentClass(UID=1, value=5, enum_val=TestEnum.B, nested=nested, init_val=0)
    assert obj._parse_("value") == 5
    assert obj._parse_("enum_val") == "B"
    assert obj._parse_("nested") == "n1"

def test_dataclass_data_structures():
    """`dict`, `list` and `tuple` export an enum by name and a nested record by UID."""
    nested = NestedClass(UID="n1", name="Nested")
    obj = ParentClass(UID=1, value=5, enum_val=TestEnum.B, nested=nested, init_val=0)
    d = obj.dict()
    assert "UID" in d
    assert "value" in d
    assert d["value"] == 5
    assert d["enum_val"] == "B"
    assert d["nested"] == "n1"
    l = obj.list()
    assert 5 in l
    assert "B" in l
    assert "n1" in l
    t = obj.tuple()
    assert 5 in t
    assert "B" in t
    assert "n1" in t

@dataclass(kw_only=True)
class TypeAPI(DataclassAPI):
    """A record whose class name is contained in the next one's."""

    kind: str = ""

@dataclass(kw_only=True)
class SecurityTypeAPI(DataclassAPI):
    """A record whose class name contains the previous one's."""

    asset: str = ""

@dataclass(kw_only=True)
class HolderClass(DataclassAPI):
    """A record naming both classes, once through a string annotation."""

    security: Union[SecurityTypeAPI, None] = None
    plain: Union[TypeAPI, None] = None
    postponed: "Union[SecurityTypeAPI, None]" = None

def test_nested_metadata_matches_whole_class_names():
    """A nested record's class is found by its whole name, so `TypeAPI` never answers for `SecurityTypeAPI`."""
    assert HolderClass.ID.security.asset == "security"
    assert HolderClass.ID.plain.kind == "plain"
    assert HolderClass.ID.postponed.asset == "postponed"
    with pytest.raises(AttributeError): _ = HolderClass.ID.security.kind