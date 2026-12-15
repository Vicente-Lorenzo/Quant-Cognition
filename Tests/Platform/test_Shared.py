"""
Guards the shared modules: they import nothing of this environment, name none of it and run under another root package name.

The Office mirror holds only these modules, under its own root package, so an import of anything else,
a literal root name, an environment word or a driver needed at import time works here and breaks there.
"""
import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from Library.Platform.Words import WORDS
from Library.Utility.Path import traceback_root

_SHARED_ = ("Utility", "Database", "Logging", "Bloomberg", "App/V1", "Auth", "Engine", "Notification", "Scheduler")

def _files_(*tops: str) -> list[Path]:
    """Lists every Python file of the shared modules under the given top folders."""
    return [path for top in tops for module in _SHARED_ for path in sorted((traceback_root() / top / module).rglob("*.py"))]

def _allowed_(name: str) -> bool:
    """Tells whether a dotted name lies in the shared set: one of its modules, or a package leading to one."""
    path = name.partition(".")[2].replace(".", "/")
    return any(path == module or path.startswith(f"{module}/") for module in _SHARED_)

def _imported_(path: Path) -> list[str]:
    """Lists the project modules a file imports, at module level or inside a function."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import): found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module: found.append(node.module)
    return [name for name in found if name.split(".")[0] in ("Library", "Script", "Tests")]

@pytest.mark.parametrize("top", ("Library", "Tests"))
def test_shared_files_import_only_shared_modules(top):
    """Neither the shared modules nor their tests reach into a package the mirror does not have."""
    offenders = [f"{path.relative_to(traceback_root()).as_posix()} · {name}" for path in _files_(top) for name in _imported_(path) if not _allowed_(name)]
    assert _files_(top) and not offenders, offenders

def test_shared_files_name_no_environment():
    """No shared module or test, in code, docstring, script, style, query or notebook, contains a word of this environment's list."""
    pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, WORDS))})\b", re.IGNORECASE)
    paths = [path for top in ("Library", "Tests") for module in _SHARED_ for path in sorted((traceback_root() / top / module).rglob("*")) if path.suffix in (".py", ".js", ".css", ".sql", ".ipynb") and "__pycache__" not in path.parts]
    offenders = [f"{path.relative_to(traceback_root()).as_posix()}:{number} · {match.group()}" for path in paths for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1) for match in pattern.finditer(line)]
    assert paths and not offenders, offenders

def test_the_shared_modules_import_under_another_root_without_any_optional_driver(tmp_path):
    """Renamed and alone in a folder, every shared module imports; the database drivers and the Bloomberg API are blocked."""
    for module in _SHARED_:
        shutil.copytree(traceback_root() / "Library" / module, tmp_path / "Mirror" / module, ignore=shutil.ignore_patterns("__pycache__", "*.ipynb"))
    for package in ("Mirror", "Mirror/App"): (tmp_path / package / "__init__.py").write_text("", encoding="utf-8")
    names = []
    for path in sorted((tmp_path / "Mirror").rglob("*.py")):
        path.write_text(re.sub(r"\bLibrary(?=\.[A-Z])", "Mirror", path.read_text(encoding="utf-8")), encoding="utf-8")
        names.append(".".join(path.relative_to(tmp_path).with_suffix("").parts).removesuffix(".__init__"))
    script = "import importlib, sys\nfor name in ('psycopg', 'oracledb', 'pymssql', 'blpapi', 'Library'): sys.modules[name] = None\nfor name in sys.argv[1:]: importlib.import_module(name)"
    result = subprocess.run([sys.executable, "-c", script, *names], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert result.returncode == 0, result.stderr