"""The weights that follow performance: how far a portfolio moves each mandate's weight by what its last days made for the risk they took.

Main class: `TiltAPI`.
"""
import math
from datetime import datetime
from statistics import fmean, stdev

from Library.Utility.Math import apportion

class TiltAPI:
    """
    Follows the result of every mandate day by day and, once a period, says which weight each should have.

    A mandate's score is the mean of what one unit of its weight made on each of its last days, over the error of that mean: what it earned for the risk it took,
    by how far so few days can be trusted. Its weight is the one it began with times e to the strength times the score, so equal scores leave every weight as it was.
    The weights then keep the sum they began with, each within the portfolio's bounds. A mandate with too few days, or that never moved, scores zero.
    """

    def __init__(self, strength: float, lookback: int, period: int, bounds: tuple[float, float]) -> None:
        """
        Starts with no days.

        Args:
            strength: How far a score moves a weight; zero moves none.
            lookback: The days a score is made of.
            period: The days between two moves of the weights.
            bounds: The smallest and the largest weight.

        Raises:
            ValueError: If the strength is below zero, a score would have fewer than two days, the period is no day or the smallest weight is zero: a mandate
                that fell to it would trade nothing, and so never earn its way back.
        """
        if not 0.0 <= strength < math.inf: raise ValueError(f"Portfolio Tilt: Refused · {strength} is not a number of zero or more")
        if lookback < 2: raise ValueError(f"Portfolio Lookback: Refused · {lookback} is fewer than two days")
        if period < 1: raise ValueError(f"Portfolio Period: Refused · {period} is fewer than one day")
        if strength and not bounds[0] > 0.0: raise ValueError("Portfolio Tilt: Refused · MinWeight must be above zero, or a mandate that fell to it would never come back")
        self._strength_, self._lookback_, self._period_, self._bounds_ = strength, lookback, period, bounds
        self._day_: datetime | None = None
        self._count_: int = 0
        self._equities_: dict[str, float] = {}
        self._days_: dict[str, list[float]] = {}
        self._starts_: dict[str, float] = {}
        self._asked_: dict[str, float] = {}

    def memory(self) -> dict:
        """
        Snapshots the days and the weights.

        Returns:
            Plain values by name.
        """
        return {"Day": None if self._day_ is None else self._day_.isoformat(), "Count": self._count_, "Equities": dict(self._equities_), "Days": {name: list(days) for name, days in self._days_.items()},
                "Starts": dict(self._starts_), "Asked": dict(self._asked_)}

    def recall(self, memory: dict) -> None:
        """
        Restores what `memory` returned.

        Args:
            memory: The snapshot.
        """
        self._day_, self._count_ = None if memory["Day"] is None else datetime.fromisoformat(memory["Day"]), memory["Count"]
        self._equities_, self._days_ = dict(memory["Equities"]), {name: list(days) for name, days in memory["Days"].items()}
        self._starts_, self._asked_ = dict(memory["Starts"]), dict(memory["Asked"])

    def _score_(self, days: list[float]) -> float:
        """
        Returns the mean of some days over its error, zero when they are too few or all alike.

        Args:
            days: What one unit of weight made on each.
        """
        spread = stdev(days) if len(days) >= self._lookback_ else 0.0
        return fmean(days) / spread * math.sqrt(len(days)) if spread else 0.0

    def hear(self, day: datetime, equities: dict[str, float], weights: dict[str, float]) -> dict[str, float]:
        """
        Takes in the end of a day and, when it is the last of a period, tells the weights to move.

        Args:
            day: When the day began; one heard of already, as when a second product closes it, changes nothing.
            equities: The equity of each mandate then.
            weights: The weight each has.

        Returns:
            The new weight of every mandate whose weight moves.
        """
        if self._day_ is not None and day <= self._day_: return {}
        # A weight that is not the one asked for was moved by somebody else, and the next ones start from it
        for name, weight in weights.items():
            if self._asked_.get(name) != weight: self._starts_[name] = self._asked_[name] = weight
        # A mandate that has left is forgotten, so one that joins under its name later starts anew
        for kept in (self._days_, self._starts_, self._asked_, self._equities_):
            for name in kept.keys() - weights.keys(): del kept[name]
        for name, before in self._equities_.items():
            if weights[name]: self._days_[name] = [*self._days_.get(name, ()), (equities[name] - before) / weights[name]][-self._lookback_:]
        # The first day's end is where the first whole day starts
        self._day_, self._count_, self._equities_ = day, self._count_ + bool(self._equities_), dict(equities)
        if self._count_ < self._lookback_ or self._count_ % self._period_: return {}
        scores, (low, high) = {name: self._strength_ * self._score_(self._days_.get(name, [])) for name in weights}, self._bounds_
        # Only the distances between the scores count, and measured from the best none is too large for a number
        best = max((score for name, score in scores.items() if self._starts_[name]), default=0.0)
        tilted = [self._starts_[name] * math.exp(min(score - best, 0.0)) for name, score in scores.items()]
        wanted = {name: min(max(round(weight, 4), low), high) for name, weight in zip(weights, apportion(sum(self._starts_[name] for name in weights), tilted, low, high))}
        moved = {name: weight for name, weight in wanted.items() if weight != self._asked_[name]}
        self._asked_.update(moved)
        return moved

__all__ = ["TiltAPI"]