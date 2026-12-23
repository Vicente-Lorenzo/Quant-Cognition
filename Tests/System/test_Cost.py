"""Tests for the costs of a backtest: every type of spread, commission, swap and slippage."""
import pickle

import pytest

from Library.Database.Dataframe import np
from Library.System.Cost import CommissionAPI, SlippageAPI, SpreadAPI, SwapAPI
from Library.Universe.Contract import CommissionMode, CommissionType, ContractAPI, SlippageType, SpreadType, SwapMode, SwapType
from Library.Utility.Math import quantize
from Library.Utility.Typing import MISSING

def _terms_(**changes) -> ContractAPI:
    """Build EURUSD-like terms.

    Args:
        **changes: The terms that differ.
    """
    return ContractAPI(**{**dict(PointSize=0.00001, PipSize=0.0001, LotSize=100000, Commission=45.0, CommissionMode=CommissionMode.BaseAssetPerMillionVolume, SwapLong=-2.445, SwapShort=-0.105, SwapMode=SwapMode.Pips), **changes})

@pytest.mark.parametrize("kind, value, amount", [(SpreadType.Points, 2.0, 0.00002), (SpreadType.Percentage, 0.01, 0.00011), (SpreadType.Markup, 3.0, 0.00008), (SpreadType.Accurate, None, 0.00005), (SpreadType.Off, MISSING, 0.0)])
def test_a_spread_is_what_its_type_says(kind, value, amount):
    """Points, a percentage of the bid, the stored spread plus a markup, the stored one, and none; both bounds of the ask are that spread."""
    spread, terms = SpreadAPI(kind, value), _terms_()
    assert spread.amount(terms, 1.10005, 1.1, 0) == pytest.approx(amount)
    assert spread.bounds(terms, 1.10005, 1.1) == pytest.approx((1.1, 1.1 + amount, 1.1 + amount))

def test_a_random_spread_belongs_to_its_quote():
    """The seed and the moment alone decide the spread: evenly between nothing and the value, the same in any order, another for another seed and for each run without one."""
    spread, terms = SpreadAPI(SpreadType.Random, 3.0, 1), _terms_()
    drawn = lambda cost, stamps: {stamp: cost.amount(terms, 1.1, 1.1, stamp) / 0.00001 for stamp in stamps}
    values = drawn(spread, range(1_700_000_000_000, 1_700_000_002_000))
    assert values == drawn(SpreadAPI(SpreadType.Random, 3.0, 1), reversed(range(1_700_000_000_000, 1_700_000_002_000))) == drawn(spread, values)
    assert np.histogram(list(values.values()), bins=3, range=(0.0, 3.0))[0] == pytest.approx([667, 667, 667], abs=80) and len(set(values.values())) == 2_000
    assert drawn(SpreadAPI(SpreadType.Random, 3.0, 2), values) != values and drawn(SpreadAPI(SpreadType.Random, 3.0), values) != drawn(SpreadAPI(SpreadType.Random, 3.0), values)
    assert spread.bounds(terms, 1.1, 1.1) == pytest.approx((1.1, 1.1, 1.1 + 3.0 * 0.00001))

@pytest.mark.parametrize("kind", list(SpreadType))
def test_the_bounds_of_a_spread_hold_for_a_whole_tape(kind):
    """On arrays the bounds are those of each quote."""
    spread, terms, bids = SpreadAPI(kind, 2.0), _terms_(), np.array([1.1, 1.2, 1.3])
    asks = bids + np.array([0.00001, 0.0, 0.0005])
    assert np.array(spread.bounds(terms, asks, bids)).T == pytest.approx(np.array([spread.bounds(terms, float(ask), float(bid)) for ask, bid in zip(asks, bids)]))

@pytest.mark.parametrize("kind, value, volume, price, quote, amount", [
    (CommissionType.Points, 1.0, 10_000.0, 1.1, 1.0 / 1.1, -0.1 / 1.1), (CommissionType.Percentage, 1.0, 10_000.0, 1.1, 1.0 / 1.1, -100.0), (CommissionType.Amount, 5.0, 10_000.0, 1.1, 1.0 / 1.1, -5.0),
    (CommissionType.Units, 0.000035, 100_000.0, 1.1, 1.0 / 1.1, -3.5), (CommissionType.Units, 0.000035, 250_000.0, 150.0, 1.0 / 150.0, -8.75),
    (CommissionType.Lots, 3.5, 100_000.0, 1.1, 1.0 / 1.1, -3.5), (CommissionType.Lots, 3.5, 250_000.0, 150.0, 1.0 / 150.0, -8.75), (CommissionType.Off, 9.0, 10_000.0, 1.1, 1.0, 0.0)])
def test_a_commission_is_what_its_type_says(kind, value, volume, price, quote, amount):
    """Points on the volume, a percentage of its value, an amount per deal, per unit and per lot, the last two the same on every pair, and none."""
    assert CommissionAPI(kind, value).amount(_terms_(), volume, price, 1.0, quote) == pytest.approx(amount)

@pytest.mark.parametrize("mode, rate, volume, price, quote, amount", [
    (CommissionMode.BaseAssetPerMillionVolume, 45.0, 10_000.0, 1.1, 0.9, -0.45), (CommissionMode.BaseAssetPerOneLot, 45.0, 100_000.0, 1.1, 0.9, -45.0),
    (CommissionMode.PercentageOfVolume, 0.01, 10.0, 4000.0, 0.9, -3.6), (CommissionMode.QuoteAssetPerOneLot, 45.0, 200_000.0, 1.1, 0.9, -81.0)])
def test_an_accurate_commission_follows_the_mode_of_the_contract(mode, rate, volume, price, quote, amount):
    """The contract's rate is charged by its own mode, and never less than its minimum."""
    commission, terms = CommissionAPI(), _terms_(CommissionMode=mode, Commission=rate)
    assert commission.Accurate and commission.amount(terms, volume, price, 1.0, quote) == pytest.approx(amount)
    assert commission.amount(terms, volume, price, 1.0, quote, minimum=100.0) == -100.0
    assert commission.amount(_terms_(Commission=None), volume, price, 1.0, quote) == 0.0

def test_an_accurate_commission_is_rounded_half_up_per_deal():
    """0.315 becomes 0.32."""
    assert quantize(CommissionAPI().amount(_terms_(), 7_000.0, 1.1, 1.0, 1.0 / 1.1)) == pytest.approx(-0.32)

@pytest.mark.parametrize("kind, long, short, days, bought, sold", [
    (SwapType.Points, -5.0, 2.0, 2, -1.0, 0.4), (SwapType.Percentage, -3.65, 1.0, 1, -1.1, 11_000.0 * 0.01 / 365.0), (SwapType.Amount, -2.0, -3.0, 2, -4.0, -6.0), (SwapType.Lots, -20.0, 10.0, 3, -6.0, 3.0),
    (SwapType.Accurate, None, None, 3, 3 * 10_000.0 * -2.445 * 0.0001, 3 * 10_000.0 * -0.105 * 0.0001), (SwapType.Off, -5.0, -5.0, 1, 0.0, 0.0)])
def test_a_swap_is_what_its_type_says_for_each_side(kind, long, short, days, bought, sold):
    """Points, a percentage a year, an amount a day, an amount per lot and day, the contract's own terms, and none."""
    swap, terms = SwapAPI(kind, long, short), _terms_()
    assert [swap.amount(terms, side, 10_000.0, 1.1, days, 1.0) for side in (True, False)] == pytest.approx([bought, sold])

def test_a_swap_in_the_quote_currency_is_converted():
    """An accurate swap in pips is paid in the quote currency, so its rate counts."""
    assert SwapAPI().amount(_terms_(), True, 10_000.0, 1.1, 1, 0.5) == pytest.approx(10_000.0 * -2.445 * 0.0001 * 0.5)

@pytest.mark.parametrize("kind, value, volume, amount", [
    (SlippageType.Points, 2.0, 100_000.0, 0.00002), (SlippageType.Percentage, 0.01, 100_000.0, 0.00011), (SlippageType.Impact, 0.5, 400_000.0, 0.00001), (SlippageType.Impact, 0.5, 1_600_000.0, 0.00002), (SlippageType.Off, 0.0, 100_000.0, 0.0)])
def test_a_slippage_is_what_its_type_says(kind, value, volume, amount):
    """Points, a percentage of the price, points by the square root of the lots, and none."""
    assert SlippageAPI(kind, value).amount(_terms_(), volume, 1.1, 0) == pytest.approx(amount) and SlippageAPI(kind, value).Off is (kind is SlippageType.Off)

@pytest.mark.parametrize("kind, value, reason", [
    (SlippageType.Points, MISSING, "Slippage Points: Refused · No value"), (SlippageType.Impact, None, "Slippage Impact: Refused · No value"),
    (SlippageType.Off, 3.0, "Slippage 3: Refused · No type"), (SlippageType.Random, -1.0, "Slippage -1: Refused · It always costs")])
def test_a_slippage_that_would_be_ignored_or_pay_is_refused(kind, value, reason):
    """A type without its number, a number without its type and a negative number never pass in silence."""
    with pytest.raises(ValueError, match=reason): SlippageAPI(kind, value)

@pytest.mark.parametrize("base, answer", [(SpreadAPI, "Accurate"), (SlippageAPI, "Off"), (CommissionAPI, "Accurate")])
def test_a_model_of_ones_own_is_never_taken_for_the_plain_one(base, answer):
    """A subclass that works out its own amount is asked for it, though it chose no type."""
    model = type("Own", (base,), {"amount": lambda self, *arguments: 0.001})
    assert getattr(base(), answer) is True and getattr(model(), answer) is False

def test_a_random_slippage_belongs_to_its_deal():
    """The seed, the moment and the volume decide it, between nothing and the value, apart from the spread drawn from the same seed at the same moment."""
    slippage, spread, terms = SlippageAPI(SlippageType.Random, 3.0, 1), SpreadAPI(SpreadType.Random, 3.0, 1), _terms_()
    drawn = [slippage.amount(terms, 1_000.0, 1.1, stamp) / 0.00001 for stamp in range(2_000)]
    assert drawn == [SlippageAPI(SlippageType.Random, 3.0, 1).amount(terms, 1_000.0, 1.1, stamp) / 0.00001 for stamp in range(2_000)] != [slippage.amount(terms, 2_000.0, 1.1, stamp) / 0.00001 for stamp in range(2_000)]
    assert 0.0 <= min(drawn) < 0.1 and 2.9 < max(drawn) <= 3.0
    assert abs(np.corrcoef(drawn, [spread.amount(terms, 1.1, 1.1, stamp) for stamp in range(2_000)])[0, 1]) < 0.1

@pytest.mark.parametrize("cost", [SlippageAPI(SlippageType.Random, 2.0, 7), SpreadAPI(SpreadType.Random, 2.0, 7), CommissionAPI(CommissionType.Lots, 3.5), SwapAPI(SwapType.Points, 1.0, 2.0)])
def test_a_cost_travels_to_a_worker(cost):
    """A cost is pickled whole, so a worker charges what its parent does."""
    assert vars(pickle.loads(pickle.dumps(cost))) == vars(cost)