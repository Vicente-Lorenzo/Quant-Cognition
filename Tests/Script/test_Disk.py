"""Tests the nightly disk cleanup: which browser profiles count as stale, their removal, and the cache commands."""
import os
import time
import subprocess

from Script.Machine import Disk
from Script.Machine.Disk import DiskAPI

def _profile_(folder, days: float):
    """Builds a browser profile folder last written the given number of days ago."""
    folder.mkdir()
    (folder / "Local State").write_text("{}", encoding="utf-8")
    (folder / "Default").mkdir()
    (folder / "Default" / "History").write_bytes(b"x" * 100)
    moment = time.time() - days * 86_400
    for path in (folder / "Default" / "History", folder / "Default", folder / "Local State", folder): os.utime(path, (moment, moment))
    return folder

def test_only_a_profile_untouched_past_the_horizon_is_stale(tmp_path):
    """An old profile is stale; a fresh one, an old folder that is no profile and a loose file are not."""
    stale, fresh = _profile_(tmp_path / "tmpold", 3), _profile_(tmp_path / "tmpnew", 0.1)
    (tmp_path / "Other").mkdir()
    os.utime(tmp_path / "Other", (time.time() - 10 * 86_400,) * 2)
    (tmp_path / "Loose.txt").write_text("x", encoding="utf-8")
    assert DiskAPI(temporary=tmp_path, days=1).profiles() == [stale] and fresh.exists()

def _age_(*paths, days: float) -> None:
    """Sets the modification time of each path the given number of days back; a link's own time where the platform can."""
    moment = time.time() - days * 86_400
    for path in paths: os.utime(path, (moment, moment), **({"follow_symlinks": False} if os.utime in os.supports_follow_symlinks else {}))

def test_a_profile_a_running_browser_holds_is_never_stale(tmp_path):
    """An old profile whose lock is held stays; once released it goes. Windows holds an open `lockfile`, elsewhere a `SingletonLock` link names a live process."""
    profile = _profile_(tmp_path / "tmpheld", 3)
    check = DiskAPI(temporary=tmp_path, days=1)
    if os.name == "nt":
        lock = profile / "lockfile"
        with open(lock, "w", encoding="utf-8"):
            _age_(lock, profile, days=3)
            assert check.profiles() == []
        _age_(lock, profile, days=3)
    else:
        lock = profile / "SingletonLock"
        os.symlink(f"host-{os.getpid()}", lock)
        _age_(lock, profile, days=3)
        assert check.profiles() == []
        lock.unlink()
        os.symlink("host-999999999", lock)
        _age_(lock, profile, days=3)
    assert check.profiles() == [profile]

def test_deleting_the_stale_profiles_counts_what_they_held(tmp_path):
    """The stale profile goes and its bytes are counted; the fresh one stays."""
    _profile_(tmp_path / "tmpold", 3)
    fresh = _profile_(tmp_path / "tmpnew", 0.1)
    removed, reclaimed = DiskAPI(temporary=tmp_path, days=1).browsers()
    assert removed == 1 and reclaimed == 102 and not (tmp_path / "tmpold").exists() and fresh.exists()

def test_each_installed_tool_empties_its_cache(monkeypatch):
    """Conda goes through the package manager, pip through this interpreter, npm only where it is installed."""
    managed, ran = [], []
    monkeypatch.setattr(Disk, "manage", lambda arguments: managed.append(arguments))
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: ran.append(command[1:]))
    monkeypatch.setattr(Disk.shutil, "which", lambda name: None)
    assert DiskAPI.packages() == ["Conda", "Pip"] and managed == [["clean", "--all", "--yes"]] and ran == [["-m", "pip", "cache", "purge"]]
    monkeypatch.setattr(Disk.shutil, "which", lambda name: "npm")
    assert DiskAPI.packages() == ["Conda", "Pip", "Npm"] and ran[-1] == ["cache", "clean", "--force"]