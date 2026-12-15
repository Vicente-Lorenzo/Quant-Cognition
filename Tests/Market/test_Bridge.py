"""Tests of the composition of two conversion legs into one tape of rates."""
import pytest

from Library.Database.Dataframe import np
from Library.Market.Tape import TapeAPI

def _tape_(stamps, asks, bids):
    """Builds a tape of security 1 from stamps, asks and bids, with zero volumes.

    Args:
        stamps: The tick stamps.
        asks: The asks.
        bids: The bids.
    """
    return TapeAPI(Security=1, Stamps=np.array(stamps, dtype=np.int64), Asks=np.array(asks), Bids=np.array(bids), Volumes=np.zeros(len(stamps)))

def test_a_bridged_rate_multiplies_its_legs_at_every_stamp_either_leg_moves():
    """A bridged tape multiplies the rates of its legs at every stamp where either leg quotes, from the first stamp where both do."""
    usdjpy = _tape_([10, 30], [150.02, 151.02], [150.00, 151.00])
    usdchf = _tape_([20, 40], [0.9002, 0.9102], [0.9000, 0.9100])
    bridged = TapeAPI.compose((usdjpy, True), (usdchf, False))
    assert bridged.Stamps.tolist() == [20, 30, 40]
    assert bridged.Asks.tolist() == pytest.approx([0.9002 / 150.00, 0.9002 / 151.00, 0.9102 / 151.00])
    assert bridged.Bids.tolist() == pytest.approx([0.9000 / 150.02, 0.9000 / 151.02, 0.9100 / 151.02])

def test_a_bridged_rate_reads_like_a_direct_pair():
    """A bridged tape reads through `rates` like a direct pair and is `NaN` before both legs quote."""
    usdjpy = _tape_([10, 30], [150.02, 151.02], [150.00, 151.00])
    usdchf = _tape_([5, 40], [0.9002, 0.9102], [0.9000, 0.9100])
    asks, bids = TapeAPI.rates(np.array([12, 35, 45], dtype=np.int64), (TapeAPI.compose((usdjpy, True), (usdchf, False)), False))
    assert bids.tolist() == pytest.approx([0.9000 / 150.02, 0.9000 / 151.02, 0.9100 / 151.02])
    assert np.isnan(TapeAPI.rates(np.array([7], dtype=np.int64), (TapeAPI.compose((usdjpy, True), (usdchf, False)), False))[0][0])