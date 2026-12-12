import os
import sys
import types
import importlib
import tempfile
from pathlib import Path, PurePath

import pytest

import Library.Utility.Path as paths
from Library.Utility.Path import PathAPI, inspect_application, inspect_cached, inspect_destination, inspect_local, inspect_persistent, inspect_root, inspect_temporary, traceback_depth, traceback_root

def test_application_is_the_project_root_name():
    assert inspect_application() == Path(__file__).resolve().parents[2].name

def test_every_tier_is_namespaced_by_the_application():
    application = inspect_application()
    assert application in inspect_temporary().parts
    assert application in inspect_persistent().parts
    assert application in inspect_cached().parts

def test_no_tier_hardcodes_a_product_name():
    for tier in (inspect_temporary(), inspect_persistent(), inspect_cached()):
        assert "Quant" not in str(tier)

def test_the_application_root_sits_in_the_user_local_folder_beside_other_vendors():
    assert inspect_root() == inspect_local(inspect_application())
    assert inspect_local("Spotware", "cTrader").parent.parent == inspect_root().parent

def test_every_tier_shares_one_application_root():
    assert inspect_temporary("Runs") == inspect_root() / "Temp" / "Runs"
    assert inspect_persistent("Runs") == inspect_root() / "Data" / "Runs"
    assert inspect_cached("Preload") == inspect_root() / "Cache" / "Preload"

def test_no_tier_depends_on_the_operating_system_temporary_folder():
    system = Path(tempfile.gettempdir()).resolve()
    for tier in (inspect_temporary(), inspect_persistent(), inspect_cached()):
        resolved = tier.resolve()
        assert resolved != system and system not in resolved.parents

def test_cache_is_separate_from_persisted():
    assert inspect_cached().resolve() != inspect_persistent().resolve()

def test_folders_append_in_order():
    assert inspect_cached("Preload", "EURUSD").parts[-2:] == ("Preload", "EURUSD")

def test_destination_still_resolves_against_the_temporary_tier():
    assert inspect_destination(True, "Exports") == inspect_temporary("Exports")
    assert inspect_destination(False, "Exports") is None
    assert inspect_destination("D:/Somewhere", "Exports") == Path("D:/Somewhere")

def _cell_() -> str:
    scope = {"traceback_depth": traceback_depth}
    exec(compile("found = traceback_depth(depth=1)", "<cell>", "exec"), scope)
    return scope["found"]

def test_a_cell_in_a_notebook_without_a_session_resolves_to_the_working_folder(notebook, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert _cell_() == os.getcwd()

def test_a_cell_in_a_notebook_with_a_session_resolves_to_its_file(notebook):
    notebook["__session__"] = "C:/Notebooks/Report.ipynb"
    assert _cell_() == "C:/Notebooks/Report.ipynb"

def test_a_path_in_a_notebook_without_a_session_anchors_on_the_working_folder(notebook, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert PathAPI(path="Data.csv").file == Path(os.getcwd()).resolve() / "Data.csv"

def _entry_(monkeypatch, file=None) -> None:
    entry = types.ModuleType("__main__")
    if file is not None: entry.__file__ = str(file)
    monkeypatch.setitem(sys.modules, "__main__", entry)

def test_an_editable_package_ignores_the_entry_script(monkeypatch, tmp_path):
    _entry_(monkeypatch, tmp_path / "Elsewhere" / "run.py")
    assert inspect_application() == traceback_root().name

@pytest.mark.parametrize("folder", ["site-packages", "dist-packages"])
def test_an_installed_package_names_the_application_after_the_entry_script(monkeypatch, tmp_path, folder):
    monkeypatch.setattr(paths, "traceback_root", lambda: tmp_path / "lib" / folder)
    _entry_(monkeypatch, tmp_path / "Reports" / "run.py")
    assert inspect_application() == "Reports"
    assert inspect_root(PurePath).name == "Reports"

def test_an_installed_package_without_an_entry_script_names_the_working_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "traceback_root", lambda: tmp_path / "lib" / "site-packages")
    _entry_(monkeypatch)
    (tmp_path / "Workbench").mkdir()
    monkeypatch.chdir(tmp_path / "Workbench")
    assert inspect_application() == "Workbench"

def _user_(monkeypatch, folder: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(folder))
    monkeypatch.setattr(Path, "home", lambda: folder)

def test_a_writable_root_is_kept(probe, monkeypatch, tmp_path):
    _user_(monkeypatch, tmp_path)
    root = inspect_root()
    assert tmp_path in root.parents and root.name == inspect_application()

def test_an_unwritable_root_falls_back_to_the_temporary_folder(probe, monkeypatch):
    monkeypatch.setattr(paths, "is_writable", lambda path: False)
    fallback = Path(tempfile.gettempdir()) / inspect_application()
    assert inspect_root() == fallback
    assert inspect_persistent("Reports") == fallback / "Data" / "Reports"
    assert inspect_destination(True, "Exports") == fallback / "Temp" / "Exports"

@pytest.mark.skipif(os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="Needs POSIX permissions and a non-root user")
def test_a_read_only_user_folder_falls_back_to_the_temporary_folder(probe, monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _user_(monkeypatch, home)
    home.chmod(0o500)
    try: assert inspect_root() == Path(tempfile.gettempdir()) / inspect_application()
    finally: home.chmod(0o700)

def test_a_pure_builder_never_probes_the_disk(probe, monkeypatch):
    def refuse(path):
        pytest.fail("A pure path probed the disk")
    monkeypatch.setattr(paths, "is_writable", refuse)
    assert inspect_root(PurePath).name == inspect_application()

def test_a_renamed_package_derives_its_own_root(monkeypatch, tmp_path):
    utility = tmp_path / "Acme" / "Toolkit" / "Utility"
    utility.mkdir(parents=True)
    (tmp_path / "Acme" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "Acme" / "Toolkit" / "__init__.py").write_text("", encoding="utf-8")
    for name in ("IO", "Path", "Runtime", "Typing"):
        source = (traceback_root() / "Library" / "Utility" / f"{name}.py").read_text(encoding="utf-8")
        (utility / f"{name}.py").write_text(source.replace("Library.", "Acme.Toolkit."), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [name for name in sys.modules if name == "Acme" or name.startswith("Acme.")]: monkeypatch.delitem(sys.modules, name)
    try:
        copy = importlib.import_module("Acme.Toolkit.Utility.Path")
        assert copy.find_root_package() == "Acme.Toolkit"
        assert copy.traceback_root() == (tmp_path / "Acme").resolve()
        assert copy.inspect_application() == "Acme"
    finally:
        for name in [name for name in sys.modules if name == "Acme" or name.startswith("Acme.")]: sys.modules.pop(name)