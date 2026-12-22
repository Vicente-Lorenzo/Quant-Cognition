"""Tests for the file sink's destinations: `VolumeAPI`, the local file, and `MirrorAPI`, the local file plus an uploaded copy.

The `handle` fixture is an in-memory store. Mirrors made by `mirror` upload every 30 seconds unless a test says otherwise,
so an upload within a test comes from the flush, rotation or stop under test and not from the timer.
"""
import os
import re
import time
import threading
from pathlib import Path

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
        """Records the calling thread's name and returns the store."""
        calls.append(threading.current_thread().name)
        return handle
    connect.calls = calls
    return connect

def _uploaded_(handle, volume, eventually, needle: str) -> bool:
    """
    Waits until the store holds the needle under the volume's current key.

    Args:
        handle: The store.
        volume: The mirror whose key is read.
        eventually: The polling fixture, which bounds the wait.
        needle: The text expected in the uploaded object.

    Returns:
        Whether the text arrived in time.
    """
    return eventually(lambda: volume.Key in handle.objects and needle in handle.text(volume.Key))

def test_local_defaults_to_the_temporary_tier():
    """A volume without a folder writes to the temporary tier and shares nothing off the host."""
    volume = VolumeAPI()
    assert volume.Directory == VolumeAPI.folder()
    assert volume.Temporary is True
    assert volume.Shared is False

def test_local_writes_appends_and_reports_the_size(tmp_path):
    """Reopening a file reports the size already there and appends to it."""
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
    """A folder that cannot be created moves the log to the temporary tier, reported once however often it reopens."""
    # A regular file where a parent folder should be: no platform can create a folder under it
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
    """With neither the folder nor the temporary tier writable, `start` raises."""
    # Both the folder and the fallback sit under a regular file, so neither can be created
    blocker = tmp_path / "file.txt"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(VolumeAPI, "folder", classmethod(lambda cls: blocker / "Fallback"))
    with pytest.raises(OSError):
        VolumeAPI(blocker / "Logs").start("Test.log")

def test_local_prune_spares_the_open_file(tmp_path):
    """Pruning deletes old backups but never the open file, however old it looks."""
    volume = VolumeAPI(tmp_path)
    (tmp_path / "Test.log").write_text("old\n", encoding="utf-8")
    backup = tmp_path / "Test.log.1"
    backup.write_text("older\n", encoding="utf-8")
    # Age is read from the modification time, so both files are backdated past the 30-day horizon
    ancient = time.time() - 40 * 86400
    os.utime(tmp_path / "Test.log", (ancient, ancient))
    os.utime(backup, (ancient, ancient))
    volume.start("Test.log")
    volume.prune(30)
    volume.stop()
    assert (tmp_path / "Test.log").exists()
    assert not backup.exists()

def test_local_upload_and_fork_hooks_do_nothing(tmp_path):
    """On a local volume `upload` and `forked` leave the file as it is."""
    volume = VolumeAPI(tmp_path)
    volume.start("Test.log")
    volume.write("kept\n")
    volume.upload()
    volume.forked()
    volume.stop()
    assert (tmp_path / "Test.log").read_text(encoding="utf-8") == "kept\n"

def test_a_custom_destination_subclasses_the_local_volume(tmp_path, lines):
    """A subclass that overrides `write` changes what reaches the file."""
    class TaggedVolumeAPI(VolumeAPI):
        """A local volume that marks every line."""

        def write(self, text):
            """Writes the text behind a fixed mark."""
            super().write(f"[Tagged] {text}")
    LoggingAPI.file.set_volume(TaggedVolumeAPI(tmp_path))
    LoggingAPI.file.set_level(VerboseLevel.Debug)
    LoggingAPI("Custom").info(lambda: "Custom Volume: Written")
    assert any(line.startswith("[Tagged] ") and "Custom Volume: Written" in line for line in lines())

def test_mirror_writes_the_local_file_first(handle, tmp_path, lines):
    """A mirrored record is in the local file whatever the store does."""
    mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Local First")
    assert any("Local First" in line for line in lines())
    assert (tmp_path / LoggingAPI.file.Filename).exists()

def test_mirror_is_a_local_volume_shared_under_its_prefix(handle):
    """A mirror is a local volume that reports itself shared, strips slashes around its prefix and has its documented defaults."""
    volume = MirrorAPI(lambda: handle, "/Logs/App/")
    assert isinstance(volume, VolumeAPI)
    assert volume.Shared is True
    assert volume.Prefix == "Logs/App" == volume.Location
    assert (volume.Interval, volume.Timeout) == (60.0, 10.0)

def test_mirror_connects_lazily_once_from_the_upload_thread(handle, tmp_path, counted, eventually):
    """The store is connected at the first upload, on the upload thread, and that connection is kept after the sink closes."""
    # With a retention, opening the file wakes the thread to prune the store, which connects before any upload
    LoggingAPI.file.set_retention(days=0)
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
    """A failed call drops the connection, and the next upload connects again and sends what was logged meanwhile."""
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
    """A store that cannot be reached is reported once over several attempts, and the local log keeps working."""
    def connect():
        """Raises in place of connecting."""
        raise ConnectionError("No route to store")
    volume = mirror(None, tmp_path, connect=connect, interval=0.02)
    LoggingAPI("Mirror").info(lambda: "Stays Local")
    LoggingAPI.file.flush()
    assert eventually(lambda: volume.Failing)
    # Time for further attempts, which must stay silent
    time.sleep(0.2)
    assert len(diagnostics.matching("File Upload: Failed")) == 1
    assert LoggingAPI.file.Failed is False
    assert any("Stays Local" in line for line in lines())
    assert volume.Uploads == 0

def test_mirror_uploads_periodically(handle, tmp_path, eventually):
    """The timer alone uploads the file, under a key naming the host, process, start time and index."""
    volume = mirror(handle, tmp_path, interval=0.05)
    LoggingAPI("Mirror").info(lambda: "Periodic")
    # The private flush only empties the buffer to the disk; the public one would also request an upload
    LoggingAPI.file._flush_()
    assert _uploaded_(handle, volume, eventually, "Periodic")
    assert re.fullmatch(rf"Logs/App/Test\.{re.escape(find_host())}\.{os.getpid()}\.\d{{8}}T\d{{6}}\.\d+\.log", volume.Key)
    assert LoggingAPI.file.Location == volume.Key

def test_mirror_uploads_only_when_the_file_changed(handle, tmp_path, eventually):
    """Later cycles do not send an unchanged file again."""
    volume = mirror(handle, tmp_path, interval=0.02)
    LoggingAPI("Mirror").info(lambda: "Once")
    LoggingAPI.file._flush_()
    assert _uploaded_(handle, volume, eventually, "Once")
    # Several more cycles at this interval, none of which may write
    time.sleep(0.2)
    assert handle.writes[volume.Key] == 1

def test_mirror_never_reads_an_unchanged_file(handle, tmp_path, eventually, monkeypatch):
    """Once the current part is sent, cycles compare its size and never read the file again until it grows."""
    volume = mirror(handle, tmp_path, interval=0.02)
    LoggingAPI("Mirror").info(lambda: "Once")
    LoggingAPI.file._flush_()
    assert _uploaded_(handle, volume, eventually, "Once")
    reads, original = [], Path.open
    def counting(self, mode="r", *args, **kwargs):
        """Counts the binary reads of the log file, then opens as usual."""
        if self == volume.Path and "r" in mode and "b" in mode: reads.append(mode)
        return original(self, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", counting)
    # Several cycles at this interval, none of which may open the unchanged file
    time.sleep(0.2)
    assert reads == []

def test_mirror_flush_requests_an_upload(handle, tmp_path, eventually):
    """`flush` uploads at once instead of waiting for the timer."""
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Flushed")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Flushed")

def test_mirror_uploads_this_run_only(handle, tmp_path, eventually):
    """Lines a previous run left in the local file are not uploaded."""
    (tmp_path / "Test.log").write_text("Previous Run\n", encoding="utf-8")
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "This Run")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "This Run")
    assert "Previous Run" not in handle.text(volume.Key)

def test_mirror_final_upload_at_stop(handle, tmp_path):
    """Closing the sink uploads everything not sent yet, in one write."""
    volume = mirror(handle, tmp_path)
    log = LoggingAPI("Mirror")
    for index in range(20): log.info(lambda index=index: f"Record {index}")
    key = volume.Key
    LoggingAPI.file.close()
    assert handle.writes == {key: 1}
    assert handle.text(key).count("Record ") == 20

def test_mirror_stop_is_bounded_by_the_timeout(handle, tmp_path, diagnostics):
    """Closing never waits for a slow store longer than the timeout, and reports giving up."""
    # Every call to the store takes far longer than the timeout
    handle.delay = 2.0
    mirror(handle, tmp_path, timeout=0.2)
    LoggingAPI("Mirror").info(lambda: "Slow Store")
    start = time.perf_counter()
    LoggingAPI.file.close()
    assert time.perf_counter() - start < 1.5
    assert diagnostics.matching("File Upload: Failed · Timeout · 0.2s")

def test_mirror_rotation_uploads_each_sealed_file_once(handle, tmp_path):
    """Each rotated file is uploaded once under its own key, and the objects in order equal the local files in order."""
    volume = mirror(handle, tmp_path, pending=50)
    LoggingAPI.file.set_rotation(size=512, count=50)
    log = LoggingAPI("Mirror")
    for index in range(60): log.info(lambda index=index: f"Rotation Line {index}: {'x' * 40}")
    LoggingAPI.file.close()
    assert len(handle.writes) > 1
    # A key may be sent while it grows, but its final content is written exactly once, and last
    assert all(handle.payloads[key].count(handle.objects[key]) == 1 and handle.payloads[key][-1] == handle.objects[key] for key in handle.writes)
    # The index is the part of the key before the extension; it grows at every rotation
    indexes = [int(key.rsplit(".", 2)[-2]) for key in handle.writes]
    assert len(set(indexes)) == len(indexes)
    # Oldest first: the highest backup number down to the live file, which has none
    local = sorted(tmp_path.glob("Test.log*"), key=lambda path: -int(path.suffix[1:]) if path.suffix[1:].isdigit() else 0)
    assert b"".join(handle.objects[key] for key in sorted(handle.writes, key=lambda key: int(key.rsplit(".", 2)[-2]))) == b"".join(path.read_bytes() for path in local)

def test_mirror_rotation_wakes_the_upload_thread(handle, tmp_path, eventually):
    """A rotation sends the sealed file at once, without a flush and long before the timer."""
    volume = mirror(handle, tmp_path, interval=30.0)
    LoggingAPI.file.set_rotation(size=10, count=3)
    log = LoggingAPI("Mirror")
    log.info(lambda: "Sealed Record")
    sealed = volume.Key
    log.info(lambda: "Next Record")
    assert eventually(lambda: sealed in handle.objects and "Sealed Record" in handle.text(sealed))

def test_mirror_rotation_never_resends_a_part_already_sent(handle, tmp_path, eventually):
    """A sealed part the current-file upload already sent whole is not queued, so its key is written once."""
    volume = mirror(handle, tmp_path, interval=30.0)
    LoggingAPI.file.set_rotation(size=10, count=3)
    log = LoggingAPI("Mirror")
    log.info(lambda: "First Record")
    LoggingAPI.file.flush()
    first = volume.Key
    assert _uploaded_(handle, volume, eventually, "First Record")
    log.info(lambda: "Second Record")
    LoggingAPI.file.close()
    assert handle.writes[first] == 1
    assert "Second Record" in handle.text(volume.Key)

def test_mirror_keys_are_distinct_per_host_process_and_start(handle, monkeypatch):
    """Changing only the host, only the process id or only the start time gives a new key: none of the three may be dropped."""
    # A baseline, then one variant per component, each differing from the baseline in that component alone
    starts = {"early": 1767225600.0, "late": 1767225601.0}
    keys = set()
    for host, pid, start in (("pod-a", 1, "early"), ("pod-b", 1, "early"), ("pod-a", 2, "early"), ("pod-a", 1, "late")):
        monkeypatch.setattr("Library.Logging.Volume.find_host", lambda host=host: host)
        monkeypatch.setattr(os, "getpid", lambda pid=pid: pid)
        monkeypatch.setattr("Library.Logging.Volume.time", lambda start=start: starts[start])
        volume = MirrorAPI(lambda: handle, "Logs")
        volume._name_ = "Test.log"
        assert f".{host}.{pid}.{volume._moment_(starts[start])}." in volume.Key
        keys.add(volume.Key)
    assert len(keys) == 4

def test_mirror_reports_an_outage_once_and_recovers(handle, tmp_path, diagnostics, eventually):
    """A store that fails for a while is reported once, and its recovery once."""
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
    """Logging stays fast while the store is slow."""
    handle.delay = 3.0
    mirror(handle, tmp_path, interval=0.01, timeout=0.0)
    log = LoggingAPI("Mirror")
    start = time.perf_counter()
    for index in range(200): log.warning(lambda index=index: f"Warning {index}")
    assert time.perf_counter() - start < 1.5

def test_mirror_never_raises_while_the_store_is_down(handle, tmp_path, lines):
    """Logging, rotating and flushing never raise while the store is down."""
    handle.failing = True
    mirror(handle, tmp_path, interval=0.01)
    LoggingAPI.file.set_rotation(size=256, count=2)
    log = LoggingAPI("Mirror")
    for index in range(50): log.info(lambda index=index: f"Line {index}: {'x' * 40}")
    LoggingAPI.file.flush()
    assert lines()

def test_mirror_bounds_the_sealed_files_held_in_an_outage(handle, tmp_path):
    """During an outage only the newest rotated files are held for upload, and the rest are counted as dropped."""
    handle.failing = True
    volume = mirror(handle, tmp_path, pending=2)
    LoggingAPI.file.set_rotation(size=256, count=10)
    log = LoggingAPI("Mirror")
    for index in range(100): log.info(lambda index=index: f"Line {index}: {'x' * 40}")
    assert len(volume._sealed_) <= 2
    assert volume.Dropped > 0

def test_mirror_prune_removes_only_keys_past_the_horizon(handle, tmp_path):
    """Retention deletes old log objects of any program and keeps recent ones and foreign files."""
    # Keys carry their start time, which is what the horizon is compared with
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

def test_mirror_prune_wakes_the_upload_thread(handle, tmp_path, eventually):
    """Retention runs on the store as soon as the sink opens, not at the first timer tick."""
    old = MirrorAPI._moment_(time.time() - 40 * 86400)
    handle.objects[f"Logs/App/Alpha.host.7.{old}.1.log"] = b"x"
    LoggingAPI.file.set_retention(days=30)
    mirror(handle, tmp_path, interval=30.0)
    LoggingAPI("Mirror").info(lambda: "Opens The Sink")
    assert eventually(lambda: handle.removed == [f"Logs/App/Alpha.host.7.{old}.1.log"])

def test_mirror_creates_the_prefix_once(handle, tmp_path, eventually):
    """The folder in the store is checked and created once per connection, not at every upload."""
    volume = mirror(handle, tmp_path)
    log = LoggingAPI("Mirror")
    for index in range(3):
        log.info(lambda index=index: f"Cycle {index}")
        LoggingAPI.file.flush()
        assert _uploaded_(handle, volume, eventually, f"Cycle {index}")
    assert handle.folders == ["Logs/App"]
    assert handle.exists_calls == 1

def test_mirror_fork_hook_starts_a_new_key(handle, tmp_path):
    """After the fork hook the volume has a new key, no upload thread and a zeroed counter."""
    volume = mirror(handle, tmp_path)
    LoggingAPI("Mirror").info(lambda: "Parent")
    before = volume.Key
    LoggingAPI.file._forked_()
    assert volume.Key != before
    assert volume._thread_ is None and volume.Uploads == 0

def test_mirror_fork_hook_drops_the_connection(handle, tmp_path, counted, eventually):
    """After the fork hook the next upload connects again and holds only records logged since."""
    volume = mirror(handle, tmp_path, connect=counted)
    log = LoggingAPI("Mirror")
    log.info(lambda: "Parent Record")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Parent Record")
    # The sequence a real fork runs, without forking, so it is also tested where the platform cannot fork
    LoggingAPI.file._suspend_()
    LoggingAPI.file._resume_()
    LoggingAPI.file._forked_()
    assert volume.Connected is False
    log.info(lambda: "Child Record")
    LoggingAPI.file.flush()
    assert _uploaded_(handle, volume, eventually, "Child Record")
    assert len(counted.calls) == 2
    assert "Parent Record" not in handle.text(volume.Key)

def test_mirror_paced_flush_restarts_the_upload_thread_after_the_fork_hook(handle, tmp_path, eventually):
    """After the fork hook the first paced flush starts a new upload thread, so a child uploads without an explicit flush."""
    volume = mirror(handle, tmp_path, interval=0.02)
    log = LoggingAPI("Mirror")
    log.info(lambda: "Parent")
    LoggingAPI.file._forked_()
    assert volume._thread_ is None
    # A Warning always paces a flush, which is the only flush a forked worker is sure to run
    log.warning(lambda: "Child Paced")
    assert volume._thread_ is not None and volume._thread_.is_alive()
    assert _uploaded_(handle, volume, eventually, "Child Paced")