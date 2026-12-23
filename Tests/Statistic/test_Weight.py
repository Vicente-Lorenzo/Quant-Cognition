"""Tests of `WeightAPI`: the weights each rule proposes from the days of the mandates, against answers known by hand, by formula or from every point of a grid."""
import math
from itertools import product

import numpy as np
import pytest

from Library.Statistic.Weight import WeightAPI, WeightType

def _exact_(means: list, spreads: list, days: int = 64) -> np.ndarray:
    """Return days whose means, deviations and correlations of zero are exact.

    Args:
        means: The mean of each mandate.
        spreads: The deviation of each.
        days: How many, a power of two.
    """
    waves = [np.where((np.arange(days) >> place) & 1, 1.0, -1.0) for place in range(len(means))]
    return np.column_stack([mean + spread * math.sqrt((days - 1) / days) * wave for mean, spread, wave in zip(means, spreads, waves)])

def test_equal_risk_gives_each_the_same_volatility():
    """The weights are inverse to the deviations and keep the total."""
    weights = WeightAPI(_exact_([1.0, 5.0, -2.0], [10.0, 20.0, 40.0]), 3.0).propose(WeightType.Risk)
    assert weights == pytest.approx([3 * 4 / 7, 3 * 2 / 7, 3 * 1 / 7])

def test_a_fall_counts_from_the_first_day():
    """Days that only lose fall by all they lose, the first one included, and a gain before a fall does not shrink it."""
    assert WeightAPI.measure(np.array([[-5.0, 4.0], [-3.0, -6.0], [-2.0, 1.0]]), WeightType.Drawdown) == pytest.approx([-10.0, -6.0])

def test_one_that_did_nothing_counts_as_the_most_volatile_of_all():
    """Days without a move prove no low risk, so that mandate gets no more than the riskiest, and all alike when nobody moved."""
    days = _exact_([1.0, 1.0, 0.0], [10.0, 20.0, 1.0])
    days[:, 2] = 0.0
    assert WeightAPI(days, 2.0).propose(WeightType.Risk) == pytest.approx([1.0, 0.5, 0.5])
    assert WeightAPI(np.zeros((9, 4)), 2.0).propose(WeightType.Risk) == pytest.approx([0.5] * 4)

def test_the_best_sharpe_of_uncorrelated_mandates_is_the_one_of_the_formula():
    """Without correlation the best weights go with the mean over the variance."""
    means, spreads = [1.0, 3.0, 2.0], [10.0, 20.0, 12.0]
    raw = np.array([mean / spread ** 2 for mean, spread in zip(means, spreads)])
    assert WeightAPI(_exact_(means, spreads), 3.0).propose(WeightType.Sharpe) == pytest.approx(3.0 * raw / raw.sum(), abs=1e-3)

def test_a_loser_gets_the_least_the_bounds_allow():
    """The best Sharpe leaves out a mandate that only loses, down to the smallest weight."""
    weights = WeightAPI(_exact_([2.0, 2.0, -3.0], [10.0, 10.0, 10.0]), 3.0, low=0.25).propose(WeightType.Sharpe)
    assert weights == pytest.approx([1.375, 1.375, 0.25], abs=1e-3)

def test_when_nothing_makes_money_the_sharpe_gives_way_to_equal_risk():
    """The ratio of a loss would favor more volatility, so with nothing to gain each gets the same risk."""
    board = WeightAPI(_exact_([-1.0, -2.0], [10.0, 20.0]), 2.0)
    assert board.propose(WeightType.Sharpe) == pytest.approx(board.propose(WeightType.Risk))

@pytest.mark.parametrize("rule", [WeightType.Sharpe, WeightType.Drawdown])
@pytest.mark.parametrize("seed", range(6))
def test_no_point_of_a_grid_beats_what_a_rule_proposes(rule, seed):
    """Over random correlated mandates, bounds included, no weights on a fine grid score better."""
    source = np.random.default_rng(seed)
    days = source.normal(source.uniform(0.0, 2.0, 3), 1.0, (250, 3)) @ (np.eye(3) + source.uniform(-0.6, 0.6, (3, 3)))
    low, high = [(0.0, math.inf), (0.5, 1.4)][seed % 2]
    weights = WeightAPI(days, 3.0, low, high).propose(rule)
    grid = np.array([(a, b, 3.0 - a - b) for a, b in product(np.linspace(0.0, 3.0, 121), repeat=2) if low - 1e-9 <= min(a, b, 3.0 - a - b) and max(a, b, 3.0 - a - b) <= high + 1e-9])
    best, mine = WeightAPI.measure(days @ grid.T, rule).max(), WeightAPI.measure(days @ weights[:, None], rule)[0]
    assert mine >= best - 1e-3 * abs(best)

@pytest.mark.parametrize("rule", list(WeightType))
@pytest.mark.parametrize("size", [1, 2, 7, 20])
def test_the_bounds_and_the_total_always_hold(rule, size):
    """Whatever the rule and the number of mandates, the weights stay within the bounds and make the total, and the same days give the same weights."""
    days, total = np.random.default_rng(size).normal(0.1, 1.0, (120, size)), 0.8 * size
    first, second = (WeightAPI(days, total, 0.2, 1.5).propose(rule) for _ in range(2))
    assert first.sum() == pytest.approx(total) and first.min() >= 0.2 - 1e-9 and first.max() <= 1.5 + 1e-9 and (first == second).all()

def test_the_measures_are_those_of_the_summed_days():
    """The Sharpe is a year's, and a fall is measured from the highest the sum has been, its start included."""
    curve = np.array([[-3.0], [5.0], [-1.0], [-4.0], [2.0]])
    assert WeightAPI.measure(curve, WeightType.Drawdown)[0] == -5.0
    assert WeightAPI.measure(curve, WeightType.Sharpe)[0] == pytest.approx(curve.mean() / curve.std(ddof=1) * math.sqrt(252))
    assert WeightAPI.measure(np.zeros((5, 1)), WeightType.Sharpe)[0] == 0.0