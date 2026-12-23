"""The weights of the mandates of a portfolio, proposed from what each made day by day.

`WeightType` names the rules and `WeightAPI` applies them.
"""
import math

import numpy as np

from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Math import EPSILON, apportion

class WeightType(EnumerationAPI):
    """The rules: the same volatility for each, the best Sharpe ratio of the sum, or its smallest fall."""

    Risk = 1
    Sharpe = 2
    Drawdown = 3

class WeightAPI:
    """
    Proposes weights for some mandates: each within two bounds, and all of them keeping a total.

    It knows what one unit of each made on each day and takes the sum of the days by their weights as what the portfolio makes.
    """

    def __init__(self, days: np.ndarray, total: float, low: float = 0.0, high: float = math.inf) -> None:
        """
        Takes the days.

        Args:
            days: What one unit of each mandate made, a row for each day and a column for each mandate.
            total: What the weights sum to.
            low: The smallest weight.
            high: The largest weight.
        """
        self._days_, self._total_, self._low_, self._high_ = days, total, low, high

    @staticmethod
    def measure(curves: np.ndarray, rule: WeightType, yearly: float = 252.0) -> np.ndarray:
        """
        Scores series of days by what a rule looks for; more is better.

        Args:
            curves: A row for each day and a column for each series.
            rule: The rule.
            yearly: The days in a year, for the Sharpe ratio.

        Returns:
            For each series its yearly Sharpe ratio, its largest fall below zero for `Drawdown`, or its deviation below zero for `Risk`.
        """
        spread = curves.std(axis=0, ddof=1)
        match rule:
            case WeightType.Sharpe: return np.divide(curves.mean(axis=0) * math.sqrt(yearly), spread, out=np.zeros_like(spread), where=spread > EPSILON)
            case WeightType.Drawdown:
                worth = np.vstack((np.zeros(curves.shape[1]), curves.cumsum(axis=0)))
                return -(np.maximum.accumulate(worth, axis=0) - worth).max(axis=0)
            case WeightType.Risk: return -spread

    def _balance_(self) -> np.ndarray:
        """Returns the weights that give each the same volatility; one that never moved counts as the most volatile, for its days prove nothing."""
        spreads = self._days_.std(axis=0, ddof=1)
        spreads = np.where(spreads > EPSILON, spreads, spreads.max() if spreads.max() > EPSILON else 1.0)
        return np.array(apportion(self._total_, list(1.0 / spreads), self._low_, self._high_))

    def _climb_(self, rule: WeightType) -> np.ndarray:
        """
        Searches the weights a rule scores best, from those of equal risk.

        It moves weight between two mandates, or among all along directions drawn anew each time, by steps that halve once none is better. What the rules
        look for has one summit only, and the drawn directions keep the search from stopping on an edge of the largest fall.

        Args:
            rule: The rule.

        Returns:
            The weights.
        """
        weights, source, count = self._balance_(), np.random.default_rng(0), self._days_.shape[1]
        pairs = np.eye(count)[:, None, :] - np.eye(count)[None, :, :]
        pairs, best, step, idle = pairs[~np.eye(count, dtype=bool)], self.measure(self._days_ @ weights[:, None], rule)[0], self._total_ / 4.0, 0
        while count > 1 and step > 1e-5 * self._total_:
            drawn = source.normal(size=(16 * count, count))
            drawn -= drawn.mean(axis=1, keepdims=True)
            ways = np.vstack((pairs, drawn / np.abs(drawn).max(axis=1, keepdims=True)))
            # Each way is followed for a step, or as far as the first weight that meets a bound
            with np.errstate(divide="ignore", invalid="ignore"): room = np.where(ways > 0.0, (self._high_ - weights) / ways, np.where(ways < 0.0, (self._low_ - weights) / ways, np.inf))
            tried = weights + np.minimum(room.min(axis=1), step)[:, None].clip(0.0) * ways
            scores = self.measure(self._days_ @ tried.T, rule)
            place = int(scores.argmax())
            if scores[place] > best + 1e-12 * abs(best): weights, best, idle = tried[place], scores[place], 0
            elif (idle := idle + 1) == 3: step, idle = step / 2.0, 0
        return weights

    def propose(self, rule: WeightType) -> np.ndarray:
        """
        Proposes the weights of a rule.

        Args:
            rule: The rule.

        Returns:
            The weight of each mandate. `Sharpe` gives those of equal risk when no weights make money, since the ratio of a loss favors the more volatile.
        """
        if rule is WeightType.Risk: return self._balance_()
        weights = self._climb_(rule)
        return self._balance_() if rule is WeightType.Sharpe and self.measure(self._days_ @ weights[:, None], rule)[0] <= 0.0 else weights

__all__ = ["WeightType", "WeightAPI"]