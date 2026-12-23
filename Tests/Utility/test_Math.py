"""Tests for `Library.Utility.Math`: tolerant float equality, truncation toward zero, half-away-from-zero rounding, and a total divided within bounds."""
import math

import pytest

from Library.Utility.Math import apportion, EPSILON, equals, quantize, truncate

def test_equals():
    """Values within the default tolerance are equal; a 1e-6 gap is not."""
    assert equals(1.0, 1.0) is True
    assert equals(1.0, 1.0 + 1e-13) is True
    assert equals(1.0, 1.0 + 1e-6) is False

def test_equals_scales_the_tolerance_with_magnitude_and_floors_it_at_one():
    """The tolerance grows with the magnitude of the values, and near zero it stays at EPSILON."""
    assert equals(1e6, 1e6 + 1e-3) is True
    assert equals(1e6, 1e6 + 1e-1) is False
    assert equals(0.0, EPSILON) is True
    assert equals(0.0, 2.0 * EPSILON) is False

def test_equals_takes_the_tolerance_as_an_argument():
    """An explicit tolerance replaces the default, and 0.0 demands an exact match."""
    assert equals(1.0, 1.001, tolerance=1e-2) is True
    assert equals(1.0, 1.0 + 1e-9, tolerance=0.0) is False

def test_truncate_toward_zero():
    """Truncation to two digits drops the rest toward zero, for positive and negative values."""
    assert truncate(0.315) == pytest.approx(0.31)
    assert truncate(-0.315) == pytest.approx(-0.31)
    assert truncate(0.36) == pytest.approx(0.36)
    assert truncate(0.27) == pytest.approx(0.27)
    assert truncate(-0.629) == pytest.approx(-0.62)
    assert truncate(0.0) == pytest.approx(0.0)

def test_truncate_digits():
    """The digit count is an argument, and 0 truncates to a whole number."""
    assert truncate(1.23456, 3) == pytest.approx(1.234)
    assert truncate(-1.23456, 3) == pytest.approx(-1.234)
    assert truncate(123.456, 0) == pytest.approx(123.0)
    assert truncate(-123.456, 0) == pytest.approx(-123.0)

def test_truncate_tolerance_recovers_a_unit_lost_to_float_error_from_below():
    """A value a hair below the next unit truncates up to it by default, but not with a zero tolerance or a real gap."""
    assert truncate(0.29999999999) == 0.3
    assert truncate(-0.29999999999) == -0.3
    assert truncate(0.29999999999, tolerance=0.0) == 0.29
    assert truncate(0.2999, tolerance=0.0) == truncate(0.2999)

def test_quantize_rounds_half_away_from_zero():
    """Halves round away from zero, and a tiny negative rounds to a positive zero."""
    assert quantize(0.225) == 0.23 and quantize(-0.225) == -0.23
    assert quantize(0.2249) == 0.22 and quantize(0.315) == 0.32
    # `str` tells 0.0 from -0.0, which compare equal
    assert quantize(-0.001) == 0.0 and str(quantize(-0.001)) == "0.0"

@pytest.mark.parametrize("total, shares, low, high, parts", [
    (3.0, [1.0, 1.0, 1.0], 0.0, math.inf, [1.0, 1.0, 1.0]),
    (3.0, [1.0, 2.0, 3.0], 0.0, math.inf, [0.5, 1.0, 1.5]),
    (3.0, [0.0, 1.0, 5.0], 0.5, 2.0, [0.5, 0.5, 2.0]),
    (3.0, [1.0, 1.0, 100.0], 0.0, 1.5, [0.75, 0.75, 1.5]),
    (2.0, [0.0, 0.0], 0.0, math.inf, [1.0, 1.0]),
    (0.0, [1.0, 2.0], 0.0, math.inf, [0.0, 0.0])
])
def test_a_total_is_apportioned_within_bounds(total, shares, low, high, parts):
    """Each part follows its share, but for those a bound holds, and the parts make the total."""
    assert apportion(total, shares, low, high) == pytest.approx(parts)

def test_a_total_that_the_bounds_cannot_make_is_refused():
    """Parts that could not reach the total, or would pass it, are an error, never a silent other total."""
    for total in (0.5, 5.0):
        with pytest.raises(ValueError): apportion(total, [1.0, 1.0], 0.5, 2.0)