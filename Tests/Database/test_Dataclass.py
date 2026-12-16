"""Tests of `DataclassAPI`: construction, column metadata and export to plain data."""
import copy
import pickle
import pytest
from typing import Union
from dataclasses import dataclass, InitVar
from enum import Enum
from Library.Database.Dataclass import DataclassAPI, overridefield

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

    @property
    def derived(self) -> SecurityTypeAPI:
        """Returns the held security, so its metadata comes from the return annotation."""
        return self.security

def test_nested_metadata_matches_whole_class_names():
    """A nested record's class is found by its whole name, so `TypeAPI` never answers for `SecurityTypeAPI`."""
    assert HolderClass.ID.security.asset == "security"
    assert HolderClass.ID.plain.kind == "plain"
    assert HolderClass.ID.postponed.asset == "postponed"
    with pytest.raises(AttributeError): _ = HolderClass.ID.security.kind

def test_nested_metadata_reads_a_property_return_annotation():
    """A property returning a record resolves to that record's metadata through its return annotation."""
    assert HolderClass.ID.derived._cls_ is SecurityTypeAPI and HolderClass.ID.derived.asset == "derived"

def test_plain_fields_stay_plain_names():
    """A field holding a record resolves to metadata, while a plain field stays its column name."""
    assert HolderClass.ID.plain._cls_ is TypeAPI
    assert TypeAPI.ID.kind == "kind" and isinstance(TypeAPI.ID.kind, str)

def _shadow_() -> type:
    """Builds a record named `CodeAPI` before the module's own, so a lookup by name alone finds it first."""
    @dataclass(kw_only=True)
    class CodeAPI(DataclassAPI):
        """The shadow: the same name, another field."""

        shadow: str = ""
    return CodeAPI

# Kept alive so the shadow stays registered as a subclass for the whole session
_SHADOW_ = _shadow_()

@dataclass(kw_only=True)
class CodeAPI(DataclassAPI):
    """The record this module binds to the name."""

    code: str = ""

@dataclass(kw_only=True)
class OwnerClass(DataclassAPI):
    """A record naming `CodeAPI` through a string annotation."""

    kind: "CodeAPI" = None

def test_nested_metadata_resolves_a_string_through_the_owner_module():
    """Of two records named alike, a string annotation finds the one its module binds, whichever registered first."""
    assert OwnerClass.ID.kind._cls_ is CodeAPI and OwnerClass.ID.kind.code == "kind"
    with pytest.raises(AttributeError): _ = OwnerClass.ID.kind.shadow

def test_nested_metadata_falls_back_to_the_exact_name_of_a_local_class():
    """A record defined inside a function is in no module's globals, so its string annotation resolves by exact name."""
    @dataclass(kw_only=True)
    class NoteAPI(DataclassAPI):
        """A record whose name is contained in the next one's."""

        text: str = ""

    @dataclass(kw_only=True)
    class FootNoteAPI(DataclassAPI):
        """The record the annotation names."""

        page: int = 0

    @dataclass(kw_only=True)
    class PageAPI(DataclassAPI):
        """A record naming the local class through a string."""

        foot: "FootNoteAPI" = None

    assert PageAPI.ID.foot._cls_ is FootNoteAPI and PageAPI.OID.foot.page == "foot.page"

def test_an_overridden_override_field_exports_once():
    """A subclass that redefines an `overridefield` property exports it once, with the subclass's value."""
    @dataclass(kw_only=True)
    class BaseAPI(DataclassAPI):
        """A record exporting a derived value."""

        value: int = 1

        @property
        @overridefield
        def derived(self) -> int:
            """Returns the base's value."""
            return 1

    @dataclass(kw_only=True)
    class DerivedAPI(BaseAPI):
        """A record redefining the derived value."""

        @property
        @overridefield
        def derived(self) -> int:
            """Returns the subclass's value."""
            return 2

    assert DerivedAPI().data() == [("value", 1), ("derived", 2)]
    assert BaseAPI().data() == [("value", 1), ("derived", 1)]

def test_column_metadata_survives_copy_and_pickle():
    """`ID` metadata, at the root and nested, copies and pickles to an equal object that still resolves names."""
    for meta in (ParentClass.ID, ParentClass.ID.nested):
        for restored in (copy.copy(meta), copy.deepcopy(meta), pickle.loads(pickle.dumps(meta))):
            assert restored == meta and str(restored) == str(meta)
    assert pickle.loads(pickle.dumps(ParentClass.OID.nested)).name == "nested.name"