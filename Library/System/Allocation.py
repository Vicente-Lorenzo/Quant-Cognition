"""The search for the weights of a portfolio: `AllocationAPI` proposes them from what each mandate made day by day, proves the rule on days it has not seen and confirms the weights with one full run."""
from collections.abc import Sequence
from datetime import timedelta

import numpy as np
from dateutil.relativedelta import relativedelta

from Library.Logging import VerboseLevel
from Library.Protocol.Action import ActionAPI
from Library.Statistic.Metric import align_series, daily_series
from Library.Statistic.Weight import WeightAPI, WeightType
from Library.Strategy.Syntax import SweepAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Plan import PlanAPI
from Library.System.Selection import ElectionMode, FitnessType, SelectionMode
from Library.Utility.IO import write_yaml

class AllocationAPI(BacktestingAPI):
    """
    Finds the weights of the mandates of a portfolio, a sibling of `OptimizationAPI` built on `BacktestingAPI`.

    One run with the weights of the file tells what a unit of each mandate makes on every day, which is all a rule needs, so its windows cost no further run.
    The weights keep the sum they have in the file and the bounds of its portfolio. A rule that does not beat equal risk over the validation windows gives way to it.
    The held-out window judges the weights once. A last run over the full range, with the weights, shows how far the mandates' limits, volume steps and messages
    take the portfolio from what the days promised.
    """

    WEIGHTS: str = "Allocation.yml"

    def __init__(self, plan: PlanAPI, rule: str | WeightType = WeightType.Risk, training: int = 0, validation: int = 0, testing: int = 0, rolling: bool = False, purge: int | None = None, embargo: int | None = None,
                 margin: float = 10.0, report: bool = False, export: bool | str = False, plot: bool | str = False, **settings) -> None:
        """
        Prepares the backtest of the file.

        Args:
            plan: The file of the mandates.
            rule: The rule that proposes the weights.
            training: The months of a training window; the whole span before the validation when zero.
            validation: The months of a validation window; none when zero, and the rule is then not proven.
            testing: The months held out at the end.
            rolling: Whether the training window moves on instead of growing.
            purge: The days removed before each validation window and before the held-out one.
            embargo: The days left between a fold and the next training window.
            margin: How far the last run may be from what was promised, in percent, before it is warned of.
            report: Whether to print the report of the last run.
            export: Whether, or where, to export its tables.
            plot: Whether, or where, to plot it.
            **settings: The arguments of `BacktestingAPI`.

        Raises:
            ValueError: If the file has a single mandate, or one whose weight is zero, which would tell nothing of what it makes.
        """
        super().__init__(report=False, export=False, plot=False, **settings)
        if len(plan.Mandates) < 2: raise ValueError("Allocation: Refused · One mandate alone has no weight to find")
        idle = next((entry.Name for entry in plan.Mandates if not entry.Weight), None)
        if idle: raise ValueError(f"Allocation: Refused · {idle} has a weight of zero, which tells nothing of what it makes")
        self._walk_forward_(deliverables=(report, export, plot), fitness=FitnessType.AnnualizedReturn, selection=SelectionMode.Best, election=ElectionMode.Last, training=training, validation=validation, testing=testing, rolling=rolling, continuous=False, purge=purge, embargo=embargo)
        self._plan_, self._rule_, self._leeway_ = plan, WeightType.parse(rule), margin
        self._given_: np.ndarray = np.array([entry.Weight for entry in plan.Mandates])
        self._outcome_: dict = {}
        self._itself_: bool = False
        self._yearly_: float = 0.0

    def _weighted_(self, actions: list[ActionAPI], waited: Sequence[ActionAPI] = ()) -> list[ActionAPI]:
        """
        Weighs what the mandates open, and notes whether the portfolio opens anything itself, which no weight touches.

        Args:
            actions: The actions.
            waited: Those among them that were weighed when they were wanted.
        """
        self._itself_ = self._itself_ or any(action.Own and action.ActionID.name.startswith("Open") for action in actions)
        return super()._weighted_(actions, waited)

    def _learn_(self) -> tuple[np.ndarray, np.ndarray]:
        """
        Reads the days of the run that just ended, from the one on which every mandate had begun: before its first bar a mandate makes nothing, which would pass for days without risk.

        Returns:
            The days, and what each mandate made on them, a column each and the account's last.
        """
        track = self.portfolio.Book.EquityCurve.Track
        spine = [stamp for stamp, _ in track]
        worths = []
        for book in (*(mandate.Book for mandate in self.mandates), self.portfolio.Book):
            # Before its first point a mandate stands at the balance it opens with
            closes = daily_series(spine, [book.InitialBalance if value is None else value for value in align_series(spine, book.EquityCurve.Track)])
            worths.append(np.diff(np.array([book.InitialBalance, *closes])))
        dates = np.array(sorted({stamp.date() for stamp in spine}))
        begun, name = max(((mandate.Book.EquityCurve.Track or track)[0][0].date(), mandate.Name) for mandate in self.mandates)
        late = int((dates < begun).sum())
        if late: self._log_.warning(lambda: f"Days Allocation: Cut ({late} of {len(dates)}) · {name} begins on {begun}")
        return dates[late:], np.column_stack(worths)[late:]

    @staticmethod
    def _within_(dates: np.ndarray, window: tuple) -> np.ndarray:
        """
        Tells which days a window holds: those that begin in it, so that two windows in a row share none and the last day of the range has its place.

        Args:
            dates: The days.
            window: Its first moment and the one it ends before.
        """
        begins, (start, stop) = dates.astype("datetime64[us]"), (np.datetime64(moment, "us") for moment in window)
        return (begins >= start) & (begins < stop)

    def _weigh_(self, days: np.ndarray, rule: WeightType) -> np.ndarray:
        """
        Applies a rule to some days.

        Args:
            days: What a unit of each mandate made on them.
            rule: The rule.
        """
        return WeightAPI(days, float(self._given_.sum()), self.portfolio.MinWeight, self.portfolio.MaxWeight).propose(rule)

    def _prove_(self, dates: np.ndarray, days: np.ndarray, folds: list) -> tuple[WeightType, list]:
        """
        Judges the rule against equal risk on the windows after those it learned from.

        Args:
            dates: The days.
            days: What a unit of each mandate made on them.
            folds: The training and validation windows.

        Returns:
            The rule that stands, and a record for each fold.
        """
        records, kept, rival = [], [], []
        for place, (training, validation) in enumerate(folds, start=1):
            if validation is None: continue
            seen, unseen = days[self._within_(dates, training)], days[self._within_(dates, validation)]
            if min(len(seen), len(unseen)) < 2:
                self._log_.warning(lambda place=place: f"Fold Allocation: Skipped ({place}) · Fewer than two days")
                continue
            weights, equal = self._weigh_(seen, self._rule_), self._weigh_(seen, WeightType.Risk)
            kept.append(unseen @ weights)
            rival.append(unseen @ equal)
            scores = [float(WeightAPI.measure(series[:, None], self._rule_, self._yearly_)[0]) for series in (seen @ weights, kept[-1], rival[-1])]
            records.append({"Fold": place, "Start": str(validation[0])[:10], "Stop": str(validation[1])[:10], "Training": round(scores[0], 4), "Validation": round(scores[1], 4), "Risk": round(scores[2], 4), "Weights": self._named_(weights)})
            self._log_.info(lambda place=place, scores=scores: f"Fold Allocation: Judged ({place}) · {self._rule_.name} {scores[1]:+.4f} · Equal Risk {scores[2]:+.4f}")
        if self._rule_ is WeightType.Risk: return self._rule_, records
        if not records:
            self._log_.warning(lambda: f"Rule Allocation: Unproven ({self._rule_.name}) · No window to judge it on")
            return self._rule_, records
        mine, equal = (float(WeightAPI.measure(np.concatenate(series)[:, None], self._rule_, self._yearly_)[0]) for series in (kept, rival))
        stands = mine > equal
        self._log_.info(lambda: f"Rule Allocation: {'Kept' if stands else 'Refused'} ({self._rule_.name}) · {mine:+.4f} over all windows · Equal Risk {equal:+.4f}")
        return self._rule_ if stands else WeightType.Risk, records

    def _named_(self, weights: np.ndarray) -> dict[str, float]:
        """
        Gives each weight its mandate's name, with four decimals where the bounds of the portfolio have no more.

        Args:
            weights: The weights, in the order of the file.
        """
        return {entry.Name: self.portfolio.bound(round(float(weight), 4)) for entry, weight in zip(self._plan_.Mandates, weights)}

    def _reckon_(self, days: np.ndarray) -> dict[str, float]:
        """
        Sums up a series of days.

        Args:
            days: What was made on each.

        Returns:
            The net result, the yearly Sharpe ratio and the largest fall.
        """
        return {"Net": round(float(days.sum()), 2), "Sharpe": round(float(WeightAPI.measure(days[:, None], WeightType.Sharpe, self._yearly_)[0]), 4), "Fall": round(-float(WeightAPI.measure(days[:, None], WeightType.Drawdown)[0]), 2)}

    def run(self) -> None:
        """
        Finds the weights and delivers the run made with them.

        Raises:
            ValueError: If the portfolio moves the weights itself, for its days then belong to no weight, or opens positions itself, which no weight touches,
                or if the training holds fewer than two days.
        """
        folds, test = self._folds_()
        self._log_.info(lambda: f"Plan Allocation: Started · {len(self.mandates)} Mandates · Rule {self._rule_.name} · {sum(validation is not None for _, validation in folds)} Folds · Test {'Yes' if test else 'No'}")
        with self.quieted(): self.deploy()
        if any(mandate.Weight != weight for mandate, weight in zip(self.mandates, self._given_)): raise ValueError("Allocation: Refused · The portfolio moves the weights itself, so its days tell nothing of the ones in the file")
        if self._itself_: raise ValueError("Allocation: Refused · The portfolio opens positions itself, and no weight touches those")
        dates, made = self._learn_()
        if len(dates) < 2: raise ValueError("Allocation: Refused · The mandates share fewer than two days")
        # A market that opens on Sundays has more days in a year than one that does not
        self._yearly_ = 365.0 * len(dates) / ((dates[-1] - dates[0]).days + 1)
        days = made[:, :-1] / self._given_
        rule, records = self._prove_(dates, days, folds)
        stop = test[0] if test else self._range_stop_
        # The last training window ends where the held-out one starts, so the weights that are delivered are the ones judged there
        start = max(self._range_start_, stop - relativedelta(months=self._training_)) if self._rolling_ and self._training_ > 0 else self._range_start_
        # A position may be held into the window that judges the weights, so the days right before it teach nothing
        if test and self._purge_: stop -= timedelta(days=self._purge_)
        seen = days[self._within_(dates, (start, stop))]
        if len(seen) < 2: raise ValueError("Allocation: Refused · The training holds fewer than two days")
        weights = self._weigh_(seen, rule)
        named = self._named_(weights)
        self._outcome_ = {"Rule": {"Asked": self._rule_.name, "Kept": rule.name}, "Weights": {name: {"Given": float(given), "Found": found} for (name, found), given in zip(named.items(), self._given_)}, "Folds": records}
        self._log_.info(lambda: f"Weights Allocation: Found ({rule.name}) · {' · '.join(f'{name} {weight:g}' for name, weight in named.items())}")
        if test:
            unseen = days[self._within_(dates, test)]
            if len(unseen) > 1:
                self._outcome_["Test"] = {name: self._reckon_(unseen @ each) for name, each in (("Found", weights), ("Risk", self._weigh_(seen, WeightType.Risk)), ("Given", self._given_))}
                sharpes = " · ".join(f"{name} {each['Sharpe']:+.4f}" for name, each in self._outcome_["Test"].items())
                self._log_.info(lambda: f"Held Out Allocation: Completed · Sharpe {sharpes}")
        self._confirm_(days, np.array(list(named.values())))

    def _confirm_(self, days: np.ndarray, weights: np.ndarray) -> None:
        """
        Runs the full range with the weights, compares it with what the days promised and writes the weights.

        Args:
            days: What a unit of each mandate made on every day of the first run.
            weights: The weights, as they are written.
        """
        promised, self._mandate_weights_ = self._reckon_(days @ weights), tuple(float(weight) for weight in weights)
        with self.deliverables(*self._deliverables_): self._replay_(self._range_start_, self._range_stop_)
        with self.quieted(VerboseLevel.Error): made = self._reckon_(self._learn_()[1][:, -1])
        scale = max(abs(promised["Net"]), promised["Fall"])
        apart = 100.0 * max(abs(made["Net"] - promised["Net"]), abs(made["Fall"] - promised["Fall"])) / scale if scale else 0.0
        self._outcome_["Confirmation"] = {"Promised": promised, "Made": made, "Apart": round(apart, 2)}
        told = lambda: f"Confirmation Allocation: {'Close' if apart <= self._leeway_ else 'Apart'} · {apart:.1f}% · Net {made['Net']:+.2f} for {promised['Net']:+.2f} · Fall {made['Fall']:.2f} for {promised['Fall']:.2f}"
        if apart <= self._leeway_: self._log_.info(told)
        else: self._log_.warning(told)
        self._publish_(self.WEIGHTS, self._outcome_)
        if self._run_ is not None: self._output_(self.PORTFOLIO, lambda path, content, safe: write_yaml(path, content, safe=safe, sets=SweepAPI), self._plan_.weighted(dict(zip(self._names_, self._mandate_weights_))))

    @property
    def outcome(self) -> dict:
        """The rule asked and kept, the weight given and found of each mandate, the folds, the held-out window and the confirmation."""
        return self._outcome_

__all__ = ["AllocationAPI"]