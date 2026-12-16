"""Records as dataclasses: `DataclassAPI`, which exports itself as plain data, and `DatametaAPI`, its column names.

`Record.ID.Field` gives the column a field is stored under and `Record.OID.Field.Inner` a dotted path into a nested
record; both raise on a name the class does not have. `data`, `tuple`, `list`, `dict` and `json` export a record: a
related record becomes its UID, an enum member its name, and a MISSING value is left out. `overridefield` marks a
property that exports as a field would, and `coerce` clears the default such a property leaves on its InitVar.
"""
import re
import sys
import json
import typing
import functools
import dataclasses
from enum import Enum
from dataclasses import dataclass, field
from typing import Union, Any, ClassVar
from typing_extensions import Self

from Library.Utility.Typing import MISSING

def overridefield(func):
    """Marks a property getter so its value is exported along with the fields; goes under `@property`."""
    func._overridefield_ = True
    return func

def coerce(value: Any) -> Any:
    """
    Turns the default of an InitVar that shares its name with a property into MISSING.

    The property replaces the InitVar's class attribute, so dataclasses takes the property object itself as the default.

    Args:
        value: The constructor argument.

    Returns:
        MISSING when the caller gave nothing, else the value.
    """
    return MISSING if isinstance(value, property) else value

class DatametaAPI:
    """
    The column names of a dataclass, read as attributes and checked against its fields and properties.

    It prints, compares and hashes as its own name, so it can stand wherever a column name is expected.
    """

    def __init__(self, cls: type, name: Union[str, None] = None, full: bool = False):
        """
        Args:
            cls: The dataclass described.
            name: The column name carried so far, None at the root.
            full: If True, nested names are dotted paths from the root; otherwise the outer field's name stands for them all.
        """
        self._cls_ = cls
        self._name_ = name
        self._full_ = full

    @staticmethod
    @functools.cache
    def _resolve_(cls: type, name: Union[str, None], full: bool, item: str) -> Any:
        """
        Resolves an attribute of a dataclass to its column name, or to the metadata of the dataclass it holds.

        Args:
            cls: The dataclass.
            name: The name the metadata carries so far, None at the root.
            full: If True, names are dotted paths from the root.
            item: The attribute.

        Returns:
            The column name, or a `DatametaAPI` over the nested dataclass. Cached, so the answer must not depend
            on the order subclasses were registered in.

        Raises:
            AttributeError: If the dataclass has no such field or property.
        """
        attrs = {k: v for base in reversed(cls.mro()) if base is not object for k, v in base.__dict__.items()}
        fs = attrs.get("__dataclass_fields__", {})
        is_prop = item in attrs and isinstance(attrs[item], property)
        is_field = item in fs
        is_private_field = f"_{item}_" in fs or f"_{item}" in fs
        if not (is_prop or is_field or is_private_field):
            raise AttributeError(f"'{cls.__name__}' object has no attribute '{item}'")
        attr_val = f"{name}.{item}" if name and full else name if name else item
        # A string annotation is read in the module it was written in: the declaring class's, or the getter's
        annotation, namespace = None, DatametaAPI._namespace_(cls, item)
        if is_prop:
            annotation = attrs[item].fget.__annotations__.get("return")
            namespace = attrs[item].fget.__globals__
        elif is_field:
            annotation = fs[item].type
            if "InitVar" in str(annotation) and is_private_field:
                annotation = attrs.get("__annotations__", {}).get(item)
        elif is_private_field:
            annotation = attrs.get("__annotations__", {}).get(item)
        nested = DatametaAPI._nested_(annotation, namespace)
        return DatametaAPI(cls=nested, name=attr_val, full=full) if nested is not None else attr_val

    @staticmethod
    def _descendants_(cls: type) -> list:
        """
        Lists every subclass of a class, depth first.

        Args:
            cls: The root class.

        Returns:
            The subclasses, children before grandchildren.
        """
        children = cls.__subclasses__()
        return children + [grandchild for child in children for grandchild in DatametaAPI._descendants_(child)]

    @staticmethod
    def _namespace_(cls: type, item: str) -> dict:
        """
        Returns the globals of the module whose class declares a field, where its string annotation was written.

        Args:
            cls: The dataclass.
            item: The field name.

        Returns:
            The declaring module's globals; the dataclass's own module when no class in its MRO annotates the field.
        """
        owner = next((base for base in cls.mro() if item in base.__dict__.get("__annotations__", {})), cls)
        return getattr(sys.modules.get(owner.__module__), "__dict__", {})

    @staticmethod
    def _named_(annotation: str, namespace: dict) -> Union[type, None]:
        """
        Finds the record a string annotation names: the class the module binds to one of its names, else the first whole-name match.

        Args:
            annotation: The annotation as written, such as `"CodeAPI"` or `"Union[CodeAPI, None]"`.
            namespace: The globals of the module the annotation was written in.

        Returns:
            The `DataclassAPI` subclass named, or None.
        """
        names, known = re.findall(r"[A-Za-z_]\w*", annotation), DatametaAPI._descendants_(DataclassAPI)
        # The module's own binding wins, so a same-named record elsewhere never answers whatever its registration order
        for name in names:
            candidate = namespace.get(name)
            if any(candidate is child for child in known): return candidate
        # A class defined inside a function is bound in no module, so only its exact name can find it
        return next((child for child in known if child.__name__ in names), None)

    @staticmethod
    def _nested_(annotation: Any, namespace: dict) -> Union[type, None]:
        """
        Finds the dataclass an annotation names, so a field holding one resolves to its metadata.

        Args:
            annotation: A class, a typing construct such as a Union, an InitVar, a ForwardRef or a string.
            namespace: The globals of the module the annotation was written in.

        Returns:
            The `DataclassAPI` subclass named, or None.

        A class object is matched by identity, a string by the class its module binds to the name, then by whole
        identifiers: one class name can sit inside another (`TypeAPI` in `SecurityTypeAPI`), and two modules can
        each define a class of the same name.
        """
        if isinstance(annotation, dataclasses.InitVar): annotation = annotation.type
        if isinstance(annotation, typing.ForwardRef): annotation = annotation.__forward_arg__
        if isinstance(annotation, str): return DatametaAPI._named_(annotation, namespace)
        # A generic alias passes for a type, so its arguments are searched before the class check
        if arguments := typing.get_args(annotation): return next((nested for argument in arguments if (nested := DatametaAPI._nested_(argument, namespace)) is not None), None)
        return annotation if isinstance(annotation, type) and issubclass(annotation, DataclassAPI) else None

    def __getattr__(self, item: str) -> Any:
        """
        Resolves an attribute of the dataclass; see `_resolve_`.

        Raises:
            AttributeError: For a special name: copy and pickle probe one on an instance whose own attributes are not set
                yet, where resolving it would look `_cls_` up through this method again, without end.
        """
        if item.startswith("__") and item.endswith("__"): raise AttributeError(item)
        return self._resolve_(self._cls_, self._name_, self._full_, item)

    def __str__(self) -> str:
        """Returns the column name, or the class name at the root."""
        return self._name_ if self._name_ else self._cls_.__name__

    def __repr__(self) -> str:
        """Returns the quoted form of the column name, or of the class name at the root."""
        return repr(self._name_ if self._name_ else self._cls_.__name__)

    def __eq__(self, other: Any) -> bool:
        """Compares by name, with plain strings too."""
        return str(self) == str(other)

    def __hash__(self) -> int:
        """Hashes as the name, so a lookup by the plain string finds it."""
        return hash(str(self))

@dataclass
class DataclassAPI:
    """
    The base of every record: a keyword-only `UID`, column metadata on the class, and export to plain data.

    Args:
        UID: The identifier another record refers to this one by; MISSING until it is known.
    """

    UID: Any = field(default=MISSING, kw_only=True)

    # Nested records that flatten expands even when they carry a UID; a documented subclass seam
    _flatten_: ClassVar[tuple[str, ...]] = ()

    def __init_subclass__(cls, **kwargs):
        """Gives every subclass its metadata: `ID` for column names, `OID` for dotted paths."""
        super(DataclassAPI, cls).__init_subclass__(**kwargs)
        cls.ID = DatametaAPI(cls, full=False)
        cls.OID = DatametaAPI(cls, full=True)

    def _parse_(self, name, flatten=False):
        """
        Reads one attribute in its exported form.

        Args:
            name: The attribute.
            flatten: If True, a nested record listed in `_flatten_` is returned whole.

        Returns:
            An enum member's name, a related record's UID once it has one, else the value itself.
        """
        f = getattr(self, name)
        if isinstance(f, Enum): return f.name
        if flatten and name in self._flatten_ and isinstance(f, DataclassAPI): return f
        if isinstance(f, DataclassAPI) and (uid := f.UID) is not MISSING: return uid
        return f

    @classmethod
    def initvars(cls) -> set[str]:
        """Returns the names the constructor accepts, InitVar arguments included."""
        # dataclasses keeps a ClassVar among the fields and tells it apart only by this private marker
        return {name for name, f in cls.__dataclass_fields__.items()
                if f.init and getattr(f, "_field_type", None) != getattr(dataclasses, "_FIELD_CLASSVAR", None)}

    @classmethod
    def fields(cls) -> set[str]:
        """Returns every field name, InitVar and private ones included."""
        return {name for name, f in cls.__dataclass_fields__.items()
                if getattr(f, "_field_type", None) != getattr(dataclasses, "_FIELD_CLASSVAR", None)}

    @classmethod
    def parse(cls, data: Union[tuple, list, dict], **overrides) -> Self:
        """
        Builds a record from raw data.

        Args:
            data: A dictionary, whose unknown keys are ignored, or a row of positional arguments.
            **overrides: Arguments that win over a dictionary's values.

        Returns:
            The record.
        """
        if isinstance(data, dict):
            valid = cls.initvars()
            kwargs = {k: v for k, v in data.items() if k in valid}
            kwargs.update(overrides)
            return cls(**kwargs)
        return cls(*data, **overrides)

    def update(self, **kwargs) -> Self:
        """
        Sets several attributes at once, ignoring the ones the record does not have.

        Args:
            **kwargs: The new values by name.

        Returns:
            Self reference.
        """
        for k, v in kwargs.items():
            if hasattr(self, k):
                setattr(self, k, v)
        return self

    @staticmethod
    @functools.cache
    def _plan_(cls):
        """
        Lists what a class can export.

        Args:
            cls: The dataclass.

        Returns:
            A (name, is an InitVar, is shown in repr) triple per field, and a (name, is an override field) pair per property,
            base classes first; a property a subclass redefines keeps its first place and takes the subclass's flag. Cached
            per class.
        """
        classvar = getattr(dataclasses, "_FIELD_CLASSVAR", None)
        initvar = getattr(dataclasses, "_FIELD_INITVAR", None)
        fields = []
        # Read from the class's own dictionary, so a subclass without `@dataclass` exports no field, inherited ones included
        for f_name, f in cls.__dict__.get("__dataclass_fields__", {}).items():
            kind = getattr(f, "_field_type", None)
            if kind == classvar:
                continue
            fields.append((f_name, kind == initvar, f.repr))
        # Keyed by name, so a property redefined down the MRO is exported once
        properties = {}
        for base in reversed(cls.mro()):
            if base is object:
                continue
            for attr_name, attr in base.__dict__.items():
                if isinstance(attr, property):
                    properties[attr_name] = getattr(attr.fget, "_overridefield_", False)
        return tuple(fields), tuple(properties.items())

    @staticmethod
    @functools.cache
    def _names_(cls, include_fields, include_initvar_fields, include_hidden_fields, include_override_fields, include_properties) -> tuple:
        """
        Selects the names one combination of export flags keeps; see `data` for the flags.

        Returns:
            The names, fields before properties. Cached per class and flags, so exporting a record never inspects its class.
        """
        fields, properties = DataclassAPI._plan_(cls)
        names = []
        if include_fields: names += [name for name, initvar, visible in fields if (include_initvar_fields if initvar else include_hidden_fields or visible)]
        if include_override_fields or include_properties: names += [name for name, override in properties if (include_override_fields if override else include_properties)]
        return tuple(names)

    def data(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, include_missing_fields=False, flatten=False):
        """
        Exports the record as (name, value) pairs: a related record as its UID once it has one, an enum member as its name.

        Args:
            include_fields: If True, includes the fields.
            include_initvar_fields: If True, includes the InitVar fields too.
            include_hidden_fields: If True, includes the fields left out of repr, the private ones.
            include_override_fields: If True, includes the properties marked with `overridefield`.
            include_properties: If True, includes every other property.
            include_missing_fields: If True, keeps the values that are MISSING.
            flatten: If True, expands a nested record that has no UID, or that `_flatten_` lists, into `Field.Inner` pairs.

        Returns:
            The pairs, fields before properties.
        """
        result, nested = [], self._flatten_ if flatten else ()
        for name in self._names_(type(self), include_fields, include_initvar_fields, include_hidden_fields, include_override_fields, include_properties):
            value = getattr(self, name)
            if isinstance(value, DataclassAPI):
                if name not in nested and (uid := value.UID) is not MISSING: value = uid
                elif flatten:
                    result.extend((f"{name}.{key}", item) for key, item in value.data(include_fields, include_initvar_fields, include_hidden_fields, include_override_fields, include_properties, include_missing_fields, flatten))
                    continue
            elif isinstance(value, Enum): value = value.name
            elif value is MISSING and not include_missing_fields: continue
            result.append((name, value))
        return result

    def tuple(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, include_missing_fields=False, flatten=False):
        """Exports the values as a tuple; see `data` for the arguments."""
        return tuple(v for _, v in self.data(
            include_fields=include_fields,
            include_initvar_fields=include_initvar_fields,
            include_hidden_fields=include_hidden_fields,
            include_override_fields=include_override_fields,
            include_properties=include_properties,
            include_missing_fields=include_missing_fields,
            flatten=flatten
        ))

    def list(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, include_missing_fields=False, flatten=False):
        """Exports the values as a list; see `data` for the arguments."""
        return [v for _, v in self.data(
            include_fields=include_fields,
            include_initvar_fields=include_initvar_fields,
            include_hidden_fields=include_hidden_fields,
            include_override_fields=include_override_fields,
            include_properties=include_properties,
            include_missing_fields=include_missing_fields,
            flatten=flatten
        )]

    def dict(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, include_missing_fields=False, flatten=False):
        """Exports the record as a dictionary; see `data` for the arguments."""
        return dict(self.data(
            include_fields=include_fields,
            include_initvar_fields=include_initvar_fields,
            include_hidden_fields=include_hidden_fields,
            include_override_fields=include_override_fields,
            include_properties=include_properties,
            include_missing_fields=include_missing_fields,
            flatten=flatten
        ))

    def json(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, flatten=False, **extras) -> str:
        """
        Exports the record as a JSON object, without its None and missing values; see `data` for the flags.

        Args:
            **extras: Further entries, which win over the record's own.

        Raises:
            TypeError: If a value has no JSON form, a datetime for one.
        """
        d = self.dict(include_fields=include_fields, include_initvar_fields=include_initvar_fields, include_hidden_fields=include_hidden_fields, include_override_fields=include_override_fields, include_properties=include_properties, flatten=flatten)
        d.update(extras)
        return json.dumps({k: v for k, v in d.items() if v is not None and v is not MISSING})