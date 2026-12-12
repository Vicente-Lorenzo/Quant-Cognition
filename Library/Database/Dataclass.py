import re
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
    func._overridefield_ = True
    return func

def coerce(value: Any) -> Any:
    return MISSING if isinstance(value, property) else value

class DatametaAPI:

    def __init__(self, cls: type, name: Union[str, None] = None, full: bool = False):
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
        annotation = ""
        if is_prop:
            annotation = attrs[item].fget.__annotations__.get("return", "")
        elif is_field:
            annotation = fs[item].type
            if "InitVar" in str(annotation) and is_private_field:
                annotation = attrs.get("__annotations__", {}).get(item, "")
        elif is_private_field:
            annotation = attrs.get("__annotations__", {}).get(item, "")
        nested = DatametaAPI._nested_(annotation)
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
    def _nested_(annotation: Any) -> Union[type, None]:
        """
        Finds the dataclass an annotation names, so a field holding one resolves to its metadata.

        Args:
            annotation: A class, a typing construct such as a Union, or a string under postponed annotations.

        Returns:
            The `DataclassAPI` subclass named, or None.

        A class object is matched by identity, a string by whole identifiers: one class name can sit inside
        another (`TypeAPI` in `SecurityTypeAPI`), so a substring match picks whichever registered first.
        """
        if isinstance(annotation, type) and not typing.get_args(annotation): return annotation if issubclass(annotation, DataclassAPI) else None
        if not isinstance(annotation, str):
            for argument in typing.get_args(annotation):
                if (found := DatametaAPI._nested_(argument)) is not None: return found
        names = set(re.findall(r"[A-Za-z_]\w*", str(annotation)))
        return next((child for child in DatametaAPI._descendants_(DataclassAPI) if child.__name__ in names), None)

    def __getattr__(self, item: str) -> Any:
        return self._resolve_(self._cls_, self._name_, self._full_, item)

    def __str__(self) -> str:
        return self._name_ if self._name_ else self._cls_.__name__

    def __repr__(self) -> str:
        return repr(self._name_ if self._name_ else self._cls_.__name__)

    def __eq__(self, other: Any) -> bool:
        return str(self) == str(other)

    def __hash__(self) -> int:
        return hash(str(self))

@dataclass
class DataclassAPI:

    UID: Any = field(default=MISSING, kw_only=True)

    _flatten_: ClassVar[tuple[str, ...]] = ()

    def __init_subclass__(cls, **kwargs):
        super(DataclassAPI, cls).__init_subclass__(**kwargs)
        cls.ID = DatametaAPI(cls, full=False)
        cls.OID = DatametaAPI(cls, full=True)

    def _parse_(self, name, flatten=False):
        f = getattr(self, name)
        if isinstance(f, Enum): return f.name
        if flatten and name in self._flatten_ and isinstance(f, DataclassAPI): return f
        if isinstance(f, DataclassAPI) and (uid := f.UID) is not MISSING: return uid
        return f

    @classmethod
    def initvars(cls) -> set[str]:
        return {name for name, f in cls.__dataclass_fields__.items()
                if f.init and getattr(f, "_field_type", None) != getattr(dataclasses, "_FIELD_CLASSVAR", None)}

    @classmethod
    def fields(cls) -> set[str]:
        return {name for name, f in cls.__dataclass_fields__.items()
                if getattr(f, "_field_type", None) != getattr(dataclasses, "_FIELD_CLASSVAR", None)}

    @classmethod
    def parse(cls, data: Union[tuple, list, dict], **overrides) -> Self:
        if isinstance(data, dict):
            valid = cls.initvars()
            kwargs = {k: v for k, v in data.items() if k in valid}
            kwargs.update(overrides)
            return cls(**kwargs)
        return cls(*data, **overrides)

    def update(self, **kwargs) -> Self:
        for k, v in kwargs.items():
            if hasattr(self, k):
                setattr(self, k, v)
        return self

    @staticmethod
    @functools.cache
    def _plan_(cls):
        classvar = getattr(dataclasses, "_FIELD_CLASSVAR", None)
        initvar = getattr(dataclasses, "_FIELD_INITVAR", None)
        fields = []
        for f_name, f in cls.__dict__.get("__dataclass_fields__", {}).items():
            kind = getattr(f, "_field_type", None)
            if kind == classvar:
                continue
            fields.append((f_name, kind == initvar, f.repr))
        properties = []
        for base in reversed(cls.mro()):
            if base is object:
                continue
            for attr_name, attr in base.__dict__.items():
                if isinstance(attr, property):
                    properties.append((attr_name, getattr(attr.fget, "_overridefield_", False)))
        return tuple(fields), tuple(properties)

    @staticmethod
    @functools.cache
    def _names_(cls, include_fields, include_initvar_fields, include_hidden_fields, include_override_fields, include_properties) -> tuple:
        fields, properties = DataclassAPI._plan_(cls)
        names = []
        if include_fields: names += [name for name, initvar, visible in fields if (include_initvar_fields if initvar else include_hidden_fields or visible)]
        if include_override_fields or include_properties: names += [name for name, override in properties if (include_override_fields if override else include_properties)]
        return tuple(names)

    def data(self, include_fields=True, include_initvar_fields=False, include_hidden_fields=False, include_override_fields=True, include_properties=False, include_missing_fields=False, flatten=False):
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
        d = self.dict(include_fields=include_fields, include_initvar_fields=include_initvar_fields, include_hidden_fields=include_hidden_fields, include_override_fields=include_override_fields, include_properties=include_properties, flatten=flatten)
        d.update(extras)
        return json.dumps({k: v for k, v in d.items() if v is not None and v is not MISSING})