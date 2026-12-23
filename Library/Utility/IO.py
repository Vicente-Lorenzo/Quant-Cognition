"""Filesystem helpers: probes, folders, removal, text/JSON/YAML reading and writing, links and copies.

Every function takes a keyword `safe`: True (the default) turns any failure into a neutral result (False,
an empty string or dictionary, None) so callers can probe without try blocks; False re-raises the
original exception. Writers create the parent folder first, and every text operation is explicit UTF-8.
`read_yaml`/`write_yaml` can round-trip a set type as a YAML flow mapping of null values (`{a, b}`).
"""
from uuid import uuid4
from typing import Union
from pathlib import Path
from functools import cache

from Library.Utility.Typing import MISSING, Missing

def is_readable(path: Path) -> bool:
    """Returns whether a folder can be listed or a file opened for reading; False for a missing path or any error."""
    try:
        if path.is_dir():
            next(path.iterdir(), None)
            return True
        if path.is_file() or path.is_symlink():
            with path.open("rb"):
                return True
        return False
    except Exception:
        return False

def is_writable(path: Path) -> bool:
    """
    Returns whether a folder, or a file's folder, accepts a new file, by writing and removing a probe file.

    Permission bits are not trusted: a read-only filesystem or an ACL can refuse a write they allow. Each probe has a name of its own,
    since two of one name at the same moment make each other fail.
    """
    try:
        base = path if path.is_dir() else path.parent
        if not base.exists():
            return False
        tmp = base / f".write_test.{uuid4().hex}.tmp"
        tmp.write_text("x", encoding="utf-8")
        tmp.unlink(missing_ok=True)
        return True
    except Exception:
        return False

def mkdir(path: Path, *, safe: bool = True) -> bool:
    """Creates a folder and its parents; returns True when it exists afterwards."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except Exception:
        if safe:
            return False
        raise

def _force_(function, path, information) -> None:
    """
    Retries a failed `shutil.rmtree` step after clearing the read-only bit; its `onerror` callback.

    Windows refuses to delete read-only files (git objects, for one); a retry that fails again is ignored
    here and caught by the caller's existence check.

    Args:
        function: The `os` function that failed.
        path: The path it failed on.
        information: The exception information, unused.
    """
    import os
    import stat
    try:
        os.chmod(path, stat.S_IWRITE)
        function(path)
    except Exception:
        pass

def _clear_(path: Path) -> None:
    """Prepares a destination: creates its parent folder and removes whatever is already there, quietly."""
    mkdir(path.parent, safe=True)
    # A dangling symlink reports exists() False, so it is tested separately
    if path.exists() or path.is_symlink(): remove(path, safe=True)

def _guard_(dst: Path, src: Path) -> None:
    """
    Refuses a replacement that would delete its own source, since the destination is cleared before anything is written.

    Args:
        dst: The destination about to be cleared.
        src: The source that must outlive it.

    Raises:
        shutil.SameFileError: `src` is `dst` itself or lies inside it, links followed.
    """
    import shutil
    # Clearing a link removes the link alone, so its own location counts and not its target
    location = dst.parent.resolve() / dst.name if dst.is_symlink() else dst.resolve()
    if any(path.is_relative_to(location) for path in (src.resolve(), src.parent.resolve() / src.name)):
        raise shutil.SameFileError(f"{src} would be deleted with {dst}")

def remove(path: Path, *, safe: bool = True) -> bool:
    """
    Removes a file, a symlink (never its target) or a folder tree; a missing path counts as removed.

    Raises:
        OSError: The path still exists afterwards, when `safe` is False.
    """
    import shutil
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, onerror=_force_)
        # rmtree can fail silently (notably under OneDrive), so success is proved by the path being gone
        if path.exists():
            raise OSError(f"Failed to remove {path}")
        return True
    except Exception:
        if safe:
            return False
        raise

def read_text(path: Path, *, safe: bool = True, encoding: str = "utf-8", errors: str = "strict") -> str:
    """Returns a file's text; an empty string on failure when safe."""
    try:
        return path.read_text(encoding=encoding, errors=errors)
    except Exception:
        if safe:
            return ""
        raise

def tail_text(path: Path, size: int, *, safe: bool = True, encoding: str = "utf-8", errors: str = "replace") -> str:
    """
    Returns at most the last `size` bytes of a file, decoded; an empty string on failure when safe.

    The cut can fall inside a multi-byte character, so undecodable bytes are replaced by default.
    """
    try:
        with open(path, "rb") as handle:
            # seek(0, 2) returns the file size, so the read starts `size` bytes before the end
            handle.seek(max(0, handle.seek(0, 2) - size))
            return handle.read().decode(encoding, errors=errors)
    except Exception:
        if safe:
            return ""
        raise

def write_text(path: Path, text: str, *, safe: bool = True, encoding: str = "utf-8") -> bool:
    """Writes text to a file, replacing it and creating its folder; returns whether it succeeded."""
    try:
        mkdir(path.parent, safe=True)
        path.write_text(text, encoding=encoding)
        return True
    except Exception:
        if safe:
            return False
        raise

def read_json(path: Path, *, safe: bool = True, encoding: str = "utf-8") -> dict:
    """Returns a JSON file's object; an empty dictionary when the top level is not an object, or on failure when safe."""
    import json
    try:
        data = json.loads(path.read_text(encoding=encoding))
        return data if isinstance(data, dict) else {}
    except Exception:
        if safe:
            return {}
        raise

def write_json(path: Path, data: dict, *, safe: bool = True, encoding: str = "utf-8") -> bool:
    """Writes a dictionary as indented JSON with sorted keys, so the file diffs stably; returns whether it succeeded."""
    import json
    try:
        mkdir(path.parent, safe=True)
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding=encoding)
        return True
    except Exception:
        if safe:
            return False
        raise

@cache
def _yaml_loader_(sets: Union[type, Missing], unique: bool = False) -> type:
    """
    Returns a safe YAML loader that reads a flow mapping whose values are all null (`{a, b}`) as the given set type.

    Built once per choice and cached, so repeated reads do not rebuild the class.

    Args:
        sets: The set type, called with the keys as positional arguments; `MISSING` leaves every mapping a dictionary.
        unique: Whether a key written twice in one mapping raises `ValueError`.
    """
    import yaml
    null = "tag:yaml.org,2002:null"
    class _SetLoader_(yaml.SafeLoader):
        """A `SafeLoader` subclass, so its constructor never leaks into the shared `SafeLoader`."""
        pass
    def mapping(loader, node):
        """Constructs a set from an all-null flow mapping and a dictionary from any other mapping."""
        if unique:
            keys = [loader.construct_object(key, deep=True) for key, _ in node.value]
            twice = next((place for place, key in enumerate(keys) if key in keys[:place]), None)
            if twice is not None: raise ValueError(f"{keys[twice]} is written twice · Line {node.value[twice][0].start_mark.line + 1}")
        # Only the flow style marks a set; a block mapping of nulls stays a dictionary
        if sets is not MISSING and node.flow_style and node.value and all(value.tag == null for _, value in node.value):
            return sets(*(loader.construct_object(key, deep=True) for key, _ in node.value))
        return loader.construct_mapping(node, deep=True)
    _SetLoader_.add_constructor("tag:yaml.org,2002:map", mapping)
    return _SetLoader_

@cache
def _yaml_dumper_(sets: type) -> type:
    """
    Returns a safe YAML dumper that writes the given set type as a flow mapping of bare keys (`{a, b}`).

    Built once per set type and cached. Set items that are sequences or mappings are written in flow
    style too, so they can stand as flow keys.

    Args:
        sets: The set type to represent.
    """
    import yaml
    from yaml.events import MappingStartEvent, ScalarEvent, SequenceStartEvent
    null = "tag:yaml.org,2002:null"
    class _SetDumper_(yaml.SafeDumper):
        """A `SafeDumper` subclass that allows flow collections as keys and omits the `: ` of null values in flow mappings."""
        def check_simple_key(self):
            """Accepts a flow collection inside a flow context as a simple key, which the base emitter refuses."""
            if isinstance(self.event, (SequenceStartEvent, MappingStartEvent)) and self.event.flow_style and self.flow_level: return True
            return super().check_simple_key()
        def expect_flow_mapping_simple_value(self):
            """Skips an empty null value in a flow mapping, so a set item renders as a bare key."""
            if isinstance(self.event, ScalarEvent) and self.event.tag == null and self.event.value == "":
                self.state = self.expect_flow_mapping_key
                return
            super().expect_flow_mapping_simple_value()
    def flowing(node):
        """Marks a node and all its descendants as flow style; returns the node."""
        if isinstance(node, (yaml.SequenceNode, yaml.MappingNode)):
            node.flow_style = True
            # Mapping children are (key, value) pairs, sequence children single nodes
            for child in node.value:
                for part in (child if isinstance(child, tuple) else (child,)): flowing(part)
        return node
    def represent(dumper, value):
        """Represents a set as a flow mapping from each item to an empty null scalar."""
        return yaml.MappingNode("tag:yaml.org,2002:map", [(flowing(dumper.represent_data(item)), yaml.ScalarNode(null, "")) for item in value], flow_style=True)
    _SetDumper_.add_representer(sets, represent)
    return _SetDumper_

def read_yaml(path: Path, *, safe: bool = True, encoding: str = "utf-8", sets: Union[type, Missing] = MISSING, unique: bool = False) -> dict:
    """
    Returns a YAML file's mapping; an empty dictionary for an empty file, a non-mapping top level, or a failure when safe.

    Args:
        path: The file.
        safe: Whether a failure returns an empty dictionary instead of raising.
        encoding: The text encoding.
        sets: A set type that all-null flow mappings (`{a, b}`) are read as; plain safe loading when omitted.
        unique: Whether a key written twice in one mapping is a failure, instead of the last one winning.
    """
    import yaml
    try:
        text = path.read_text(encoding=encoding)
        data = (yaml.safe_load(text) if sets is MISSING and not unique else yaml.load(text, Loader=_yaml_loader_(sets, unique))) or {}
        return data if isinstance(data, dict) else {}
    except Exception:
        if safe:
            return {}
        raise

def write_yaml(path: Path, data: dict, *, safe: bool = True, encoding: str = "utf-8", sets: Union[type, Missing] = MISSING) -> bool:
    """
    Writes a dictionary as YAML, keeping key order; returns whether it succeeded.

    Args:
        path: The file, replaced; its folder is created.
        data: The mapping.
        safe: Whether a failure returns False instead of raising.
        encoding: The text encoding.
        sets: A set type written as a flow mapping of bare keys (`{a, b}`); plain safe dumping when omitted.
    """
    import yaml
    try:
        mkdir(path.parent, safe=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False) if sets is MISSING else yaml.dump(data, Dumper=_yaml_dumper_(sets), sort_keys=False), encoding=encoding)
        return True
    except Exception:
        if safe:
            return False
        raise

def symlink(dst: Path, src: Path, *, safe: bool = True) -> bool:
    """
    Replaces `dst` with a symbolic link to `src`; Windows refuses it without developer mode or privilege.

    Raises:
        shutil.SameFileError: `src` is `dst` or lies inside it, when `safe` is False; `dst` is left alone.
    """
    import os
    try:
        _guard_(dst, src)
        _clear_(dst)
        os.symlink(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def hardlink(dst: Path, src: Path, *, safe: bool = True) -> bool:
    """
    Replaces `dst` with a hard link to the file `src`; both must be on the same volume.

    Raises:
        IsADirectoryError: `src` is a folder, which cannot be hard linked, when `safe` is False.
        FileNotFoundError: `src` does not exist, when `safe` is False; `dst` is left alone.
        shutil.SameFileError: `src` is `dst` or lies inside it, when `safe` is False; `dst` is left alone.
    """
    import os
    try:
        if src.is_dir():
            raise IsADirectoryError(str(src))
        src.stat()
        _guard_(dst, src)
        _clear_(dst)
        os.link(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def copy(dst: Path, src: Path, *, safe: bool = True) -> bool:
    """
    Replaces `dst` with a copy of the file `src`, metadata included.

    Raises:
        IsADirectoryError: `src` is a folder, when `safe` is False; `copy_tree` copies those.
        FileNotFoundError: `src` does not exist, when `safe` is False; `dst` is left alone.
        shutil.SameFileError: `src` is `dst` or lies inside it, when `safe` is False; `dst` is left alone.
    """
    import shutil
    try:
        if src.is_dir():
            raise IsADirectoryError(str(src))
        # A missing source raises here, before the destination is cleared
        src.stat()
        _guard_(dst, src)
        _clear_(dst)
        shutil.copy2(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def copy_tree(dst: Path, src: Path, *, ignore: tuple = (), merge: bool = False, safe: bool = True) -> bool:
    """
    Copies the folder `src` to `dst`.

    Args:
        dst: The destination folder.
        src: The source folder.
        ignore: Glob patterns of names left out, at every level.
        merge: Whether to copy over an existing `dst`, keeping its other files; otherwise `dst` is replaced.
        safe: Whether a failure returns False instead of raising.

    Raises:
        FileNotFoundError: `src` does not exist, when `safe` is False; `dst` is left alone.
        NotADirectoryError: `src` is a file, when `safe` is False; `dst` is left alone.
        shutil.SameFileError: `src` is `dst` or lies inside it and `dst` would be replaced, when `safe` is False.
    """
    import shutil
    try:
        src.stat()
        if not src.is_dir():
            raise NotADirectoryError(str(src))
        if not merge:
            _guard_(dst, src)
            _clear_(dst)
        shutil.copytree(str(src), str(dst), dirs_exist_ok=merge, ignore=shutil.ignore_patterns(*ignore) if ignore else None)
        return True
    except Exception:
        if safe:
            return False
        raise

def smartlink(dst: Path, src: Path, *, safe: bool = True) -> Union[str, None]:
    """
    Makes `dst` show the file `src` the cheapest way the platform allows: a symlink, else a hard link, else a copy.

    Returns:
        "symlink", "hardlink" or "copy", whichever succeeded; None when all failed and `safe` is True.

    Raises:
        RuntimeError: All three failed, when `safe` is False.
    """
    if symlink(dst, src, safe=True):
        return "symlink"
    if hardlink(dst, src, safe=True):
        return "hardlink"
    if copy(dst, src, safe=True):
        return "copy"
    if safe:
        return None
    raise RuntimeError(f"Failed to link/copy {src} to {dst}")