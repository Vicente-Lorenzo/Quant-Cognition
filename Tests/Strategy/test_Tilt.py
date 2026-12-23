"""Tests of `TiltAPI`: what a mandate's days are worth, how weights follow them, and what a restart takes back."""
import json
import math
from datetime import datetime, timedelta
from random import Random
from statistics import mean, stdev

import pytest

from Library.Strategy.Portfolio.Exposure import ExposureAPI
from Library.Strategy.Portfolio.Tilt import TiltAPI
from Library.Utility.Parameter import Parameter

def _day_(number: int) -> datetime:
    """Return when a day begins.

    Args:
        number: Its place, from zero.
    """
    return datetime(2023, 1, 1, 22) + timedelta(days=number)

def test_the_days_go_on_when_a_mandate_leaves_and_another_joins():
    """One that left counts for nothing any more, and one that joined has no score until it has days enough."""
    tilt, equities = TiltAPI(0.5, 3, 1, (0.1, 10.0)), {"Old": 10_000.0, "Good": 10_000.0, "Bad": 10_000.0}
    for day in range(5):
        equities = {"Old": equities["Old"] + 1.0, "Good": equities["Good"] + 10.0 + day % 2, "Bad": equities["Bad"] - 10.0 - day % 2}
        tilt.hear(_day_(day), equities, dict.fromkeys(equities, 1.0))
    equities = {"Good": 10_100.0, "Bad": 9_900.0, "New": 10_000.0}
    moved = tilt.hear(_day_(5), equities, dict.fromkeys(equities, 1.0))
    assert moved["Good"] > moved["New"] > moved["Bad"] and "Old" not in moved

def test_a_mandate_that_comes_back_has_no_days_from_before():
    """One that left and joins again under its name starts like any new one, so what it lost a month ago moves no weight."""
    tilt, equities = TiltAPI(0.5, 3, 1, (0.1, 10.0)), {"Old": 10_000.0, "Good": 10_000.0}
    for day in range(5):
        equities = {"Old": equities["Old"] - 10.0 - day % 2, "Good": equities["Good"] + 10.0 + day % 2}
        tilt.hear(_day_(day), equities, dict.fromkeys(equities, 1.0))
    alone = {"Good": equities["Good"] + 10.0}
    tilt.hear(_day_(5), alone, {"Good": 1.0})
    tilt.hear(_day_(6), {"Good": alone["Good"] + 11.0, "Old": 10_000.0}, {"Good": 1.0, "Old": 1.0})
    assert not tilt.memory()["Days"].get("Old")

def _days_(tilt: TiltAPI, results: dict, weights: dict = None) -> list:
    """Let days pass.

    Args:
        tilt: What follows them.
        results: By mandate, what one unit of weight made on each day.
        weights: The weights at the start; one when missing.

    Returns:
        What it asked for at each day's end, and the weights it left.
    """
    weights, equities, asked = weights or dict.fromkeys(results, 1.0), dict.fromkeys(results, 10_000.0), []
    assert tilt.hear(_day_(0), equities, weights) == {}
    for day in range(len(next(iter(results.values())))):
        equities = {name: equity + results[name][day] * weights[name] for name, equity in equities.items()}
        moved = tilt.hear(_day_(day + 1), equities, weights)
        weights = {**weights, **moved}
        asked.append(moved)
    return [asked, weights]

def test_a_weight_follows_the_mean_of_its_days_over_its_error():
    """Each weight is that of the start times e to the strength times the score, brought to the same sum."""
    results = {"Good": [10.0, 12.0, 8.0, 11.0], "Flat": [5.0, -5.0, 5.0, -5.0], "Bad": [-10.0, -7.0, -12.0, -9.0]}
    asked, weights = _days_(TiltAPI(0.1, 4, 1, (1e-6, math.inf)), results)
    assert asked[:3] == [{}, {}, {}]
    score = lambda days: mean(days) / (stdev(days) / math.sqrt(len(days)))
    raw = {name: math.exp(0.1 * score(days)) for name, days in results.items()}
    assert weights == pytest.approx({name: 3.0 * each / sum(raw.values()) for name, each in raw.items()}, abs=1e-4)
    assert weights["Good"] > weights["Flat"] > weights["Bad"] and sum(weights.values()) == pytest.approx(3.0, abs=1e-3)

def test_a_small_share_is_no_handicap():
    """Two mandates that make the same for each unit of weight are scored alike, whatever their weights are."""
    days = [3.0, 1.0, 4.0, 1.0, 5.0]
    asked, weights = _days_(TiltAPI(0.5, 5, 1, (1e-6, math.inf)), {"Small": days, "Large": days}, {"Small": 0.1, "Large": 1.9})
    assert weights == {"Small": 0.1, "Large": 1.9} and asked[-1] == {}

def test_the_days_before_a_change_of_weight_count_like_those_after():
    """A mandate that makes the same for each unit of weight all along scores the same whether its weight changed on the way or not."""
    steady, changed = TiltAPI(0.1, 6, 6, (1e-6, math.inf)), TiltAPI(0.1, 6, 6, (1e-6, math.inf))
    results, starts = {"A": [10.0, 12.0, 8.0, 11.0, 9.0, 13.0], "B": [5.0, -5.0, 4.0, -4.0, 6.0, -3.0]}, {"A": 1.0, "B": 4.0}
    for tilt, before in ((steady, starts), (changed, {"A": 4.0, "B": 1.0})):
        equities = dict.fromkeys(results, 10_000.0)
        assert tilt.hear(_day_(0), equities, before) == {}
        for day in range(6):
            weights = before if day < 3 else starts
            equities = {name: equity + results[name][day] * weights[name] for name, equity in equities.items()}
            moved = tilt.hear(_day_(day + 1), equities, weights)
        if tilt is steady: expected = moved
    assert expected and moved == expected

def test_a_mandate_without_enough_days_or_that_never_moves_keeps_its_weight():
    """What has no score weighs as at the start: one that did nothing, and all until the days are enough."""
    tilt = TiltAPI(0.5, 3, 1, (1e-6, math.inf))
    asked, weights = _days_(tilt, {"Idle": [0.0] * 3, "Other": [0.0] * 3})
    assert asked == [{}] * 3 and weights == {"Idle": 1.0, "Other": 1.0}

def test_the_weights_move_once_every_period():
    """Between two of its days the weights rest, though each day still counts."""
    source = Random(1)
    asked, _ = _days_(TiltAPI(0.5, 4, 3, (1e-6, math.inf)), {name: [source.gauss(drift, 10.0) for _ in range(12)] for name, drift in (("One", 5.0), ("Two", -5.0))})
    assert [bool(each) for each in asked] == [False] * 5 + [True, False, False, True, False, False, True]

@pytest.mark.parametrize("seed", range(20))
def test_the_bounds_and_the_sum_hold_whatever_happens(seed):
    """Every weight stays between the smallest and the largest, and all of them keep the sum they began with."""
    source = Random(seed)
    names, low, high = [f"M{place}" for place in range(source.randint(1, 8))], source.choice([0.01, 0.3, 0.6]), source.choice([1.5, 2.0, math.inf])
    weights = {name: source.uniform(max(low, 0.6), min(high, 1.5)) for name in names}
    results = {name: [source.gauss(source.uniform(-20, 20), 10.0) for _ in range(30)] for name in names}
    asked, after = _days_(TiltAPI(source.choice([0.1, 1.0, 5.0]), 5, 1, (low, high)), results, dict(weights))
    assert all(low <= each <= high for moved in asked for each in moved.values())
    assert sum(after.values()) == pytest.approx(sum(weights.values()), abs=1e-3)

def test_days_that_are_almost_alike_break_nothing():
    """A score without end, of a mandate that makes nearly the same every day, takes all that the bounds give it."""
    asked, weights = _days_(TiltAPI(5.0, 3, 1, (1 / 3, 5 / 3)), {"Sure": [1.0, 1.0 + 1e-9, 1.0], "Other": [1.0, -1.0, 0.0]})
    assert weights == {"Sure": 5 / 3, "Other": 1 / 3}

def test_a_weight_somebody_else_moved_is_the_new_start():
    """A weight that is not the one last asked for, as after the file changed, is what the next ones are measured from."""
    tilt = TiltAPI(0.5, 2, 1, (1e-6, math.inf))
    _days_(tilt, {"A": [1.0, 2.0, 3.0], "B": [-1.0, -2.0, -3.0]})
    moved = tilt.hear(_day_(4), {"A": 10_100.0, "B": 9_900.0}, {"A": 4.0, "B": 2.0})
    assert sum({"A": 4.0, "B": 2.0, **moved}.values()) == pytest.approx(6.0, abs=1e-3)

def test_a_market_of_the_name_the_days_take_is_refused():
    """A portfolio whose weights follow performance reads its days on a market of its own, which replaces none that the file declares."""
    own = lambda **settings: ExposureAPI(portfolio_management=Parameter({"MarketManagement": {"Days": "H4", "Weeks": "W1"}, **settings}, "Portfolio.yml"))
    with pytest.raises(ValueError, match="Market Days: Refused"): own(Tilt=[1.0], MinWeight=[0.1])
    assert own().MarketManagement.data == {"Days": "H4", "Weeks": "W1"}

def test_a_tilt_needs_a_smallest_weight():
    """A mandate whose weight fell to zero would trade nothing and so never earn its way back, so weights may not follow performance down to it."""
    with pytest.raises(ValueError, match="Portfolio Tilt: Refused · MinWeight"): TiltAPI(0.5, 5, 1, (0.0, 2.0))
    assert TiltAPI(0.0, 5, 1, (0.0, 2.0)).memory()["Count"] == 0

def test_a_mandate_that_fell_to_the_least_comes_back():
    """However bad its first days were, once it is the better one its weight grows again."""
    source = Random(3)
    results = {"Late": [source.gauss(-8.0 if day < 60 else 8.0, 10.0) for day in range(200)], "Early": [source.gauss(0.0, 10.0) for _ in range(200)]}
    asked, weights = _days_(TiltAPI(2.0, 20, 5, (0.01, math.inf)), results)
    assert min(moved.get("Late", 1.0) for moved in asked) == 0.01 and weights["Late"] > 1.5

def test_a_day_ends_once():
    """The second product that closes a day, and one that closes an older day late, change nothing."""
    tilt = TiltAPI(0.5, 2, 1, (1e-6, math.inf))
    _days_(tilt, {"A": [1.0, 2.0, 3.0], "B": [-1.0, -2.0, -3.0]})
    saved = tilt.memory()
    # What the first product's bar asked for is not in force yet when the second's is heard
    for day in (3, 2, 0): assert tilt.hear(_day_(day), {"A": 1.0, "B": 2.0}, {"A": 1.0, "B": 1.0}) == {}
    assert tilt.memory() == saved

def test_a_restart_goes_on_where_it_was():
    """What is saved, once through JSON and back, gives the same weights as never having stopped."""
    source = Random(3)
    results = {name: [source.gauss(drift, 10.0) for _ in range(9)] for name, drift in (("One", 5.0), ("Two", -5.0), ("Three", 0.0))}
    whole, cut = TiltAPI(0.5, 4, 2, (0.2, 3.0)), TiltAPI(0.5, 4, 2, (0.2, 3.0))
    weights, equities = dict.fromkeys(results, 1.0), dict.fromkeys(results, 10_000.0)
    for day in range(10):
        asked = whole.hear(_day_(day), equities, weights)
        assert cut.hear(_day_(day), equities, weights) == asked
        weights = {**weights, **asked}
        saved, cut = json.loads(json.dumps(cut.memory())), TiltAPI(0.5, 4, 2, (0.2, 3.0))
        cut.recall(saved)
        if day < 9: equities = {name: equity + results[name][day] * weights[name] for name, equity in equities.items()}