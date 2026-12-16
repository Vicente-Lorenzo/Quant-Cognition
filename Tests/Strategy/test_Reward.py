"""Tests of `RewardAPI`: log-return and differential Sharpe and Sortino rewards."""
import math

from Library.Strategy.Model.Reward import RewardAPI, RewardType

def test_log_return_is_exact():
    """The log-return reward equals the natural log of the equity ratio."""
    reward = RewardAPI(kind=RewardType.LogReturn, scale=1.0)
    assert abs(reward.reward(10100.0, 10000.0) - math.log(10100.0 / 10000.0)) < 1e-12

def test_scale_is_applied():
    """The reward is multiplied by the scale."""
    reward = RewardAPI(kind=RewardType.LogReturn, scale=10000.0, clip=0.0)
    assert abs(reward.reward(10100.0, 10000.0) - 10000.0 * math.log(1.01)) < 1e-9

def test_clip_bounds_reward():
    """A positive clip bounds the reward to plus or minus the clip and a zero clip leaves it unbounded."""
    reward = RewardAPI(kind=RewardType.LogReturn, scale=10000.0, clip=1.0)
    assert reward.reward(10100.0, 10000.0) == 1.0
    assert reward.reward(9900.0, 10000.0) == -1.0
    unclipped = RewardAPI(kind=RewardType.LogReturn, scale=10000.0, clip=0.0)
    assert abs(unclipped.reward(10100.0, 10000.0)) > 1.0

def test_zero_when_no_previous_equity():
    """The reward is zero when there is no previous equity."""
    reward = RewardAPI(kind=RewardType.LogReturn)
    assert reward.reward(10000.0, None) == 0.0

def test_differential_sharpe_finite_and_rewards_gains():
    """The differential Sharpe reward stays finite and its running mean turns positive on a rising equity."""
    reward = RewardAPI(kind=RewardType.DifferentialSharpe)
    equities = [10000.0, 10100.0, 10050.0, 10200.0, 10150.0, 10300.0]
    values = [reward.reward(equities[i], equities[i - 1]) for i in range(1, len(equities))]
    assert all(math.isfinite(v) for v in values)
    assert reward._mean_ > 0.0

def test_differential_sortino_finite():
    """The differential Sortino reward stays finite on an equity with losses."""
    reward = RewardAPI(kind=RewardType.DifferentialSortino)
    equities = [10000.0, 10100.0, 9950.0, 10200.0, 10050.0]
    values = [reward.reward(equities[i], equities[i - 1]) for i in range(1, len(equities))]
    assert all(math.isfinite(v) for v in values)

def test_reset_clears_state():
    """Resetting zeroes the running mean, square and downside moments."""
    reward = RewardAPI(kind=RewardType.DifferentialSharpe)
    for equity, previous in ((10100.0, 10000.0), (10200.0, 10100.0)):
        reward.reward(equity, previous)
    reward.reset()
    assert reward._mean_ == 0.0 and reward._square_ == 0.0 and reward._downside_ == 0.0