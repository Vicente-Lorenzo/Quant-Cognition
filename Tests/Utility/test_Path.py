"""Tests for `Library.Utility.Path`: the application name and its three storage tiers, the read-only fallback, and path resolution in notebooks.

The tiers (`Temp`, `Data`, `Cache`) all sit under one application root, so most tests pin how that root is named and where it lands.
"""
import os
import sys
import types
import importlib
import tempfile
from pathlib import Path, PurePath

import pytest

import Library.Utility.Path as paths
from Library.Utility.Path import PathAPI, inspect_application, inspect_cached, inspect_destination, inspect_file, inspect_local, inspect_module, inspect_path, inspect_persistent, inspect_root, inspect_temporary, traceback_depth, traceback_root

def test_application_is_the_project_root_name():
    """In a checkout the application is named after the project folder."""
    assert inspect_application() == Path(__file__).resolve().parents[2].name

def test_every_tier_is_namespaced_by_the_application():
    """The application name is a folder of every tier's path, so two applications never share one."""
    application = inspect_application()
    assert application in inspect_temporary().parts
    assert application in inspect_persistent().parts
    assert application in inspect_cached().parts

def test_no_tier_hardcodes_a_product_name(monkeypatch, tmp_path):
    """Every tier follows the derived application name: a root package folder named `Acme` names every tier `Acme`."""
    monkeypatch.setattr(paths, "traceback_root", lambda: tmp_path / "Acme")
    for tier in (inspect_temporary(), inspect_persistent(), inspect_cached()):
        assert "Acme" in tier.parts

def test_the_application_root_sits_in_the_user_local_folder_beside_other_vendors():
    """The root is the application's folder in the per-user data folder, next to the folders of other programs."""
    assert inspect_root() == inspect_local(inspect_application())
    assert inspect_local("Vendor", "Product").parent.parent == inspect_root().parent

def test_every_tier_shares_one_application_root():
    """The temporary, persistent and cached tiers are the `Temp`, `Data` and `Cache` folders of the same root."""
    assert inspect_temporary("Runs") == inspect_root() / "Temp" / "Runs"
    assert inspect_persistent("Runs") == inspect_root() / "Data" / "Runs"
    assert inspect_cached("Preload") == inspect_root() / "Cache" / "Preload"

def test_no_tier_depends_on_the_operating_system_temporary_folder():
    """With a writable user folder no tier sits in the system temporary folder, which the system may empty at any time."""
    system = Path(tempfile.gettempdir()).resolve()
    for tier in (inspect_temporary(), inspect_persistent(), inspect_cached()):
        resolved = tier.resolve()
        assert resolved != system and system not in resolved.parents

def test_cache_is_separate_from_persisted():
    """The cache and the persisted data are different folders, so clearing one leaves the other."""
    assert inspect_cached().resolve() != inspect_persistent().resolve()

def test_folders_append_in_order():
    """Folder arguments become nested folders in the order given."""
    assert inspect_cached("Preload", "EURUSD").parts[-2:] == ("Preload", "EURUSD")

def test_destination_still_resolves_against_the_temporary_tier():
    """A destination of True means the temporary tier, False means none, and a path is used as given."""
    assert inspect_destination(True, "Exports") == inspect_temporary("Exports")
    assert inspect_destination(False, "Exports") is None
    assert inspect_destination("D:/Somewhere", "Exports") == Path("D:/Somewhere")

def _cell_() -> str:
    """Runs code compiled under the file name `<cell>`, as a notebook cell is, and returns the caller file `traceback_depth` finds."""
    scope = {"traceback_depth": traceback_depth}
    exec(compile("found = traceback_depth(depth=1)", "<cell>", "exec"), scope)
    return scope["found"]

def test_a_cell_in_a_notebook_without_a_session_resolves_to_the_working_folder(notebook, monkeypatch, tmp_path):
    """A cell in a notebook that nothing can name falls back to the working folder."""
    monkeypatch.chdir(tmp_path)
    assert _cell_() == os.getcwd()

def test_a_cell_in_a_notebook_with_a_session_resolves_to_its_file(notebook):
    """A cell resolves to the notebook file the kernel's `__session__` variable names."""
    notebook["__session__"] = "C:/Notebooks/Report.ipynb"
    assert _cell_() == "C:/Notebooks/Report.ipynb"

def test_a_path_in_a_notebook_without_a_session_anchors_on_the_working_folder(notebook, monkeypatch, tmp_path):
    """A relative `PathAPI` built in a cell of an unnamed notebook resolves against the working folder."""
    monkeypatch.chdir(tmp_path)
    scope = {"PathAPI": PathAPI}
    exec(compile("found = PathAPI(path='Data.csv').file", "<cell>", "exec"), scope)
    assert scope["found"] == Path(os.getcwd()).resolve() / "Data.csv"

def test_a_path_without_a_module_anchors_on_the_calling_file_whatever_the_working_folder(monkeypatch, tmp_path):
    """A relative `PathAPI` built in a module resolves against that module's folder, not the working folder."""
    monkeypatch.chdir(tmp_path)
    assert PathAPI(path="Data.csv").file == Path(__file__).resolve().parent / "Data.csv"

def test_a_folder_with_a_dot_in_its_name_is_its_own_module(tmp_path):
    """An existing folder named like a file is its own folder, and an existing file without an extension has its parent."""
    (tmp_path / "Release.2026").mkdir()
    (tmp_path / "Makefile").write_text("", encoding="utf-8")
    assert inspect_module(tmp_path / "Release.2026") == tmp_path / "Release.2026"
    assert inspect_module(tmp_path / "Makefile") == tmp_path
    assert inspect_module(PurePath("Vendor/Report.csv")) == PurePath("Vendor")

def _entry_(monkeypatch, file=None) -> None:
    """Replaces the `__main__` module, simulating a process started from another script.

    Args:
        monkeypatch: The pytest fixture that restores the real module.
        file: The entry script; None simulates an interactive session, whose `__main__` has no file.
    """
    entry = types.ModuleType("__main__")
    if file is not None: entry.__file__ = str(file)
    monkeypatch.setitem(sys.modules, "__main__", entry)

def test_an_editable_package_ignores_the_entry_script(monkeypatch, tmp_path):
    """A checkout keeps its own folder as the application name, whichever script started the process."""
    _entry_(monkeypatch, tmp_path / "Elsewhere" / "run.py")
    assert inspect_application() == traceback_root().name

@pytest.mark.parametrize("folder", ["site-packages", "dist-packages"])
def test_an_installed_package_names_the_application_after_the_entry_script(monkeypatch, tmp_path, folder):
    """An installed package takes the entry script's folder as the name, so applications sharing the install stay apart."""
    monkeypatch.setattr(paths, "traceback_root", lambda: tmp_path / "lib" / folder)
    _entry_(monkeypatch, tmp_path / "Reports" / "run.py")
    assert inspect_application() == "Reports"
    assert inspect_root(PurePath).name == "Reports"

def test_an_installed_package_without_an_entry_script_names_the_working_folder(monkeypatch, tmp_path):
    """An installed package in an interactive session takes the working folder as the name."""
    monkeypatch.setattr(paths, "traceback_root", lambda: tmp_path / "lib" / "site-packages")
    _entry_(monkeypatch)
    (tmp_path / "Workbench").mkdir()
    monkeypatch.chdir(tmp_path / "Workbench")
    assert inspect_application() == "Workbench"

def _user_(monkeypatch, folder: Path) -> None:
    """Moves the per-user data folder under `folder`: `LOCALAPPDATA` decides on Windows, the home folder elsewhere."""
    monkeypatch.setenv("LOCALAPPDATA", str(folder))
    monkeypatch.setattr(Path, "home", lambda: folder)

def test_a_writable_root_is_kept(probe, monkeypatch, tmp_path):
    """A writable user folder holds the application root, with no fallback."""
    _user_(monkeypatch, tmp_path)
    root = inspect_root()
    assert tmp_path in root.parents and root.name == inspect_application()

def test_an_unwritable_root_falls_back_to_the_temporary_folder(probe, monkeypatch):
    """When the user folder cannot be written, the root and every tier move to the system temporary folder together."""
    monkeypatch.setattr(paths, "is_writable", lambda path: False)
    fallback = Path(tempfile.gettempdir()) / inspect_application()
    assert inspect_root() == fallback
    assert inspect_persistent("Reports") == fallback / "Data" / "Reports"
    assert inspect_destination(True, "Exports") == fallback / "Temp" / "Exports"

@pytest.mark.skipif(os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="Needs POSIX permissions and a non-root user")
def test_a_read_only_user_folder_falls_back_to_the_temporary_folder(probe, monkeypatch, tmp_path):
    """The fallback also triggers on a folder that is really read-only, not only on a patched probe."""
    home = tmp_path / "home"
    home.mkdir()
    _user_(monkeypatch, home)
    # Read and enter only; the write permission comes back afterwards so pytest can clean the folder up
    home.chmod(0o500)
    try: assert inspect_root() == Path(tempfile.gettempdir()) / inspect_application()
    finally: home.chmod(0o700)

def test_a_pure_builder_never_probes_the_disk(probe, monkeypatch):
    """Asking for a pure path only names the root and never touches the filesystem."""
    def refuse(path):
        """Fails the test when the writability probe is called."""
        pytest.fail("A pure path probed the disk")
    monkeypatch.setattr(paths, "is_writable", refuse)
    assert inspect_root(PurePath).name == inspect_application()

def test_a_renamed_package_derives_its_own_root(monkeypatch, tmp_path):
    """The modules copied under another, nested package name find that package, its folder and its application name."""
    # Builds `Acme.Toolkit.Utility` from the real sources, with only the root package name replaced
    utility = tmp_path / "Acme" / "Toolkit" / "Utility"
    utility.mkdir(parents=True)
    (tmp_path / "Acme" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "Acme" / "Toolkit" / "__init__.py").write_text("", encoding="utf-8")
    for name in ("IO", "Path", "Runtime", "Typing"):
        source = (inspect_module(paths.__file__) / f"{name}.py").read_text(encoding="utf-8")
        (utility / f"{name}.py").write_text(source.replace(f"{paths.find_root_package()}.", "Acme.Toolkit."), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    # Modules already imported under that name would be returned in place of the copy
    for name in [name for name in sys.modules if name == "Acme" or name.startswith("Acme.")]: monkeypatch.delitem(sys.modules, name)
    try:
        copy = importlib.import_module("Acme.Toolkit.Utility.Path")
        assert copy.find_root_package() == "Acme.Toolkit"
        assert copy.traceback_root() == (tmp_path / "Acme").resolve()
        assert copy.inspect_application() == "Acme"
    finally:
        # The copy lives in a temporary folder, so no later test may find it still imported
        for name in [name for name in sys.modules if name == "Acme" or name.startswith("Acme.")]: sys.modules.pop(name)

def test_inspect_file_strips_or_adds_the_leading_separator():
    """`header=False` strips leading separators and `header=True` leads with one."""
    assert inspect_file("a/b", header=False) == Path("a/b")
    assert str(inspect_file("a", header=True)).startswith(("\\", "/"))

def test_inspect_path_strips_or_adds_the_trailing_separator():
    """`footer=True` ends the text with a separator and `footer=False` leaves none."""
    folder = Path("a") / "b"
    assert inspect_path(folder, footer=True).endswith(("\\", "/"))
    assert inspect_path(folder, footer=False) == str(folder)