"""Tests for `Library.Utility.Memory`: byte-size formatting, `BlockAPI` and the resource tracker, and `ParcelAPI`, which hands a value to another process through shared memory."""
import pytest

from concurrent.futures import ProcessPoolExecutor
from multiprocessing.shared_memory import SharedMemory

import Library.Utility.Memory as memory
from Library.Utility.Memory import BlockAPI, ParcelAPI, memory_to_string

def _shared_() -> bool:
    """Tells whether this process may create a shared memory block; sandboxes and some containers refuse it."""
    try: block = SharedMemory(create=True, size=1)
    except OSError: return False
    block.close()
    block.unlink()
    return True

shared = pytest.mark.skipif(not _shared_(), reason="Shared memory blocks are refused here")

def _received_(handle: tuple) -> int:
    """Runs in a worker process: attaches to the parcel and returns the length of its `Rows`."""
    return len(ParcelAPI.attach(handle)["Rows"])

def test_memory_to_string_keeps_bytes_whole():
    """Sizes under 1 kB print as whole bytes."""
    assert memory_to_string(0) == "0 B"
    assert memory_to_string(512) == "512 B"
    assert memory_to_string(1023) == "1023 B"

def test_memory_to_string_scales_by_1024_with_one_decimal():
    """Larger sizes scale by 1024 per unit and print one decimal."""
    assert memory_to_string(1024) == "1.0 kB"
    assert memory_to_string(1536) == "1.5 kB"
    assert memory_to_string(1572864) == "1.5 MB"
    assert memory_to_string(3 * 1024 ** 3) == "3.0 GB"

def test_memory_to_string_treats_missing_as_zero():
    """None prints as zero bytes."""
    assert memory_to_string(None) == "0 B"

def test_memory_to_string_caps_at_the_largest_unit():
    """Sizes beyond the largest unit stay in PB rather than running off the unit list."""
    assert memory_to_string(4096 * 1024 ** 5) == "4096.0 PB"

@shared
def test_a_parcel_hands_the_same_value_back():
    """Attaching to a parcel's handle returns a value equal to the one stored."""
    value = {"Name": "EURUSD", "Rows": list(range(1000)), "Empty": None}
    parcel = ParcelAPI(value)
    try: assert ParcelAPI.attach(parcel.handle()) == value
    finally: parcel.close()

@shared
def test_a_worker_process_receives_a_parcel_larger_than_the_spawn_pipe():
    """A worker process reads a 2 MB value whole, while only the small handle travels through the process pipe."""
    parcel = ParcelAPI({"Rows": b"x" * 2_000_000})
    try:
        with ProcessPoolExecutor(max_workers=1) as pool: assert pool.submit(_received_, parcel.handle()).result(timeout=120) == 2_000_000
    finally: parcel.close()

@shared
def test_a_closed_parcel_is_gone():
    """After `close`, the shared memory is released and attaching to the old handle fails."""
    parcel = ParcelAPI([1, 2, 3])
    handle = parcel.handle()
    parcel.close()
    with pytest.raises(FileNotFoundError): ParcelAPI.attach(handle)

@shared
def test_an_attachment_leaves_the_creators_registration_in_place(monkeypatch):
    """On POSIX an attaching process shares its creator's resource tracker, so attaching and closing must never drop the creator's registration.

    The tracker is replaced by a set and POSIX is simulated, so the test runs on every platform; the creator's
    registration is added by hand, since only a POSIX creator makes one itself.
    """
    from multiprocessing import resource_tracker
    registry = set()
    monkeypatch.setattr(resource_tracker, "register", lambda name, rtype: registry.add(name))
    monkeypatch.setattr(resource_tracker, "unregister", lambda name, rtype: registry.discard(name))
    creator = BlockAPI(create=True, size=16)
    try:
        registry.add(creator._name)
        monkeypatch.setattr(memory.os, "name", "posix")
        attached = BlockAPI(name=creator.name)
        attached.close()
        assert registry == {creator._name}
    finally:
        # Removed while the stand-in tracker is still in place, so the real one is never told of a block it never saw
        creator.close()
        creator.unlink()