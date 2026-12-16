"""YAML-backed parameter trees: `Parameter`, a dictionary read and written through attribute or item access.

Every write (set or delete, at any depth) saves the whole tree back to its YAML file, so the file always
mirrors the in-memory state. Nested dictionaries are wrapped in child `Parameter` objects that share the
root's file and delegate their saves upward.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Union

import yaml
from typing_extensions import Self

class Parameter:
    """
    A dictionary node of a YAML file, read through attributes or items and saved to the file on every write.

    A missing key reads as None rather than raising. Child dictionaries are wrapped once at construction
    (and on assignment) and cached, so repeated reads return the same child object.
    """

    def __init__(self, data: dict, path: Union[Path, str], parent: Union[Parameter, None] = None, parent_key: Union[str, None] = None) -> None:
        """
        Wraps a dictionary and, recursively, every dictionary it holds.

        Args:
            data: The dictionary this node reads and writes in place.
            path: The YAML file the root node saves to.
            parent: The node holding this one; None for the root.
            parent_key: The key this node lives under in its parent; None for the root.
        """
        self.data = data
        self.path = Path(path)
        self.parent = parent
        self.parent_key = parent_key

        self._cache_ = {}
        # Wrap child dictionaries once, so attribute chains return stable child nodes
        for k, v in self.data.items():
            if isinstance(v, dict):
                self._cache_[k] = Parameter(v, self.path, parent=self, parent_key=k)

    def __getattr__(self, key: str) -> Any:
        """Returns the child node for a dictionary value, the raw value otherwise, or None when the key is missing."""
        if key in self._cache_:
            return self._cache_[key]
        if key in self.data:
            return self.data[key]
        return None

    def __getitem__(self, key: str) -> Any:
        """Returns the same value as attribute access: child node, raw value or None."""
        return self.__getattr__(key)

    def first(self, key: str, default: Any = None) -> Any:
        """
        Returns the first element of a sequence value.

        Args:
            key: The key holding a sequence.
            default: Returned when the key is missing or its value is empty.

        Returns:
            The value's first element, or the default.
        """
        value = self.__getattr__(key)
        return value[0] if value else default

    def _assign_(self, key: str, value: Any) -> None:
        """
        Sets a key of the data and saves the tree, whatever the key is named.

        A `Parameter` value is adopted as a child, a dictionary is wrapped in a new child, and any other
        value replaces a cached child under the same key.
        """
        if isinstance(value, Parameter):
            self.data[key] = value.data
            self._cache_[key] = value
            value.parent = self
            value.parent_key = key
        elif isinstance(value, dict):
            self.data[key] = value
            self._cache_[key] = Parameter(value, self.path, parent=self, parent_key=key)
        else:
            self.data[key] = value
            self._cache_.pop(key, None)
        self._save_()

    def __setattr__(self, key: str, value: Any) -> None:
        """Sets a key and saves the tree (see `_assign_`); the node's own fields are set as plain attributes instead."""
        # The node's own fields must bypass the data dictionary, or __init__ would recurse into saving
        if key in ("data", "path", "parent", "parent_key", "_cache_"): super().__setattr__(key, value)
        else: self._assign_(key, value)

    def __setitem__(self, key: str, value: Any) -> None:
        """Sets a key and saves the tree (see `_assign_`); a key named like one of the node's own fields is data here too."""
        self._assign_(key, value)

    def __delattr__(self, key: str) -> None:
        """
        Removes a key and saves the tree.

        Raises:
            KeyError: The key is not present.
        """
        if key in self.data:
            del self.data[key]
            self._cache_.pop(key, None)
            self._save_()
        else:
            raise KeyError(f"Key {key} not found.")

    def __delitem__(self, key: str) -> None:
        """Removes a key and saves the tree, as attribute deletion does."""
        self.__delattr__(key)

    def _save_(self) -> None:
        """Writes the whole tree to the YAML file: a child relinks its data into its parent and delegates upward."""
        if self.parent:
            self.parent.data[self.parent_key] = self.data
            self.parent._save_()
        else:
            # Key order is kept so the file reads in the order the keys were written
            with self.path.open("w", encoding="utf-8") as f:
                yaml.safe_dump(self.data, f, sort_keys=False)

    def keys(self) -> Any:
        """Returns the keys of this node's dictionary."""
        return self.data.keys()

    def values(self) -> Any:
        """Returns the raw values of this node's dictionary; dictionaries are not wrapped."""
        return self.data.values()

    def items(self) -> Any:
        """Returns the raw key-value pairs of this node's dictionary; dictionaries are not wrapped."""
        return self.data.items()

    def clone(self) -> Self:
        """Returns a deep copy of this node, attached to the same file and parent; writes to it save that file too."""
        return Parameter(copy.deepcopy(self.data), self.path, parent=self.parent, parent_key=self.parent_key)

    def __repr__(self) -> str:
        """Returns the quoted text `Parameter(path=..., data=...)`."""
        return repr(f"Parameter(path={self.path}, data={self.data})")