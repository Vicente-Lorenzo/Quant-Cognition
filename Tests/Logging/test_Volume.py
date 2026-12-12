import os
import re
import time
import threading

import pytest

from Library.Utility.Runtime import find_host
from Library.Logging import LoggingAPI, MirrorAPI, VerboseLevel, VolumeAPI

def mirror(handle, tmp_path, connect=None, **kwargs) -> MirrorAPI:
    """Installs a MirrorAPI on the shared File sink at Debug and returns it."""
    kwargs.setdefault("interval", 30.0)
    volume = MirrorAPI(connect or (lambda: handle), "/Logs/App/", directory=tmp_path, **kwargs)
    LoggingAPI.file.set_volume(volume)
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    return volume

@pytest.fixture
def counted(handle):
    """A connect callable that records the name of the thread calling it."""
    calls = []
    def connect():
        calls.append(threading.current_thread().name)
        return handle
    connect.calls = calls
    return connect

def _uploaded_(handle, volume, eventually, needle: str) -> bool:
    return eventually(lambda: volume.Key in handle.objects and needle in handle.text(volume.Key))

def test_local_defaults_to_the_temporary_tier():
    volume = VolumeAPI()
    assert volume.Directory == VolumeAPI.folder()
    assert volume.Temporary is True
    assert volume.Shared is False

def test_local_writes_appends_and_reports_the_size(tmp_path):
    volume = VolumeAPI(tmp_path)
    assert volume.start("Test.log") == 0
    volume.write("first\n")
    volume.stop()
    assert volume.start("Test.log") == 6
    volume.write("second\n")
    volume.stop()
    assert (tmp_path / "Test.log").read_text(encoding="utf-8") == "first\nsecond\n"
    assert volume.Location == str(tmp_path / "Test.log")

def test_local_redirects_a_read_only_folder_once(tmp_path, monkeypatch, diagnostics):
    blocker = tmp_path / "file.txt"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(VolumeAPI, "folder", classmethod(lambda cls: tmp_path / "Fallback"))
    volume = VolumeAPI(blocker / "Logs")
    volume.start("Test.log")
    volume.stop()
    volume.start("Test.log")
    volume.stop()
    assert volume.Redirected is True and volume.Temporary is True
    assert volume.Path == tmp_path / "Fallback" / "Test.log"
    assert len(diagnostics.matching("File Open: Redirected")) == 1

def test_local_raises_when_the_fallback_fails_too(tmp_path, monkeypatch):
    blocker = tmp_path / "file.txt"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(VolumeAPI, "folder", classmethod(lambda cls: blocker / "Fallback"))
    with pytest.raises(OSError):
        VolumeAPI(blocker / "Logs").start("Test.log")

def test_local_prune_spares_the_open_file(tmp_path):
    volume = VolumeAPI(tmp_path)
    (tmp_path / "Test.log").write_text("old\n", encoding="utf-8")
    backup = tmp_path / "Test.log.1"
    backup.write_text("older\n", encoding="utf-8")
    ancient = time.time() - 40 * 86400
    os.utime(tmp_path / "Test.log", (ancient, ancient))
    os.utime(backup, (ancient, ancient))
    volume.start("Test.log")
    volume.prune(30)
    volume.stop()
    assert (tmp_path / "Test.log").exists()
    assert not backup.exists()

def test_local_upload_and_fork_hooks_do_nothing(tmp_path):
    volume = VolumeAPI(tmp_path)
    volume.start("Test.log")
    volume.write("kept\n")
    volume.upload()
    volume.forked()
    volume.stop()
    assert (tmp_path / "Test.log").read_text(encoding="utf-8") == "kept\n"

def test_a_custom_destination_subclasses_the_local_volume(tmp_path, lines):
    class TaggedVolumeAPI(VolumeAPI):

        def write(self, text):
            super().write(f"[Tagged] {text}")
    LoggingAPI.file.set_volume(TaggedVolumeAPI(tmp_path))
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI("Custom").info(lambda: "Custom Volume: Written")
    assert any(line.startswith("[Tagged] ") and "Custom Volume: Written" in line for line in lines())

def test_mirror_writes_the_local_file_first(handle, tmp_path, lines):
    mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Local First")
    assert any("Local First" in line for line in lines())
    assert (tmp_path / LoggingAPI.file.Filename).exists()

def test_mirror_is_a_local_volume_shared_under_its_prefix(handle):
    volume = MirrorAPI(lambda: handle, "/Logs/App/")
    assert isinstance(volume, VolumeAPI)
    assert volume.Shared is True
    assert volume.Prefix == "Logs/App" == volume.Location
    assert (volume.Interval, volume.Timeout) == (60.0, 10.0)

def test_mirror_connects_lazily_once_from_the_upload_thread(handle, tmp_path, counted, eventually):
    volume = mirror(handle, tmp_path, connect=counted)
    log = LoggingAPI("Mirror")
    log.info(lambda: "First")
    assert counted.calls == []
    for index in range(3):
        log.info(lambda index=index: f"Upload {index}")
        LoggingAPI.file.flush()
        assert _uploaded_(handle, volume, eventually, f"Upload {index}")
    assert counted.calls == ["LoggingUpload"]
    LoggingAPI.file.close()
    assert volume.Connected is True

def test_mirror_reconnects_after_a_failed_call(handle, tmp_path, counted, eventually, diagnostics):
    volume = mirror(handle, tmp_path, connect=counted)
    handle.failing = True
    LoggingAPI("Mirror").info(lambda: "During Outage")
    LoggingAPI.file.flush()
    assert eventually(lambda: volume.Failing)
    assert volume.Connected is False
    handle.failing = False
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "During Outage")
    assert len(counted.calls) >= 2

def test_mirror_reports_a_failing_connect_once_and_never_raises(tmp_path, diagnostics, eventually, lines):
    def connect(): raise ConnectionError("No route to store")
    volume = mirror(None, tmp_path, connect=connect, interval=0.02)
    LoggingAPI("Mirror").info(lambda: "Stays Local")
    LoggingAPI.file.flush()
    assert eventually(lambda: volume.Failing)
    time.sleep(0.2)
    assert len(diagnostics.matching("File Upload: Failed")) == 1
    assert LoggingAPI.file.Failed is False
    assert any("Stays Local" in line for line in lines())
    assert volume.Uploads == 0

def test_mirror_uploads_periodically(handle, tmp_path, eventually):
    volume = mirror(handle, tmp_path, interval=0.05)
    LoggingAPI("Mirror").info(lambda: "Periodic")
    LoggingAPI.file._flush_()
    assert _uploaded_(handle, volume, eventually, "Periodic")
    assert re.fullmatch(rf"Logs/App/Test\.{re.escape(find_host())}\.{os.getpid()}\.\d{{8}}T\d{{6}}\.\d+\.log", volume.Key)
    assert LoggingAPI.file.Location == volume.Key

def test_mirror_uploads_only_when_the_file_changed(handle, tmp_path, eventually):
    volume = mirror(handle, tmp_path, interval=0.02)
    LoggingAPI("Mirror").info(lambda: "Once")
    LoggingAPI.file._flush_()
    assert _uploaded_(handle, volume, eventually, "Once")
    time.sleep(0.2)
    assert handle.writes[volume.Key] == 1

def test_mirror_flush_requests_an_upload(handle, tmp_path, eventually):
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Flushed")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Flushed")

def test_mirror_uploads_this_run_only(handle, tmp_path, eventually):
    (tmp_path / "Test.log").write_text("Previous Run\n", encoding="utf-8")
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "This Run")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "This Run")
    assert "Previous Run" not in handle.text(volume.Key)

def test_mirror_final_upload_at_stop(handle, tmp_path):
    volume = mirror(handle, tmp_path)
    log = LoggingAPI("Mirror")
    for index in range(20): log.info(lambda index=index: f"Record {index}")
    key = volume.Key
    LoggingAPI.file.close()
    assert handle.writes == {key: 1}
    assert handle.text(key).count("Record ") == 20

def test_mirror_stop_is_bounded_by_the_timeout(handle, tmp_path, diagnostics):
    handle.delay = 2.0
    mirror(handle, tmp_path, timeout=0.2)
    LoggingAPI("Mirror").info(lambda: "Slow Store")
    start = time.perf_counter()
    LoggingAPI.file.close()
    assert time.perf_counter() - start < 1.5
    assert diagnostics.matching("File Upload: Failed · Timeout · 0.2s")

def test_mirror_rotation_uploads_each_sealed_file_once(handle, tmp_path):
    volume = mirror(handle, tmp_path, pending=50)
    LoggingAPI.file.set_rotation(size=512, count=50)
    log = LoggingAPI("Mirror")
    for index in range(60): log.info(lambda index=index: f"Rotation Line {index}: {'x' * 40}")
    LoggingAPI.file.close()
    assert len(handle.writes) > 1 and set(handle.writes.values()) == {1}
    indexes = [int(key.rsplit(".", 2)[-2]) for key in handle.writes]
    assert len(set(indexes)) == len(indexes)
    local = sorted(tmp_path.glob("Test.log*"), key=lambda path: -int(path.suffix[1:]) if path.suffix[1:].isdigit() else 0)
    assert b"".join(handle.objects[key] for key in sorted(handle.writes, key=lambda key: int(key.rsplit(".", 2)[-2]))) == b"".join(path.read_bytes() for path in local)

def test_mirror_keys_are_distinct_per_host_process_and_start(handle, monkeypatch):
    monkeypatch.setattr(os, "getpid", lambda: 1)
    keys = set()
    for host in ("pod-a", "pod-b"):
        monkeypatch.setattr("Library.Logging.Volume.find_host", lambda host=host: host)
        volume = MirrorAPI(lambda: handle, "Logs")
        volume._name_ = "Test.log"
        keys.add(volume.Key)
    assert len(keys) == 2 and all(".1." in key for key in keys)

def test_mirror_reports_an_outage_once_and_recovers(handle, tmp_path, diagnostics, eventually):
    volume = mirror(handle, tmp_path, interval=0.02)
    handle.failing = True
    log = LoggingAPI("Mirror")
    log.info(lambda: "Down")
    LoggingAPI.file._flush_()
    assert eventually(lambda: volume.Failing)
    time.sleep(0.2)
    handle.failing = False
    assert eventually(lambda: not volume.Failing, timeout=10.0)
    assert len(diagnostics.matching("File Upload: Failed")) == 1
    assert len(diagnostics.matching("File Upload: Recovered")) == 1

def test_mirror_writes_never_wait_on_the_store(handle, tmp_path):
    handle.delay = 3.0
    mirror(handle, tmp_path, interval=0.01, timeout=0.0)
    log = LoggingAPI("Mirror")
    start = time.perf_counter()
    for index in range(200): log.warning(lambda index=index: f"Warning {index}")
    assert time.perf_counter() - start < 1.5

def test_mirror_never_raises_while_the_store_is_down(handle, tmp_path, lines):
    handle.failing = True
    mirror(handle, tmp_path, interval=0.01)
    LoggingAPI.file.set_rotation(size=256, count=2)
    log = LoggingAPI("Mirror")
    for index in range(50): log.info(lambda index=index: f"Line {index}: {'x' * 40}")
    LoggingAPI.file.flush()
    assert lines()

def test_mirror_bounds_the_sealed_files_held_in_an_outage(handle, tmp_path):
    handle.failing = True
    volume = mirror(handle, tmp_path, pending=2)
    LoggingAPI.file.set_rotation(size=256, count=10)
    log = LoggingAPI("Mirror")
    for index in range(100): log.info(lambda index=index: f"Line {index}: {'x' * 40}")
    assert len(volume._sealed_) <= 2
    assert volume.Dropped > 0

def test_mirror_prune_removes_only_keys_past_the_horizon(handle, tmp_path):
    old = MirrorAPI._moment_(time.time() - 40 * 86400)
    recent = MirrorAPI._moment_(time.time() - 86400)
    for key in (f"Logs/App/Alpha.host.7.{old}.1.log", f"Logs/App/Beta.host.8.{old}.3.log", f"Logs/App/Gamma.host.9.{recent}.1.log", "Logs/App/notes.txt"):
        handle.objects[key] = b"x"
    LoggingAPI.file.set_retention(days=30)
    mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Opens The Sink")
    LoggingAPI.file.close()
    assert sorted(handle.removed) == [f"Logs/App/Alpha.host.7.{old}.1.log", f"Logs/App/Beta.host.8.{old}.3.log"]
    assert f"Logs/App/Gamma.host.9.{recent}.1.log" in handle.objects and "Logs/App/notes.txt" in handle.objects

def test_mirror_creates_the_prefix_once(handle, tmp_path, eventually):
    volume = mirror(handle, tmp_path)
    log = LoggingAPI("Mirror")
    for index in range(3):
        log.info(lambda index=index: f"Cycle {index}")
        LoggingAPI.file.flush()
        assert _uploaded_(handle, volume, eventually, f"Cycle {index}")
    assert handle.folders == ["Logs/App"]
    assert handle.exists_calls == 1

def test_mirror_fork_hook_starts_a_new_key(handle, tmp_path):
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Parent")
    before = volume.Key
    LoggingAPI.file._forked_()
    assert volume.Key != before
    assert volume._thread_ is None and volume.Uploads == 0

def test_mirror_fork_hook_drops_the_connection(handle, tmp_path, counted, eventually):
    volume = mirror(handle, tmp_path, connect=counted)
    log = LoggingAPI("Mirror")
    log.info(lambda: "Parent Record")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Parent Record")
    LoggingAPI.file._suspend_()
    LoggingAPI.file._resume_()
    LoggingAPI.file._forked_()
    assert volume.Connected is False
    log.info(lambda: "Child Record")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Child Record")
    assert len(counted.calls) == 2
    assert "Parent Record" not in handle.text(volume.Key)