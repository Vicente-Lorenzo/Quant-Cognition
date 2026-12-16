"""Tests of `ActionAPI`: decoding an agent output into a signed target volume."""
from types import SimpleNamespace

from Library.Book.Sizing import SizingMode
from Library.Strategy.Model.Action import ActionAPI

def _update_(close=1.15, balance=10000.0):
    """Builds a minimal bar update stub with a contract, an account balance and a closing price.

    Args:
        close: The closing bid price, also used as the base conversion rate.
        balance: The account balance.

    Returns:
        A namespace shaped like the bar update that `ActionAPI` reads.
    """
    contract = SimpleNamespace(VolumeStep=1000.0, VolumeMin=1000.0, VolumeMax=100000.0)
    book = SimpleNamespace(Account=SimpleNamespace(Balance=balance), Security=SimpleNamespace(Contract=contract))
    bar = SimpleNamespace(ClosePoint=SimpleNamespace(Bid=SimpleNamespace(Price=close), BidTick=SimpleNamespace(BidBaseConversion=SimpleNamespace(Price=close), BidQuoteConversion=SimpleNamespace(Price=1.0))))
    return SimpleNamespace(Bar=bar, Book=book)

def test_volume_mode_caps_at_fixed_units():
    """In volume mode the maximum is the fixed number of units."""
    action = ActionAPI(mode=SizingMode.Volume, maximum=5000.0, deadzone=0.0)
    assert action.maximum_volume(_update_()) == 5000.0

def test_balance_mode_uses_percent_of_balance():
    """In balance mode the maximum is a percent of the balance converted at the close price and floored to the volume step."""
    action = ActionAPI(mode=SizingMode.Balance, maximum=50.0, deadzone=0.0)
    assert action.maximum_volume(_update_(close=1.15, balance=10000.0)) == 4000.0

def test_balance_full_exposure_uses_whole_balance():
    """A full-exposure maximum at a unit price equals the whole balance."""
    action = ActionAPI(mode=SizingMode.Balance, maximum=100.0, deadzone=0.0)
    assert action.maximum_volume(_update_(close=1.0, balance=10000.0)) == 10000.0

def test_balance_zero_without_balance_or_price():
    """A balance-mode maximum is zero when the balance is zero."""
    assert ActionAPI(mode=SizingMode.Balance, maximum=100.0, deadzone=0.0).maximum_volume(_update_(balance=0.0)) == 0.0

def test_target_signs_and_scales_by_action():
    """The target takes the sign of the action and scales the maximum by its magnitude."""
    action = ActionAPI(mode=SizingMode.Volume, maximum=10000.0, deadzone=0.0)
    assert action.target(0.5, _update_()) == 5000.0
    assert action.target(-0.5, _update_()) == -5000.0

def test_target_deadzone_returns_flat():
    """An action inside the deadzone gives a flat target and one outside it does not."""
    action = ActionAPI(mode=SizingMode.Volume, maximum=10000.0, deadzone=0.3)
    assert action.target(0.2, _update_()) == 0.0
    assert action.target(0.5, _update_()) == 5000.0

def test_target_below_minimum_volume_is_flat():
    """A target below the contract's minimum volume is flat."""
    action = ActionAPI(mode=SizingMode.Volume, maximum=10000.0, deadzone=0.0)
    assert action.target(0.05, _update_()) == 0.0