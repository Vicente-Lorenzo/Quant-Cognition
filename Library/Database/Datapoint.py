"""The base of every stored record: `DatapointAPI`, a dataclass that knows its table and can create, load and save itself.

A subclass names its `Schema` and `Table` and returns its columns from `Structure`. An instance given a database
handle can then migrate the table, fill itself from the stored row and write itself back, stamped with who and when.
"""
from __future__ import annotations

from threading import local
from datetime import datetime
from dataclasses import dataclass, field, InitVar
from typing import Any, Callable, ClassVar, Union

from Library.Utility.Datetime import utc_now
from Library.Database.Dataframe import pl
from Library.Database.Dataclass import DataclassAPI
from Library.Database.Database import DatabaseAPI, IdentityKey, ForeignKey
from Library.Utility.Typing import MISSING

@dataclass
class DatapointAPI(DataclassAPI):
    """
    A record bound to one table row. Without a database handle it is a plain dataclass, and loading or saving does nothing.

    Args:
        UpdatedAt: When the row was last saved, in UTC; set by `save`.
        UpdatedBy: Who saved it last; set by `save`.
        db: The database handle.
        migrate: If True, creates or migrates the table at construction.
        autoload: If True, fills the empty fields from the stored row at construction.
        autooverload: If True, replaces the fields with the stored row's at construction; wins over `autoload`.
        autosave: If True, saves the record on every assignment to a capitalized attribute; meant for interactive use.
    """

    Schema: ClassVar[str]
    Table: ClassVar[str]
    # Attribute name to EnumerationAPI class: those attributes are read as members at construction
    Enums: ClassVar[dict] = {}

    # The rows each thread is loading, so two records that refer to each other do not load in circles
    _LOADING_: ClassVar[local] = local()

    UpdatedAt: Union[datetime, None] = field(default=None, kw_only=True)
    UpdatedBy: Union[str, None] = field(default=None, kw_only=True)

    db: InitVar[Union[DatabaseAPI, None]] = field(default=None, kw_only=True)
    migrate: InitVar[bool] = field(default=False, kw_only=True)
    autoload: InitVar[bool] = field(default=False, kw_only=True)
    autooverload: InitVar[bool] = field(default=False, kw_only=True)
    autosave: InitVar[bool] = field(default=False, kw_only=True)

    _db_: Union[DatabaseAPI, None] = field(default=None, init=False, repr=False)
    _migrate_: bool = field(default=False, init=False, repr=False)
    _autoload_: bool = field(default=False, init=False, repr=False)
    _autooverload_: bool = field(default=False, init=False, repr=False)
    _autosave_: bool = field(default=False, init=False, repr=False)

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types; a subclass lists its own and ends with `**super().Structure`."""
        return {
            self.ID.UpdatedAt: pl.Datetime(),
            self.ID.UpdatedBy: pl.String()
        }

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """Reads the declared enums, binds the database and runs the steps asked for; see the class for the arguments."""
        if self.Enums:
            for name, enumeration in self.Enums.items(): setattr(self, name, enumeration.parse(getattr(self, name)))
        self._db_, self._migrate_, self._autoload_, self._autooverload_ = db, migrate, autoload, autooverload
        if self._db_ is not None:
            if self._migrate_: self._db_.migrate(schema=self.Schema, table=self.Table, structure=self.Structure)
            if self._autooverload_: self.overload()
            elif self._autoload_: self.load()
        if autosave: self._arm_()

    def _autosaving_(self, name: str, value: Any) -> None:
        """
        The `__setattr__` of an armed class: sets the attribute, then saves the record if this instance asked for it.

        Only a capitalized name is a column, so private state never triggers a write. A failed save is logged as a warning
        and never raised from the assignment.

        Args:
            name: The attribute.
            value: Its new value.
        """
        object.__setattr__(self, name, value)
        state = self.__dict__
        if not name[0].isupper() or not state.get("_autosave_"): return
        # Off during the save, whose own assignments would otherwise save again
        state["_autosave_"] = False
        try: self.save()
        except Exception as error:
            if self._db_ is not None: self._db_._log_.warning(lambda error=error: f"Autosave {type(self).__name__}: Failed · {error}")
        finally: state["_autosave_"] = True

    def _arm_(self) -> None:
        """
        Turns autosave on for this instance, installing the hook on its class the first time one asks.

        The hook goes on the class that needs it rather than on every record, because a Python `__setattr__` makes each
        assignment a call and hot records are built by the million. An armed class stays armed; its other instances pay for
        a flag check.
        """
        kind = type(self)
        if kind.__setattr__ is not DatapointAPI._autosaving_: kind.__setattr__ = DatapointAPI._autosaving_
        self.__dict__["_autosave_"] = True

    @staticmethod
    def _relate_(value: Any, kind: type, normalize: Callable = MISSING, **kwargs) -> Any:
        """
        Turns a constructor argument into the related record it stands for.

        Args:
            value: The record itself, its UID, or None or MISSING for none.
            kind: The related record's class.
            normalize: Applied to a UID before the record is built.
            **kwargs: Further arguments of the related record, such as `db` and `autoload`.

        Returns:
            The related record, or None.
        """
        if isinstance(value, kind): return value
        if value is MISSING or value is None: return None
        return kind(UID=normalize(value) if normalize else value, **kwargs)

    @classmethod
    def reference(cls, clause: str = MISSING) -> str:
        """
        Renders this table's UID column as the target of a foreign key.

        Args:
            clause: A clause to append, such as `ON DELETE CASCADE`.

        Returns:
            The text `ForeignKey` takes as its reference.
        """
        target = f'"{cls.Schema}"."{cls.Table}"("{cls.ID.UID}")'
        return f"{target} {clause}" if clause else target

    def primary_keys(self) -> list[str]:
        """Returns the columns of the primary key."""
        return [str(n) for n, d in self.Structure.items() if DatabaseAPI.primary(d)]

    def foreign_keys(self) -> list[str]:
        """Returns the columns that reference another table."""
        return [str(n) for n, d in self.Structure.items() if isinstance(d, ForeignKey)]

    def identity_keys(self) -> list[str]:
        """Returns the generated identity columns that are not part of the primary key."""
        return [str(n) for n, d in self.Structure.items() if isinstance(d, IdentityKey) and not getattr(d, "primary", False)]

    def natural_keys(self) -> list[str]:
        """Returns the columns that identify a record before the database numbers it; the primary key unless overridden."""
        return self.primary_keys()

    def identifier(self) -> dict[str, Any]:
        """
        Finds the values that select this record's row.

        Returns:
            The generated identity when it is set, else the complete natural key, else nothing.
        """
        data_dict = self.dict(include_fields=True, include_initvar_fields=False, include_override_fields=True, include_properties=False)
        id_keys = self.identity_keys()
        if id_keys and all(data_dict.get(k) not in (None, MISSING) for k in id_keys):
            return {k: data_dict[k] for k in id_keys}
        nat_keys = self.natural_keys()
        if nat_keys and all(data_dict.get(k) not in (None, MISSING) for k in nat_keys):
            return {k: data_dict[k] for k in nat_keys}
        return {}

    def _stamp_(self, by: str, at: Union[datetime, None] = None) -> None:
        """Records who saves the record and when, now in UTC unless a time is given."""
        self.UpdatedBy = by
        self.UpdatedAt = at or utc_now()

    def _push_(self, by: str) -> None:
        """Writes the record with autosave paused, so the stamp and the values read back do not save it again."""
        if self._db_ is None: return
        state = self.__dict__
        armed, state["_autosave_"] = state.get("_autosave_", False), False
        try: self._execute_(by)
        finally: state["_autosave_"] = armed

    def _assign_(self, result: Any, columns: list[str]) -> None:
        """
        Writes the columns a save returned, generated identities among them, back onto the record.

        Args:
            result: The frame the insert or upsert returned, or the database handle when it returned nothing.
            columns: The returned columns to assign.
        """
        if isinstance(result, DatabaseAPI) or not columns: return
        # Read through the handle's own reader, which takes a Polars or a Pandas (legacy) frame alike
        rows = DatabaseAPI._records_(result)
        if not rows: return
        for column in columns:
            if rows[0].get(column) is not None: setattr(self, column, rows[0][column])

    def _execute_(self, by: str) -> None:
        """
        Writes the record, choosing the statement from the keys it declares and holds.

        Args:
            by: The name stamped into UpdatedBy.

        A primary identity key the database has not generated yet is inserted without it and read back; once
        set, the row is updated by it. A natural key upserts, reading back any other identity. An identity alone
        updates by it; anything else upserts on the first key the structure offers.
        """
        self._stamp_(by)
        natural_key = self.natural_keys()
        identity_cols = self.identity_keys()
        generated = [str(n) for n, d in self.Structure.items() if isinstance(d, IdentityKey) and d.primary]
        columns = {str(name) for name in self.Structure}
        data = {k: v for k, v in self.dict(include_fields=True, include_initvar_fields=False, include_properties=False, include_override_fields=True).items() if v is not None and v is not MISSING and k in columns}
        if generated and not all(data.get(k) is not None for k in generated):
            # An unset primary identity cannot key an upsert: insert without it and take the database's value.
            insert_data = {k: v for k, v in data.items() if k not in generated and k not in identity_cols}
            self._assign_(self._db_.insert(schema=self.Schema, table=self.Table, data=insert_data, returning=generated + identity_cols), generated + identity_cols)
        elif generated:
            # A generated identity rejects an explicit value even on a conflict, so a set one updates by it.
            update_data = {k: v for k, v in data.items() if k not in generated and k not in identity_cols}
            if update_data:
                condition, parameters = self._db_.where(**{k: data[k] for k in generated})
                self._db_.update(schema=self.Schema, table=self.Table, data=update_data, condition=condition, parameters=parameters)
        elif natural_key and all(data.get(k) is not None for k in natural_key):
            insert_data = {k: v for k, v in data.items() if k not in identity_cols}
            result = self._db_.upsert(schema=self.Schema, table=self.Table, data=insert_data, key=natural_key, returning=identity_cols if identity_cols else None)
            self._assign_(result, identity_cols)
        elif identity_cols and all(data.get(k) is not None for k in identity_cols):
            update_data = {k: v for k, v in data.items() if k not in identity_cols}
            if update_data:
                condition, parameters = self._db_.where(**{k: data[k] for k in identity_cols})
                self._db_.update(schema=self.Schema, table=self.Table, data=update_data, condition=condition, parameters=parameters)
        else:
            fallback_key = identity_cols or natural_key or list(self.Structure.keys())[:1]
            self._db_.upsert(schema=self.Schema, table=self.Table, data=data, key=fallback_key)

    def save(self, by: str = "Autosave") -> None:
        """
        Writes the record to its table, reading back any identity the database generated; does nothing without a database.

        Args:
            by: The name stamped into UpdatedBy.
        """
        self._push_(by=by)

    def _loading_(self) -> set:
        """Returns the set of row selections this thread is loading, creating it on first use."""
        keys = getattr(self._LOADING_, "keys", None)
        if keys is None: keys = self._LOADING_.keys = set()
        return keys

    def _fetch_(self, condition: str, parameters: dict, overload: bool) -> Union[dict, None]:
        """
        Fills the record from the first row a condition selects, with autosave paused.

        Args:
            condition: The WHERE condition.
            parameters: Its parameters.
            overload: If True, a stored value replaces the record's; otherwise it only fills a None or MISSING one.

        Returns:
            The stored row, or None without a database, without a match, or while this thread is already loading that row.
        """
        if self._db_ is None: return None
        loading = self._loading_()
        key = (self.Schema, self.Table, condition, tuple(sorted((str(k), str(v)) for k, v in (parameters or {}).items())))
        if key in loading: return None
        loading.add(key)
        try:
            row = self._db_.first(schema=self.Schema, table=self.Table, condition=condition, parameters=parameters)
            if row is None: return None
            state = self.__dict__
            # Filling the record is not a change to it, so it must not autosave
            armed, state["_autosave_"] = state.get("_autosave_", False), False
            try:
                for k, v in row.items():
                    if hasattr(self, k) and v is not None:
                        if overload or getattr(self, k) is None or getattr(self, k) is MISSING:
                            setattr(self, k, v)
            finally: state["_autosave_"] = armed
            return row
        finally: loading.discard(key)

    def _pull_(self, overload: bool) -> Union[dict, None]:
        """
        Fills the record from the row its identifier selects.

        Args:
            overload: If True, stored values replace the record's; otherwise they only fill empty ones.

        Returns:
            The stored row, or None when the record holds no complete key or no row matches.
        """
        if self._db_ is None: return None
        ident = self.identifier()
        if not ident: return None
        condition, parameters = self._db_.where(**ident)
        return self._fetch_(condition=condition, parameters=parameters, overload=overload)

    def overload(self) -> Union[dict, None]:
        """Replaces the record's values with the stored row's; returns that row, or None when there is none."""
        return self._pull_(overload=True)

    def load(self) -> Union[dict, None]:
        """Fills the record's empty values from the stored row; returns that row, or None when there is none."""
        return self._pull_(overload=False)