"""The command line of the system: `SystemCommandAPI` parses a run's arguments, resolves its strategy, securities and parameters, builds the engine of the chosen `SystemType` and runs it inside a run folder."""
import sys
import json
import uuid
from argparse import ArgumentParser, Namespace
from functools import partial
from pathlib import Path
from typing import Union

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from Library.Book.Account import AccountType, MarginMode, StopOutMode
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Strategy import LadderAPI, RewardType, StrategyAPI, StrategyType
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Markets import MarketsAPI
from Library.Strategy.Syntax import SweepAPI
from Library.System import BacktestingAPI, ElectionMode, FitnessType, LearningAPI, OptimizationAPI, RealtimeAPI, SelectionMode, SystemAPI, SystemType
from Library.System.Limit import LimitAPI
from Library.Universe import CommissionType, SecurityAPI, SpreadType, SwapType, TickerAPI, TimeframeAPI
from Library.Utility import MISSING, Missing, Parameter, inspect_temporary, profiler, timer
from Library.Utility.Datetime import utc_now
from Library.Utility.IO import mkdir, read_yaml, write_text, write_yaml
from Library.Utility.Command import CommandAPI
from Library.Utility.Path import traceback_root
from Library.Utility.Runtime import find_packages, find_revision, join_arguments

class SystemCommandAPI(CommandAPI):
    """The `System` command: one subcommand per `SystemType` (`Live`, `Simulation`, `Testing`, `Backtesting`, `Optimization`, `Learning`).

    Every run owns a folder (`--run`, or a new temporary one) holding its manifest, log, input snapshot and output.
    """

    def __init__(self) -> None:
        """Names the command `System`, with no refusals."""
        super().__init__(name="System", refusals=())

    @classmethod
    def _system_(cls, args: Namespace, strategy: type[StrategyAPI], security: SecurityAPI, timeframe: TimeframeAPI, resolve) -> Union[SystemAPI, None]:
        """Builds the engine a run asks for.

        Args:
            args: The parsed arguments.
            strategy: The strategy class.
            security: The traded security, or the list of them for a run of several.
            timeframe: The chart's timeframe.
            resolve: Resolves the parameters of a kind (`Realtime`, `Backtesting`, `Optimization` or `Learning`), optionally pinned to a file.

        Returns:
            The `RealtimeAPI`, `BacktestingAPI`, `OptimizationAPI` or `LearningAPI` the subcommand names.
        """
        system = SystemType(args.system)
        match system:
            case SystemType.Live | SystemType.Simulation | SystemType.Testing:
                params: Parameter = resolve("Realtime", args.parameters)
                return RealtimeAPI(
                    system=system,
                    strategy=strategy,
                    security=security,
                    timeframe=timeframe,
                    parameters=params,
                    iid=args.iid,
                    symbols=args.ticker.split(","),
                    risk_free=args.risk_free,
                    benchmark=args.benchmark,
                    report=args.report,
                    export=args.export,
                    plot=args.plot,
                    run=args.run,
                    description=args.description,
                    timeout=args.timeout,
                    deployment=args.deployment
                )
            case SystemType.Backtesting:
                params: Parameter = resolve("Backtesting", args.parameters)
                return BacktestingAPI(
                    strategy=strategy,
                    security=security,
                    timeframe=timeframe,
                    resolution=args.resolution,
                    parameters=params,
                    start=args.start,
                    stop=args.stop,
                    account=(args.account_asset, args.account_balance, args.account_leverage, args.bridge, args.account_type, args.account_digits, args.account_stop_out_level, args.account_margin_mode, args.account_stop_out_mode, tuple(args.account_margin_call)),
                    spread=(SpreadType(args.spread_type), args.spread_value, args.spread_seed),
                    commission=(CommissionType(args.commission_type), args.commission_value),
                    swap=(SwapType(args.swap_type), args.swap_buy, args.swap_sell),
                    risk_free=args.risk_free,
                    benchmark=args.benchmark,
                    report=args.report,
                    export=args.export,
                    plot=args.plot,
                    run=args.run,
                    description=args.description,
                    revival=args.revive,
                    limits=LimitAPI.collect(args)
                )
            case SystemType.Optimization:
                params: Parameter = resolve("Backtesting", args.parameters)
                space: Parameter = resolve("Optimization")
                return OptimizationAPI(
                    strategy=strategy,
                    security=security,
                    timeframe=timeframe,
                    resolution=args.resolution,
                    parameters=params,
                    space=space,
                    start=args.start,
                    stop=args.stop,
                    account=(args.account_asset, args.account_balance, args.account_leverage, args.bridge, args.account_type, args.account_digits, args.account_stop_out_level, args.account_margin_mode, args.account_stop_out_mode, tuple(args.account_margin_call)),
                    spread=(SpreadType(args.spread_type), args.spread_value, args.spread_seed),
                    commission=(CommissionType(args.commission_type), args.commission_value),
                    swap=(SwapType(args.swap_type), args.swap_buy, args.swap_sell),
                    fitness=args.fitness,
                    selection=args.selection,
                    election=args.election,
                    purge=args.purge,
                    embargo=args.embargo,
                    training=args.training,
                    validation=args.validation,
                    testing=args.testing,
                    rolling=args.rolling,
                    continuous=args.continuous,
                    workers=args.workers,
                    risk_free=args.risk_free,
                    benchmark=args.benchmark,
                    report=args.report,
                    export=args.export,
                    plot=args.plot,
                    run=args.run,
                    description=args.description
                )
            case SystemType.Learning:
                params: Parameter = resolve("Learning", args.parameters)
                return LearningAPI(
                    strategy=strategy,
                    security=security,
                    timeframe=timeframe,
                    parameters=params,
                    start=args.start,
                    stop=args.stop,
                    account=(args.account_asset, args.account_balance, args.account_leverage, args.bridge, args.account_type, args.account_digits, args.account_stop_out_level, args.account_margin_mode, args.account_stop_out_mode, tuple(args.account_margin_call)),
                    spread=(SpreadType(args.spread_type), args.spread_value, args.spread_seed),
                    commission=(CommissionType(args.commission_type), args.commission_value),
                    swap=(SwapType(args.swap_type), args.swap_buy, args.swap_sell),
                    reward=args.reward,
                    episodes=args.episodes,
                    epochs=args.epochs,
                    gradient_frequency=args.gradient_frequency,
                    gradient_steps=args.gradient_steps,
                    purge=args.purge,
                    embargo=args.embargo,
                    training=args.training,
                    validation=args.validation,
                    testing=args.testing,
                    rolling=args.rolling,
                    continuous=args.continuous,
                    fitness=args.fitness,
                    selection=args.selection,
                    election=args.election,
                    patience=args.patience,
                    activity=args.activity,
                    balance=args.balance,
                    ratio=args.ratio,
                    mirror=args.mirror,
                    mirror_ratio=args.mirror_ratio,
                    final=args.final,
                    seed=args.seed,
                    seeds=args.seeds,
                    workers=args.workers,
                    threads=args.threads,
                    risk_free=args.risk_free,
                    benchmark=args.benchmark,
                    report=args.report,
                    export=args.export,
                    plot=args.plot,
                    run=args.run,
                    description=args.description
                )

    @staticmethod
    def _pinned_(pinned: str, ticker: str) -> Union[str, Path]:
        """Locates the pinned file of a ticker.

        Args:
            pinned: A file, or a folder holding one `<ticker>.yml` per security.
            ticker: The ticker whose file is wanted.

        Returns:
            The file inside the folder, or the path unchanged when it is a file.
        """
        return Path(pinned) / f"{ticker}.yml" if Path(pinned).is_dir() else pinned

    @classmethod
    def _parameters_(cls, ladder: LadderAPI, strategy: type[StrategyAPI], rungs: tuple, trails: dict, folder: Path, kind: str, pinned: Union[str, Missing] = MISSING, several: bool = False) -> Parameter:
        """Resolves the parameters of one security and records where they came from.

        Args:
            ladder: The parameter ladder.
            strategy: The strategy class.
            rungs: The scope of the security: provider, category, ticker and timeframe.
            trails: Receives the provenance of the resolved kind, under the kind's name.
            folder: The run folder, which receives the copy a pinned file resolves to.
            kind: The kind of parameters.
            pinned: A file or folder to use in place of the ladder.
            several: Whether the run trades several securities, in which case a pinned folder gives each its own file and the copy goes under `Input/Parameters/`.

        Returns:
            The resolved parameters.
        """
        if pinned is MISSING: parameters, trails[kind] = ladder.parameterize(strategy, kind, *rungs)
        elif not several: parameters, trails[kind] = ladder.pin(strategy, kind, pinned, folder / SystemAPI.INPUT / SystemAPI.PARAMETERS)
        else: parameters, trails[kind] = ladder.pin(strategy, kind, cls._pinned_(pinned, rungs[2]), folder / SystemAPI.INPUT / Path(SystemAPI.PARAMETERS).stem / f"{rungs[2]}.yml")
        return parameters

    @classmethod
    def _contract_(cls, security: SecurityAPI, pinned: Union[str, Missing] = MISSING) -> None:
        """Replaces a security's contract terms with those of a pinned file.

        Args:
            security: The security.
            pinned: A file or folder to read the terms from; nothing is done when it is missing.

        Raises:
            ValueError: If the security has no contract.
        """
        if pinned is MISSING: return
        if security.Contract is None: raise ValueError(f"Contract Pin: Failed · Due to {security.Ticker.UID if security.Ticker else 'the security'} having no contract")
        security.Contract.pin(read_yaml(Path(cls._pinned_(pinned, security.Ticker.UID)), safe=False))

    @staticmethod
    def _scope_(provider, category, ticker, timeframe) -> tuple:
        """Names the scope that selects a security's parameters.

        Args:
            provider: The security's provider.
            category: The security's category.
            ticker: The security's ticker.
            timeframe: The chart's timeframe.

        Returns:
            The four UIDs, the timeframe normalized.
        """
        return (provider.UID, category.UID, ticker.UID, TimeframeAPI.normalize(timeframe.UID))

    @staticmethod
    def _kind_(args: Namespace) -> tuple[str, Union[str, Missing]]:
        """Tells which kind of parameters a system reads.

        Args:
            args: The parsed arguments.

        Returns:
            The kind (`Realtime`, `Learning` or `Backtesting`) and the pinned parameters argument.
        """
        match SystemType(args.system):
            case SystemType.Live | SystemType.Simulation | SystemType.Testing: return "Realtime", args.parameters
            case SystemType.Learning: return "Learning", args.parameters
        return "Backtesting", args.parameters

    @classmethod
    def _declared_(cls, ladder: LadderAPI, strategy: type[StrategyAPI], args: Namespace, rungs: tuple) -> Parameter:
        """Resolves the parameters the run's chart would use, before the securities are known.

        Args:
            ladder: The parameter ladder.
            strategy: The strategy class.
            args: The parsed arguments.
            rungs: The chart's scope.

        Returns:
            The parameters, from the ladder or from the pinned file.
        """
        kind, pinned = cls._kind_(args)
        if pinned is MISSING: return ladder.parameterize(strategy, kind, *rungs)[0]
        return ladder.pin(strategy, kind, cls._pinned_(pinned, rungs[2]), Path(pinned))[0]

    @staticmethod
    def _defaults_(parameters: Parameter) -> list:
        """Reads the tickers a strategy trades by default.

        Args:
            parameters: The resolved parameters.

        Returns:
            The `Tickers` of `PortfolioManagement` as a list of stripped names, empty when none is declared.
        """
        node = parameters.PortfolioManagement
        value = node["Tickers"] if node else None
        if not value: return []
        return [str(each).strip() for each in (value if isinstance(value, (list, tuple)) else [value]) if str(each).strip()]

    @staticmethod
    def _tickers_(chart: str, defaults: list, given: list) -> list:
        """Merges the chart, the default tickers and the given ones into the run's tickers.

        Args:
            chart: The chart's ticker.
            defaults: The strategy's default tickers.
            given: The tickers of the command line.

        Returns:
            Each ticker once, in that order and so with the chart first; a repeated ticker keeps the spelling of the later list.
        """
        # The chart comes first and each ticker appears once, whichever way it was spelled
        spelled = {TickerAPI.normalize(name): name for name in [*reversed(defaults), *reversed([chart, *given])]}
        return [spelled[key] for key in dict.fromkeys(TickerAPI.normalize(name) for name in [chart, *defaults, *given])]

    @staticmethod
    def _frames_(parameters: Parameter, timeframe: TimeframeAPI) -> int:
        """Counts the timeframes a strategy's markets use.

        Args:
            parameters: The resolved parameters.
            timeframe: The chart's timeframe.

        Returns:
            The number of distinct timeframes.
        """
        return len({each for market in MarketsAPI.declare(parameters.MarketManagement, timeframe.UID) for each in market.Timeframes})

    @staticmethod
    def _snapshot_(folder: Path, args: Namespace, parameters, log: LoggingAPI, trails: Union[dict, None] = None, rungs: Union[tuple, dict] = ()) -> None:
        """Writes the run's input and manifest into its folder.

        The snapshot keeps what the run actually resolved, so a later change of the defaults cannot rewrite its history. A
        failure is logged and does not stop the run.

        Args:
            folder: The run folder.
            args: The parsed arguments.
            parameters: The resolved parameters, or a dictionary of them by ticker for a run of several securities.
            log: The logger that receives a failure.
            trails: The provenance of the parameters.
            rungs: The scope of the security, or of each security.
        """
        try:
            entry = folder / SystemAPI.INPUT
            mkdir(entry, safe=False)
            if isinstance(parameters, dict):
                for ticker, each in parameters.items():
                    data = getattr(each, "data", None)
                    if data is not None: write_yaml(entry / Path(SystemAPI.PARAMETERS).stem / f"{ticker}.yml", data, safe=False, sets=SweepAPI)
            elif (data := getattr(parameters, "data", None)) is not None: write_yaml(entry / SystemAPI.PARAMETERS, data, safe=False, sets=SweepAPI)
            start, stop = getattr(args, "start", None), getattr(args, "stop", None)
            contract = getattr(args, "contract", MISSING)
            manifest = {"System": args.system, "Strategy": args.strategy, "Provider": args.provider, "Ticker": args.ticker, "Chart": getattr(args, "chart", None),
                        "Timeframe": args.timeframe, "Start": None if start is None else str(start), "Stop": None if stop is None else str(stop),
                        "Description": args.description, "User": args.user, "StartedAt": utc_now().isoformat(),
                        "Command": join_arguments(sys.argv[1:]),
                        "Parameters": trails or None,
                        "Contract": contract if contract is not MISSING else None,
                        "Scope": (rungs if isinstance(rungs, dict) else list(rungs)) or None,
                        "Revision": find_revision(traceback_root()) or None,
                        "Packages": find_packages("torch", "numpy", "polars", "pandas")}
            write_text(folder / SystemAPI.MANIFEST, json.dumps({key: value for key, value in manifest.items() if value is not None}, indent=2), safe=False)
        except Exception as error:
            log.warning(lambda error=error: f"Snapshot Operation: Failed · {error}")

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the subcommands and their arguments.

        Each argument group is its own parser, combined per subcommand as its parents, so a flag has one definition wherever it applies.

        Args:
            parser: The command's parser.
        """
        identity_parser = ArgumentParser(add_help=False)
        identity_parser.add_argument("--strategy", type=str, default=StrategyType.Trend.name, choices=StrategyType.names())
        identity_parser.add_argument("--provider", type=str, default="Spotware")
        identity_parser.add_argument("--ticker", type=str, default="EURUSD")
        identity_parser.add_argument("--chart", type=str, default=MISSING)
        identity_parser.add_argument("--timeframe", type=str, default="Daily")
        period_parser = ArgumentParser(add_help=False)
        period_parser.add_argument("--start", type=str, required=True)
        period_parser.add_argument("--stop", type=str, required=True)
        resolution_parser = ArgumentParser(add_help=False)
        resolution_parser.add_argument("--resolution", type=str, default=MISSING)
        limit_parser = ArgumentParser(add_help=False)
        LimitAPI.declare(limit_parser)
        laboratory_parser = ArgumentParser(add_help=False)
        laboratory_parser.add_argument("--revive", type=int, default=0, metavar="CYCLES", help="Crash the strategy every CYCLES cycles and bring it back from its saved state · the crash laboratory")
        input_parser = ArgumentParser(add_help=False)
        input_parser.add_argument("--parameters", type=str, default=MISSING, metavar="PATH")
        input_parser.add_argument("--contract", type=str, default=MISSING, metavar="PATH")
        realtime_parser = ArgumentParser(add_help=False)
        realtime_parser.add_argument("--parameters", type=str, default=MISSING, metavar="PATH")
        realtime_parser.add_argument("--iid", type=str, default=None)
        realtime_parser.add_argument("--timeout", type=float, default=0.0)
        realtime_parser.add_argument("--deployment", type=str, default=None)
        account_parser = ArgumentParser(add_help=False)
        account_parser.add_argument("--account-asset", type=str, default="EUR")
        account_parser.add_argument("--account-balance", type=float, default=10000.0)
        account_parser.add_argument("--account-type", type=str, default=MISSING, choices=AccountType.names())
        account_parser.add_argument("--account-leverage", type=float, default=30.0)
        account_parser.add_argument("--account-margin-mode", type=str, default=MarginMode.Max.name, choices=MarginMode.names())
        account_parser.add_argument("--account-stop-out-level", type=float, default=50.0)
        account_parser.add_argument("--account-stop-out-mode", type=str, default=StopOutMode.Fair.name, choices=StopOutMode.names())
        account_parser.add_argument("--account-margin-call", type=float, nargs="*", default=[], metavar="LEVEL")
        account_parser.add_argument("--account-digits", type=int, default=MISSING)
        account_parser.add_argument("--bridge", type=str, default=MISSING)
        cost_parser = ArgumentParser(add_help=False)
        cost_parser.add_argument("--spread-type", type=str, default=SpreadType.Accurate.name, choices=SpreadType.names())
        cost_parser.add_argument("--spread-value", type=float, default=MISSING)
        cost_parser.add_argument("--spread-seed", type=int, default=None)
        cost_parser.add_argument("--commission-type", type=str, default=CommissionType.Accurate.name, choices=CommissionType.names())
        cost_parser.add_argument("--commission-value", type=float, default=MISSING)
        cost_parser.add_argument("--swap-type", type=str, default=SwapType.Accurate.name, choices=SwapType.names())
        cost_parser.add_argument("--swap-buy", type=float, default=MISSING)
        cost_parser.add_argument("--swap-sell", type=float, default=MISSING)
        walk_parser = ArgumentParser(add_help=False)
        walk_parser.add_argument("--training", type=int, default=0)
        walk_parser.add_argument("--validation", type=int, default=0)
        walk_parser.add_argument("--testing", type=int, default=0)
        walk_parser.add_argument("--rolling", action="store_true", default=False)
        walk_parser.add_argument("--continuous", action="store_true", default=False)
        walk_parser.add_argument("--purge", type=int, default=None)
        walk_parser.add_argument("--embargo", type=int, default=None)
        optimization_scoring_parser = ArgumentParser(add_help=False)
        optimization_scoring_parser.add_argument("--fitness", type=str, default=FitnessType.AnnualizedReturn.name, choices=FitnessType.names())
        optimization_scoring_parser.add_argument("--selection", type=str, default=SelectionMode.Best.name, choices=SelectionMode.names(), help="which candidate wins each fold")
        optimization_scoring_parser.add_argument("--election", type=str, default=ElectionMode.Frequency.name, choices=ElectionMode.names(), help="which fold winner the run keeps across folds")
        learning_scoring_parser = ArgumentParser(add_help=False)
        learning_scoring_parser.add_argument("--fitness", type=str, default=FitnessType.AnnualizedReturn.name, choices=FitnessType.names())
        learning_scoring_parser.add_argument("--selection", type=str, default=SelectionMode.Best.name, choices=SelectionMode.names(), help="which candidate wins each fold")
        learning_scoring_parser.add_argument("--election", type=str, default=ElectionMode.Last.name, choices=ElectionMode.names(), help="which fold winner the run keeps across folds")
        learning_scoring_parser.add_argument("--patience", type=int, default=0)
        learning_scoring_parser.add_argument("--activity", type=int, default=0)
        learning_scoring_parser.add_argument("--balance", type=int, default=0)
        learning_scoring_parser.add_argument("--ratio", type=float, default=0.0)
        learning_scoring_parser.add_argument("--final", action="store_true", default=False)
        learning_parser = ArgumentParser(add_help=False)
        learning_parser.add_argument("--reward", type=str, default=RewardType.LogReturn.name, choices=RewardType.names())
        learning_parser.add_argument("--episodes", type=int, default=1)
        learning_parser.add_argument("--epochs", type=int, default=1)
        learning_parser.add_argument("--gradient-frequency", type=int, default=1)
        learning_parser.add_argument("--gradient-steps", type=int, default=1)
        learning_parser.add_argument("--seed", type=int, default=None)
        learning_parser.add_argument("--seeds", type=int, default=1)
        learning_parser.add_argument("--mirror", action="store_true", default=False)
        learning_parser.add_argument("--mirror-ratio", type=float, default=0.5)
        worker_parser = ArgumentParser(add_help=False)
        worker_parser.add_argument("--workers", type=int, default=1)
        thread_parser = ArgumentParser(add_help=False)
        thread_parser.add_argument("--threads", type=int, default=None)
        output_parser = ArgumentParser(add_help=False)
        output_parser.add_argument("--risk-free", type=float, default=0.0)
        output_parser.add_argument("--benchmark", type=str, nargs="?", const="", default=None)
        output_parser.add_argument("--report", action="store_true", default=False)
        output_parser.add_argument("--export", nargs="?", const=True, default=False, metavar="PATH")
        output_parser.add_argument("--plot", nargs="?", const=True, default=False, metavar="PATH")
        output_parser.add_argument("--run", type=str, default=None, metavar="FOLDER")
        output_parser.add_argument("--description", type=str, default=None)
        output_parser.add_argument("--user", type=str, default=None)
        output_parser.add_argument("--profile", nargs="?", const=True, default=False, metavar="PATH")
        logging_parser = ArgumentParser(add_help=False)
        logging_parser.add_argument("--console", type=str, default=VerboseLevel.Debug.name, choices=VerboseLevel.names())
        logging_parser.add_argument("--file", type=str, default=VerboseLevel.Debug.name, choices=VerboseLevel.names())
        logging_parser.add_argument("--storage", type=str, default=VerboseLevel.Warning.name, choices=VerboseLevel.names())
        system_parser = parser.add_subparsers(dest="system", required=True)
        system_parser.add_parser(SystemType.Live.name, parents=[identity_parser, realtime_parser, output_parser, logging_parser])
        system_parser.add_parser(SystemType.Simulation.name, parents=[identity_parser, realtime_parser, output_parser, logging_parser])
        system_parser.add_parser(SystemType.Testing.name, parents=[identity_parser, realtime_parser, output_parser, logging_parser])
        system_parser.add_parser(SystemType.Backtesting.name, parents=[identity_parser, period_parser, resolution_parser, input_parser, account_parser, cost_parser, limit_parser, laboratory_parser, output_parser, logging_parser])
        system_parser.add_parser(SystemType.Optimization.name, parents=[identity_parser, period_parser, resolution_parser, input_parser, account_parser, cost_parser, walk_parser, optimization_scoring_parser, worker_parser, output_parser, logging_parser])
        system_parser.add_parser(SystemType.Learning.name, parents=[identity_parser, period_parser, input_parser, account_parser, cost_parser, walk_parser, learning_scoring_parser, learning_parser, worker_parser, thread_parser, output_parser, logging_parser])

    @staticmethod
    def _tracked_(security: SecurityAPI) -> SecurityAPI:
        """Checks that the Market service records a security's ticks.

        Args:
            security: The security.

        Returns:
            The same security.

        Raises:
            ValueError: If the security is not tracked, because a run on it would have no tape.
        """
        if not security.Tracked: raise ValueError(f"Security Lookup: Refused ({security.Provider.UID} {security.Ticker.UID}) · Not tracked · Track it on the Universe page so the Market service keeps its ticks")
        return security

    def run(self, args: Namespace) -> int:
        """Runs the system a subcommand names.

        Sets up logging, creates the run folder, resolves the securities and parameters, snapshots the input and runs the engine.
        When an engine cannot start, a live run's refusal is passed on to the cBot that launched it.

        Args:
            args: The parsed arguments.

        Returns:
            The exit code, 0 on success.

        Raises:
            ValueError: If no chart or ticker is given, or a security has no category or is not tracked.
        """
        ladder: LadderAPI = LadderAPI()
        log: LoggingAPI = LoggingAPI("Execution Management")
        log.set_shared_tags(args.provider)
        log.console.set_level(VerboseLevel[args.console])
        log.file.set_level(VerboseLevel[args.file])
        log.storage.set_level(VerboseLevel[args.storage])
        folder = Path(args.run) if args.run else inspect_temporary(SystemAPI.RUNS, uuid.uuid4().hex)
        mkdir(folder, safe=False)
        args.run = str(folder)
        log.file.set_path(folder)
        log.file.set_name("Run")
        # A bare --profile writes into the run's output folder
        if args.profile is True: args.profile = str(folder / SystemAPI.OUTPUT)
        @timer
        @log.guard
        def execute() -> None:
            """Does the run's work under the logger's guard and the timer."""
            bound = False
            try:
                with PostgresDatabaseAPI(database="Quant") as db:
                    given = [ticker.strip() for ticker in (args.ticker or "").replace(";", ",").split(",") if ticker.strip()]
                    args.chart = args.chart or (given[0] if given else MISSING)
                    if not args.chart: raise ValueError("Security Lookup: Refused · No chart and no ticker")
                    chart = args.chart
                    timeframe = TimeframeAPI(UID=TimeframeAPI.normalize(args.timeframe), db=db, autoload=True)
                    strategy = CatalogAPI.CATALOG[args.strategy]
                    host = SecurityAPI(Provider=args.provider, Ticker=chart, db=db, autoload=True)
                    if host.Category is None: raise ValueError(f"Security {host.Provider.UID} {host.Ticker.UID}: Failed · Due to missing Category")
                    declared = self._declared_(ladder, strategy, args, self._scope_(host.Provider, host.Category, host.Ticker, timeframe))
                    tickers = self._tickers_(chart, self._defaults_(declared), given)
                    args.ticker = ",".join(tickers)
                    several = len(tickers) > 1
                    log.set_shared_tags(args.provider, f"{chart} ({'Multi' if several else 'Single'})", f"{args.timeframe} ({'Multi' if self._frames_(declared, timeframe) > 1 else 'Single'})")
                    securities = [self._tracked_(SecurityAPI(Provider=args.provider, Ticker=ticker, db=db, autoload=True)) for ticker in tickers]
                    for security in securities: self._contract_(security, getattr(args, "contract", MISSING))
                    for security in securities:
                        if security.Category is None: raise ValueError(f"Security {security.Provider.UID} {security.Ticker.UID}: Failed · Due to missing Category")
                    rungs = {security.Ticker.UID: self._scope_(security.Provider, security.Category, security.Ticker, timeframe) for security in securities}
                    trails = {ticker: {} for ticker in rungs}
                    resolvers = [partial(self._parameters_, ladder, strategy, rungs[ticker], trails[ticker], folder, several=several) for ticker in rungs]
                    resolve = (lambda kind, pinned=MISSING: [each(kind, pinned) for each in resolvers]) if several else resolvers[0]
                    system = self._system_(args, strategy, securities if several else securities[0], timeframe, resolve)
                    if system is None: return
                    if several: self._snapshot_(folder, args, dict(zip(rungs, getattr(system, "_mandate_parameters_", ()))), log, trails, {ticker: list(each) for ticker, each in rungs.items()})
                    else: self._snapshot_(folder, args, getattr(system, "_parameters_", None), log, next(iter(trails.values())), next(iter(rungs.values())))
                    bound = True
                    with system:
                        system.run()
            except Exception:
                # A live run that failed before binding the channel tells the cBot, which would otherwise wait for it
                if not bound and getattr(args, "iid", None): RealtimeAPI.refuse(args.iid, log)
                raise
        if args.profile: profiler(execute, args.profile)()
        else: execute()
        return 0

if __name__ == "__main__":
    raise SystemExit(SystemCommandAPI().main())