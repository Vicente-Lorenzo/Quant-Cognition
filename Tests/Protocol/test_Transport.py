"""Tests of the transport's mailboxes and its closed and dead-peer behavior (Windows only)."""
import struct
import threading
from unittest.mock import MagicMock

import pytest

from Library.Protocol.Transport import TransportAPI
from Library.Utility.Runtime import is_windows

# The transport runs on Windows named shared memory and events, the cTrader bridge's only platform
pytestmark = pytest.mark.skipif(not is_windows(), reason="The transport needs Windows named shared memory and events")

@pytest.fixture
def buffers():
    """Creates the update and action mailboxes and closes them afterwards.

    Yields:
        The update and action buffers.
    """
    import mmap
    update = mmap.mmap(-1, TransportAPI._BUF_SIZE_, "test_transport_update")
    action = mmap.mmap(-1, TransportAPI._BUF_SIZE_, "test_transport_action")
    yield update, action
    update.close()
    action.close()

def test_write_read_round_trip(buffers):
    """A message written to a mailbox reads back unchanged."""
    update, _ = buffers
    payload = b"\x01\x02\x03\x04\x05"
    TransportAPI._write_(update, payload)
    result = TransportAPI._read_(update)
    assert result == payload

def test_write_read_empty(buffers):
    """An empty message reads back empty."""
    update, _ = buffers
    TransportAPI._write_(update, b"")
    result = TransportAPI._read_(update)
    assert result == b""

def test_write_max_capacity(buffers):
    """A message that fills the mailbox exactly fits."""
    update, _ = buffers
    max_payload = b"\xFF" * (TransportAPI._BUF_SIZE_ - 4)
    TransportAPI._write_(update, max_payload)
    result = TransportAPI._read_(update)
    assert result == max_payload

def test_write_overflow_raises(buffers):
    """A message one byte too large for the mailbox raises `ValueError`."""
    update, _ = buffers
    oversized = b"\xFF" * (TransportAPI._BUF_SIZE_ - 3)
    with pytest.raises(ValueError, match="Message too large"):
        TransportAPI._write_(update, oversized)

def test_write_uses_little_endian_length(buffers):
    """The length prefix is a little-endian 32-bit integer."""
    update, _ = buffers
    payload = b"\xAA" * 300
    TransportAPI._write_(update, payload)
    update.seek(0)
    raw_len = update.read(4)
    assert struct.unpack("<I", raw_len)[0] == 300

def test_length_struct_is_little_endian_unsigned():
    """The length prefix format is little-endian unsigned 32-bit."""
    assert TransportAPI._LENGTH_.format == b'<I' or TransportAPI._LENGTH_.format == '<I'
    assert TransportAPI._LENGTH_.size == 4

def test_class_constants():
    """The buffer size, poll period and Windows constants have their documented values."""
    assert TransportAPI._BUF_SIZE_ == 4096
    assert TransportAPI._POLL_MS_ == 500
    assert TransportAPI._INFINITE_ == 0xFFFFFFFF
    assert TransportAPI._SYNCHRONIZE_ == 0x00100000
    assert TransportAPI._WAIT_TIMEOUT_ == 0x00000102

def test_send_raises_when_closed():
    """Sending on a closed transport exits."""
    transport = MagicMock(spec=TransportAPI)
    transport._closed_ = True
    transport.send = TransportAPI.send.__get__(transport, TransportAPI)
    with pytest.raises(SystemExit, match="Transport closed"):
        transport.send(b"\x01")

def test_receive_raises_when_closed():
    """Receiving on a closed transport exits."""
    transport = MagicMock(spec=TransportAPI)
    transport._closed_ = True
    transport.receive = TransportAPI.receive.__get__(transport, TransportAPI)
    with pytest.raises(SystemExit, match="Transport closed"):
        transport.receive()

def test_wait_raises_on_peer_dead():
    """A wait ends with an exit once the peer's process is known dead."""
    transport = MagicMock(spec=TransportAPI)
    transport._closed_ = False
    transport._peer_dead_ = threading.Event()
    transport._peer_dead_.set()
    transport._wait_ = TransportAPI._wait_.__get__(transport, TransportAPI)
    with pytest.raises(SystemExit, match="Peer process exited"):
        transport._wait_(MagicMock())

def test_close_idempotent():
    """Closing a closed transport does nothing."""
    transport = MagicMock(spec=TransportAPI)
    transport._closed_ = True
    transport.close = TransportAPI.close.__get__(transport, TransportAPI)
    transport.close()