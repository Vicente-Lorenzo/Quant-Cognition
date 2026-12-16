"""The learning engine: `LearningAPI` trains a DRL strategy (DDPG) over walk-forward folds and seeds, scores each episode on the fold's validation window, keeps the weights of the elected episode, fold and seed, and runs them on the held-out window and the full range.

The `_Frozen*API_` classes replay indicator values computed once, so the many passes over one window do not recompute them.
"""
from __future__ import annotations

import math
import os
import torch

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Union, TYPE_CHECKING

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI
from Library.Market.Tape import ShareAPI
from Library.Statistic.Label import (
    CALMARRATIOANN,
    MAXEQUITYDRAWDOWNPERC,
    NETRETURNANNPERC,
    NETRETURNPERC,
    NET_BUY_AGGREGATED,
    NET_SELL_AGGREGATED,
    SHARPERATIOANN,
    SORTINORATIOANN,
    TOTALTRADESVALUE
)
from Library.Strategy.Hybrid.DDPG import DDPGStrategyAPI
from Library.Strategy.Model.Reward import RewardType
from Library.Strategy.Markets import MarketsAPI
from Library.System.Backtesting import BacktestingAPI, DatasetAPI
from Library.System.Selection import ElectionMode, FitnessType, SelectionMode, elect, select
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Utility.Datetime import utc_now, STAMP
from Library.Utility.IO import copy, copy_tree, mkdir, remove, write_json
from Library.Utility.Memory import ParcelAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Profiler import timer
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Strategy.Strategy import StrategyAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Timeframe import TimeframeAPI

class _FrozenResultAPI_:
    """The values of one indicator computed ahead, read at a shared cursor in place of a live result."""

    def __init__(self, values: np.ndarray, cursor: list, start: int) -> None:
        """Wraps the precomputed values.

        Args:
            values: The indicator's values, the warmup first.
            cursor: A one-item list holding the number of bars advanced, shared by all the indicators of a set.
            start: The position of the first executed bar in the values.
        """
        self._values_ = values
        self._cursor_ = cursor
        self._start_ = start

    def last(self, shift: int = 0, dataframe: bool = False):
        """Reads the value at the cursor, as a live result's `last` does.

        Args:
            shift: How many bars back to read.
            dataframe: Unused; kept to match the live result's signature.

        Returns:
            The value, or `None` when it lies outside the values or is not a number.
        """
        index = self._start_ + self._cursor_[0] - shift
        if index < 0 or index >= self._values_.size: return None
        value = self._values_[index]
        return None if value is None or (isinstance(value, float) and math.isnan(value)) else float(value)

class _FrozenIndicatorAPI_:
    """One indicator whose result is frozen: its name, its window and a `Result` to read."""

    def __init__(self, name: str, values: np.ndarray, cursor: list, start: int, window: Union[int, None]) -> None:
        """Wraps the precomputed values of an indicator.

        Args:
            name: The indicator's name.
            values: The indicator's values.
            cursor: The shared cursor.
            start: The position of the first executed bar in the values.
            window: The bars the indicator needs before its first value.
        """
        self.Name = name
        self.Window = window
        self.Result = _FrozenResultAPI_(values, cursor, start)

class _FrozenTechnicalAPI_:
    """A set of frozen indicators that stands in for a strategy's technical indicators.

    Advancing it moves one cursor shared by every indicator, and each is reachable by name.
    """

    def __init__(self, results: dict) -> None:
        """Builds the set.

        Args:
            results: For each indicator name, its values, the position of the first executed bar and its window.
        """
        self._cursor_ = [-1]
        self._named_ = {}
        self._indicators_ = []
        for name, (values, start, window) in results.items():
            indicator = _FrozenIndicatorAPI_(name, values, self._cursor_, start, window)
            self._indicators_.append(indicator)
            setattr(self, name, indicator)

    def init_data(self, market=None) -> None:
        """Rewinds the cursor, as a live indicator set does when the market initializes.

        Args:
            market: Unused.
        """
        self._cursor_[0] = -1

    def update_data(self, market=None) -> None:
        """Advances the cursor by one bar, as a live indicator set does when a bar closes.

        Args:
            market: Unused.
        """
        self._cursor_[0] += 1

    def update_offset(self, offset: int = 1) -> None:
        """Does nothing: a frozen set has no offset to move.

        Args:
            offset: Unused.
        """
        pass

    def __getattr__(self, name: str) -> Any:
        """Resolves an indicator by name once ordinary lookup has failed.

        Args:
            name: The attribute.

        Returns:
            The named indicator.

        Raises:
            AttributeError: If no indicator or market has that name.
        """
        named = self.__dict__.get("_named_")
        if named is not None and name in named: return named[name]
        raise AttributeError(f"{type(self).__name__} has no attribute or market {name!r}")

class LearningAPI(BacktestingAPI):
    """Trains a reinforcement-learning strategy by replaying it over walk-forward folds, a sibling of `OptimizationAPI`.

    Each fold trains for a number of episodes: a training pass over the training window, then a pass over the validation
    window that scores the episode. The selection mode picks the episode kept in each fold and the election mode the fold
    whose weights are kept; several seeds can run in worker processes, and the best seed is promoted. The elected weights run
    on the held-out window and over the full range, which is the run that delivers. Indicator values and datasets are computed
    once per window and replayed, so a pass costs little more than the strategy itself.
    """

    _RESERVED_ = ("Fold ", "Episode ")

    def __init__(self,
                 strategy: type[StrategyAPI],
                 security: SecurityAPI,
                 timeframe: TimeframeAPI,
                 parameters: Parameter,
                 start: Union[str, date, datetime],
                 stop: Union[str, date, datetime],
                 account: tuple[str, float, float],
                 spread: tuple[SpreadType, Union[float, Missing, None]],
                 commission: tuple[CommissionType, Union[float, Missing, None]],
                 swap: tuple[SwapType, Union[float, Missing, None], Union[float, Missing, None]],
                 reward: Union[str, RewardType],
                 episodes: int,
                 epochs: int = 1,
                 gradient_frequency: int = 1,
                 gradient_steps: int = 1,
                 purge: Union[int, None] = None,
                 embargo: Union[int, None] = None,
                 training: int = 0,
                 validation: int = 0,
                 testing: int = 0,
                 rolling: bool = False,
                 continuous: bool = False,
                 fitness: Union[str, FitnessType] = FitnessType.AnnualizedReturn,
                 selection: Union[str, SelectionMode] = SelectionMode.Best,
                 election: Union[str, ElectionMode] = ElectionMode.Last,
                 patience: int = 0,
                 activity: int = 0,
                 balance: int = 0,
                 ratio: float = 0.0,
                 mirror: bool = False,
                 mirror_ratio: float = 0.5,
                 final: bool = False,
                 seed: Union[int, None] = None,
                 seeds: int = 1,
                 workers: int = 1,
                 threads: Union[int, None] = None,
                 risk_free: float = 0.0,
                 benchmark: Union[str, list, None] = None,
                 report: bool = True,
                 export: bool = True,
                 plot: bool = False,
                 run: Union[str, Path, None] = None,
                 description: Union[str, None] = None,
                 readers: int = 32,
                 shelf: Union[dict, Missing] = MISSING,
                 history: Union[dict, Missing] = MISSING) -> None:
        """Reads the settings of the backtest and of the training.

        Args:
            strategy: The strategy class, a DDPG one.
            security: The traded security.
            timeframe: The execution timeframe, also the walk's resolution.
            parameters: The resolved parameters.
            start: The first day of the range.
            stop: The last day of the range.
            account: The account settings, as `BacktestingAPI` reads them.
            spread: The spread settings.
            commission: The commission settings.
            swap: The swap settings.
            reward: The reward type or its name.
            episodes: The most episodes per fold.
            epochs: The gradient epochs per training pass.
            gradient_frequency: The bars between gradient updates.
            gradient_steps: The gradient steps per update.
            purge: Bars dropped before a window.
            embargo: Bars dropped after a window.
            training: The training window's length.
            validation: The validation window's length.
            testing: The held-out window's length.
            rolling: Whether the training window rolls instead of growing.
            continuous: Whether each fold starts from the weights of the previous one.
            fitness: The score of an episode.
            selection: How the episode kept in a fold is picked.
            election: How the fold whose weights are kept is elected.
            patience: Stops a fold after this many episodes without improvement; 0 disables it.
            activity: The fewest trades a validation pass needs for its episode to be eligible; 0 disables it.
            balance: The fewest bars in each direction a validation pass needs to be eligible; 0 disables it.
            ratio: The smaller direction's least share of the larger one's bars; 0 disables it.
            mirror: Whether some training passes run on the price-mirrored window.
            mirror_ratio: The share of episodes that train on the mirrored window.
            final: Whether the weights of the last episode are saved every episode.
            seed: The first seed.
            seeds: The number of seeds; the seeds are consecutive.
            workers: The worker processes that train seeds in parallel.
            threads: The torch threads of a process; the cores divided among the workers when missing.
            risk_free: The annual risk-free rate the ratios use.
            benchmark: The benchmark securities of the report.
            report: Whether the final run prints its report.
            export: Whether the final run exports its tables.
            plot: Whether the final run plots.
            run: The run folder.
            description: The run's description.
            readers: The most connections and threads the tape's reads use, divided among the workers.
            shelf: The shared tapes, when this is a worker.
            history: The shared warmup history, when this is a worker.

        Raises:
            ValueError: If the run has several securities.
        """
        super().__init__(strategy=strategy, security=security, timeframe=timeframe, resolution=timeframe, parameters=parameters, start=start, stop=stop, account=account, spread=spread, commission=commission, swap=swap, risk_free=risk_free, benchmark=benchmark, report=False, export=False, plot=False, run=run, description=description, readers=readers, shelf=shelf, history=history)
        if self._several_: raise ValueError("Learning: Refused · Several securities are not supported in Learning yet")
        self._walk_forward_(deliverables=(report, export, plot), fitness=fitness, selection=selection, election=election, training=training, validation=validation, testing=testing, rolling=rolling, continuous=continuous, purge=purge, embargo=embargo)
        self._reward_type_: RewardType = RewardType.parse(reward)
        self._episodes_: int = episodes
        self._tracker_: Union[ProgressAPI, None] = None
        self._epochs_: int = epochs
        self._gradient_frequency_: int = gradient_frequency
        self._gradient_steps_: int = gradient_steps
        self._patience_: int = patience
        self._activity_: int = activity
        self._balance_: int = balance
        self._ratio_: float = ratio
        self._mirror_: bool = mirror
        self._mirror_ratio_: float = mirror_ratio
        self._final_: bool = final
        self._seed_: Union[int, None] = seed
        self._seeds_: int = seeds
        self._workers_: int = workers
        self._threads_: Union[int, None] = threads
        self._weights_: Path = self._weights_directory_()
        self._tapes_: dict = {}
        self._frozen_: dict = {}
        self._mirroring_: bool = False

    def _connect_(self) -> None:
        """Connects the backtest and swaps the strategy's indicators for frozen ones when their values were computed ahead.

        Raises:
            ValueError: If the strategy has several markets.
        """
        if len(MarketsAPI.declare(self._parameters_.MarketManagement, self._timeframe_.UID)) > 1: raise ValueError("Learning: Refused · Several markets in one strategy are not supported in Learning yet")
        super()._connect_()
        dataset = getattr(self, "_dataset_", None)
        if dataset is not None and not dataset.IndicatorResults:
            results = self._thaw_(self._start_, self._mirroring_, len(dataset.ExecutionBars))
            if results: dataset = self._dataset_ = replace(dataset, IndicatorResults=results)
        if dataset is not None and dataset.IndicatorResults:
            frozen = _FrozenTechnicalAPI_(dataset.IndicatorResults)
            self.indicator.Technical = frozen
            self.technical = frozen
            self._name_markets_()

    def _weights_directory_(self) -> Path:
        """Creates the folder the weights are kept in.

        Returns:
            The run's `Output/Weights` folder, or a folder named after the security, timeframe and strategy beside the strategy's default weights.
        """
        directory = self._run_ / self.OUTPUT / "Weights" if self._run_ is not None else DDPGStrategyAPI._DEFAULT_WEIGHTS_ / f"{self._security_.UID} {self._timeframe_.UID} {self._strategy_.__name__}"
        mkdir(directory)
        return directory

    def _net_return_(self) -> float:
        """Returns the run's net return in percent."""
        return self._metric_(NETRETURNPERC)

    def _trades_(self) -> float:
        """Returns the number of trades of the run."""
        return self._metric_(TOTALTRADESVALUE)

    def _exposure_directions_(self) -> tuple[float, float]:
        """Returns the bars the strategy spent long and short.

        Returns:
            The long and the short bars, 0 and 0 without a strategy.
        """
        strategy = self.strategy
        if strategy is None: return 0.0, 0.0
        return float(strategy._long_bars_), float(strategy._short_bars_)

    def _pass_(self, start: datetime, stop: datetime, training: bool, mirror: bool = False) -> float:
        """Replays the strategy over a window, training it or not, and scores it.

        The dataset of each window (and of its mirror) is kept with its indicator values, so later passes over it reuse them.

        Args:
            start: The window's first moment.
            stop: The window's last moment.
            training: Whether the agent learns during the pass.
            mirror: Whether to run on the window with its prices mirrored.

        Returns:
            The fitness of the pass.
        """
        self._strategy_.Training = training
        key = (start, stop, mirror)
        if mirror and key not in self._tapes_:
            source = self._tapes_.get((start, stop, False))
            if source is not None: self._tapes_[key] = self._mirror_dataset_(source)
        dataset = self._tapes_.get(key)
        self._mirroring_ = mirror and dataset is not None
        self.inject(dataset)
        try: score = self._replay_(start, stop)
        finally: self._mirroring_ = False
        if dataset is None or dataset.IndicatorResults is None:
            extracted = self.extract()
            self._tapes_[key] = extracted if extracted.IndicatorResults else replace(extracted, IndicatorResults=self._capture_())
        return score

    def _thaw_(self, start: datetime, mirror: bool, total: int) -> Union[dict, None]:
        """Takes the frozen indicator values of a window.

        Args:
            start: The window's first moment.
            mirror: Whether the window is the mirrored one.
            total: The number of executed bars the run needs.

        Returns:
            The values cut to the run's length, or `None` when none were frozen or the run is longer than they are.
        """
        frozen = self._frozen_.get((start, mirror))
        if frozen is None or not total or total > frozen[1]: return None
        return {name: (values[:offset + total], offset, window) for name, (values, offset, window) in frozen[0].items()}

    def _freeze_(self, folds: list, test: Union[tuple, None]) -> dict:
        """Computes the indicator values of every window once, before the seeds start.

        For each window start it runs one pass over the longest window beginning there, which every shorter one reads a prefix of, and
        likewise for the mirrored training window. Caches are cleared after each so the tapes are released.

        Args:
            folds: The folds' windows.
            test: The held-out window, or `None`.

        Returns:
            The values and the executed bars by `(start, mirror)`.
        """
        spans = {}
        for window in [window for fold in folds for window in fold if window is not None] + ([test] if test is not None else []):
            spans[window[0]] = max(spans.get(window[0], window[1]), window[1])
        mirrors = {}
        if self._mirror_:
            for train, _ in folds: mirrors[train[0]] = max(mirrors.get(train[0], train[1]), train[1])
        frozen = {}
        for start, stop in spans.items():
            self._pass_(start, stop, False)
            dataset = self._tapes_[(start, stop, False)]
            frozen[(start, False)] = (dataset.IndicatorResults, len(dataset.ExecutionBars))
            if start in mirrors:
                if mirrors[start] != stop: self._pass_(start, mirrors[start], False)
                self._pass_(start, mirrors[start], False, mirror=True)
                dataset = self._tapes_[(start, mirrors[start], True)]
                frozen[(start, True)] = (dataset.IndicatorResults, len(dataset.ExecutionBars))
            # The window's tape is released once its indicators are frozen
            self._tapes_.clear()
            self._PRELOAD_CACHE_.clear()
            self._TAPE_CACHE_.clear()
        self._restore_()
        self._log_.info(lambda: f"Frozen Learning: Published · {len(frozen)} Windows · {sum(len(results[0] or {}) for results in frozen.values())} Indicators")
        return frozen

    @staticmethod
    def _mirror_frame_(frame: Union[pl.DataFrame, None], anchor: float, base: bool = False, quote: bool = False) -> Union[pl.DataFrame, None]:
        """Mirrors the prices of a table of bars around an anchor.

        A price `p` becomes `anchor / p`, so a rise becomes a fall of the same proportion; highs and lows swap, as do asks and bids, and
        the conversions follow when the account asset is the base or the quote.

        Args:
            frame: The bars, as rows, or `None`.
            anchor: The square of the first close.
            base: Whether the account asset is the quote, so the base conversion is the mirrored pair.
            quote: Whether the account asset is the base, so the quote conversion is the mirrored pair.

        Returns:
            The mirrored table.
        """
        if frame is None or frame.is_empty(): return frame
        columns, swap = [], {"HighPoint": "LowPoint", "LowPoint": "HighPoint", "AskTick": "BidTick", "MidTick": "MidTick", "BidTick": "AskTick"}
        for point in ("GapPoint", "OpenPoint", "HighPoint", "LowPoint", "ClosePoint"):
            for side in ("AskTick", "MidTick", "BidTick"):
                prefix, source = f"{point}.{side}", f"{swap.get(point, point)}.{swap[side]}"
                if f"{prefix}.Ask" not in frame.columns: continue
                columns.append((anchor / pl.col(f"{source}.Bid")).alias(f"{prefix}.Ask"))
                columns.append((anchor / pl.col(f"{source}.Ask")).alias(f"{prefix}.Bid"))
                columns.append(pl.col(f"{source}.Timestamp").alias(f"{prefix}.Timestamp"))
                if f"{prefix}.Volume" in frame.columns: columns.append(pl.col(f"{source}.Volume").alias(f"{prefix}.Volume"))
                derived = {"AskBaseConversion": anchor / pl.col(f"{source}.Bid"), "BidBaseConversion": anchor / pl.col(f"{source}.Ask")} if base else {}
                if quote: derived.update({"AskQuoteConversion": pl.col(f"{source}.Ask") / anchor, "BidQuoteConversion": pl.col(f"{source}.Bid") / anchor})
                for conversion in ("AskBaseConversion", "BidBaseConversion", "AskQuoteConversion", "BidQuoteConversion"):
                    if f"{prefix}.{conversion}" in frame.columns: columns.append(derived.get(conversion, pl.col(f"{source}.{conversion}")).alias(f"{prefix}.{conversion}"))
        return frame.with_columns(columns)

    def _mirror_dataset_(self, dataset: DatasetAPI) -> DatasetAPI:
        """Builds the mirrored version of a dataset: the warmup and the executed bars with inverted prices.

        Args:
            dataset: The dataset.

        Returns:
            The mirrored dataset, without indicator values.
        """
        rows = dataset.ExecutionRows if dataset.ExecutionRows is not None else None
        warmup = dataset.WarmupBars
        source = warmup if warmup is not None and warmup.height else rows
        anchor_price = source[str(BarAPI.OID.ClosePoint.BidTick.Bid)][0] if source is not None and source.height else 1.0
        # Mirroring prices as anchor / price keeps the first close at the same level, so only the direction of the moves flips
        anchor = anchor_price * anchor_price
        base, quote = self._account_asset_ == self._quote_asset_, self._account_asset_ == self._base_asset_
        mirrored_warmup = self._mirror_frame_(warmup, anchor, base, quote)
        mirrored_rows = self._mirror_frame_(rows, anchor, base, quote)
        bars = [self._row_to_bar_(row) for row in mirrored_rows.iter_rows(named=True)] if mirrored_rows is not None else list(dataset.ExecutionBars)
        return replace(dataset, WarmupBars=mirrored_warmup, ExecutionRows=mirrored_rows, ExecutionBars=bars, IndicatorResults=None)

    def _capture_(self) -> Union[dict, None]:
        """Collects the indicator values of the pass that just ran, to freeze them.

        Returns:
            For each indicator, its values, the position of the first executed bar and its window; `None` when there are none.
        """
        indicators = getattr(self.technical, "_indicators_", None)
        if not indicators: return None
        closed = max(0, len(self._dataset_.ExecutionBars) - 1)
        results = {}
        for indicator in indicators:
            values = indicator.Result.dataframe().to_numpy()
            results[indicator.Name] = (values, max(0, values.size - closed), getattr(indicator, "Window", None))
        return results or None

    def _configure_(self, seed: Union[int, None], weights: Path) -> None:
        """Sets the strategy up for training.

        Args:
            seed: The agent's seed.
            weights: The folder its weights live in.
        """
        self._strategy_.Training = True
        self._strategy_.Reward = self._reward_type_
        self._strategy_.Epochs = self._epochs_
        self._strategy_.GradientFrequency = self._gradient_frequency_
        self._strategy_.GradientSteps = self._gradient_steps_
        self._strategy_.Seed = seed
        self._strategy_.Weights = weights
        self._strategy_.Agent = None

    def _restore_(self) -> None:
        """Takes the strategy out of training and drops its agent."""
        self._strategy_.Training = False
        self._strategy_.Agent = None

    @classmethod
    def _stash_(cls, directory: Path, label: str) -> Path:
        """Copies the current weights into a labeled folder of the weights directory.

        Args:
            directory: The weights directory.
            label: The folder's name.

        Returns:
            The folder; one kept from before is replaced.
        """
        target = directory / label
        remove(target)
        mkdir(target)
        for item in directory.iterdir():
            if item.is_dir() and not item.name.startswith(cls._RESERVED_): copy_tree(target / item.name, item, safe=False)
        if (directory / DDPGStrategyAPI.LAYOUT).is_file(): copy(target / DDPGStrategyAPI.LAYOUT, directory / DDPGStrategyAPI.LAYOUT, safe=False)
        return target

    @classmethod
    def _archive_(cls, directory: Path, index: int) -> None:
        """Keeps the current weights as a fold's.

        Args:
            directory: The weights directory.
            index: The fold's number.
        """
        cls._stash_(directory, f"Fold {index}")

    @classmethod
    def _revive_(cls, directory: Path, label: str) -> bool:
        """Makes a labeled stash the current weights.

        Args:
            directory: The weights directory.
            label: The stash's folder name.

        Returns:
            Whether the stash exists.
        """
        source = directory / label
        if not source.is_dir(): return False
        for item in source.iterdir():
            if item.is_dir(): copy_tree(directory / item.name, item, safe=False)
            else: copy(directory / item.name, item, safe=False)
        return True

    def _promote_(self, source: Path) -> None:
        """Copies the weights of the best seed into the run's weights folder.

        Args:
            source: The best seed's folder.
        """
        copy_tree(self._weights_, source, ignore=("Fold *",), merge=True, safe=False)
        self._log_.info(lambda: f"Checkpoint Learning: Promoted · From {source} · To {self._weights_}")

    def _export_weights_(self) -> None:
        """Copies the weights of a run with no folder to a folder beside its parameters, named after the strategy and the time."""
        if self._run_ is not None:
            self._log_.info(lambda: f"Weights Learning: Exported · To {self._weights_}")
            return
        directory = self._parameters_.path.parent / f"{self._strategy_.key()} {utc_now():{STAMP}}"
        copy_tree(directory, self._weights_, ignore=("Seed *", "Fold *"), merge=True, safe=False)
        self._log_.info(lambda: f"Weights Learning: Exported · To {directory}")

    @staticmethod
    def _starts_(folds: list, test: Union[tuple, None]) -> list:
        """Lists the first moment of every window of the folds and of the held-out window.

        Args:
            folds: The folds' windows.
            test: The held-out window, or `None`.
        """
        return [window[0] for fold in folds for window in fold if window is not None] + ([test[0]] if test is not None else [])

    def _spawns_(self) -> bool:
        """Tells that the run fans out to worker processes when it trains several seeds with several workers."""
        return self._workers_ > 1 and self._seeds_ > 1

    def _payload_(self, seed: Union[int, None], directory: Path, folds: list, test: Union[tuple, None], shelf: list, history: dict, frozen: Union[tuple, Missing] = MISSING) -> dict:
        """Builds what a worker needs to train one seed.

        Args:
            seed: The seed.
            directory: The folder for the seed's weights.
            folds: The folds' windows.
            test: The held-out window, or `None`.
            shelf: The handles of the shared tapes.
            history: The shared warmup history.
            frozen: The handle of the frozen indicator values.

        Returns:
            The backtest's payload with the training settings, the thread count and the reader budget of one worker.
        """
        return {
            **self._dispatch_(self._parameters_, self._range_start_, self._range_stop_),
            "reward": self._reward_type_,
            "episodes": self._episodes_,
            "epochs": self._epochs_,
            "gradient_frequency": self._gradient_frequency_,
            "gradient_steps": self._gradient_steps_,
            "training": self._training_,
            "validation": self._validation_,
            "testing": self._testing_,
            "rolling": self._rolling_,
            "continuous": self._continuous_,
            "fitness": self._fitness_label_,
            "selection": self._selection_.name,
            "election": self._election_.name,
            "patience": self._patience_,
            "activity": self._activity_,
            "balance": self._balance_,
            "ratio": self._ratio_,
            "mirror": self._mirror_,
            "mirror_ratio": self._mirror_ratio_,
            "final": self._final_,
            "seed": seed,
            "weights": str(directory),
            "folds": folds,
            "test": test,
            "threads": self._threads_ if self._threads_ else max(1, (os.cpu_count() or self._workers_) // self._workers_),
            "readers": max(1, self._readers_ // self._workers_),
            "shelf": shelf,
            "history": history,
            "frozen": frozen
        }

    def _full_range_(self) -> Union[dict, None]:
        """Runs the elected weights over the whole range, which is the run that delivers.

        Returns:
            The range and its statistics: returns, ratios, drawdown, trades and the bars long and short.
        """
        self._restore_()
        self._strategy_.Weights = self._weights_
        try:
            with self.deliverables(*self._deliverables_):
                self._pass_(self._range_start_, self._range_stop_, False)
        finally:
            self._strategy_.Weights = None
        return {
            "Start": self._range_start_.isoformat(),
            "Stop": self._range_stop_.isoformat(),
            "NetReturn": self._net_return_(),
            "AccountReturn": self._account_return_() * 100.0 if self.book is not None and self.book.InitialBalance else None,
            "AnnualizedReturn": self._metric_(NETRETURNANNPERC),
            "Sharpe": self._metric_(SHARPERATIOANN),
            "Sortino": self._metric_(SORTINORATIOANN),
            "Calmar": self._metric_(CALMARRATIOANN),
            "MaxDrawdown": self._metric_(MAXEQUITYDRAWDOWNPERC),
            "Trades": self._metric_(TOTALTRADESVALUE),
            "BuyTrades": self._metric_(TOTALTRADESVALUE, NET_BUY_AGGREGATED),
            "SellTrades": self._metric_(TOTALTRADESVALUE, NET_SELL_AGGREGATED),
            "LongBars": self._exposure_directions_()[0],
            "ShortBars": self._exposure_directions_()[1]
        }

    def _manifest_(self, results: list, best: Union[float, None], full_range: Union[dict, None] = None) -> None:
        """Writes the manifest of the training next to the weights.

        Args:
            results: The result of each seed.
            best: The best seed's metric.
            full_range: The full-range statistics.
        """
        manifest = {
            "Strategy": self._strategy_.__name__,
            "Security": str(self._security_.UID),
            "Timeframe": str(self._timeframe_.UID),
            "Start": self._range_start_.isoformat(),
            "Stop": self._range_stop_.isoformat(),
            "Reward": self._reward_type_.name,
            "RewardScale": self.strategy._reward_._scale_,
            "Episodes": self._episodes_,
            "Epochs": self._epochs_,
            "GradientFrequency": self._gradient_frequency_,
            "GradientSteps": self._gradient_steps_,
            "Training": self._training_,
            "Validation": self._validation_,
            "Testing": self._testing_,
            "Rolling": self._rolling_,
            "Continuous": self._continuous_,
            "Fitness": self._fitness_label_,
            "Patience": self._patience_,
            "Activity": self._activity_,
            "Balance": self._balance_,
            "Ratio": self._ratio_,
            "Mirror": self._mirror_,
            "MirrorRatio": self._mirror_ratio_,
            "Final": self._final_,
            "Seeds": self._seeds_,
            "Workers": self._workers_,
            "Threads": self._threads_,
            "Selection": self._selection_.name,
            "Election": self._election_.name,
            "ObservationShape": self.strategy._observation_.shape(),
            "ActionShape": self._strategy_._ACTION_SHAPE_,
            "RiskPercentage": self.strategy._risk_percentage_,
            "ATRScale": self.strategy._atr_scale_,
            "DirectionalEntryThreshold": list(self.strategy.DirectionalEntryThreshold),
            "DirectionalExitThreshold": list(self.strategy.DirectionalExitThreshold),
            "Best": best,
            "Elected": next((result["Seed"] for result in results if result["Metric"] == best), None),
            "FullRange": full_range,
            "Results": [{key: value for key, value in result.items() if key != "Stitched"} for result in results],
            "Weights": str(self._weights_)
        }
        path = self._weights_ / f"{self._strategy_.__name__} Manifest.json"
        write_json(path, manifest, safe=False)
        self._log_.info(lambda: f"Manifest Learning: Saved · {path}")

    def _train_seed_(self, seed: Union[int, None], directory: Path, folds: list, test: Union[tuple, None]) -> dict:
        """Trains one seed over every fold and scores it on the held-out window.

        Each fold trains episode by episode, stops early after `patience` stale ones and keeps the episode its selection mode picks.
        An episode is eligible only if its validation pass was active and balanced enough, and an eligible one always beats an ineligible one.
        The fold's weights are archived, and the election across folds restores the elected fold's.

        Args:
            seed: The seed.
            directory: The folder for the seed's weights.
            folds: The folds' windows.
            test: The held-out window, or `None`.

        Returns:
            The seed, the folds' metrics and returns, the held-out metric and return, the mean metric, the stitched folds and the journal.
        """
        self._configure_(seed, directory)
        self._folded_, self._journal_ = [], []
        fold_metrics = []
        fold_returns = []
        for index, (train_window, validation_window) in enumerate(folds, start=1):
            # Only the windows the fold needs stay in memory
            self._tapes_ = {key: tape for key, tape in self._tapes_.items() if key[:2] in (train_window, validation_window)}
            if self._continuous_ and self._strategy_.Agent is not None:
                self.strategy.load()
            else:
                self._strategy_.Agent = None
            best_validation = None
            best_return = None
            best_curve = []
            best_train = None
            best_eligible = False
            stale = 0
            online = self._selection_ in (SelectionMode.Best, SelectionMode.Worst, SelectionMode.Plateau)
            ascending = self._selection_ is not SelectionMode.Worst
            attempts = []
            for episode in range(1, self._episodes_ + 1):
                if self._tracker_ is not None: self._tracker_.advance()
                train_metric = self._pass_(train_window[0], train_window[1], True, mirror=self._mirror_ and int(episode * self._mirror_ratio_) != int((episode - 1) * self._mirror_ratio_))
                if self._strategy_.Agent is None: self._strategy_.Agent = self.strategy._agent_
                selection = self._pass_(validation_window[0], validation_window[1], False) if validation_window is not None else train_metric
                longs, shorts = self._exposure_directions_()
                active = self._activity_ <= 0 or self._trades_() >= self._activity_
                balanced = self._balance_ <= 0 or (min(longs, shorts) >= self._balance_ and (self._ratio_ <= 0 or min(longs, shorts) >= self._ratio_ * max(longs, shorts)))
                eligible = validation_window is None or (active and balanced)
                improved = best_validation is None or (selection > best_validation if ascending else selection < best_validation)
                if not online:
                    attempts.append((episode, selection, self._net_return_(), self._tracked_(), train_metric))
                    self.strategy.save()
                    self._stash_(directory, f"Episode {episode}")
                # An eligible episode always beats an ineligible one; among equals the better score wins
                if (eligible and not best_eligible) or (eligible == best_eligible and improved):
                    best_validation = selection
                    best_return = self._net_return_()
                    best_curve = self._tracked_()
                    best_train = train_metric
                    best_eligible = eligible
                    if online: self.strategy.save()
                    stale = 0
                else:
                    stale += 1
                if self._final_: self.strategy.save()
                self._record_(Fold=index, Seed=seed, Episode=episode, Train=train_metric, Validation=selection, Return=self._net_return_(), Longs=longs, Shorts=shorts, Eligible=eligible)
                self._log_.info(lambda s=seed, i=index, e=episode, t=train_metric, v=selection: f"Episode Learning: Completed · Seed {s} · Fold {i} · {e}/{self._episodes_} · Train {t:+.4f} · Selection {v:+.4f}")
                if self._patience_ and stale >= self._patience_:
                    self._log_.info(lambda e=episode: f"Episode Learning: Stopped · Early · Patience {self._patience_} · Episode {e}")
                    break
            if not online and attempts:
                chosen = select([((episode, score, gain, curve, train), score) for episode, score, gain, curve, train in attempts], self._selection_)
                if chosen is not None:
                    (episode, best_validation, best_return, best_curve, best_train), _ = chosen
                    self._revive_(directory, f"Episode {episode}")
                    self._log_.info(lambda e=episode, m=self._selection_: f"Episode Learning: Selected · {m.name} · Episode {e}")
                for spent in directory.glob("Episode *"):
                    remove(spent)
            fold_metrics.append(best_validation)
            fold_returns.append(best_return)
            if validation_window is not None:
                self._stitch_(index, f"Fold {index}", validation_window, best_validation, best_curve, training=best_train)
            self._archive_(directory, index)
            self._log_.info(lambda i=index, n=len(folds), b=best_validation: f"Fold Learning: Completed · {i}/{n} · Best {b:+.4f}")
        if len(folds) > 1 and fold_metrics:
            records = [{"Key": position, "Score": score} for position, score in enumerate(fold_metrics, start=1)]
            chosen = elect(records, self._election_)
            if chosen is not None:
                position, evidence = chosen
                if self._revive_(directory, f"Fold {position}"):
                    self._log_.info(lambda p=position, e=evidence: f"Fold Learning: Elected · {self._election_.name} · Fold {p} · {e.get('Reason')}")
        test_metric = None
        test_return = None
        if test is not None:
            if self._strategy_.Agent is not None: self.strategy.load()
            test_metric = self._pass_(test[0], test[1], False)
            test_return = self._net_return_()
        metric = sum(fold_metrics) / len(fold_metrics) if fold_metrics else None
        self._log_.info(lambda s=seed, m=metric, t=test_metric: f"Seed Learning: Completed · {s} · Metric {m:+.4f}" + (f" · Test {t:+.4f}" if t is not None else ""))
        return {"Seed": seed, "Folds": fold_metrics, "FoldsReturn": fold_returns, "Test": test_metric, "TestReturn": test_return,
                "Metric": metric, "Stitched": list(self._folded_), "Journal": list(self._journal_)}

    @timer
    def run(self) -> None:
        """Trains every seed and delivers the elected one.

        Seeds run in worker processes when there are several workers, each in its own folder; the seed with the highest metric is
        promoted, its weights run over the full range and the manifest is written.
        """
        folds, test = self._folds_()
        seeds = [self._seed_] if self._seeds_ <= 1 else [(self._seed_ or 0) + offset for offset in range(self._seeds_)]
        self._log_.info(lambda: f"Learning Plan: Started · {len(seeds)} Seeds · {len(folds)} Folds · {self._episodes_} Episodes · Test {'Yes' if test else 'No'}")
        parallel = self._workers_ > 1 and len(seeds) > 1
        if self._threads_ and not parallel: torch.set_num_threads(self._threads_)
        self._tracker_ = (ProgressAPI(len(seeds), label=self._identity_(), unit="seeds") if parallel
                          else ProgressAPI(len(seeds) * max(1, len(folds)) * self._episodes_, label=self._identity_(), unit="episodes"))
        results = []
        best_metric = None
        best_directory = None
        try:
            if parallel:
                self._log_.info(lambda: f"Parallel Learning: Started · {min(self._workers_, len(seeds))} Workers · {len(seeds)} Seeds")
                directories = {seed: self._weights_ / f"Seed {seed}" for seed in seeds}
                for directory in directories.values(): mkdir(directory)
                shared, frozen = self._shelve_(), None
                try:
                    history = self._histories_(shared, [*self._starts_(folds, test), self._range_start_], self._widest_(self._parameters_))
                    frozen = ParcelAPI(self._freeze_(folds, test))
                    payloads = [self._payload_(seed, directories[seed], folds, test, shared.handles(), history, frozen.handle()) for seed in seeds]
                    with ProcessPoolExecutor(max_workers=min(self._workers_, len(seeds))) as pool:
                        results = list(pool.map(LearningAPI._learn_seed_, payloads))
                finally:
                    if frozen is not None: frozen.close()
                    shared.close()
                for result in results:
                    self._tracker_.advance()
                    if result["Metric"] is not None and (best_metric is None or result["Metric"] > best_metric):
                        best_metric = result["Metric"]
                        best_directory = directories[result["Seed"]]
            else:
                for seed in seeds:
                    directory = self._weights_ if len(seeds) <= 1 else self._weights_ / f"Seed {seed}"
                    mkdir(directory)
                    result = self._train_seed_(seed, directory, folds, test)
                    results.append(result)
                    if result["Metric"] is not None and (best_metric is None or result["Metric"] > best_metric):
                        best_metric = result["Metric"]
                        best_directory = directory
            self._tracker_.close()
            elected = next((result for result in results if result["Metric"] == best_metric), None)
            self._folded_ = list(elected.get("Stitched") or []) if elected is not None else []
            self._journal_ = [record for result in results for record in (result.get("Journal") or [])]
            if best_directory is not None and best_directory != self._weights_: self._promote_(best_directory)
            self._manifest_(results, best_metric, self._full_range_())
            self._export_weights_()
            self._aggregate_(results, best_metric)
        finally:
            self._restore_()

    def _aggregate_(self, results: list, best: Union[float, None]) -> None:
        """Logs the mean, the deviation and the best of the seeds' metrics, and the held-out scores when there are any.

        Args:
            results: The result of each seed.
            best: The best seed's metric.
        """
        metrics = [result["Metric"] for result in results if result["Metric"] is not None]
        if not metrics: return
        mean = sum(metrics) / len(metrics)
        deviation = (sum((metric - mean) ** 2 for metric in metrics) / len(metrics)) ** 0.5
        tests = [result["Test"] for result in results if result["Test"] is not None]
        elected = next((result["Test"] for result in results if result["Metric"] == best), None)
        held = f" · Test Mean {sum(tests) / len(tests):+.4f} · Elected Test {elected:+.4f}" if tests and elected is not None else ""
        self._log_.info(lambda: f"Learning Summary: Completed · {len(metrics)} Seeds · Mean {mean:+.4f} · Std {deviation:.4f} · Best {best:+.4f}{held}")

    @staticmethod
    def _learn_seed_(payload: dict) -> dict:
        """Trains one seed in a worker process.

        Args:
            payload: The dictionary `_payload_` built.

        Returns:
            The seed's result, as `_train_seed_` returns it.
        """
        torch.set_num_threads(payload.get("threads") or torch.get_num_threads())
        from Library.Logging import LoggingAPI, VerboseLevel
        log = LoggingAPI("Worker")
        log.file.set_level(VerboseLevel.Debug)
        security, timeframe = LearningAPI._worker_(payload, log)
        learner = LearningAPI(strategy=payload["strategy"], security=security, timeframe=timeframe, parameters=Parameter(payload["parameters"], "."), start=payload["start"], stop=payload["stop"], account=payload["account"], spread=payload["spread"], commission=payload["commission"], swap=payload["swap"], reward=payload["reward"], episodes=payload["episodes"], epochs=payload["epochs"], gradient_frequency=payload["gradient_frequency"], gradient_steps=payload["gradient_steps"], training=payload["training"], validation=payload["validation"], testing=payload["testing"], rolling=payload["rolling"], continuous=payload["continuous"], fitness=payload["fitness"], selection=payload["selection"], election=payload["election"], patience=payload["patience"], activity=payload.get("activity", 0), balance=payload.get("balance", 0), ratio=payload.get("ratio", 0.0), mirror=payload.get("mirror", False), mirror_ratio=payload.get("mirror_ratio", 0.5), final=payload.get("final", False), seed=payload["seed"], seeds=1, workers=1, risk_free=payload["risk_free"], report=False, export=False, readers=payload["readers"], shelf=ShareAPI.attach(payload["shelf"]), history=payload["history"])
        if payload.get("frozen"): learner._frozen_ = ParcelAPI.attach(payload["frozen"])
        try:
            return learner._train_seed_(payload["seed"], Path(payload["weights"]), payload["folds"], payload["test"])
        finally:
            learner._restore_()

__all__ = ["LearningAPI"]