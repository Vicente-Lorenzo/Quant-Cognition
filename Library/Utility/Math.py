"""Numeric helpers sharing one tolerance: tolerant equality, truncation, half-up rounding to a number of digits and the division of a total within bounds.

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

def apportion(total: float, shares: list[float], low: float = 0.0, high: float = math.inf) -> list[float]:
    """Divides a total in proportion to shares, with every part between two bounds: what a bound holds back or adds is divided among the others.

    Args:
        total: The total.
        shares: What each part is proportional to, zero or more; all zero divide it alike.
        low: The smallest part.
        high: The largest part.

    Returns:
        The parts, in the order of the shares.

    Raises:
        ValueError: If no parts within the bounds make the total.
    """
    if not len(shares) * low - EPSILON <= total <= len(shares) * high + EPSILON: raise ValueError(f"{len(shares)} parts from {low:g} to {high:g} cannot make {total:g}")
    parts, free = [0.0] * len(shares), list(range(len(shares)))
    while free:
        whole, left = sum(shares[place] for place in free), total - sum(part for place, part in enumerate(parts) if place not in free)
        wanted = {place: left * shares[place] / whole if whole else left / len(free) for place in free}
        held = {place: min(max(part, low), high) for place, part in wanted.items()}
        excess = sum(held.values()) - left
        # What the bounds raise and lower pulls the others both ways, so only the side that pulls more is settled before dividing again
        settled = free if abs(excess) <= EPSILON else [place for place in free if (held[place] > wanted[place] if excess > 0.0 else held[place] < wanted[place])]
        for place in settled: parts[place] = held[place]
        free = [place for place in free if place not in settled]
    return parts