"""The optimization engine: `OptimizationAPI` expands an `Optimization.yml` space into candidates, sweeps them over walk-forward folds (serially or across worker processes), selects a winner in each fold, elects one across folds and runs it on the held-out window and the full range."""
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from typing import Union

from Library.Market.Tape import ShareAPI
from Library.Strategy.Strategy import StrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Cost import CommissionAPI, SlippageAPI, SpreadAPI, SwapAPI
from Library.System.Selection import ElectionMode, FitnessType, SelectionMode, elect, select
from Library.System.Space import CandidateAPI, SpaceAPI
from Library.Universe.Contract import CommissionType, SlippageType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Memory import ParcelAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Profiler import timer
from Library.Utility.Typing import MISSING, Missing

class OptimizationAPI(BacktestingAPI):
    """Walk-forward optimization of a strategy's parameters, a sibling of `LearningAPI` built on `BacktestingAPI`.

    Each fold's training window is swept stage by stage and round by round; the candidate selected there is scored on the fold's
    validation window, and the election across folds picks the one to deliver. Candidates write nothing: only the elected
    run, over the full range, produces the report, export and plot.
    """

    _CHUNK_: int = 8
    _WORKER_: Union["OptimizationAPI", None] = None

    def __init__(self,
                 strategy: type[StrategyAPI],
                 security: SecurityAPI,
                 timeframe: TimeframeAPI,
                 resolution: Union[str, TimeframeAPI, Missing, None],
                 parameters: Parameter,
                 space: Parameter,
                 start: Union[str, date, datetime],
                 stop: Union[str, date, datetime],
                 account: tuple[str, float, float],
                 spread: Union[tuple[SpreadType, Union[float, Missing, None]], SpreadAPI],
                 commission: Union[tuple[CommissionType, Union[float, Missing, None]], CommissionAPI],
                 swap: Union[tuple[SwapType, Union[float, Missing, None], Union[float, Missing, None]], SwapAPI],
                 slippage: Union[tuple[SlippageType, Union[float, Missing, None]], SlippageAPI, Missing] = MISSING,
                 delay: int = 0,
                 fitness: Union[str, FitnessType] = FitnessType.AnnualizedReturn,
                 selection: Union[str, SelectionMode] = SelectionMode.Best,
                 election: Union[str, ElectionMode] = ElectionMode.Frequency,
                 purge: Union[int, None] = None,
                 embargo: Union[int, None] = None,
                 training: int = 0,
                 validation: int = 0,
                 testing: int = 0,
                 rolling: bool = False,
                 continuous: bool = False,
                 workers: int = 1,
                 risk_free: float = 0.0,
                 benchmark: Union[str, list, None] = None,
                 report: bool = False,
                 export: bool = False,
                 plot: bool = False,
                 run: Union[str, Path, None] = None,
                 description: Union[str, None] = None,
                 readers: int = 32,
                 shelf: Union[dict, Missing] = MISSING,
                 history: Union[dict, Missing] = MISSING,
                 spans: Union[dict, Missing] = MISSING) -> None:
        """Reads the settings of the backtest and of the walk-forward search.

        Args:
            strategy: The strategy class.
            security: The traded security.
            timeframe: The execution timeframe.
            resolution: The walk's resolution, as `BacktestingAPI` reads it.
            parameters: The base parameters every candidate overrides.
            space: The `Optimization` parameters: the sections to search.
            start: The first day of the range.
            stop: The last day of the range.
            account: The account settings, as `BacktestingAPI` reads them.
            spread: The spread settings.
            commission: The commission settings.
            swap: The swap settings.
            slippage: The slippage settings; none when missing.
            delay: The milliseconds an order takes.
            fitness: The score to maximize.
            selection: How a candidate is picked inside a fold.
            election: How one candidate is elected across folds.
            purge: Bars dropped before a window.
            embargo: Bars dropped after a window.
            training: The training window's length.
            validation: The validation window's length.
            testing: The held-out window's length.
            rolling: Whether the training window rolls instead of growing.
            continuous: Whether each fold starts from the previous fold's winner.
            workers: The worker processes; 1 runs serially.
            risk_free: The annual risk-free rate the ratios use.
            benchmark: The benchmark securities of the report.
            report: Whether the elected run prints its report.
            export: Whether the elected run exports its tables.
            plot: Whether the elected run plots.
            run: The run folder.
            description: The run's description.
            readers: The most connections and threads the tape's reads use, divided among the workers.
            shelf: The shared tapes, when this is a worker.
            history: The shared warmup history, when this is a worker.
            spans: The shared execution bars, when this is a worker.

        Raises:
            ValueError: If the run has several securities.
        """
        super().__init__(
            strategy=strategy,
            security=security,
            timeframe=timeframe,
            resolution=resolution,
            parameters=parameters,
            start=start,
            stop=stop,
            account=account,
            spread=spread,
            commission=commission,
            swap=swap,
            slippage=slippage,
            delay=delay,
            risk_free=risk_free,
            benchmark=benchmark,
            report=False,
            export=False,
            plot=False,
            run=run,
            description=description,
            readers=readers,
            shelf=shelf,
            history=history,
            spans=spans
        )
        if self._several_: raise ValueError("Optimization: Refused · Several securities are not supported in Optimization yet")
        self._walk_forward_(deliverables=(report, export, plot), fitness=fitness, selection=selection, election=election, training=training, validation=validation, testing=testing, rolling=rolling, continuous=continuous, purge=purge, embargo=embargo)
        self._space_ = space
        self._workers_ = max(1, int(workers or 1))
        self._pool_: Union[tuple, None] = None
        self._baseline_ = self._parameters_
        self._stages_: list = []
        self._labels_: dict = {}
        self._trials_: int = 0
        self._carried_: dict = {}
        self._winner_: Union[CandidateAPI, None] = None
        self._verdict_: Union[float, None] = None
        self._outcome_: Union[float, None] = None

    def _evaluate_(self, candidate: CandidateAPI, start, stop) -> Union[float, None]:
        """Scores one candidate on a window.

        Args:
            candidate: The candidate.
            start: The window's first moment.
            stop: The window's last moment.

        Returns:
            The fitness, or `None` when the run failed; the failure is logged and the candidate skipped.
        """
        try:
            self._parameters_ = SpaceAPI.apply_candidate(self._baseline_, candidate)
            return self._replay_(start, stop)
        except Exception as error:
            self._log_.warning(lambda error=error, candidate=candidate: f"Candidate Optimization: Skipped ({candidate.index}) · {error}")
            return None

    def _payload_(self, start, stop, history: dict, spans: dict) -> dict:
        """Builds what a worker needs to rebuild this run.

        Args:
            start: The first moment the workers run from.
            stop: The last moment.
            history: The shared warmup history.
            spans: The shared execution bars.

        Returns:
            The backtest's payload with the resolution, the fitness, the reader budget of one worker and the shared tapes.
        """
        return {
            **self._dispatch_(self._baseline_, start, stop),
            "resolution": self._resolution_arg_.UID if isinstance(self._resolution_arg_, TimeframeAPI) else (self._resolution_arg_ if isinstance(self._resolution_arg_, str) else None),
            "fitness": self._fitness_label_,
            "readers": max(1, self._readers_ // self._workers_),
            "shelf": self._shared_.handles() if self._shared_ is not None else [],
            "history": history,
            "spans": spans
        }

    def _sweep_(self, grid: list, start, stop, tracker) -> list:
        """Scores a grid of candidates on a window.

        Args:
            grid: The candidates.
            start: The window's first moment.
            stop: The window's last moment.
            tracker: The progress bar, advanced per candidate.

        Returns:
            The `(candidate, fitness)` pairs, in the order scored.
        """
        ordered = self._ordered_(grid)
        if self._workers_ <= 1 or len(ordered) < 2: return self._serial_(ordered, start, stop, tracker)
        return self._parallel_(ordered, start, stop, tracker)

    @staticmethod
    def _ordered_(grid: list) -> list:
        """Orders candidates by their markets and then their technical parameters, so the ones sharing bars and an indicator setup run consecutively and reuse them.

        Args:
            grid: The candidates.
        """
        return sorted(grid, key=lambda candidate: tuple(repr(sorted(candidate.overrides.get(section, {}).items())) for section in ("MarketManagement", "TechnicalManagement")))

    def _serial_(self, grid: list, start, stop, tracker) -> list:
        """Scores a grid in this process.

        Args:
            grid: The candidates.
            start: The window's first moment.
            stop: The window's last moment.
            tracker: The progress bar, advanced per candidate.
        """
        scored = []
        for candidate in grid:
            scored.append((candidate, self._evaluate_(candidate, start, stop)))
            if tracker is not None: tracker.advance()
        return scored

    def _reach_(self, candidate: CandidateAPI) -> int:
        """Returns the warmup window a candidate needs.

        Args:
            candidate: The candidate.

        Returns:
            The bars, or 0 when its parameters cannot be built.
        """
        try: return self._widest_(SpaceAPI.apply_candidate(self._baseline_, candidate))
        except Exception: return 0

    def _spawns_(self) -> bool:
        """Tells that the run fans out to worker processes when it has more than one."""
        return self._workers_ > 1

    def _release_(self) -> None:
        """Shuts down the worker pool and frees the parcel it was started with; nothing to do without a pool."""
        if self._pool_ is None: return
        pool, parcel = self._pool_[0], self._pool_[1]
        self._pool_ = None
        try: pool.shutdown(wait=True, cancel_futures=True)
        finally: parcel.close()

    def _acquire_(self, start, stop, window: int) -> ProcessPoolExecutor:
        """Returns a worker pool for a window, reusing the current one when it fits.

        The pool is rebuilt only when the window changes or a wider warmup is needed, so every round and stage of a fold shares its warm workers.

        Args:
            start: The window's first moment.
            stop: The window's last moment.
            window: The warmup the candidates need.

        Returns:
            The pool.
        """
        if self._pool_ is not None and self._pool_[2] == (start, stop) and self._pool_[3] >= window: return self._pool_[0]
        self._release_()
        shared = self._shelve_()
        parcel = ParcelAPI(self._payload_(start, stop, self._histories_(shared, [start], window), self._shared_bars_(shared, [(start, stop)])))
        try: pool = ProcessPoolExecutor(max_workers=self._workers_, initializer=OptimizationAPI._prepare_, initargs=(parcel.handle(),))
        except BaseException:
            parcel.close()
            raise
        self._pool_ = (pool, parcel, (start, stop), window)
        return pool

    def _parallel_(self, grid: list, start, stop, tracker) -> list:
        """Scores a grid across the worker pool.

        The parent closes its own database connection first. The grid is cut in chunks of at most eight candidates, never fewer than
        one per worker.

        Args:
            grid: The candidates.
            start: The window's first moment.
            stop: The window's last moment.
            tracker: The progress bar, advanced per candidate.

        Returns:
            The `(candidate, fitness)` pairs by candidate index.
        """
        # The parent's own connection is closed before the pool starts, to stay within the connection budget
        self._disconnect_()
        pool = self._acquire_(start, stop, max(self._reach_(candidate) for candidate in grid))
        candidates = {candidate.index: candidate for candidate in grid}
        scores = {}
        for index, score in pool.map(OptimizationAPI._score_, [(c.index, c.overrides) for c in grid], chunksize=max(1, min(self._CHUNK_, -(-len(grid) // self._workers_)))):
            scores[index] = score
            if tracker is not None: tracker.advance()
        return [(candidates[index], scores.get(index)) for index in sorted(scores)]

    def _stage_(self, fold: int, order: int, stage: dict, winners: list, span: tuple, tracker,
                seeded: Union[dict, None] = None) -> Union[tuple, None]:
        """Searches one stage of the plan on a fold's training window.

        Each round sweeps a grid and selects its best candidate, around which the next, finer round is built.

        Args:
            fold: The fold's number.
            order: The stage's number, from 1.
            stage: The stage's sections.
            winners: The values elected by the earlier stages, which `Result=N` reads.
            span: The training window.
            tracker: The progress bar.
            seeded: The previous fold's choice, which a continuous run starts from.

        Returns:
            The selected candidate, its score, the candidates swept and the values to carry to the next fold; `None` when no candidate produced a fitness.
        """
        space = SpaceAPI.unpack_section(SpaceAPI.resolve_inheritance(stage, winners, order - 1))
        depth = SpaceAPI.rounds_space(space)
        chosen, outcome, width = seeded, None, 0
        # A continuous run seeded from the previous fold skips the coarse round and refines around the previous winner
        for position in range(1 if seeded is not None and depth > 1 else 0, depth):
            grid = SpaceAPI.build_grid(space, chosen, position)
            if not grid: break
            scored = self._sweep_(grid, span[0], span[1], tracker)
            # Trials count every candidate that produced a fitness, across all stages, rounds and folds, since the search compounds its own overfitting
            self._trials_ += sum(1 for _, score in scored if score is not None)
            for candidate, score in scored:
                self._record_(Fold=fold, Stage=order, Round=position + 1, Candidate=candidate.index, Fitness=score, **candidate.settings())
            picked = select(scored, self._selection_, adjacency=SpaceAPI.neighborhoods)
            if picked is None: break
            candidate, score = picked
            chosen = candidate.pinned()
            outcome, width = (candidate, score), width + len(grid)
            if depth > 1:
                self._log_.debug(lambda fold=fold, order=order, round=position + 1, candidate=candidate, score=score, size=len(grid):
                                 f"Round Optimization: Refined ({fold}.{order}.{round}) · {candidate.label()} · {size} Candidates · Train {score:+.4f}")
        if outcome is None:
            self._log_.warning(lambda fold=fold, order=order: f"Stage Optimization: Barren ({fold}.{order}) · No candidate produced a fitness")
            return None
        return outcome[0], outcome[1], width, chosen

    def _fold_(self, fold: int, plan: list, span: tuple, tracker) -> Union[tuple, None]:
        """Searches every stage of the plan on a fold.

        Args:
            fold: The fold's number.
            plan: The stages.
            span: The training window.
            tracker: The progress bar.

        Returns:
            The fold's candidate, holding every stage's overrides, the last stage's score and the trail of stages; `None` when no stage produced one.
        """
        winners, accumulated, trail, score = [], {}, [], None
        for order, stage in enumerate(plan, start=1):
            seeded = self._carried_.get(order) if self._continuous_ else None
            outcome = self._stage_(fold, order, stage, winners, span, tracker, seeded)
            if outcome is None:
                winners.append({})
                continue
            candidate, score, width, chosen = outcome
            self._carried_[order] = chosen
            winners.append(deepcopy(candidate.overrides))
            for section, block in candidate.overrides.items(): accumulated.setdefault(section, {}).update(deepcopy(block))
            trail.append({"Stage": order, "Parameters": candidate.label(), "Training": score, "Candidates": width})
            if len(plan) > 1:
                self._log_.info(lambda fold=fold, order=order, candidate=candidate, score=score, width=width:
                                f"Stage Optimization: Selected ({fold}.{order}) · {candidate.label()} · {width} Candidates · Train {score:+.4f}")
        if not accumulated: return None
        return CandidateAPI(index=fold, overrides=accumulated), score, trail

    @timer
    def run(self) -> None:
        """Optimizes: searches each fold, checks it on its validation window and elects the result."""
        folds, test = self._folds_()
        plan = SpaceAPI.unpack_plan(self._space_)
        budget = SpaceAPI.measure_plan(plan)
        if not budget:
            self._log_.warning(lambda: "Plan Optimization: Empty · No searchable parameters declared")
            return
        self._log_.info(lambda: f"Plan Optimization: Started · {budget} Candidates · {len(plan)} Stages · {len(folds)} Folds · {self._selection_.name}/{self._election_.name}{' · Continuous' if self._continuous_ else ''} · Test {'Yes' if test else 'No'}")
        tracker = ProgressAPI(len(folds) * budget, label=self._identity_(), unit="candidates")
        ProgressAPI.mute()
        try:
            for index, (train, validation) in enumerate(folds, start=1):
                outcome = self._fold_(index, plan, train, tracker)
                if outcome is None:
                    self._log_.warning(lambda index=index: f"Fold Optimization: Barren ({index}) · No candidate produced a fitness")
                    continue
                candidate, score, trail = outcome
                self._labels_[candidate.label()] = candidate
                verified = self._evaluate_(candidate, validation[0], validation[1]) if validation is not None else None
                if validation is not None:
                    self._stitch_(index, candidate.label(), validation, verified, training=score, settings=candidate.settings())
                self._stages_.append({"Fold": index, "Parameters": candidate.label(), "Training": score,
                                      "Validation": verified, "Trail": trail})
                self._log_.info(lambda index=index, candidate=candidate, score=score, verified=verified:
                                f"Fold Optimization: Selected ({index}) · {candidate.label()} · Train {score:+.4f}"
                                + (f" · Validation {verified:+.4f}" if verified is not None else ""))
        finally:
            ProgressAPI.mute(False)
            tracker.close()
            self._release_()
            if self._shared_ is not None: self._shared_.close()
        self._summarize_(test)

    def _elect_(self) -> Union[tuple, None]:
        """Elects the candidate to deliver among the folds' winners.

        Returns:
            The candidate and the evidence for the choice, or `None`. A fold votes with its validation score, or its training score when it has no validation.
        """
        records = [{"Key": stage["Parameters"], "Score": stage["Validation"] if stage["Validation"] is not None else stage["Training"]}
                   for stage in self._stages_]
        chosen = elect(records, self._election_)
        if chosen is None: return None
        key, evidence = chosen
        candidate = self._labels_.get(key)
        return (candidate, evidence) if candidate is not None else None

    def _summarize_(self, test) -> None:
        """Elects the winner, logs the summary and delivers it.

        Args:
            test: The held-out window, or `None`.
        """
        elected = self._elect_()
        if elected is None:
            self._log_.warning(lambda: "Summary Optimization: Empty · No fold produced a selection")
            return
        candidate, evidence = elected
        self._winner_ = candidate
        detail = " · ".join(f"{key} {value}" for key, value in evidence.items())
        self._log_.info(lambda: f"Summary Optimization: Completed · {len(self._stages_)} Folds · {self._trials_} Trials · {detail} · {candidate.label()}")
        self._deliver_(candidate, test)

    def _deliver_(self, candidate: CandidateAPI, test) -> None:
        """Runs the elected candidate on the held-out window and then on the full range.

        The held-out run is the only unbiased score; the full-range run is the one that delivers the report, export and plot.

        Args:
            candidate: The elected candidate.
            test: The held-out window, or `None`.
        """
        if test is None and not any(self._deliverables_): return
        if test is not None:
            self._log_.info(lambda: f"Held Out Optimization: Started · {candidate.label()} · {test[0]:%Y-%m-%d} · {test[1]:%Y-%m-%d}")
            with self.quieted():
                self._verdict_ = self._evaluate_(candidate, test[0], test[1])
            if self._verdict_ is None: self._log_.warning(lambda: "Held Out Optimization: Failed · The elected candidate produced no fitness")
            else: self._log_.info(lambda: f"Held Out Optimization: Completed · {self._fitness_label_} {self._verdict_:+.4f}")
        start, stop = self._range_start_, self._range_stop_
        self._log_.info(lambda: f"Final Optimization: Started · {candidate.label()} · {start:%Y-%m-%d} · {stop:%Y-%m-%d}")
        with self.deliverables(*self._deliverables_):
            self._outcome_ = self._evaluate_(candidate, start, stop)
        if self._outcome_ is None:
            self._log_.warning(lambda: "Final Optimization: Failed · The elected candidate produced no fitness")
            return
        if self._verdict_ is None: self._verdict_ = self._outcome_
        if any(self._deliverables_): self._publish_(self.PARAMETERS, getattr(self._parameters_, "data", None))
        self._log_.info(lambda: f"Final Optimization: Completed · Full Range · {self._fitness_label_} {self._outcome_:+.4f}")

    @property
    def stages(self) -> list:
        """The winner of each fold: its number, parameters, training and validation scores and the stages' trail."""
        return list(self._stages_)

    @property
    def trials(self) -> int:
        """The number of candidates that produced a fitness."""
        return self._trials_

    @property
    def winner(self) -> Union[CandidateAPI, None]:
        """The elected candidate, or `None`."""
        return self._winner_

    @property
    def verdict(self) -> Union[float, None]:
        """The elected candidate's held-out score, or its full-range score when there is no held-out window."""
        return self._verdict_

    @property
    def outcome(self) -> Union[float, None]:
        """The elected candidate's score over the full range."""
        return self._outcome_

    @staticmethod
    def _prepare_(parcel: tuple[str, int]) -> None:
        """Builds the optimization that a worker process scores candidates with.

        Args:
            parcel: The handle of the shared parcel the parent published.
        """
        payload = ParcelAPI.attach(parcel)
        from Library.Logging import LoggingAPI
        log = LoggingAPI("Worker")
        ProgressAPI.mute()
        security, timeframe = OptimizationAPI._worker_(payload, log)
        OptimizationAPI._WORKER_ = OptimizationAPI(
            strategy=payload["strategy"],
            security=security,
            timeframe=timeframe,
            resolution=payload["resolution"] if payload["resolution"] else MISSING,
            parameters=Parameter(payload["parameters"], "."),
            space=Parameter({}, "."),
            start=payload["start"],
            stop=payload["stop"],
            account=payload["account"],
            spread=payload["spread"],
            commission=payload["commission"],
            swap=payload["swap"],
            slippage=payload["slippage"],
            delay=payload["delay"],
            fitness=payload["fitness"],
            risk_free=payload["risk_free"],
            report=False,
            readers=payload["readers"],
            shelf=ShareAPI.attach(payload["shelf"]),
            history=payload["history"],
            spans=payload["spans"]
        )

    @staticmethod
    def _score_(work: tuple) -> tuple:
        """Scores one candidate in a worker.

        Args:
            work: The candidate's index and overrides.

        Returns:
            The index and the fitness, `None` when the worker is not prepared or the run failed.
        """
        index, overrides = work
        if OptimizationAPI._WORKER_ is None: return index, None
        candidate = CandidateAPI(index=index, overrides=overrides)
        return index, OptimizationAPI._WORKER_._evaluate_(candidate, OptimizationAPI._WORKER_._range_start_, OptimizationAPI._WORKER_._range_stop_)

__all__ = ["OptimizationAPI"]