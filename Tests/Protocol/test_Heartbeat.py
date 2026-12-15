"""Tests of the transport heartbeat: each side's beat, the silence of a peer and the timeouts it triggers (Windows only)."""
import time
import uuid

import pytest

from Library.Protocol.Transport import TransportAPI, PeerExit
from Library.Utility.Runtime import is_windows

# The transport runs on Windows named shared memory and events, the cTrader bridge's only platform
pytestmark = pytest.mark.skipif(not is_windows(), reason="The transport needs Windows named shared memory and events")

@pytest.fixture
def pair():
    """Creates a transport and its peer on one fresh instance id, and closes both afterwards.

    Yields:
        The Python transport (with a one-second silence timeout) and the peer.
    """
    iid = uuid.uuid4().hex
    python, peer = TransportAPI(iid=iid, create=True, timeout=1.0), TransportAPI(iid=iid, create=False)
    yield python, peer
    peer.close()
    python.close()

def _stamp_(transport: TransportAPI, age: float) -> None:
    """Writes a beat into the transport's own beat slot, as if the transport had beaten some seconds ago.

    Args:
        transport: The transport whose buffer is written.
        age: The seconds since the beat.
    """
    TransportAPI._BEAT_.pack_into(transport._beat_buf_, 0, TransportAPI._kernel_().GetTickCount64() - int(age * 1000))

def test_a_beat_lands_in_the_slot_the_other_side_reads(pair):
    """A beat is written to the slot the other side reads its silence from."""
    python, peer = pair
    python.beat()
    assert TransportAPI._BEAT_.unpack_from(peer._beat_buf_, TransportAPI._BEAT_.size)[0] > 0
    _stamp_(peer, 5.0)
    assert 4.5 < python.silence() < 6.0

def test_a_peer_that_never_beat_is_not_silent(pair):
    """A peer that never beat has no silence, and a wait on it ends by its own timeout."""
    python, _ = pair
    assert python.silence() == 0.0
    with pytest.raises(TimeoutError):
        python.receive(timeout=1.2)

def test_a_silent_peer_ends_the_wait_as_a_peer_exit(pair):
    """A peer silent past the timeout ends a wait with `PeerExit` before the wait's own deadline."""
    python, peer = pair
    _stamp_(peer, 10.0)
    started = time.monotonic()
    with pytest.raises(PeerExit, match=r"Peer silent for 1\d+s"):
        python.receive(timeout=5.0)
    assert time.monotonic() - started < 2.0

def test_a_beating_peer_is_waited_for(pair):
    """A peer that keeps beating is waited for until the wait's own deadline."""
    python, peer = pair
    _stamp_(peer, 0.0)
    with pytest.raises(TimeoutError):
        python.receive(timeout=0.8)

def test_without_a_timeout_silence_is_ignored():
    """Without a silence timeout a silent peer is waited for until the wait's own deadline."""
    iid = uuid.uuid4().hex
    python, peer = TransportAPI(iid=iid, create=True), TransportAPI(iid=iid, create=False)
    try:
        _stamp_(peer, 60.0)
        with pytest.raises(TimeoutError):
            python.receive(timeout=1.2)
    finally:
        peer.close()
        python.close()

def test_an_unbound_channel_is_known_before_any_wait():
    """A transport whose events nobody created reports itself unbound."""
    transport = TransportAPI(iid=uuid.uuid4().hex, create=False)
    try: assert not transport.bound()
    finally: transport.close()
