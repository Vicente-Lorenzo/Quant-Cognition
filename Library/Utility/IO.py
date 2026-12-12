from typing import Union
from pathlib import Path
from functools import cache

from Library.Utility.Typing import MISSING, Missing

def is_readable(path: Path) -> bool:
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
    try:
        base = path if path.is_dir() else path.parent
        if not base.exists():
            return False
        tmp = base / ".write_test.tmp"
        tmp.write_text("x", encoding="utf-8")
        tmp.unlink(missing_ok=True)
        return True
    except Exception:
        return False

def mkdir(path: Path, *, safe: bool = True) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except Exception:
        if safe:
            return False
        raise

def _force_(function, path, information) -> None:
    import os
    import stat
    try:
        os.chmod(path, stat.S_IWRITE)
        function(path)
    except Exception:
        pass

def _clear_(path: Path) -> None:
    mkdir(path.parent, safe=True)
    if path.exists() or path.is_symlink(): remove(path, safe=True)

def remove(path: Path, *, safe: bool = True) -> bool:
    import shutil
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, onerror=_force_)
        if path.exists():
            raise OSError(f"Failed to remove {path}")
        return True
    except Exception:
        if safe:
            return False
        raise

def read_text(path: Path, *, safe: bool = True, encoding: str = "utf-8", errors: str = "strict") -> str:
    try:
        return path.read_text(encoding=encoding, errors=errors)
    except Exception:
        if safe:
            return ""
        raise

def tail_text(path: Path, size: int, *, safe: bool = True, encoding: str = "utf-8", errors: str = "replace") -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, handle.seek(0, 2) - size))
            return handle.read().decode(encoding, errors=errors)
    except Exception:
        if safe:
            return ""
        raise

def write_text(path: Path, text: str, *, safe: bool = True, encoding: str = "utf-8") -> bool:
    try:
        mkdir(path.parent, safe=True)
        path.write_text(text, encoding=encoding)
        return True
    except Exception:
        if safe:
            return False
        raise

def read_json(path: Path, *, safe: bool = True, encoding: str = "utf-8") -> dict:
    import json
    try:
        data = json.loads(path.read_text(encoding=encoding))
        return data if isinstance(data, dict) else {}
    except Exception:
        if safe:
            return {}
        raise

def write_json(path: Path, data: dict, *, safe: bool = True, encoding: str = "utf-8") -> bool:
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
def _yaml_loader_(sets: type) -> type:
    import yaml
    null = "tag:yaml.org,2002:null"
    class _SetLoader_(yaml.SafeLoader):
        pass
    def mapping(loader, node):
        if node.flow_style and node.value and all(value.tag == null for _, value in node.value):
            return sets(*(loader.construct_object(key, deep=True) for key, _ in node.value))
        return loader.construct_mapping(node, deep=True)
    _SetLoader_.add_constructor("tag:yaml.org,2002:map", mapping)
    return _SetLoader_

@cache
def _yaml_dumper_(sets: type) -> type:
    import yaml
    from yaml.events import MappingStartEvent, ScalarEvent, SequenceStartEvent
    null = "tag:yaml.org,2002:null"
    class _SetDumper_(yaml.SafeDumper):
        def check_simple_key(self):
            if isinstance(self.event, (SequenceStartEvent, MappingStartEvent)) and self.event.flow_style and self.flow_level: return True
            return super().check_simple_key()
        def expect_flow_mapping_simple_value(self):
            if isinstance(self.event, ScalarEvent) and self.event.tag == null and self.event.value == "":
                self.state = self.expect_flow_mapping_key
                return
            super().expect_flow_mapping_simple_value()
    def flowing(node):
        if isinstance(node, (yaml.SequenceNode, yaml.MappingNode)):
            node.flow_style = True
            for child in node.value:
                for part in (child if isinstance(child, tuple) else (child,)): flowing(part)
        return node
    def represent(dumper, value):
        return yaml.MappingNode("tag:yaml.org,2002:map", [(flowing(dumper.represent_data(item)), yaml.ScalarNode(null, "")) for item in value], flow_style=True)
    _SetDumper_.add_representer(sets, represent)
    return _SetDumper_

def read_yaml(path: Path, *, safe: bool = True, encoding: str = "utf-8", sets: Union[type, Missing] = MISSING) -> dict:
    import yaml
    try:
        text = path.read_text(encoding=encoding)
        data = (yaml.safe_load(text) if sets is MISSING else yaml.load(text, Loader=_yaml_loader_(sets))) or {}
        return data if isinstance(data, dict) else {}
    except Exception:
        if safe:
            return {}
        raise

def write_yaml(path: Path, data: dict, *, safe: bool = True, encoding: str = "utf-8", sets: Union[type, Missing] = MISSING) -> bool:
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
    import os
    try:
        _clear_(dst)
        os.symlink(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def hardlink(dst: Path, src: Path, *, safe: bool = True) -> bool:
    import os
    try:
        if src.is_dir():
            raise IsADirectoryError(str(src))
        _clear_(dst)
        os.link(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def copy(dst: Path, src: Path, *, safe: bool = True) -> bool:
    import shutil
    try:
        _clear_(dst)
        shutil.copy2(str(src), str(dst))
        return True
    except Exception:
        if safe:
            return False
        raise

def copy_tree(dst: Path, src: Path, *, ignore: tuple = (), merge: bool = False, safe: bool = True) -> bool:
    import shutil
    try:
        if not merge: _clear_(dst)
        shutil.copytree(str(src), str(dst), dirs_exist_ok=merge, ignore=shutil.ignore_patterns(*ignore) if ignore else None)
        return True
    except Exception:
        if safe:
            return False
        raise

def smartlink(dst: Path, src: Path, *, safe: bool = True) -> Union[str, None]:
    if symlink(dst, src, safe=True):
        return "symlink"
    if hardlink(dst, src, safe=True):
        return "hardlink"
    if copy(dst, src, safe=True):
        return "copy"
    if safe:
        return None
    raise RuntimeError(f"Failed to link/copy {src} to {dst}")