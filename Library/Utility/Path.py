"""Path helpers: the three persistence tiers under one derived application root, path inspection, and the caller's file through the stack (`traceback_*`).

A pure-function module plus `PathAPI`, a path anchored on a module's folder.

The `traceback_*` functions come in families. The bare name finds a file: `working` (the working folder), `depth` (a
frame by position), `origin` (the outermost frame), `current` (the code calling in), `calling` (the file that called
that code), `regex` (the nearest frame whose file matches a pattern) and `package` (an imported package). Each family
then has four variants that differ only in what they return (`working`, already a folder, has the last two):

- `_file`: the file, as a path (`inspect_file`)
- `_file_path`: the file, as text (`inspect_file_path`)
- `_module`: the folder holding the file, as a path (`inspect_module`)
- `_module_path`: the folder holding the file, as text (`inspect_module_path`)

All of them share the same options, documented once on `inspect_file` (`header`, `resolve`, `builder`) and
`inspect_path` (`footer`).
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
    """Returns the platform's per-user application data folder, shared by every vendor, or a path under it.

    `%LOCALAPPDATA%` on Windows, `~/Library/Application Support` on macOS and `~/.local/share` elsewhere.

    Args:
        *folders: Folder names appended in order.
        builder: The path type built.

    Returns:
        The folder, not created.
    """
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
    """Returns a path in the temporary tier, `<root>/Temp`, for output that cleanup removes by age; not created."""
    return inspect_root(builder).joinpath("Temp", *folders)

def inspect_persistent(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns a path in the persistent tier, `<root>/Data`, for files that cleanup never removes; not created."""
    return inspect_root(builder).joinpath("Data", *folders)

def inspect_cached(*folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns a path in the cache tier, `<root>/Cache`, for files that can be rebuilt; not created."""
    return inspect_root(builder).joinpath("Cache", *folders)

def inspect_destination(value, *folders: str, builder: type[PurePath] = Path) -> Union[PurePath, Path, None]:
    """Turns an optional-path flag into a destination.

    Args:
        value: `None` or `False` (off), `True` (on, default place) or a path.
        *folders: Folders under the temporary tier that make the default place; ignored for an explicit path.
        builder: The path type built.

    Returns:
        `None` when off, the default place for `True`, else the given path.
    """
    if value is None or value is False: return None
    if value is True: return inspect_temporary(*folders, builder=builder)
    return builder(str(value))

def inspect_separator(*, builder: type[PurePath] = Path) -> str:
    """Returns the separator a path type renders with: a backslash for Windows paths, a slash otherwise."""
    # Rendered rather than looked up, so a pure type of the other platform gives its own separator
    return str(builder("a", "b"))[1]

def inspect_file(file: Union[PurePath, str, None], *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Builds a path from text, controlling its leading separator.

    Args:
        file: The path; `None` or empty text gives `.`.
        header: True to lead with a separator, False to strip leading separators, `None` to leave the path as given.
        resolve: Whether to make the path absolute and follow links; ignored for a pure path type.
        builder: The path type built, such as `PurePosixPath` for a URL.

    Returns:
        The path.
    """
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
    """Renders a path as text, controlling its trailing separator.

    Args:
        file: The path; its type decides the separator.
        footer: True to end with a separator, False to strip trailing separators, `None` to leave the text as rendered.

    Returns:
        The text.
    """
    sep: str = inspect_separator(builder=type(file))
    file: str = str(file)
    if footer is True:
        # A root made only of separators already ends with one
        return file + sep if set(file) != set(sep) else file
    elif footer is False:
        return file.rstrip(sep)
    else:
        return file

def inspect_file_path(file: Union[PurePath, str, None], *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns a path as text: `inspect_file`, then `inspect_path`, with their options."""
    path: PurePath = inspect_file(file=file, header=header, resolve=resolve, builder=builder)
    return inspect_path(file=path, footer=footer)

def inspect_module(file: Union[PurePath, str, None], *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the folder of a path: the path itself when it is a folder, else its parent.

    An existing path is judged by the disk, so a folder with a dot in its name is its own folder and a file without an
    extension has its parent. A pure path, or one that does not exist, is judged by its name: an extension makes it a
    file. Options as in `inspect_file`.
    """
    path: PurePath = inspect_file(file=file, header=header, resolve=resolve, builder=builder)
    if isinstance(path, Path) and path.exists(): return path if path.is_dir() else path.parent
    return path.parent if path.suffix else path

def inspect_module_path(file: Union[str, None], *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the folder of a path as text: `inspect_module`, then `inspect_path`, with their options."""
    module: PurePath = inspect_module(file=file, header=header, resolve=resolve, builder=builder)
    return inspect_path(file=module, footer=footer)

def traceback_working() -> str:
    """Returns the working folder."""
    return getcwd()

def traceback_working_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the working folder as a path; options as in `inspect_file`."""
    traceback: str = traceback_working()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_working_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the working folder as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_working()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_depth(*, depth: int = 1) -> Union[str, None]:
    """Returns the file of the frame `depth` levels up, resolving notebook cells to their notebook.

    A cell frame (`<...>`) or a frame inside the IPython machinery stands for the notebook in a kernel; when no
    resolver names the notebook, a cell falls back to the working folder and a machinery frame to its own file,
    so `PathAPI` and every `traceback_*` helper keep working in a kernel that injects no session.

    Args:
        depth: How many frames up to look; 0 is this function's own frame, 1 its caller.

    Returns:
        The file path.

    Raises:
        ValueError: The stack is not that deep.
    """
    f: str = _getframe(depth).f_code.co_filename
    if f.startswith("<") and f.endswith(">"):
        return (find_notebook() or traceback_working()) if is_notebook() else traceback_working()
    if contains(f, ("ipython", "ipykernel", "interactiveshell", "runpy")):
        return (find_notebook() or f) if is_notebook() else f
    return f

def traceback_depth_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> Union[PurePath, Path]:
    """Returns a frame's file as a path; options as in `inspect_file`, and the default `depth` of 2 is the caller, 3 its caller."""
    traceback: str = traceback_depth(depth=depth)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_depth_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> str:
    """Returns a frame's file as text; `depth` as in `traceback_depth_file`, options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_depth(depth=depth)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_depth_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> Union[PurePath, Path]:
    """Returns the folder of a frame's file as a path; `depth` as in `traceback_depth_file`, options as in `inspect_file`."""
    traceback: str = traceback_depth(depth=depth)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_depth_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path, depth: int = 2) -> str:
    """Returns the folder of a frame's file as text; `depth` as in `traceback_depth_file`, options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_depth(depth=depth)
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_origin() -> str:
    """Returns the file of the outermost frame: the script that was run, or the thread machinery inside a thread."""
    depth: int = 0
    # The stack's depth is unknown, so the walk goes up until a frame is missing and then steps back one
    try:
        while origin := traceback_depth(depth=depth):
            depth += 1
    except ValueError:
        depth -= 1
        origin = traceback_depth(depth=depth)
    return origin

def traceback_origin_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the outermost frame's file as a path; options as in `inspect_file`."""
    traceback: str = traceback_origin()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_origin_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the outermost frame's file as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_origin()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_origin_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the folder of the outermost frame's file as a path; options as in `inspect_file`."""
    traceback: str = traceback_origin()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_origin_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the folder of the outermost frame's file as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_origin()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_current():
    """Returns the file of the code calling into this module: the nearest frame outside it."""
    depth: int = 0
    while current := traceback_depth(depth=depth):
        if current != __file__: break
        depth += 1
    return current

def traceback_current_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the caller's own file as a path; options as in `inspect_file`."""
    traceback: str = traceback_current()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_current_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the caller's own file as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_current()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_current_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the folder of the caller's own file as a path; options as in `inspect_file`."""
    traceback: str = traceback_current()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_current_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the folder of the caller's own file as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_current()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_calling() -> str:
    """Returns the file that called the current one: the nearest frame outside both this module and the caller's own file.

    Raises:
        ValueError: No other file is on the stack; the caller's file is the one that was run.
    """
    depth: int = 0
    current: str = traceback_current()
    while calling := traceback_depth(depth=depth):
        if calling != __file__ and calling != current: break
        depth += 1
    return calling

def traceback_calling_file(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the file that called the current one as a path; options as in `inspect_file`."""
    traceback: str = traceback_calling()
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_calling_file_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the file that called the current one as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_calling()
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_calling_module(*, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the folder of the file that called the current one as a path; options as in `inspect_file`."""
    traceback: str = traceback_calling()
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_calling_module_path(*, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the folder of the file that called the current one as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_calling()
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_regex(*, pattern: str) -> str:
    """Returns the file of the nearest frame whose path matches a pattern.

    The walk starts at this module's own frames, so a pattern that matches this file's path finds this file.

    Args:
        pattern: The regular expression, searched anywhere in the path.

    Returns:
        The file path.

    Raises:
        ValueError: No frame's file matches.
    """
    depth: int = 0
    pattern: Pattern = compile(pattern)
    while not search(pattern, expression := traceback_depth(depth=depth)):
        depth += 1
    return expression

def traceback_regex_file(pattern: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the nearest file on the stack matching a pattern as a path; options as in `inspect_file`."""
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_regex_file_path(pattern: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the nearest file on the stack matching a pattern as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_regex_module(pattern: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns the folder of the nearest file on the stack matching a pattern as a path; options as in `inspect_file`."""
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_regex_module_path(pattern: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns the folder of the nearest file on the stack matching a pattern as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_regex(pattern=pattern)
    return inspect_module_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_package(*, package: str) -> str:
    """Returns the file an imported package or module was loaded from, a package's being its `__init__.py`.

    Args:
        package: The import name, dotted for a subpackage.

    Raises:
        KeyError: The package is not imported.
    """
    return sys.modules[package].__file__

def traceback_package_file(package: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns an imported package's file as a path; options as in `inspect_file`."""
    traceback: str = traceback_package(package=package)
    return inspect_file(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_package_file_path(package: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns an imported package's file as text; options as in `inspect_file` and `inspect_path`."""
    traceback: str = traceback_package(package=package)
    return inspect_file_path(file=traceback, header=header, footer=footer, resolve=resolve, builder=builder)

def traceback_package_module(package: str, *, header: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> Union[PurePath, Path]:
    """Returns an imported package's folder as a path; options as in `inspect_file`."""
    traceback: str = traceback_package(package=package)
    return inspect_module(file=traceback, header=header, resolve=resolve, builder=builder)

def traceback_package_module_path(package: str, *, header: bool = None, footer: bool = None, resolve: bool = False, builder: type[PurePath] = Path) -> str:
    """Returns an imported package's folder as text; options as in `inspect_file` and `inspect_path`."""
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
    """A path anchored on a module's folder, so a package finds its own files whatever the working folder is.

    Pass `module` to anchor on a package's folder. Omitted, the anchor is the folder of the file that builds the path;
    built in a notebook cell, it is the notebook's folder when the kernel names its notebook, else the working folder.
    """

    path: InitVar[Union[str, Path]] = field(init=True, repr=True)
    module: InitVar[Union[str, Path]] = field(default=None, init=True, repr=True)

    _path_: Path = field(default=None, init=False, repr=False)
    _module_: Path = field(default=None, init=False, repr=False)

    def __post_init__(self, path: Union[str, Path], module: Union[str, Path] = None):
        """Reads the path and settles its anchor.

        Args:
            path: The path relative to the anchor; an absolute one ignores the anchor.
            module: The anchor: a folder or a file in it as text, or a `Path` folder used as given; omitted, the caller's folder.
        """
        if isinstance(path, str):
            self._path_ = inspect_file(path)
        else:
            self._path_ = path
        if module is None:
            # The caller is the nearest frame outside this module and outside the generated dataclass `__init__`,
            # which belongs to no file and would read as a notebook cell
            inits = {getattr(owner.__dict__.get("__init__"), "__code__", None) for owner in type(self).__mro__}
            depth = 1
            while (code := _getframe(depth).f_code).co_filename == __file__ or code in inits: depth += 1
            # One level deeper, since `traceback_depth` counts its own frame
            self._module_: Path = inspect_module(traceback_depth(depth=depth + 1), resolve=True)
        elif isinstance(module, str):
            self._module_: Path = inspect_module(module, resolve=True)
        else:
            self._module_: Path = module

    @property
    def file(self) -> Path:
        """Returns the full path: the anchor joined with the path."""
        return self._module_ / self._path_

    @property
    def exists(self) -> bool:
        """Returns whether the full path exists."""
        return self.file.exists()

    def __repr__(self) -> str:
        """Returns the full path as quoted text."""
        return repr(inspect_path(self.file))