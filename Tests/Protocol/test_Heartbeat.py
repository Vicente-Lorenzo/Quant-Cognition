import time
import uuid

import pytest

from Library.Protocol.Transport import TransportAPI, PeerExit
from Library.Utility.Runtime import is_windows

# The transport runs on Windows named shared memory and events, the cTrader bridge's only platform
pytestmark = pytest.mark.skipif(not is_windows(), reason="The transport needs Windows named shared memory and events")

@pytest.fixture
def pair():
    iid = uuid.uuid4().hex
    python, peer = TransportAPI(iid=iid, create=True, timeout=1.0), TransportAPI(iid=iid, create=False)
    yield python, peer
    peer.close()
    python.close()

def _stamp_(transport: TransportAPI, age: float) -> None:
    TransportAPI._BEAT_.pack_into(transport._beat_buf_, 0, TransportAPI._kernel_().GetTickCount64() - int(age * 1000))

def test_a_beat_lands_in_the_slot_the_other_side_reads(pair):
    python, peer = pair
    python.beat()
    assert TransportAPI._BEAT_.unpack_from(peer._beat_buf_, TransportAPI._BEAT_.size)[0] > 0
    _stamp_(peer, 5.0)
    assert 4.5 < python.silence() < 6.0

def test_a_peer_that_never_beat_is_not_silent(pair):
    python, _ = pair
    assert python.silence() == 0.0
    with pytest.raises(TimeoutError):
        python.receive(timeout=1.2)

def test_a_silent_peer_ends_the_wait_as_a_peer_exit(pair):
    python, peer = pair
    _stamp_(peer, 10.0)
    started = time.monotonic()
    with pytest.raises(PeerExit, match=r"Peer silent for 1\d+s"):
        python.receive(timeout=5.0)
    assert time.monotonic() - started < 2.0

def test_a_beating_peer_is_waited_for(pair):
    python, peer = pair
    _stamp_(peer, 0.0)
    with pytest.raises(TimeoutError):
        python.receive(timeout=0.8)

def test_without_a_timeout_silence_is_ignored():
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
    transport = TransportAPI(iid=uuid.uuid4().hex, create=False)
    try: assert not transport.bound()
    finally: transport.close()
