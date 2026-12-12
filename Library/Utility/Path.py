"""Path helpers: the three persistence tiers under one derived application root, path inspection, and the caller's file through the stack (`traceback_*`).

A pure-function module plus `PathAPI`, a path anchored on the calling module's folder.
"""
import sys
from os import environ, getcwd
from typing import Union
from sys import _getframe
from functools import lru_cache
from tempfile import gettempdir
from pathlib import PurePath, Path
from re import Pattern, compile, search
from dataclasses import dataclass, field, InitVar

from Library.Utility.IO import is_writable
from Library.Utility.Typing import MISSING, Missing, contains
from Library.Utility.Runtime import is_mac, is_notebook, is_windows, find_notebook, find_root_package

def inspect_application() -> str:
    """Names the application: the folder holding the root package, or the entry point's folder for an installed package.

    Installed non-editably, the root package sits in `site-packages` or `dist-packages`, and naming the application
    after that folder would make every application on the machine share one data folder; the running entry point
    (the `__main__` file's folder, else the working folder) names it instead. Checkout and editable runs are unchanged.

    Returns:
        The application name.
    """
    root = traceback_root()
    if not any(part.lower() in ("site-packages", "dist-packages") for part in root.parts): return root.name
    entry = getattr(sys.modules.get("__main__"), "__file__", None)
    return (inspect_file(entry, resolve=True).parent if entry else Path(traceback_working())).name

def inspect_local(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    if is_windows(): home = builder(environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif is_mac(): home = builder(Path.home() / "Library" / "Application Support")
    else: home = builder(Path.home() / ".local" / "share")
    return home.joinpath(*folders)

@lru_cache(maxsize=None)
def _writable_(folder: Path) -> bool:
    """Tells whether a folder can be written, judged by its nearest existing ancestor (itself included).

    Cached per folder for the life of the process: the probe writes a file, and the answer does not change while a
    process runs.

    Returns:
        False when no ancestor exists, it cannot be written, or the filesystem raises.
    """
    try: existing = next(parent for parent in (folder, *folder.parents) if parent.exists())
    except (OSError, StopIteration): return False
    return is_writable(existing)

def inspect_root(builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the application root, `<per-user data folder>/<application>`, or `<system temporary folder>/<application>` when that root cannot be written.

    The fallback asks the filesystem, never the environment: a read-only home folder (a container) leaves the
    temporary folder as the one writable place, and every tier follows the root. A pure path type never probes the disk.

    Args:
        builder: The path type built; a pure type (`PurePath`, `PurePosixPath`) only names the derived root.

    Returns:
        The root folder, not created.
    """
    root = inspect_local(inspect_application(), builder=builder)
    if not issubclass(builder, Path) or _writable_(root): return root
    return builder(gettempdir()) / inspect_application()

def inspect_temporary(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    return inspect_root(builder).joinpath("Temp", *folders)

def inspect_persistent(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    return inspect_root(builder).joinpath("Data", *folders)

def inspect_cached(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    return inspect_root(builder).joinpath("Cache", *folders)

def inspect_destination(value, *folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path, None]:
    if value is None or value is False: return None
    if value is True: return inspect_temporary(*folders, builder=builder)
    return builder(str(value))

def inspect_separator(*, builder: type[PurePath] = Path) -> str:
    return str(builder("a", "b"))[1]

def inspect_file(file: Union[PurePath, str, None], *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    sep: str = inspect_separator(builder=builder)
    file: str = str(file) if file else ""
    if header is True:
        file: PurePath = builder(sep) / builder(file)
    elif header is False:
        file: PurePath = builder(file.lstrip(sep))
    else:
        file: PurePath = builder(file)
    return file.resolve() if (isinstance(file, Path) and resolve) else file

def inspect_path(file: PurePath, *, footer: bool = None) -> str:
    sep: str = inspect_separator(builder=type(file))
    file: str = str(file)
    if footer is True:
        return file + sep if set(file) != set(sep) else file
    elif footer is False:
        return file.rstrip(sep)
    else:
        return file

def inspect_file_path(file: Union[PurePath, str, None], *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    path: PurePath = inspect_file(file=file, header=header, resolve=resolve, builder=builder)
    return inspect_path(file=path, footer=footer)

def inspect_module(file: Union[PurePath, str, None], *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    path: PurePath = inspect_file(file=file, header=header, resolve=resolve, builder=builder)
    return path.parent if path.suffix else path

def inspect_module_path(file: Union[str, None], *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    module: PurePath = inspect_module(file=file, header=header, resolve=resolve, builder=builder)
    return inspect_path(file=module, footer=footer)

def traceback_working() -> str:
    return getcwd()

def traceback_working_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_working()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_working_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_working()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_depth(*, depth: int = 1) -> Union[str, None]:
    """Returns the file of the frame `depth` levels up, resolving notebook cells to their notebook.

    A cell frame (`<...>`) or a frame inside the IPython machinery stands for the notebook in a kernel; when no
    resolver names the notebook, a cell falls back to the working folder and a machinery frame to its own file,
    so `PathAPI` and every `traceback_*` helper keep working in a kernel that injects no session.

    Args:
        depth: How many frames up to look.

    Returns:
        The file path.
    """
    f: str = _getframe(depth).f_code.co_filename
    if f.startswith("<") and f.endswith(">"):
        return (find_notebook() or traceback_working()) if is_notebook() else traceback_working()
    if contains(f, ("ipython", "ipykernel", "interactiveshell", "runpy")):
        return (find_notebook() or f) if is_notebook() else f
    return f

def traceback_depth_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> Union[PurePath, Path]:
    traceback: str = traceback_depth(depth=depth)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_depth_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> str:
    traceback: str = traceback_depth(depth=depth)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_depth_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> Union[PurePath, Path]:
    traceback: str = traceback_depth(depth=depth)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_depth_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> str:
    traceback: str = traceback_depth(depth=depth)
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_origin() -> str:
    depth: int = 0
    try:
        while origin := traceback_depth(depth=depth):
            depth += 1
    except ValueError:
        depth -= 1
        origin = traceback_depth(depth=depth)
    return origin

def traceback_origin_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_origin()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_origin_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_origin()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_origin_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_origin()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_origin_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_origin()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_current():
    depth: int = 0
    while current := traceback_depth(depth=depth):
        if current != __file__: break
        depth += 1
    return current

def traceback_current_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_current()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_current_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_current()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_current_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_current()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_current_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_current()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_calling() -> str:
    depth: int = 0
    current: str = traceback_current()
    while calling := traceback_depth(depth=depth):
        if calling != __file__ and calling != current: break
        depth += 1
    return calling

def traceback_calling_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_calling()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_calling_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_calling()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_calling_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_calling()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_calling_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_calling()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_regex(*, pattern: str) -> str:
    depth: int = 0
    pattern: Pattern = compile(pattern)
    while not search(pattern, expression := traceback_depth(depth=depth)):
        depth += 1
    return expression

def traceback_regex_file(pattern: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_regex_file_path(pattern: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_regex_module(pattern: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_regex_module_path(pattern: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_package(*, package: str) -> str:
    return sys.modules[package].__file__

def traceback_package_file(package: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_package(package=package)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_package_file_path(package: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_package(package=package)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_package_module(package: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    traceback: str = traceback_package(package=package)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_package_module_path(package: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    traceback: str = traceback_package(package=package)
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_root(*, package: str | Missing = MISSING) -> Path:
    """Returns the folder holding a package (the project root for a checkout), the root package's by default.

    Args:
        package: The package's import name; `MISSING` derives the root package (`find_root_package`).
    """
    package = package or find_root_package()
    return traceback_package_module(package, resolve=True).parent

@dataclass(kw_only=True)
class PathAPI:

    path: InitVar[Union[str, Path]] = field(init=True, repr=True)
    module: InitVar[Union[str, Path]] = field(default=None, init=True, repr=True)

    _path_: Path = field(default=None, init=False, repr=False)
    _module_: Path = field(default=None, init=False, repr=False)

    def __post_init__(self, path: Union[str, Path], module: Union[str, Path] = None):
        if isinstance(path, str):
            self._path_ = inspect_file(path)
        else:
            self._path_ = path
        if module is None:
            self._module_: Path = traceback_current_module(resolve=True)
        elif isinstance(module, str):
            self._module_: Path = inspect_module(module, resolve=True)
        else:
            self._module_: Path = module

    @property
    def file(self) -> Path:
        return self._module_ / self._path_

    @property
    def exists(self) -> bool:
        return self.file.exists()

    def __repr__(self) -> str:
        return repr(inspect_path(self.file))