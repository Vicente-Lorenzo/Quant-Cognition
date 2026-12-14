"""Numeric helpers sharing one tolerance: tolerant equality, truncation and half-up rounding to a number of digits.

A pure-function module. `EPSILON` is the single numeric tolerance of the framework and the default of every helper.
"""
import math

# The one numeric tolerance; measured choice: truncation and equality give identical results across the goldens at this value
EPSILON: float = 1e-8

def equals(a: float, b: float, tolerance: float = EPSILON) -> bool:
    """Tells whether two numbers are equal within a relative tolerance with a floor of 1.

    The floor makes the test absolute for numbers below 1 and relative above, so `abs(a - b) <= tolerance * max(1, |a|, |b|)`.

    Args:
        a: The first number.
        b: The second number.
        tolerance: The relative tolerance.

    Returns:
        Whether the numbers are equal within the tolerance.
    """
    return abs(a - b) <= tolerance * max(1.0, abs(a), abs(b))

def truncate(value: float, digits: int = 2, tolerance: float = EPSILON) -> float:
    """Truncates a number toward zero to a number of decimal digits.

    The tolerance absorbs binary representation error, so a value a hair below a boundary (`0.29 * 100 == 28.999999999999996`)
    is not truncated one unit too far.

    Args:
        value: The number.
        digits: The decimal digits kept.
        tolerance: The slack added toward the next boundary away from zero, in scaled units.

    Returns:
        The truncated number.
    """
    scale = 10.0 ** digits
    scaled = value * scale
    # Floor for positives and ceil for negatives both move toward zero
    scaled = math.floor(scaled + tolerance) if value >= 0.0 else math.ceil(scaled - tolerance)
    return scaled / scale

def quantize(value: float, digits: int = 2, tolerance: float = EPSILON) -> float:
    """Rounds a number half away from zero to a number of decimal digits, as a broker rounds a commission.

    Args:
        value: The number.
        digits: The decimal digits kept.
        tolerance: The slack that keeps a half sitting a hair below the boundary rounding up, in scaled units.

    Returns:
        The rounded number; a result of zero is always `0.0`, never `-0.0`.
    """
    scale = 10.0 ** digits
    # Rounding the magnitude and restoring the sign makes halves round away from zero on both sides
    scaled = math.floor(abs(value) * scale + 0.5 + tolerance)
    if not scaled: return 0.0
    return scaled / scale if value >= 0.0 else -scaled / scale