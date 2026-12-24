"""The base of every engine: `SystemAPI` builds a run's mandates (strategy, markets, indicators and book per security), routes updates to the machines through `DispatcherAPI`, enforces the account and position-mode rules and produces the reports, exports and plots; `SystemType` names the kinds of run.

`RealtimeAPI` and `BacktestingAPI` are its siblings: they supply the updates and execute the actions.
"""
from __future__ import annotations

import json
import math
import bisect
import hashlib

from abc import ABC, abstractmethod
from collections import deque
from contextlib import contextmanager
from enum import Enum
from dataclasses import fields, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence, Union, TYPE_CHECKING

from Library.Statistic.Composition import backtest, excursion
from Library.Statistic.Label import ACCOUNT_LABEL, BENCHMARK_LABEL, STATISTICS_METRICS_LABEL
from Library.Database.Dataframe import DataframeAPI, np, pl
from Library.Indicator.Fundamental.Calendar import CalendarAPI
from Library.Indicator.Indicator import IndicatorAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Market.Bar import BarAPI
from Library.Market.Price import Direction, PriceAPI
from Library.Market.Market import MarketAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Book.Account import AccountAPI, AccountType
from Library.Book.Order import OrderAPI, OrderType
from Library.Book.PnL import PnLAPI
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI, PositionMode, PositionStatus, PositionType
from Library.Book.Sizing import calculate_normalized_volume
from Library.Book.Statistic import aggregate_trades, denominate, generate_benchmark_report, generate_mandate_report, generate_margin_report, generate_net_report, metric_breaks, order_view, position_view, trade_view, deal_view, unitize
from Library.Book.Trade import TradeAPI
import Library.Protocol.Action as Actions
from Library.Protocol.Action import ActionAPI, ActionID, CloseBuyPositionActionAPI, CloseSellPositionActionAPI, CompleteActionAPI, DecreaseBuyPositionVolumeActionAPI, DecreaseSellPositionVolumeActionAPI, EquityBelowTargetActionAPI, OpenBuyPositionActionAPI, OpenSellPositionActionAPI, ShutdownActionAPI, Stream
from Library.Protocol.Update import (
    UpdateID,
    CompleteUpdateAPI,
    InitUpdateAPI,
    AccountUpdateAPI,
    SecurityUpdateAPI,
    ExecutionUpdateAPI,
    BarUpdateAPI,
    TickUpdateAPI,
    ProposalAPI,
    ProposalsUpdateAPI,
    MessageUpdateAPI,
    OpenedBuyPositionUpdateAPI,
    OpenedSellPositionUpdateAPI,
    DecreasedBuyPositionVolumeUpdateAPI,
    DecreasedSellPositionVolumeUpdateAPI,
    IncreasedBuyPositionVolumeUpdateAPI,
    IncreasedSellPositionVolumeUpdateAPI,
    ModifiedBuyPositionStopLossUpdateAPI,
    ModifiedSellPositionStopLossUpdateAPI,
    ModifiedBuyPositionTakeProfitUpdateAPI,
    ModifiedSellPositionTakeProfitUpdateAPI,
    ClosedBuyPositionUpdateAPI,
    ClosedSellPositionUpdateAPI,
    StopLossBuyPositionUpdateAPI,
    StopLossSellPositionUpdateAPI,
    TakeProfitBuyPositionUpdateAPI,
    TakeProfitSellPositionUpdateAPI,
    MarginCallBuyPositionUpdateAPI,
    MarginCallSellPositionUpdateAPI,
    MarginCallDecreasedBuyPositionVolumeUpdateAPI,
    MarginCallDecreasedSellPositionVolumeUpdateAPI,
    MarginCallTriggerUpdateAPI,
    OpenedBuyStopOrderUpdateAPI,
    OpenedSellStopOrderUpdateAPI,
    ModifiedBuyStopOrderVolumeUpdateAPI,
    ModifiedSellStopOrderVolumeUpdateAPI,
    ModifiedBuyStopOrderStopPriceUpdateAPI,
    ModifiedSellStopOrderStopPriceUpdateAPI,
    ModifiedBuyStopOrderStopLossUpdateAPI,
    ModifiedSellStopOrderStopLossUpdateAPI,
    ModifiedBuyStopOrderTakeProfitUpdateAPI,
    ModifiedSellStopOrderTakeProfitUpdateAPI,
    ClosedBuyStopOrderUpdateAPI,
    ClosedSellStopOrderUpdateAPI,
    FilledBuyStopOrderUpdateAPI,
    FilledSellStopOrderUpdateAPI,
    ExpiredBuyStopOrderUpdateAPI,
    ExpiredSellStopOrderUpdateAPI,
    OpenedBuyLimitOrderUpdateAPI,
    OpenedSellLimitOrderUpdateAPI,
    ModifiedBuyLimitOrderVolumeUpdateAPI,
    ModifiedSellLimitOrderVolumeUpdateAPI,
    ModifiedBuyLimitOrderLimitPriceUpdateAPI,
    ModifiedSellLimitOrderLimitPriceUpdateAPI,
    ModifiedBuyLimitOrderStopLossUpdateAPI,
    ModifiedSellLimitOrderStopLossUpdateAPI,
    ModifiedBuyLimitOrderTakeProfitUpdateAPI,
    ModifiedSellLimitOrderTakeProfitUpdateAPI,
    ClosedBuyLimitOrderUpdateAPI,
    ClosedSellLimitOrderUpdateAPI,
    FilledBuyLimitOrderUpdateAPI,
    FilledSellLimitOrderUpdateAPI,
    ExpiredBuyLimitOrderUpdateAPI,
    ExpiredSellLimitOrderUpdateAPI,
    OpenedBuyStopLimitOrderUpdateAPI,
    OpenedSellStopLimitOrderUpdateAPI,
    ModifiedBuyStopLimitOrderVolumeUpdateAPI,
    ModifiedSellStopLimitOrderVolumeUpdateAPI,
    ModifiedBuyStopLimitOrderStopPriceUpdateAPI,
    ModifiedSellStopLimitOrderStopPriceUpdateAPI,
    ModifiedBuyStopLimitOrderLimitPriceUpdateAPI,
    ModifiedSellStopLimitOrderLimitPriceUpdateAPI,
    ModifiedBuyStopLimitOrderStopLossUpdateAPI,
    ModifiedSellStopLimitOrderStopLossUpdateAPI,
    ModifiedBuyStopLimitOrderTakeProfitUpdateAPI,
    ModifiedSellStopLimitOrderTakeProfitUpdateAPI,
    ClosedBuyStopLimitOrderUpdateAPI,
    ClosedSellStopLimitOrderUpdateAPI,
    FilledBuyStopLimitOrderUpdateAPI,
    FilledSellStopLimitOrderUpdateAPI,
    ExpiredBuyStopLimitOrderUpdateAPI,
    ExpiredSellStopLimitOrderUpdateAPI,
    ModifiedBuyStopOrderExpiryUpdateAPI,
    ModifiedSellStopOrderExpiryUpdateAPI,
    ModifiedBuyLimitOrderExpiryUpdateAPI,
    ModifiedSellLimitOrderExpiryUpdateAPI,
    ModifiedBuyStopLimitOrderExpiryUpdateAPI,
    ModifiedSellStopLimitOrderExpiryUpdateAPI,
    ApprovedUpdateAPI,
    DeniedUpdateAPI,
    ExceptionUpdateAPI
)
from Library.Strategy.Markets import MarketSpecAPI, MarketsAPI
from Library.Strategy.Portfolio import ProductAPI
from Library.System.Limit import LimitAPI, StandingAPI, AdditionAPI
from Library.System.Mandate import MandateAPI
from Library.System.Outlook import OutlookAPI, UnderwayAPI
from Library.System.Record import RecordAPI
from Library.System.Risk import RiskAPI
from Library.System.View import ViewAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Ticker import TickerAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import STAMP, datetime_to_epoch, epoch_to_datetime, parse_datetime, utc_now
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.IO import mkdir, read_text, write_text, write_yaml
from Library.Utility.Math import EPSILON
from Library.Utility.Memory import memory_to_string
from Library.Utility.Path import inspect_destination
from Library.Utility.Service import ServiceAPI
from Library.Utility.Profiler import Timer
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Engine import MachineAPI
    from Library.Indicator.Fundamental import FundamentalAPI
    from Library.Indicator.Sentimental import SentimentalAPI
    from Library.Indicator.Technical import TechnicalAPI
    from Library.Utility.Parameter import Parameter
    from Library.Strategy.Portfolio import PortfolioAPI
    from Library.Strategy.Strategy import StrategyAPI

class SystemType(EnumerationAPI):
    """The kinds of run: the three live ones launched by the cBot, and the three offline ones."""

    Live = 1
    Simulation = 2
    Testing = 3
    Backtesting = 4
    Optimization = 5
    Learning = 6

class SystemAPI(ServiceAPI, ABC):
    """The engine shared by live and offline runs: it assembles the mandates, drives the strategy through its updates and writes the run's results.

    A subclass supplies the updates (`receive_update_*`), executes the actions (`send_action`) and the system machine
    (`system_management`). The run folder constants name where a run writes its manifest, inputs and outputs.
    """

    Exports: str = "Exports"
    Plots: str = "Plots"

    RUNS: str = "Runs"
    INPUT: str = "Input"
    OUTPUT: str = "Output"
    RESULT: str = "Result.json"
    MANIFEST: str = "Run.json"
    PARAMETERS: str = "Parameters.yml"
    CONTRACT: str = "Contract.yml"
    PORTFOLIO: str = "Portfolio.yml"

    def __init__(self,
                 strategy: Union[type[StrategyAPI], Sequence[type[StrategyAPI]]],
                 security: Union[SecurityAPI, Sequence[SecurityAPI]],
                 timeframe: Union[TimeframeAPI, Sequence[TimeframeAPI]],
                 parameters: Union[Parameter, Sequence[Parameter]],
                 risk_free: float = 0.0,
                 benchmark: Union[str, Sequence, None] = None,
                 report: bool = True,
                 export: bool = True,
                 plot: bool = False,
                 run: Union[str, Path, None] = None,
                 description: Union[str, None] = None,
                 revival: int = 0,
                 limits: Union[dict, None] = None,
                 names: Union[Sequence[str], Missing] = MISSING,
                 portfolio: Union[Parameter, None, Missing] = MISSING,
                 mandate_limits: Union[dict, Sequence[dict], Missing] = MISSING,
                 weights: Union[float, Sequence[float], Missing] = MISSING) -> None:
        """Reads the run's settings; nothing is built until the system connects.

        Args:
            strategy: The strategy class, or one for each mandate.
            security: The traded security, or the list of them for a run of several mandates (mandate 0 is the first).
            timeframe: The timeframe, or one for each mandate; the run steps on the finest.
            parameters: The resolved parameters, or one set per security.
            risk_free: The annual risk-free rate the ratios use.
            benchmark: The benchmark securities, as `Provider:Ticker` in a list or in a text split on `,` or `;`; `None` asks for none.
            report: Whether to print the report.
            export: Whether to export the tables.
            plot: Whether to plot the run.
            run: The run folder, where the manifest, inputs and outputs go.
            description: The run's description.
            revival: Crashes the strategy every this many cycles and restores it from its saved state; 0 disables it.
            limits: The hard limits given beside the parameters (`LimitAPI.collect`), which win over those of the `LimitManagement` section.
            names: The name of each mandate, by which several may trade one security; without them each is named after its security.
            portfolio: The section that names the run's portfolio and its settings; the first mandate's `PortfolioManagement` when missing.
            mandate_limits: The hard limits of each mandate over its own book, checked after those of the account; none when missing.
            weights: The weight each mandate starts with; one when missing.

        Raises:
            ValueError: If the parameter sets are not one per security, or two mandates have the same name.
        """
        super().__init__()
        self._connected_: bool = False
        self._revival_: int = revival
        self._cycles_: int = 0
        self._limits_: dict = dict(limits or {})
        self._reviewer_: Union[Parameter, None, Missing] = portfolio
        self._limit_: LimitAPI = LimitAPI({})
        self._limiting_: bool = False
        self._tracking_: bool = False
        self._run_: Union[Path, None] = Path(run) if run else None
        self._reporting_: bool = report
        self._exporting_: bool = export
        self._plotting_: bool = plot
        self._description_: Union[str, None] = description
        self._failures_: list = []
        self._risk_free_: float = risk_free
        self._benchmarking_: bool = benchmark is not None
        self._benchmark_: tuple = tuple(entry.strip() for entry in (benchmark.replace(";", ",").split(",") if isinstance(benchmark, str) else benchmark or ()) if entry and entry.strip())
        self._securities_: tuple = tuple(security) if isinstance(security, (list, tuple)) else (security,)
        self._several_: bool = len(self._securities_) > 1
        self._mandate_parameters_: tuple = self._each_(parameters, "parameter sets")
        self._mandate_limits_: tuple = self._each_({} if mandate_limits is MISSING else mandate_limits, "sets of limits")
        self._mandate_weights_: tuple = self._each_(1.0 if weights is MISSING else weights, "weights")
        self._mandate_strategies_: tuple = self._each_(strategy, "strategies")
        self._mandate_timeframes_: tuple = self._each_(timeframe, "timeframes")
        self._strategy_: type[StrategyAPI] = self._mandate_strategies_[0]
        self._names_: tuple = tuple(names) if names is not MISSING else tuple(self._ticker_(each) for each in self._securities_)
        twice = next((name for name in self._names_ if self._names_.count(name) > 1), None)
        if twice is not None: raise ValueError(f"Mandates: Refused · {twice} names two of them")
        self._security_: SecurityAPI = self._securities_[0]
        # Every mandate is walked and marked on the finest timeframe of them all, so the account has one curve
        self._timeframe_: TimeframeAPI = min(self._mandate_timeframes_) if self._several_ else self._mandate_timeframes_[0]
        self._parameters_: Parameter = self._mandate_parameters_[0]
        self._contract_snapshot_: Union[dict, None] = None
        self._declared_: list = []
        self._markets_: tuple = ()
        self._timeframes_: dict = {}
        self._settling_: dict = {}
        self._deciding_: dict = {}
        self._shutdown_: bool = False
        self._traces_: dict = {}

        self.account: Union[AccountAPI, None] = None
        self.security: SecurityAPI = self._security_
        self.mandates: list[MandateAPI] = []
        self._mandate_: int = 0
        self._engine_: Union[DispatcherAPI, None] = None
        self.markets: dict = {}
        self.indicators: dict = {}
        self.market: Union[MarketAPI, None] = None
        self.indicator: Union[IndicatorAPI, None] = None
        self.technical: Union[TechnicalAPI, None] = None
        self.fundamental: Union[FundamentalAPI, None] = None
        self.sentimental: Union[SentimentalAPI, None] = None
        self.book: Union[BookAPI, None] = None
        self.strategy: Union[StrategyAPI, None] = None
        self.portfolio: Union[PortfolioAPI, None] = None
        self._view_: Union[ViewAPI, None] = None
        self._reviewing_: bool = False
        self._approving_: bool = False
        self._underway_: list[UnderwayAPI] = []
        self._halting_: bool = True
        self._withdrawing_: Union[dict, None] = None
        self._aimed_: dict = {}
        self._unknown_: list[str] = []
        self._decisions_: Union[RecordAPI, None] = None
        self._refused_: list = []
        self._answered_: tuple = ()
        self._denied_: tuple = ()
        self._event_: Union[UpdateID, None] = None
        self.statistics = None
        self.benchmarks = None
        self._annotations_: dict = {}

        self._initialization_timer_: Timer = Timer()
        self._execution_timer_: Timer = Timer()
        self._finalization_timer_: Timer = Timer()

        self._log_: LoggingAPI = LoggingAPI("System Management")

    def _each_(self, values: Any, label: str) -> tuple:
        """Gives every mandate its own of a setting: one value counts for all, a list holds one for each.

        Args:
            values: The value, or the list of them.
            label: What they are, for the refusal.

        Raises:
            ValueError: If a list does not hold one for each security.
        """
        each = tuple(values) if isinstance(values, (list, tuple)) else (values,) * len(self._securities_)
        if len(each) != len(self._securities_): raise ValueError(f"Mandates: Refused · {len(self._securities_)} securities but {len(each)} {label}")
        return each

    def connected(self) -> bool:
        """Tells whether the system is connected."""
        return self._connected_

    def disconnected(self) -> bool:
        """Tells whether the system is not connected."""
        return not self._connected_

    def _declare_(self) -> None:
        """Reads every mandate's markets and checks they can run together; mandate 0's are the run's own.

        Raises:
            ValueError: If a market spans several securities or timeframes, or the first one is not of the security traded.
        """
        self._declared_ = [self._markets_of_(security, timeframe, parameters) for security, timeframe, parameters in zip(self._securities_, self._mandate_timeframes_, self._mandate_parameters_ if self._several_ else (self._parameters_,))]
        self._markets_, self._timeframes_, self._settling_, self._deciding_ = self._declared_[0]

    def _markets_of_(self, security: SecurityAPI, timeframe: TimeframeAPI, parameters: Parameter) -> tuple:
        """Reads the markets of one mandate. One of another security than the mandate trades keeps its name in `Securities`, and is only read.

        Args:
            security: The security it trades.
            timeframe: Its timeframe, the one of a market that gives none.
            parameters: Its parameters.

        Returns:
            Its markets, their timeframes by name, and the places by name in which bars of one instant are settled (finest first) and decided on (as declared).

        Raises:
            ValueError: If a market spans several securities or timeframes, or the first one is not of the security traded.
        """
        ticker = security.Ticker.UID if security is not None and security.Ticker else None
        markets = tuple(replace(market, Securities=()) if [TickerAPI.normalize(each) for each in market.Securities] == [ticker] else market for market in MarketsAPI.declare(parameters.MarketManagement, timeframe.UID))
        # The first market is the one the run steps, prices and reports the mandate by
        if markets[0].Securities: raise ValueError(f"Market {markets[0].Name}: Refused · The first market must be of the security traded, {ticker}")
        for market in markets:
            if len(market.Securities) > 1: raise ValueError(f"Market {market.Name}: Refused · One market on several securities is not supported yet · declare one market per security")
            if len(market.Timeframes) > 1: raise ValueError(f"Market {market.Name}: Refused · One market on several timeframes is not supported yet · declare one market per timeframe")
        timeframes = {market.Name: TimeframeAPI(UID=market.Timeframes[0]) for market in markets}
        settling = {name: rank for rank, name in enumerate(sorted(timeframes, key=lambda name: timeframes[name]))}
        return markets, timeframes, settling, {market.Name: rank for rank, market in enumerate(markets)}

    @staticmethod
    def _reads_(markets: Sequence[MarketSpecAPI]) -> dict[str, str]:
        """Lists the securities a mandate reads and does not trade, by the name of their market.

        Args:
            markets: The mandate's markets.
        """
        return {market.Name: TickerAPI.normalize(market.Securities[0]) for market in markets if market.Securities}

    @staticmethod
    def _section_(parameter: Union[Parameter, None], names: list, name: str) -> Union[Parameter, None]:
        """Picks the part of an indicator section that belongs to one market.

        With several markets every indicator nests under its market's name; with one it may sit at the top level.

        Args:
            parameter: The indicator section, or `None`.
            names: The names of the mandate's markets.
            name: The market's name.

        Returns:
            The market's part, the section itself when it is not nested, or `None` when the market has none.

        Raises:
            ValueError: If the section is not nested under the names of the markets when there are several.
        """
        if not parameter or not any(isinstance(value, dict) for value in parameter.values()):
            if parameter and len(names) > 1: raise ValueError(f"Indicator Management: Refused · With several markets every indicator nests under its market's name · Markets {' · '.join(names)}")
            return parameter
        unknown = [str(key) for key, value in parameter.items() if not isinstance(value, dict) or key not in names]
        if unknown: raise ValueError(f"Indicator Management: Refused · {' · '.join(unknown)} names no market · Markets {' · '.join(names)}")
        return parameter[name] if name in parameter.keys() else None

    @staticmethod
    def _name_markets_(markets: dict, indicators: dict) -> None:
        """Makes each market and each market's indicators reachable by the market's name, and names the markets.

        Args:
            markets: The markets by name.
            indicators: Their indicators by the same names.

        Raises:
            ValueError: If a market's name clashes with an attribute of the object it would be set on.
        """
        if not markets: return
        groups = [markets, *({name: getattr(indicator, kind) for name, indicator in indicators.items() if getattr(indicator, kind) is not None} for kind in ("Technical", "Fundamental", "Sentimental"))]
        for group in groups:
            # Names are cleared first so the clash check does not see the previous naming
            for each in group.values(): each._named_ = {}
            for each in group.values():
                clash = next((name for name in markets if hasattr(each, name)), None)
                if clash is not None: raise ValueError(f"Market {clash}: Refused · {type(each).__name__} already has an attribute or indicator named {clash}")
            for each in group.values(): each._named_ = group
        for name, market in markets.items(): market.Name = name

    @staticmethod
    def _portfolio_(section: Union[Parameter, None]) -> type[PortfolioAPI]:
        """Finds the portfolio class a section selects.

        Args:
            section: The `PortfolioManagement` section.
        """
        from Library.Strategy.Catalog import CatalogAPI
        return CatalogAPI.portfolio(section)

    def _mandate_of_(self, index: int, security: SecurityAPI, parameters: Parameter) -> MandateAPI:
        """Builds one mandate: its strategy, markets, indicators and book.

        Args:
            index: The mandate's position.
            security: The security.
            parameters: The security's parameters.
        """
        strategy = self._mandate_strategies_[index](money_management=parameters.MoneyManagement, risk_management=parameters.RiskManagement, signal_management=parameters.SignalManagement, technical_management=parameters.TechnicalManagement, fundamental_management=parameters.FundamentalManagement, sentimental_management=parameters.SentimentalManagement, portfolio_management=parameters.PortfolioManagement, market_management=parameters.MarketManagement)
        declared, timeframes = self._declared_[index][:2]
        names = [market.Name for market in declared]
        strategy.Markets = dict(zip(names, declared))
        if self._several_: strategy.tag(self._names_[index])
        markets = {name: MarketAPI(mode=strategy.Pricing) for name in names}
        indicators = {name: IndicatorAPI(technical=self._section_(parameters.TechnicalManagement, names, name), fundamental=self._section_(parameters.FundamentalManagement, names, name), sentimental=self._section_(parameters.SentimentalManagement, names, name)) for name in names}
        book = BookAPI()
        book.RiskFree = self._risk_free_
        first = names[0]
        return MandateAPI(Index=index, Name=self._names_[index], Ticker=self._ticker_(security), Security=security, Parameters=parameters, Strategy=strategy, Markets=markets, Timeframes=timeframes, Indicators=indicators, Book=book, Market=markets[first], Indicator=indicators[first], Reads=self._reads_(declared), Weight=self._mandate_weights_[index])

    def _assemble_(self) -> None:
        """Builds the mandates and the portfolio, and makes mandate 0 the run's own.

        The portfolio holds the total of the mandates' books, which with one mandate is that mandate's own book.

        Raises:
            ValueError: If the securities' parameters give different hard limits, which hold for the account and not for one of them, or if a mandate starts with a weight outside the portfolio's bounds.
        """
        self._declare_()
        parameters = self._mandate_parameters_ if self._several_ else (self._parameters_,)
        limits = [LimitAPI.collect(section=each.LimitManagement) for each in parameters]
        if any(each != limits[0] for each in limits): raise ValueError("Limits: Refused · The securities' parameters give different limits")
        self._limits_ = {**limits[0], **self._limits_}
        self.mandates = [self._mandate_of_(index, security, each) for index, (security, each) in enumerate(zip(self._securities_, parameters))]
        mandate, self._mandate_ = self.mandates[0], 0
        self.security, self.strategy, self.markets, self.indicators, self.market, self.indicator, self.book = mandate.Security, mandate.Strategy, mandate.Markets, mandate.Indicators, mandate.Market, mandate.Indicator, mandate.Book
        section = self._parameters_.PortfolioManagement if self._reviewer_ is MISSING else self._reviewer_
        self.portfolio = self._portfolio_(section)(portfolio_management=section)
        for each in self.mandates:
            if self.portfolio.bound(each.Weight) != each.Weight: raise ValueError(f"Weight {each.Name}: Refused · {each.Weight:g} is not between {self.portfolio.MinWeight:g} and {self.portfolio.MaxWeight:g}")
        self.portfolio.Markets = self.strategy.Markets
        self.portfolio.Mandates, self.portfolio.Book = self.mandates, self.book
        self.portfolio.Products = self._products_()
        if self._several_:
            self.portfolio.Book = BookAPI()
            self.portfolio.Book.RiskFree = self._risk_free_
            for each in self.mandates: self.portfolio.Book.join(each.Ticker, each.Book)
        self._view_ = ViewAPI(self.mandates, self.portfolio.Book)

    def _products_(self) -> dict[str, ProductAPI]:
        """Builds what the portfolio reads on the markets of its own, and wires its machine by them.

        Returns:
            Each product by ticker, in the run's order and then as named; none when the portfolio declares no market.

        Raises:
            ValueError: If a market spans several timeframes, the portfolio has no machine to hear it, or it declares indicators and no market to compute them on.
        """
        portfolio, products = self.portfolio, {}
        if not portfolio.MarketManagement:
            lost = next((key for key in ("TechnicalManagement", "FundamentalManagement", "SentimentalManagement") if getattr(portfolio, key)), None)
            if lost: raise ValueError(f"Portfolio {lost}: Refused · It declares no market in MarketManagement to compute them on")
            return products
        portfolio.Markets = {market.Name: market for market in MarketsAPI.declare(portfolio.MarketManagement, self._timeframe_.UID)}
        names, traded = list(portfolio.Markets), dict.fromkeys(mandate.Ticker for mandate in self.mandates)
        for name, market in portfolio.Markets.items():
            if len(market.Timeframes) > 1: raise ValueError(f"Market {name}: Refused · One market on several timeframes is not supported yet · declare one market per timeframe")
            for ticker in [TickerAPI.normalize(each) for each in market.Securities] or traded:
                product = products.setdefault(ticker, ProductAPI(Ticker=ticker))
                product.Timeframes[name], product.Markets[name] = TimeframeAPI(UID=market.Timeframes[0]), MarketAPI(mode=self.strategy.Pricing)
                product.Indicators[name] = IndicatorAPI(technical=self._section_(portfolio.TechnicalManagement, names, name), fundamental=self._section_(portfolio.FundamentalManagement, names, name), sentimental=self._section_(portfolio.SentimentalManagement, names, name))
        if portfolio.portfolio_management() is None: raise ValueError(f"Market {names[0]}: Refused · The portfolio has no machine to hear it")
        return products

    def _connect_(self) -> None:
        """Takes each mandate's indicators, names its markets and marks the system connected."""
        # Reversed, so the run ends on mandate 0 and its attributes stay the run's own
        for mandate in reversed(self.mandates):
            self._enter_(mandate.Index)
            if self.indicator is not None:
                self.technical = mandate.Technical = self.indicator.Technical
                self.fundamental = mandate.Fundamental = self.indicator.Fundamental
                self.sentimental = mandate.Sentimental = self.indicator.Sentimental
            self._name_markets_(self.markets, self.indicators)
        for product in self.portfolio.Products.values() if self.portfolio is not None else (): self._name_markets_(product.Markets, product.Indicators)
        self._connected_ = True

    def _enter_(self, index: int) -> None:
        """Switches the run's current mandate, which the engine's routing and the attributes of the system then follow.

        Args:
            index: The mandate's position.
        """
        if index == self._mandate_: return
        mandate = self.mandates[index]
        self._mandate_ = index
        self.security, self.strategy, self.markets, self.indicators, self.market, self.indicator = mandate.Security, mandate.Strategy, mandate.Markets, mandate.Indicators, mandate.Market, mandate.Indicator
        self.technical, self.fundamental, self.sentimental, self.book = mandate.Technical, mandate.Fundamental, mandate.Sentimental, mandate.Book
        self._markets_, self._timeframes_, self._settling_, self._deciding_ = self._declared_[index]
        if self._engine_ is not None: self._engine_.focus(index)

    def _disconnect_(self) -> None:
        """Marks the system disconnected."""
        self._connected_ = False

    def connect(self, **kwargs):
        """Starts the initialization timer and connects."""
        if self._initialization_timer_._start_ is None: self._initialization_timer_.start()
        return super().connect(**kwargs)

    def disconnect(self):
        """Disconnects and, if the run finished, logs the finalization and its summary."""
        result = super().disconnect()
        if self._transition_(self._finalization_timer_, "Finalization"): self._summary_()
        return result

    def _transition_(self, timer: Timer, phase: str, start: Union[Timer, None] = None) -> bool:
        """Ends a phase's timer, logs it and starts the next one.

        Args:
            timer: The phase's timer.
            phase: The phase's name.
            start: The timer of the next phase, if any.

        Returns:
            `False` when the timer was not running.
        """
        if timer._start_ is None or timer._stop_ is not None: return False
        timer.stop()
        self._log_.info(lambda: f"Phase {phase}: Completed · {timer.result()}")
        if start is not None: start.start()
        return True

    def _summary_(self) -> None:
        """Logs the run's summary at its end; subclasses override it."""
        pass

    @staticmethod
    def _stringify_(df: pl.DataFrame) -> pl.DataFrame:
        """Encodes the nested columns of a table as JSON text, so it can be written as CSV.

        Args:
            df: The table.

        Returns:
            The table; unchanged when no column is nested.
        """
        nested = (pl.List, pl.Struct) + ((pl.Array,) if hasattr(pl, "Array") else ())
        columns = [name for name, dtype in df.schema.items() if isinstance(dtype, nested)]
        if not columns: return df
        def _encode_(value):
            """Encodes one value as JSON."""
            return json.dumps(value.to_list() if isinstance(value, pl.Series) else value, default=str)
        return df.with_columns([pl.col(name).map_elements(_encode_, return_dtype=pl.Utf8).alias(name) for name in columns])

    def _output_(self, name: str, write, content) -> Path:
        """Writes a file into the run's output folder.

        Args:
            name: The file's name.
            write: The writer, taking a path and the content.
            content: The content.

        Returns:
            The file's path.
        """
        path = self._run_ / self.OUTPUT / name
        write(path, content, safe=False)
        return path

    def _annotate_(self, **fields) -> None:
        """Adds fields to the run's manifest, skipping those it already holds. A failure is logged and does not stop the run.

        Args:
            **fields: The fields; `None` values are ignored.
        """
        fields = {key: value for key, value in fields.items() if value is not None and self._annotations_.get(key) != value}
        if self._run_ is None or not fields: return
        path = self._run_ / self.MANIFEST
        try:
            manifest = json.loads(read_text(path)) if path.is_file() else {}
            write_text(path, json.dumps({**manifest, **fields}, indent=2), safe=False)
            self._annotations_.update(fields)
        except Exception as error:
            self._log_.warning(lambda error=error: f"Manifest Operation: Failed · {error}")

    def _publish_(self, name: str, sections: dict) -> Union[Path, None]:
        """Writes sections to a file of the output folder.

        Args:
            name: The file's name.
            sections: The content.

        Returns:
            The path, or `None` when there is no run folder or content, or the write failed.
        """
        if self._run_ is None or not sections: return None
        try:
            path = self._output_(name, write_yaml, sections)
            self._log_.info(lambda: f"Publish Operation: Saved · {path}")
            return path
        except Exception as error:
            self._log_.warning(lambda error=error: f"Publish Operation: Failed · {error}")
            return None

    def _record_contract_(self, security: Union[SecurityAPI, Missing] = MISSING) -> None:
        """Writes a security's contract terms to the run's input, when they changed.

        A run of several securities keeps one file per ticker.

        Args:
            security: The security; the run's own when missing.
        """
        security = self._security_ if security is MISSING else security
        contract = security.Contract if security is not None else None
        if self._run_ is None or contract is None: return
        snapshot = contract.snapshot()
        if snapshot == self._contract_snapshot_: return
        path = self._run_ / self.INPUT / (self.CONTRACT if not self._several_ else Path(Path(self.CONTRACT).stem, f"{self._ticker_(security)}.yml"))
        try:
            write_yaml(path, snapshot, safe=False)
            self._contract_snapshot_ = snapshot
            self._log_.debug(lambda: f"Contract Snapshot: Saved · {path}")
        except Exception as error:
            self._log_.warning(lambda error=error: f"Contract Snapshot: Failed · {error}")

    def _destination_(self, request, temporary: str, scoped: str = "") -> Union[Path, None]:
        """Resolves where an output goes.

        Args:
            request: `True` for the run's output folder, a path to write there, or false or `None` for no output.
            temporary: The temporary folder's name for an output with no run folder.
            scoped: A folder inside the output folder.

        Returns:
            The folder, or `None` for no output.
        """
        if request is None or request is False: return None
        if request is True and self._run_ is not None: return self._run_.joinpath(self.OUTPUT, scoped) if scoped else self._run_ / self.OUTPUT
        return inspect_destination(request, temporary)

    def _decided_(self) -> dict:
        """Returns the record of the decisions as a table to export, the account's in a run of several mandates; none when the run kept none."""
        return {} if self._decisions_ is None else {f"{ACCOUNT_LABEL}/Decisions" if self._several_ else "Decisions": self._decisions_.table()}

    def _note_(self, actions: list[ActionAPI], sender: Union[str, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        """Puts orders and what is said on record, the first time they are seen.

        Args:
            actions: The actions.
            sender: Who asks for them; their mandate or the portfolio when missing.
            reason: Why, when the sender says.
        """
        if self._decisions_ is None: return
        for action in actions:
            if not self._trading_(action) and action.ActionID not in (ActionID.Message, ActionID.Weigh, ActionID.Suspend, ActionID.Resume): continue
            mandate = None if action.ActionID is ActionID.Message and action.Own else self._mandate_at_(action)
            # The only mandate goes by its product, as everywhere else, whatever a file calls it
            name, ticker = ("", "") if mandate is None else (mandate.Name if self._several_ else mandate.Ticker, mandate.Ticker)
            self._decisions_.note(action, self._now_(), sender or ("Portfolio" if action.Own else name), name, ticker, reason or getattr(action, "Reason", None))

    def _export_(self, tables: dict) -> None:
        """Writes the tables as CSV files.

        A table whose name holds `/` goes in a subfolder. A run with a folder writes into its `Output/Export`, any other run into a new stamped folder.
        Failures are logged and recorded in `_failures_`, and the other tables are still written.

        Args:
            tables: The tables by name.
        """
        try:
            ident = getattr(self, "_iid_", None) or self.__class__.__name__
            destination = self._destination_(self._exporting_, self.Exports, "Export")
            if self._run_ is not None and self._exporting_ is True:
                folder = destination
                mkdir(folder, safe=False)
            else:
                base = destination / f"{utc_now():{STAMP}} {ident}"
                folder, index = base, 2
                while folder.exists():
                    folder = base.parent / f"{base.name} ({index})"
                    index += 1
                folder.mkdir(parents=True)
            for name, table in tables.items():
                try:
                    *scope, leaf = name.split("/")
                    path = folder.joinpath(*scope, f"{leaf}.csv")
                    if scope: mkdir(path.parent, safe=False)
                    self._stringify_(table).write_csv(str(path))
                except Exception as error:
                    self._log_.error(lambda n=name, e=error: f"Export Operation: Failed · {n} · {e}")
                    self._failures_.append(f"Export {name}: {error}")
            self._log_.info(lambda: f"Export Operation: Saved · {folder}")
        except Exception as error:
            self._log_.error(lambda error=error: f"Export Operation: Failed · {error}")
            self._failures_.append(f"Export: {error}")

    def _bars_(self, market: Union[MarketAPI, Missing] = MISSING) -> list:
        """Lists a market's bars for the plot.

        Args:
            market: The market; the run's own when missing.

        Returns:
            The tuples of time, open, high, low and close bids, the open's time and the volume when present; empty when the market has no such columns.
        """
        market = self.market if market is MISSING else market
        if market is None: return []
        columns = [str(BarAPI.ID.Timestamp), str(BarAPI.OID.OpenPoint.BidTick.Bid), str(BarAPI.OID.HighPoint.BidTick.Bid), str(BarAPI.OID.LowPoint.BidTick.Bid), str(BarAPI.OID.ClosePoint.BidTick.Bid), str(BarAPI.OID.OpenPoint.BidTick.Timestamp)]
        frame = market.dataframe([*columns, str(BarAPI.ID.Volume)])
        if frame.is_empty() or any(column not in frame.columns for column in columns): return []
        return list(zip(*(frame[column].to_list() for column in frame.columns)))

    @staticmethod
    def _curves_(book: BookAPI, trades: pl.DataFrame) -> tuple[list, list]:
        """Builds the equity and balance curves of a book.

        Args:
            book: The book.
            trades: Its trades table.

        Returns:
            The equity track, and the balance at the opening and after each trade.
        """
        equity = book.EquityCurve.Track
        balance = []
        exit_stamp, exit_balance = str(TradeAPI.ID.ExitTimestamp), str(TradeAPI.ID.ExitBalance)
        if not trades.is_empty() and exit_stamp in trades.columns and exit_balance in trades.columns:
            balance = [(stamp, value) for stamp, value in zip(trades[exit_stamp].to_list(), trades[exit_balance].to_list()) if stamp is not None and value is not None]
        opening = book.InitialBalance
        if opening is not None and equity: balance.insert(0, (equity[0][0], opening))
        return equity, balance

    @staticmethod
    def _label_at_(stamp, bars: list):
        """Finds the bar a moment falls in.

        Args:
            stamp: The moment.
            bars: The bars from `_bars_`.

        Returns:
            The bar's time, or `None`.
        """
        if stamp is None or not bars: return None
        # The bar holding a moment is the last one that opened at or before it
        index = bisect.bisect_right(bars, stamp, key=lambda bar: bar[5]) - 1
        return bars[index][0] if index >= 0 else None

    def _prices_(self, markets: dict) -> dict:
        """Lists the bars of every market.

        Args:
            markets: The markets by name.
        """
        return {name: self._bars_(market) for name, market in markets.items()}

    def _markers_(self, trades: pl.DataFrame, bars: list) -> list:
        """Lists the trades as markers on the price chart.

        Args:
            trades: The trades table.
            bars: The bars the markers refer to.

        Returns:
            One tuple per trade: its UID, direction, entry and exit bars, entry and exit prices and net P&L.
        """
        if trades.is_empty(): return []
        fields = (str(TradeAPI.ID.UID), str(TradeAPI.ID.Direction), str(TradeAPI.ID.EntryTimestamp), str(TradeAPI.ID.ExitTimestamp), str(TradeAPI.ID.EntryPrice), str(TradeAPI.ID.ExitPrice), str(TradeAPI.ID.NetPnL))
        if any(field not in trades.columns for field in fields): return []
        return [(row[0], str(row[1]), self._label_at_(row[2], bars), self._label_at_(row[3], bars), row[4], row[5], row[6] or 0.0) for row in zip(*(trades[field].to_list() for field in fields))]

    def _units_(self, account: Union[AccountAPI, None], security: Union[SecurityAPI, Missing] = MISSING) -> tuple:
        """Names the units a report denominates in.

        Args:
            account: The account.
            security: The security; the run's own when missing.

        Returns:
            The account's asset, the security's unit and its quote asset.
        """
        ticker = getattr(self._security_ if security is MISSING else security, "Ticker", None)
        return getattr(account, "Asset", None) or None, getattr(ticker, "Unit", None), getattr(ticker, "QuoteAsset", None)

    @staticmethod
    def _ticker_(security: SecurityAPI) -> str:
        """Returns a security's ticker as text, `Security` when it has none.

        Args:
            security: The security.
        """
        return str(getattr(getattr(security, "Ticker", None), "UID", None) or "Security")

    @staticmethod
    def _securitize_(frame: pl.DataFrame, ticker: str) -> pl.DataFrame:
        """Puts a `Security` column first in a table.

        Args:
            frame: The table.
            ticker: The security's ticker.
        """
        return frame.select(pl.lit(ticker, dtype=pl.String).alias(str(PositionAPI.ID.Security)), pl.all())

    @staticmethod
    def _travels_(ticker: str, bars: list, marked: list, currency: str) -> list:
        """Computes the excursions of a security's trades, each row led by the security.

        Args:
            ticker: The security's ticker.
            bars: The bars.
            marked: The trade markers.
            currency: The account's asset.
        """
        return [{str(PositionAPI.ID.Security): ticker, **row} for row in excursion(bars, marked, currency)]

    @staticmethod
    def _label_(security: SecurityAPI, suffix: Union[str, None] = None) -> str:
        """Names a security for the reports.

        Args:
            security: The security.
            suffix: Appended to the name, if any.

        Returns:
            The ticker, its description, its contract's type and the suffix, joined by ` · `.
        """
        ticker = security.Ticker if security else None
        contract = security.Contract if security else None
        kind = contract.Type if contract else None
        parts = [SystemAPI._ticker_(security)]
        if ticker and ticker.Description: parts.append(str(ticker.Description))
        if kind is not None: parts.append(kind.name if hasattr(kind, "name") else str(kind))
        if suffix: parts.append(suffix)
        return " · ".join(parts)

    @staticmethod
    def _measure_(indicator: IndicatorAPI) -> int:
        """Returns the warmup an indicator set needs: the largest window of its technical, fundamental and sentimental indicators.

        Args:
            indicator: The indicator set.
        """
        return max(getattr(indicator.Technical, "Window", 0) or 0, getattr(indicator.Fundamental, "Window", 0) or 0, getattr(indicator.Sentimental, "Window", 0) or 0)

    @classmethod
    def _widest_(cls, parameters: Parameter) -> int:
        """Returns the largest warmup any market of a parameter set needs.

        Args:
            parameters: The resolved parameters.
        """
        sections = [parameters.TechnicalManagement, parameters.FundamentalManagement, parameters.SentimentalManagement]
        nested = [name for section in sections if section for name, value in section.items() if isinstance(value, dict)]
        if not nested: return cls._measure_(IndicatorAPI(technical=sections[0], fundamental=sections[1], sentimental=sections[2]))
        return max(cls._measure_(IndicatorAPI(*(section[name] if section and name in section.keys() else None for section in sections))) for name in dict.fromkeys(nested))

    def _indicator_window_(self, timeframe: Union[str, Missing] = MISSING) -> int:
        """Returns the warmup the indicators of a timeframe need.

        Args:
            timeframe: The timeframe's UID; the run's when missing.

        Returns:
            The largest window among the markets on that timeframe.
        """
        clock = timeframe if timeframe is not MISSING else self._timeframe_.UID
        reads = self._reads_(self._markets_)
        return max((self._measure_(self.indicators[name]) for name, each in self._timeframes_.items() if each.UID == clock and name not in reads), default=self._measure_(self.indicator))

    def _benchmarks_(self, start, stop, holds: list) -> dict:
        """Builds the benchmark series of the report.

        Each security held contributes its buy and hold; each named benchmark is read from the database at the run's timeframe.
        A benchmark that cannot be read is skipped with a warning.

        Args:
            start: The first day.
            stop: The last day.
            holds: The `(security, bars)` of each mandate.

        Returns:
            The closes by time, by benchmark label.
        """
        benchmarks = {self._label_(security, "Buy & Hold"): [(bar[0], bar[4]) for bar in bars] for security, bars in holds if bars}
        database = getattr(self, "_db_", None)
        if not self._benchmark_: return benchmarks
        if database is None:
            self._log_.warning(lambda: f"Benchmark Operation: Skipped · Due to no Database connection ({' · '.join(self._benchmark_)})")
            return benchmarks
        for spec in self._benchmark_:
            try:
                provider_uid, _, ticker_uid = spec.rpartition(":")
                security = SecurityAPI(Provider=provider_uid or self._security_.Provider, Ticker=ticker_uid, db=database, autoload=True)
                first, last = parse_datetime(start, end_of_day=False), parse_datetime(stop, end_of_day=True)
                tape, frame = TapeAPI.span(database, security.UID, self._timeframe_, first, last, pip=security.Contract.PipSize)
                frame = frame.filter(pl.col("Timestamp") >= datetime_to_epoch(first))
                if frame.is_empty(): raise ValueError(f"No {self._timeframe_.UID} Bars")
                benchmarks[self._label_(security)] = list(zip(map(epoch_to_datetime, frame["Timestamp"].to_list()), tape.Bids[frame["Close"].to_numpy()].tolist()))
            except Exception as error:
                self._log_.warning(lambda s=spec, e=error: f"Benchmark Operation: Skipped · {s} · {e}")
        return benchmarks

    def _workspace_(self, workspace):
        """Lets an engine add its search space to the plot's workspace; the base adds nothing.

        Args:
            workspace: The workspace.
        """
        return workspace

    def _analysis_(self) -> dict:
        """Lets an engine add its own tables to the report; the base adds none."""
        return {}

    def _plot_(self, book: BookAPI, account: Union[AccountAPI, None], start, stop, benchmarks: dict, tables: dict, bars: list, trades: pl.DataFrame, strategy: Union[StrategyAPI, None], marked: list, travels: list) -> None:
        """Draws the plot of the run, logging a failure instead of raising it.

        Args:
            book: The book.
            account: The account.
            start: The first day.
            stop: The last day.
            benchmarks: The benchmark series.
            tables: The tables.
            bars: The price bars.
            trades: The trades table.
            strategy: The strategy.
            marked: The trade markers.
            travels: The trades' excursions.
        """
        try: self._draw_(book, account, start, stop, benchmarks, tables, bars, trades, strategy, marked, travels)
        except Exception as error:
            self._log_.error(lambda error=error: f"Plot Operation: Failed · {error}")
            self._failures_.append(f"Plot: {error}")

    def _draw_(self, book: BookAPI, account: Union[AccountAPI, None], start, stop, benchmarks: dict, tables: dict, bars: list, trades: pl.DataFrame, strategy: Union[StrategyAPI, None], marked: list, travels: list) -> None:
        """Builds the run's workspace and renders it.

        The workspace is always encoded into the run's result file; the HTML plot is rendered only when plotting was asked for.

        Args:
            book: The book.
            account: The account.
            start: The first day.
            stop: The last day.
            benchmarks: The benchmark series.
            tables: The tables.
            bars: The price bars.
            trades: The trades table.
            strategy: The strategy.
            marked: The trade markers.
            travels: The trades' excursions.
        """
        equity, balance = self._curves_(book, trades)
        ticker = " · ".join(mandate.Name for mandate in self.mandates) if self._several_ else self._ticker_(self._security_)
        strategies, frames = self._listed_(each.__name__ for each in self._mandate_strategies_), self._listed_(each.UID for each in self._mandate_timeframes_)
        title = f"{self.__class__.__name__} · {strategies} · {ticker} {frames} · {start} → {stop}"
        workspace = backtest(
            title=title,
            description=self._description_,
            anchor=start,
            currency=account.Asset if account is not None and account.Asset else "",
            bars=bars,
            equity=equity,
            balance=balance,
            signals=strategy.Signals if strategy is not None else [],
            trades=marked,
            benchmarks=benchmarks,
            directional=(strategy.DirectionalEntryThreshold, strategy.DirectionalExitThreshold) if strategy is not None else MISSING,
            volumetric=(strategy.VolumeEntryThreshold, strategy.VolumeExitThreshold) if strategy is not None else MISSING,
            sheets=tables,
            excursions=travels)
        workspace = self._workspace_(workspace)
        self._result_(workspace)
        if not self._plotting_: return
        destination = self._destination_(self._plotting_, self.Plots)
        naming = "Plot" if self._run_ is not None and self._plotting_ is True else f"{utc_now():{STAMP}} {ticker} {strategies}"
        path = workspace.render(destination, name=naming)
        self._log_.info(lambda: f"Plot Operation: Rendered · {path}")

    def _result_(self, workspace) -> None:
        """Writes the workspace's payload to the run's `Result.json`, which the web app reads. A failure is logged and recorded.

        Args:
            workspace: The workspace.
        """
        if self._run_ is None: return
        try:
            path = self._output_(self.RESULT, write_text, workspace.encode())
            self._log_.info(lambda: f"Result Operation: Saved · {path} · {memory_to_string(path.stat().st_size)}")
        except Exception as error:
            self._log_.error(lambda error=error: f"Result Operation: Failed · {error}")
            self._failures_.append(f"Result: {error}")

    @contextmanager
    def quieted(self, level: VerboseLevel = VerboseLevel.Warning):
        """Lowers the console and file sinks to a level for the duration of a block, unless the run is delivering something.

        Args:
            level: The level to lower both sinks to.

        Yields:
            The system.
        """
        if self._reporting_ or self._exporting_ or self._plotting_:
            yield self
            return
        with self._log_.console.temporary(level), self._log_.file.temporary(level): yield self

    @contextmanager
    def deliverables(self, report: bool, export: bool, plot: bool):
        """Sets the report, export and plot flags for the duration of a block, so only the run that delivers produces output.

        Args:
            report: Whether to print the report.
            export: Whether to export the tables.
            plot: Whether to plot.

        Yields:
            The system.
        """
        restored = (self._reporting_, self._exporting_, self._plotting_)
        self._reporting_, self._exporting_, self._plotting_ = report, export, plot
        try: yield self
        finally: self._reporting_, self._exporting_, self._plotting_ = restored

    @staticmethod
    def _render_(frame: pl.DataFrame) -> str:
        """Renders a table as text, breaking it where the metrics change group.

        Args:
            frame: The table.
        """
        return DataframeAPI.render(frame, metric_breaks(frame[STATISTICS_METRICS_LABEL].to_list()) if STATISTICS_METRICS_LABEL in frame.columns else ())

    @staticmethod
    def _equity_(book: BookAPI) -> pl.DataFrame:
        """Builds the equity table of a book: its equity curve and, when tracked, the margin used, the free margin and the margin level.

        Args:
            book: The book.
        """
        equity = pl.DataFrame(book.EquityCurve.Track, schema={"Timestamp": pl.Datetime("us"), "Equity": pl.Float64}, orient="row")
        if not book.MarginTrack: return equity
        used = pl.DataFrame(book.MarginTrack, schema={"Timestamp": pl.Datetime("us"), "Used Margin": pl.Float64}, orient="row")
        return equity.join(used, on="Timestamp", how="left", maintain_order="left").with_columns((pl.col("Equity") - pl.col("Used Margin")).alias("Free Margin"), pl.when(pl.col("Used Margin") > EPSILON).then(pl.col("Equity") / pl.col("Used Margin") * 100.0).alias("Margin Level"))

    def _tables_(self, book: BookAPI, trades: pl.DataFrame, net: pl.DataFrame, ticker: str, units: tuple) -> dict:
        """Builds the report tables of one book.

        Args:
            book: The book.
            trades: The trades table.
            net: The net report.
            ticker: The security's ticker.
            units: The units to denominate in.

        Returns:
            The orders, positions, trades, deals and net tables, led by the security except the net one.
        """
        return {
            "Orders": self._securitize_(denominate(order_view(book.Orders), *units), ticker),
            "Positions": self._securitize_(denominate(position_view(book.Positions), *units), ticker),
            "Trades": self._securitize_(denominate(trade_view(trades), *units), ticker),
            "Deals": self._securitize_(denominate(deal_view(trades if trades.is_empty() else aggregate_trades(trades)), *units), ticker),
            "Net": unitize(net, units[0]),
        }

    def _announce_(self, tables: dict) -> None:
        """Logs each non-empty table.

        Args:
            tables: The tables by name.
        """
        for name, table in tables.items():
            if table.is_empty(): continue
            self._log_.info(lambda n=name, t=table: f"Report {n}: {self._render_(t)}")

    @staticmethod
    def _holdings_(book: BookAPI, stop: Union[datetime, None]) -> list:
        """Lists what a book held and when, each trade and each position still open; an enlarged position counts from its first fill.

        Args:
            book: The book.
            stop: When the run ended.

        Returns:
            The `(start, stop, direction, volume)` of each.
        """
        spans = [(trade.EntryTimestamp.DateTime, trade.ExitTimestamp.DateTime, trade.Direction, trade.Volume) for trade in book.closed()]
        spans += [(position.EntryTimestamp.DateTime, stop, position.Direction, position.Volume) for position in book.BuyPositions + book.SellPositions if stop is not None]
        return [span for span in spans if span[0] < span[1]]

    def _report_mandates_(self, account: Union[AccountAPI, None], start, stop) -> None:
        """Reports a run of several securities: each mandate's tables and series, then the account's.

        The account's tables (mandates, net, margin, benchmark and equity) come last, so the terminal report ends on its totals.

        Args:
            account: The account.
            start: The first day.
            stop: The last day.
        """
        total = self.portfolio.Book
        net = generate_net_report(total.Positions, total.Trades, account, start, stop, (total.BuyEquityCurve, total.SellEquityCurve, total.EquityCurve))
        self.statistics, self.benchmarks = net, None
        if not (self._reporting_ or self._exporting_ or self._plotting_): return
        currency = getattr(account, "Asset", None) or None
        tables, series, holds, marks, travels, benchmarks, compared = {}, {}, [], {}, [], {}, {}
        for mandate in self.mandates:
            book, units, prices = mandate.Book, self._units_(account, mandate.Security), self._prices_(mandate.Markets)
            bars = next(iter(prices.values()), [])
            trades = book.Trades
            holds.append((mandate.Security, bars))
            marks[mandate.Name] = self._markers_(trade_view(trades), bars)
            travels.extend(self._travels_(mandate.Name, bars, marks[mandate.Name], currency or ""))
            mandate_net = generate_net_report(book.Positions, trades, account, start, stop, (book.BuyEquityCurve, book.SellEquityCurve, book.EquityCurve))
            for name, table in self._tables_(book, trades, mandate_net, mandate.Ticker, units).items(): tables[f"{mandate.Name}/{name}"] = table
            compared[mandate.Name] = mandate.Ticker, mandate_net, book.EquityCurve.Track, self._holdings_(book, total.EquityCurve.Stop)
            for name, frame in self._series_(book, prices, mandate.Strategy).items(): series[f"{mandate.Name}/{name}"] = denominate(frame, *units)
        if self._benchmarking_:
            try: benchmarks = self._benchmarks_(start, stop, holds)
            except Exception as error: self._log_.error(lambda error=error: f"Benchmark Operation: Failed · {error}")
            self.benchmarks = generate_benchmark_report(total.EquityCurve.Track, benchmarks, start, stop, risk_free=self._risk_free_)
        tables[f"{ACCOUNT_LABEL}/Mandates"] = generate_mandate_report(compared, net, total.EquityCurve.Track, None if self._decisions_ is None else self._decisions_.refused(), currency)
        tables[f"{ACCOUNT_LABEL}/Net"] = unitize(net, currency)
        tables[f"{ACCOUNT_LABEL}/Margin"] = unitize(generate_margin_report(total), currency)
        if self.benchmarks is not None and not self.benchmarks.is_empty(): tables[f"{ACCOUNT_LABEL}/{BENCHMARK_LABEL}"] = self.benchmarks
        series[f"{ACCOUNT_LABEL}/Equity"] = denominate(self._equity_(total), currency)
        chart = self.mandates[0]
        self._plot_(total, account, start, stop, benchmarks, tables, holds[0][1], total.Trades, chart.Strategy, marks[chart.Name], travels)
        if self._reporting_: self._announce_(tables)
        if self._exporting_: self._export_({**tables, **series, **self._decided_()})
        self._delivered_()

    def _report_(self, book: BookAPI, account: Union[AccountAPI, None], start, stop) -> None:
        """Reports the run: computes its statistics and, as asked, prints, exports and plots them.

        The statistics are always computed, since a fitness reads them. Failures of the outputs are collected and raised together.

        Args:
            book: The book; nothing is done without one.
            account: The account.
            start: The first day.
            stop: The last day.

        Raises:
            RuntimeError: If an output failed.
        """
        if book is None: return
        if self._several_: return self._report_mandates_(account, start, stop)
        positions, trades = book.Positions, book.Trades
        net = generate_net_report(positions, trades, account, start, stop, (book.BuyEquityCurve, book.SellEquityCurve, book.EquityCurve))
        self.statistics = net
        self.benchmarks = None
        if not (self._reporting_ or self._exporting_ or self._plotting_): return
        prices, bars, benchmarks = {}, [], {}
        try:
            prices = self._prices_(self.markets)
            bars = next(iter(prices.values()), [])
            benchmarks = self._benchmarks_(start, stop, [(self._security_, bars)])
        except Exception as error: self._log_.error(lambda error=error: f"Benchmark Operation: Failed · {error}")
        if self._benchmarking_: self.benchmarks = generate_benchmark_report(book.EquityCurve.Track, benchmarks, start, stop, risk_free=self._risk_free_)
        view = trade_view(trades)
        units, ticker = self._units_(account), self._ticker_(self._security_)
        tables = self._tables_(book, trades, net, ticker, units)
        tables["Margin"] = unitize(generate_margin_report(book), units[0])
        if self.benchmarks is not None and not self.benchmarks.is_empty(): tables[BENCHMARK_LABEL] = self.benchmarks
        marked = self._markers_(view, bars)
        self._plot_(book, account, start, stop, benchmarks, tables, bars, view, self.strategy, marked, self._travels_(ticker, bars, marked, units[0] or ""))
        if self._reporting_: self._announce_({**tables, **self._analysis_()})
        if self._exporting_:
            self._export_({**tables, **{name: denominate(frame, *units) for name, frame in self._series_(book, prices).items()}, **self._decided_()})
        self._delivered_()

    def _series_(self, book: BookAPI, prices: dict, strategy: Union[StrategyAPI, Missing] = MISSING) -> dict:
        """Builds the time series of a book to export: the equity, each market's prices from the first equity point and the strategy's signals.

        Args:
            book: The book.
            prices: The price bars by market name.
            strategy: The strategy whose signals to export; the run's own when missing.

        Returns:
            The tables by name; a run with several markets names them `Prices/<market>`.
        """
        series = {"Equity": self._equity_(book)}
        for name, bars in prices.items():
            if not bars or not series["Equity"].height: continue
            frame = pl.DataFrame([row[:5] for row in bars], schema={"Timestamp": pl.Datetime("us"), "Open": pl.Float64, "High": pl.Float64, "Low": pl.Float64, "Close": pl.Float64}, orient="row")
            series["Prices" if len(prices) == 1 else f"Prices/{name}"] = frame.filter(pl.col("Timestamp") >= series["Equity"]["Timestamp"][0])
        signals = getattr(self.strategy if strategy is MISSING else strategy, "Signals", None)
        if signals: series["Signals"] = pl.DataFrame(signals, schema={"Timestamp": pl.Datetime("us"), "Signal": pl.Float64, "Delta": pl.Float64, "Exposure": pl.Float64, "Order": pl.Float64}, orient="row")
        return series

    @staticmethod
    def _listed_(names: Iterable[str]) -> str:
        """Joins what the mandates are called by, each name once."""
        return " · ".join(dict.fromkeys(names))

    def _identity_(self) -> str:
        """Names the run for logs and progress: its tickers and timeframes."""
        ticker = " · ".join(mandate.Name for mandate in self.mandates) if self._several_ else self._ticker_(self._security_)
        frame = self._listed_(each.UID for each in self._mandate_timeframes_) if self._timeframe_ is not None else None
        return f"{ticker} {frame}" if frame else ticker

    def _delivered_(self) -> None:
        """Raises the failures the outputs collected, then forgets them.

        Raises:
            RuntimeError: If any output failed.
        """
        if not self._failures_: return
        summary = " · ".join(self._failures_)
        self._failures_ = []
        raise RuntimeError(f"Output Operation: Failed · {summary}")

    @abstractmethod
    def send_action(self, action: ActionAPI) -> None:
        """Sends an action to the broker or the simulation.

        Args:
            action: The action.
        """
        raise NotImplementedError

    @abstractmethod
    def receive_update_id(self) -> UpdateID:
        """Reads the identifier of the next update.

        Returns:
            The update.
        """
        raise NotImplementedError

    @abstractmethod
    def _receive_update_init_(self, offset: int = 1) -> InitUpdateAPI:
        """Reads the handshake update's payload.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    @abstractmethod
    def receive_update_account(self, offset: int = 1) -> AccountAPI:
        """Reads the account of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_account_(self) -> AccountAPI:
        """Reads the account of an update, where a subclass may hook in."""
        return self.receive_update_account()

    @abstractmethod
    def receive_update_security(self, offset: int = 1) -> SecurityAPI:
        """Reads the security of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_security_(self) -> SecurityAPI:
        """Reads the security of an update, where a subclass may hook in."""
        return self.receive_update_security()

    @abstractmethod
    def receive_update_tick(self, offset: int = 1) -> TickAPI:
        """Reads the tick of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_tick_(self) -> TickAPI:
        """Reads the tick of an update, which becomes the last its mandate has seen."""
        tick = self.mandates[self._mandate_].Tick = self.receive_update_tick()
        return tick

    @abstractmethod
    def receive_update_bar(self, offset: int = 1) -> BarAPI:
        """Reads the bar of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_bar_(self) -> BarAPI:
        """Reads the bar of an update, where a subclass may hook in."""
        return self.receive_update_bar()

    def _receive_update_market_bar_(self) -> tuple[str, BarAPI]:
        """Reads the market and the bar of a bar update.

        Returns:
            The market's name, which is the first market's when the engine does not name one, and the bar.
        """
        return self._markets_[0].Name, self._receive_update_bar_()

    def _bar_update_(self, closed: bool) -> BarUpdateAPI:
        """Builds the update of a bar.

        Args:
            closed: Whether the bar closed; a closed bar becomes its market's last bar.
        """
        name, bar = self._receive_update_market_bar_()
        market, indicator = self.markets[name], self.indicators[name]
        if closed: market.Bar = bar
        return BarUpdateAPI(Account=self.account, Security=self.security, Market=market, Technical=indicator.Technical, Fundamental=indicator.Fundamental, Sentimental=indicator.Sentimental, Book=self.book, Bar=bar)

    def _initialize_(self, warmups: dict) -> None:
        """Starts the running mandate's markets and their indicators from their warmup bars.

        Args:
            warmups: The warmup table of each market by name; a market without one starts empty.
        """
        self._warm_(self.markets, self.indicators, warmups)

    @staticmethod
    def _warm_(markets: dict, indicators: dict, warmups: dict) -> None:
        """Starts markets and their indicators from their warmup bars.

        Args:
            markets: The markets by name.
            indicators: The indicators of each by name.
            warmups: The warmup table of each by name; a market without one starts empty.
        """
        for name, market in markets.items():
            warmup, indicator = warmups.get(name), indicators[name]
            if warmup is not None and warmup.height: market.init_data(warmup)
            indicator.Technical.init_data(market)
            indicator.Fundamental.init_data(market)
            indicator.Sentimental.init_data(market)

    @abstractmethod
    def receive_update_order(self, offset: int = 1) -> OrderAPI:
        """Reads the order of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_order_(self) -> OrderAPI:
        """Reads the order of an update, where a subclass may hook in."""
        return self.receive_update_order()

    @abstractmethod
    def receive_update_position(self, offset: int = 1) -> PositionAPI:
        """Reads the position of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_position_(self) -> PositionAPI:
        """Reads the position of an update, where a subclass may hook in."""
        return self.receive_update_position()

    @abstractmethod
    def receive_update_trade(self, offset: int = 1) -> TradeAPI:
        """Reads the trade of an update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    @abstractmethod
    def receive_update_position_trade(self, offset: int = 1) -> tuple[PositionAPI, TradeAPI]:
        """Reads the position and the trade of an update that carries both.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    def _receive_update_position_trade_(self, status: PositionStatus) -> tuple[PositionAPI, TradeAPI]:
        """Reads the position and trade of an update and marks the position's status.

        Args:
            status: The status to give the position.
        """
        pos, trade = self.receive_update_position_trade()
        pos.Status = status
        return pos, trade

    def _receive_update_trade_(self) -> TradeAPI:
        """Reads the trade of an update, where a subclass may hook in."""
        return self.receive_update_trade()

    @abstractmethod
    def receive_update_denied(self, offset: int = 1) -> tuple[ActionID, str]:
        """Reads the action and the reason of a refusal.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    @abstractmethod
    def receive_update_exception(self, offset: int = 1) -> str:
        """Reads the message of an exception update.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    @abstractmethod
    def receive_update_margin_call(self, offset: int = 1) -> tuple[float, float]:
        """Reads the margin level and the threshold of a margin call.

        Args:
            offset: Where the payload starts, for engines that read from a message.
        """
        raise NotImplementedError

    @abstractmethod
    def system_management(self) -> MachineAPI:
        """Builds the machine that governs the run itself: its initialization, execution and termination.

        Returns:
            The machine.
        """
        raise NotImplementedError

    def _process_updates_(self, engine: DispatcherAPI) -> list[ActionAPI]:
        """Receives updates and hands them to the machines until a cycle ends.

        A cycle ends at `Complete` or `Shutdown`. Updates bound to a security are routed to its mandate, the others reach every mandate.
        Several bars that close together are handed over as one: settled in timeframe order, then decided in the markets' order.

        Args:
            engine: The dispatcher engine.

        Returns:
            The actions the machines produced.
        """
        actions: list[ActionAPI] = []
        pending = None
        while True:
            update_id = pending if pending is not None else self.receive_update_id()
            pending = None
            if self._event_ is None: self._event_ = update_id
            # Updates of the whole account name no mandate; the others are routed to the mandate they belong to
            if self._several_ and not self._wide_(update_id): self._enter_(self._receive_update_mandate_())
            if self._underway_: self._heard_(update_id)
            match update_id:
                case UpdateID.Init:
                    actions += self._everyone_(engine, update_id, self._receive_update_init_())
                case UpdateID.Complete:
                    actions += engine.perform(update_id, CompleteUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
                    return actions
                case UpdateID.Shutdown:
                    self._shutdown_ = True
                    actions += self._everyone_(engine, update_id, CompleteUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
                    return actions
                case UpdateID.Account:
                    self.account = self._receive_update_account_()
                    if self._several_: self.portfolio.Book.Account = self.account
                    actions += self._everyone_(engine, update_id, AccountUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
                case UpdateID.Security:
                    self.security = self.mandates[self._mandate_].Security = self._receive_update_security_()
                    actions += engine.perform(update_id, SecurityUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
                case UpdateID.Execution:
                    actions += self._everyone_(engine, update_id, ExecutionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book))
                case UpdateID.Tick:
                    actions += engine.perform(update_id, TickUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Tick=self._receive_update_tick_()))
                case UpdateID.BarOpened:
                    update = self._bar_update_(False)
                    actions += engine.perform(update_id, update, update.Market.Name)
                case UpdateID.BarClosed:
                    closed = []
                    while update_id is UpdateID.BarClosed:
                        # The answers to a mandate's orders come before its next bar, so what none came for is on its way no more
                        if self._underway_: self._underway_ = [order for order in self._underway_ if order.Mandate != self._mandate_]
                        closed.append(self._bar_update_(True))
                        update_id = self.receive_update_id()
                        if self._several_ and update_id is UpdateID.BarClosed: self._enter_(self._receive_update_mandate_())
                    # The update that ended the group of closed bars is handled on the next turn
                    pending = update_id
                    if len(closed) == 1: actions += engine.perform(UpdateID.BarClosed, closed[0], closed[0].Market.Name)
                    else:
                        for update in sorted(closed, key=lambda update: self._settling_[update.Market.Name]): actions += engine.settle(UpdateID.BarClosed, update, update.Market.Name)
                        # Bricks that one tick completed are all settled, and their market decides once, on the last
                        latest = {update.Market.Name: update for update in closed}
                        for update in sorted(latest.values(), key=lambda update: self._deciding_[update.Market.Name]): actions += engine.decide(UpdateID.BarClosed, update, update.Market.Name)
                case UpdateID.AskAboveTarget:
                    actions += engine.perform(update_id, TickUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Tick=self._hit_(update_id, self._receive_update_tick_())))
                case UpdateID.AskBelowTarget:
                    actions += engine.perform(update_id, TickUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Tick=self._hit_(update_id, self._receive_update_tick_())))
                case UpdateID.BidAboveTarget:
                    actions += engine.perform(update_id, TickUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Tick=self._hit_(update_id, self._receive_update_tick_())))
                case UpdateID.BidBelowTarget:
                    actions += engine.perform(update_id, TickUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Tick=self._hit_(update_id, self._receive_update_tick_())))
                case UpdateID.EquityBelowTarget:
                    # The limits follow the equity at the end of every cycle; what the broker refused to close or cancel here is asked for again, now that its product trades
                    self._withdrawing_ = {key: bar for key, bar in (self._withdrawing_ or {}).items() if key[0] != self._mandate_}
                case UpdateID.OpenedBuyPosition:
                    actions += engine.perform(update_id, OpenedBuyPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.OpenedSellPosition:
                    actions += engine.perform(update_id, OpenedSellPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.DecreasedBuyPositionVolume:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Opened))
                    actions += engine.perform(update_id, DecreasedBuyPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.DecreasedSellPositionVolume:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Opened))
                    actions += engine.perform(update_id, DecreasedSellPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.IncreasedBuyPositionVolume:
                    actions += engine.perform(update_id, IncreasedBuyPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.IncreasedSellPositionVolume:
                    actions += engine.perform(update_id, IncreasedSellPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.ModifiedBuyPositionStopLoss:
                    actions += engine.perform(update_id, ModifiedBuyPositionStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.ModifiedSellPositionStopLoss:
                    actions += engine.perform(update_id, ModifiedSellPositionStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.ModifiedBuyPositionTakeProfit:
                    actions += engine.perform(update_id, ModifiedBuyPositionTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.ModifiedSellPositionTakeProfit:
                    actions += engine.perform(update_id, ModifiedSellPositionTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=self._traced_position_(update_id, self._receive_update_position_())))
                case UpdateID.ClosedBuyPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, ClosedBuyPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.ClosedSellPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, ClosedSellPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.StopLossBuyPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, StopLossBuyPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.StopLossSellPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, StopLossSellPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.TakeProfitBuyPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, TakeProfitBuyPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.TakeProfitSellPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, TakeProfitSellPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.MarginCallBuyPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, MarginCallBuyPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.MarginCallSellPosition:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Closed))
                    actions += engine.perform(update_id, MarginCallSellPositionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.MarginCallDecreasedBuyPositionVolume:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Opened))
                    actions += engine.perform(update_id, MarginCallDecreasedBuyPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.MarginCallDecreasedSellPositionVolume:
                    pos, trade = self._traced_trade_(update_id, self._receive_update_position_trade_(PositionStatus.Opened))
                    actions += engine.perform(update_id, MarginCallDecreasedSellPositionVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Position=pos, Trade=trade))
                case UpdateID.MarginCallTrigger:
                    level, threshold = self.receive_update_margin_call()
                    self.portfolio.Book.margin_call()
                    self._log_.warning(lambda level=level, threshold=threshold: f"Margin Call: Triggered (Level {level:.2f}% · Threshold {threshold:g}%)")
                    actions += self._everyone_(engine, update_id, MarginCallTriggerUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Level=level, Threshold=threshold))
                case UpdateID.OpenedBuyStopOrder:
                    actions += engine.perform(update_id, OpenedBuyStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.OpenedSellStopOrder:
                    actions += engine.perform(update_id, OpenedSellStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopOrderVolume:
                    actions += engine.perform(update_id, ModifiedBuyStopOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopOrderVolume:
                    actions += engine.perform(update_id, ModifiedSellStopOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopOrderStopPrice:
                    actions += engine.perform(update_id, ModifiedBuyStopOrderStopPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopOrderStopPrice:
                    actions += engine.perform(update_id, ModifiedSellStopOrderStopPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedBuyStopOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedSellStopOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedBuyStopOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedSellStopOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedBuyStopOrder:
                    actions += engine.perform(update_id, ClosedBuyStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedSellStopOrder:
                    actions += engine.perform(update_id, ClosedSellStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledBuyStopOrder:
                    actions += engine.perform(update_id, FilledBuyStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledSellStopOrder:
                    actions += engine.perform(update_id, FilledSellStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredBuyStopOrder:
                    actions += engine.perform(update_id, ExpiredBuyStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredSellStopOrder:
                    actions += engine.perform(update_id, ExpiredSellStopOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.OpenedBuyLimitOrder:
                    actions += engine.perform(update_id, OpenedBuyLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.OpenedSellLimitOrder:
                    actions += engine.perform(update_id, OpenedSellLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyLimitOrderVolume:
                    actions += engine.perform(update_id, ModifiedBuyLimitOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellLimitOrderVolume:
                    actions += engine.perform(update_id, ModifiedSellLimitOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyLimitOrderLimitPrice:
                    actions += engine.perform(update_id, ModifiedBuyLimitOrderLimitPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellLimitOrderLimitPrice:
                    actions += engine.perform(update_id, ModifiedSellLimitOrderLimitPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyLimitOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedBuyLimitOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellLimitOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedSellLimitOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyLimitOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedBuyLimitOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellLimitOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedSellLimitOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedBuyLimitOrder:
                    actions += engine.perform(update_id, ClosedBuyLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedSellLimitOrder:
                    actions += engine.perform(update_id, ClosedSellLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledBuyLimitOrder:
                    actions += engine.perform(update_id, FilledBuyLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledSellLimitOrder:
                    actions += engine.perform(update_id, FilledSellLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredBuyLimitOrder:
                    actions += engine.perform(update_id, ExpiredBuyLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredSellLimitOrder:
                    actions += engine.perform(update_id, ExpiredSellLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.OpenedBuyStopLimitOrder:
                    actions += engine.perform(update_id, OpenedBuyStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.OpenedSellStopLimitOrder:
                    actions += engine.perform(update_id, OpenedSellStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderVolume:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderVolume:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderVolumeUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderStopPrice:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderStopPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderStopPrice:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderStopPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderLimitPrice:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderLimitPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderLimitPrice:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderLimitPriceUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderStopLoss:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderStopLossUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderTakeProfit:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderTakeProfitUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedBuyStopLimitOrder:
                    actions += engine.perform(update_id, ClosedBuyStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ClosedSellStopLimitOrder:
                    actions += engine.perform(update_id, ClosedSellStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledBuyStopLimitOrder:
                    actions += engine.perform(update_id, FilledBuyStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.FilledSellStopLimitOrder:
                    actions += engine.perform(update_id, FilledSellStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredBuyStopLimitOrder:
                    actions += engine.perform(update_id, ExpiredBuyStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ExpiredSellStopLimitOrder:
                    actions += engine.perform(update_id, ExpiredSellStopLimitOrderUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopOrderExpiry:
                    actions += engine.perform(update_id, ModifiedBuyStopOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopOrderExpiry:
                    actions += engine.perform(update_id, ModifiedSellStopOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyLimitOrderExpiry:
                    actions += engine.perform(update_id, ModifiedBuyLimitOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellLimitOrderExpiry:
                    actions += engine.perform(update_id, ModifiedSellLimitOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedBuyStopLimitOrderExpiry:
                    actions += engine.perform(update_id, ModifiedBuyStopLimitOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.ModifiedSellStopLimitOrderExpiry:
                    actions += engine.perform(update_id, ModifiedSellStopLimitOrderExpiryUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Bar=self._receive_update_bar_(), Order=self._traced_order_(update_id, self._receive_update_order_())))
                case UpdateID.Denied:
                    action_id, reason = self.receive_update_denied()
                    asked = self._heard_(update_id, action_id) if self._underway_ else None
                    # An order refused on the quote it left on would be refused on it again, and be sent again, without end
                    if asked is not None and self._limit_.Quoting: self._denied_ += (asked,)
                    if self._decisions_ is not None: self._decisions_.deny(action_id.name, self._mandate_, reason)
                    self._log_.debug(lambda action_id=action_id, reason=reason: f"Action Operation: Denied ({action_id.name} · {self._where_()} · {reason})")
                    actions += engine.perform(update_id, DeniedUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ActionID=action_id, Reason=reason))
                case UpdateID.Exception:
                    reason = self.receive_update_exception()
                    actions += self._everyone_(engine, update_id, ExceptionUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Reason=reason))

    @staticmethod
    def _wide_(update_id: UpdateID) -> bool:
        """Tells whether an update concerns the whole account rather than one security, so it does not name a mandate.

        Args:
            update_id: The update.
        """
        return update_id in (UpdateID.Complete, UpdateID.Account, UpdateID.Execution, UpdateID.Shutdown, UpdateID.Init, UpdateID.Exception)

    def _receive_update_mandate_(self) -> int:
        """Reads the mandate the next update belongs to; the base has one mandate."""
        return 0

    def _everyone_(self, engine: DispatcherAPI, update_id: UpdateID, update) -> list[ActionAPI]:
        """Hands an update to every mandate, each with its own security, market, indicators and book.

        Args:
            engine: The dispatcher engine.
            update_id: The update.
            update: The update's payload, for mandate 0.

        Returns:
            The actions produced.
        """
        if not self._several_: return engine.perform(update_id, update)
        return engine.broadcast(update_id, [replace(update, Security=mandate.Security, Market=mandate.Market, Technical=mandate.Technical, Fundamental=mandate.Fundamental, Sentimental=mandate.Sentimental, Book=mandate.Book) for mandate in self.mandates])

    @staticmethod
    def _plain_(value):
        """Unwraps a price, a P&L or a timestamp to its plain value.

        Args:
            value: Any value; others pass unchanged.
        """
        if isinstance(value, PriceAPI): return value.Price
        if isinstance(value, PnLAPI): return value.PnL
        if isinstance(value, TimestampAPI): return value.DateTime
        return value

    @staticmethod
    def _decimals_(security: Union[SecurityAPI, None]) -> Union[int, None]:
        """Returns a security's price digits, or `None` when it has no contract.

        Args:
            security: The security.
        """
        return getattr(getattr(security, "Contract", None), "Digits", None)

    def _shown_(self, value, digits: Union[int, None, Missing] = MISSING) -> str:
        """Writes a value for the logs: a time to the microsecond, an enumeration by name, a float on the security's point grid.

        Args:
            value: The value.
            digits: The digits for a float; the current security's when missing.
        """
        value = self._plain_(value)
        if isinstance(value, datetime): return f"{value:%Y-%m-%d %H:%M:%S.%f}"
        if isinstance(value, EnumerationAPI): return value.name
        if not isinstance(value, float): return str(value)
        digits = self._decimals_(self.security) if digits is MISSING else digits
        return repr(value if digits is None else round(value, digits))

    def _figures_(self, item, names: tuple) -> dict:
        """Writes the named fields of an object for the logs.

        Args:
            item: The object.
            names: The fields.
        """
        return {name: self._shown_(getattr(item, name)) for name in names}

    def _position_figures_(self, position: PositionAPI) -> dict:
        """Writes the volume and levels of a position for the logs.

        Args:
            position: The position.
        """
        return self._figures_(position, ("Volume", "StopLossPrice", "TakeProfitPrice"))

    @staticmethod
    def _change_(before: Union[dict, None], after: dict, name: str, collapse: bool = False) -> str:
        """Writes a figure as it was and is.

        Args:
            before: The figures last logged, or `None`.
            after: The current figures.
            name: The figure.
            collapse: Whether to write only the current value when it did not change.
        """
        if before is None: return after[name]
        return after[name] if collapse and before[name] == after[name] else f"{before[name]} → {after[name]}"

    def _where_(self) -> str:
        """Names the mandate the current update concerns."""
        return self.mandates[self._mandate_].Name

    def _mandate_note_(self) -> str:
        """Returns the security as a suffix for a log line when the run has several, otherwise nothing."""
        return f" · {self._where_()}" if self._several_ else ""

    def _position_line_(self, update_id: UpdateID, position: PositionAPI) -> str:
        """Builds the log line of a position update and remembers its figures, so the next one shows what changed.

        Args:
            update_id: The update.
            position: The position.
        """
        key, after = ("Position", position.UID), self._position_figures_(position)
        before, self._traces_[key] = self._traces_.get(key), after
        return f"Position Operation: {update_id.name} ({self._where_()} · {position.UID} · Entry {self._shown_(position.EntryTimestamp)} at {self._shown_(position.EntryPrice)} · Volume {self._change_(before, after, 'Volume', True)} · Stop {self._change_(before, after, 'StopLossPrice')} · Target {self._change_(before, after, 'TakeProfitPrice')} · Margin {self._shown_(position.UsedMargin, getattr(self.account, 'AssetDigits', None))})"

    def _trade_line_(self, update_id: UpdateID, position: PositionAPI, trade: TradeAPI) -> str:
        """Builds the log line of an update that closes a volume of a position, with its exit and net result.

        Args:
            update_id: The update.
            position: The position.
            trade: The trade.
        """
        decreased, key = update_id in (UpdateID.DecreasedBuyPositionVolume, UpdateID.DecreasedSellPositionVolume), ("Position", position.UID)
        if decreased: self._traces_[key] = self._position_figures_(position)
        else: self._traces_.pop(key, None)
        left = f" · Left {self._shown_(position.Volume)}" if decreased else ""
        money = f"{self._shown_(trade.NetPnL, getattr(self.account, 'AssetDigits', None))} {getattr(self.account, 'Asset', None) or ''}".rstrip()
        return f"Position Operation: {update_id.name} ({self._where_()} · {position.UID} · Entry {self._shown_(trade.EntryTimestamp)} at {self._shown_(trade.EntryPrice)} · Exit {self._shown_(trade.ExitTimestamp)} at {self._shown_(trade.ExitPrice)} · Volume {self._shown_(trade.Volume)}{left} · Net {money})"

    def _order_line_(self, update_id: UpdateID, order: OrderAPI) -> str:
        """Builds the log line of an order update and remembers its figures until the order ends.

        Args:
            update_id: The update.
            order: The order.
        """
        key, after = ("Order", order.UID), self._figures_(order, ("Volume", "LimitPrice", "StopPrice", "StopLossPrice", "TakeProfitPrice"))
        before = self._traces_.pop(key, None)
        if not update_id.name.startswith(("Closed", "Filled", "Expired")): self._traces_[key] = after
        return f"Order Operation: {update_id.name} ({self._where_()} · {order.UID} · {self._shown_(order.OrderType)} · Volume {self._change_(before, after, 'Volume', True)} · Limit {self._change_(before, after, 'LimitPrice', True)} · Trigger {self._change_(before, after, 'StopPrice', True)} · Stop {self._change_(before, after, 'StopLossPrice')} · Target {self._change_(before, after, 'TakeProfitPrice')} · Expiry {self._shown_(order.ExpirationTimestamp)})"

    def _action_line_(self, action: ActionAPI) -> str:
        """Builds the log line of an action the strategy sends.

        Args:
            action: The action.
        """
        security = next((mandate.Security for mandate in self.mandates if mandate.Ticker == action.Security or mandate.Name == action.Mandate), self.security)
        digits = self._decimals_(security)
        details = " · ".join(f"{each.name} {self._shown_(getattr(action, each.name), digits)}" for each in fields(action) if each.name not in ("Security", "Mandate") and getattr(action, each.name) is not MISSING)
        name, outcome = action.ActionID.name, "Armed" if "Target" in action.ActionID.name else "Requested"
        kind = "Trigger" if outcome == "Armed" else "Position" if "Position" in name else "Order" if "Order" in name else "Action"
        return f"{kind} Operation: {outcome} ({name} · {action.Mandate or action.Security or self._ticker_(security)}{' · ' + details if details else ''})"

    def _traced_position_(self, update_id: UpdateID, position: PositionAPI) -> PositionAPI:
        """Logs a position update at the debug level.

        Args:
            update_id: The update.
            position: The position.

        Returns:
            The position.
        """
        self._log_.debug(lambda: self._position_line_(update_id, position))
        if self._decisions_ is not None: self._decisions_.answer(update_id.name, self._mandate_, position.UID)
        return position

    def _traced_trade_(self, update_id: UpdateID, received: tuple) -> tuple:
        """Logs a position-and-trade update at the debug level.

        Args:
            update_id: The update.
            received: The position and the trade.

        Returns:
            The same pair.
        """
        self._log_.debug(lambda: self._trade_line_(update_id, *received))
        if self._decisions_ is not None: self._decisions_.answer(update_id.name, self._mandate_, received[0].UID)
        return received

    def _traced_order_(self, update_id: UpdateID, order: OrderAPI) -> OrderAPI:
        """Logs an order update at the debug level and, for the limits, follows an order that filled until its position is told.

        Args:
            update_id: The update.
            order: The order.

        Returns:
            The order.
        """
        self._log_.debug(lambda: self._order_line_(update_id, order))
        if self._decisions_ is not None: self._decisions_.answer(update_id.name, self._mandate_, order.UID)
        if update_id.name.startswith("Filled"):
            if self._limiting_ or self._tracking_: self._fill_(order)
            if self._decisions_ is not None: self._decisions_.expect(self._mandate_, order.Direction.name)
        return order

    def _hit_(self, update_id: UpdateID, tick: TickAPI) -> TickAPI:
        """Logs the tick that reached a price target at the debug level.

        Args:
            update_id: The update.
            tick: The tick.

        Returns:
            The tick.
        """
        self._log_.debug(lambda: f"Trigger Operation: Hit ({update_id.name} · {self._where_()} · {self._shown_(tick.Timestamp)} · Ask {self._shown_(tick.Ask)} · Bid {self._shown_(tick.Bid)})")
        return tick

    def _position_mode_(self, parameters: Union[Parameter, Missing] = MISSING) -> PositionMode:
        """Reads the position mode a strategy declares; `Hedging` when it declares none.

        Args:
            parameters: The parameters to read; the run's when missing.
        """
        node = (self._parameters_ if parameters is MISSING else parameters).PortfolioManagement
        value = node.first("PositionMode", MISSING) if node else MISSING
        if value is MISSING: return PositionMode.Hedging
        return value if isinstance(value, PositionMode) else PositionMode[str(value)]

    def _admit_(self, account: AccountType) -> None:
        """Refuses the run when a mandate's position mode does not accept the account's type, or a netted account would hold one position for two mandates.

        Args:
            account: The account's type.

        Raises:
            ValueError: If a mode needs another account type, or several mandates of a netted account trade one security.
        """
        for parameters in (self._mandate_parameters_ if self._several_ else (self._parameters_,)):
            mode = self._position_mode_(parameters)
            if not mode.accepts(account): raise ValueError(f"Position Mode {mode.name}: Refused · Needs a {mode.account().name} account · Got {account.name}")
        if account is not AccountType.Netted: return
        for security in self._securities_:
            traders = [name for name, each in zip(self._names_, self._securities_) if each.UID == security.UID]
            if len(traders) > 1: raise ValueError(f"Mandates: Refused · A netted account holds one position of {self._ticker_(security)} · {' · '.join(traders)} trade it")

    def _outlook_(self, action: ActionAPI, outlooks: dict) -> OutlookAPI:
        """Returns the book an order is judged against: what its mandate will hold once everything let through before it is carried out.

        Args:
            action: The order.
            outlooks: The outlooks its judge has used so far, by mandate, each with what that judge let by; one is added when missing.
        """
        mandate = self._mandate_at_(action)
        outlook = outlooks.get(mandate.Index)
        if outlook is None: outlook = outlooks[mandate.Index] = OutlookAPI(mandate, [order.Action for order in self._underway_ if order.Mandate == mandate.Index])
        return outlook

    def _offset_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Turns the opens marked `Net` into the closes they imply, each after those before it.

        Args:
            actions: The strategy's actions.

        Returns:
            The actions to send.
        """
        if not any(getattr(action, "Net", False) for action in actions): return actions
        offset, outlooks = [], {}
        for action in actions:
            if not self._trading_(action):
                offset.append(action)
                continue
            outlook = self._outlook_(action, outlooks)
            for part in self._parts_(action, outlook):
                offset.append(part)
                outlook.add(part)
        return offset

    def _parts_(self, action: ActionAPI, book: Union[BookAPI, OutlookAPI]) -> list[ActionAPI]:
        """Turns an open marked `Net` into the closes it implies.

        On a netted account the action passes through. On a hedged one, an open under the `Hybrid` mode closes the oldest
        opposite positions first, reducing the one where the volume ends inside it, and opens any remainder; outside `Hybrid` it is refused.

        Args:
            action: The action.
            book: What its mandate holds.

        Returns:
            The actions that take its place.
        """
        if not getattr(action, "Net", False) or self.account is None or self.account.AccountType is AccountType.Netted: return [action]
        if self._position_mode_(self._parameters_of_(action)) is not PositionMode.Hybrid:
            self._log_.error(lambda: f"Action Open: Failed · Due to Net outside the Hybrid position mode ({action.ActionID.name})")
            if self._decisions_ is not None: self._decisions_.refuse(action, "Limits", "Net outside the Hybrid position mode")
            return []
        parts, (plan, left) = [], book.offsets(action.Direction, action.Volume)
        for position, volume in plan:
            remaining = position.Volume - volume
            if remaining > EPSILON: parts.append(DecreaseBuyPositionVolumeActionAPI(PositionID=position.UID, Volume=remaining, Mandate=action.Mandate, Security=action.Security) if position.Direction == Direction.Buy else DecreaseSellPositionVolumeActionAPI(PositionID=position.UID, Volume=remaining, Mandate=action.Mandate, Security=action.Security))
            else: parts.append(CloseBuyPositionActionAPI(PositionID=position.UID, Mandate=action.Mandate, Security=action.Security) if position.Direction == Direction.Buy else CloseSellPositionActionAPI(PositionID=position.UID, Mandate=action.Mandate, Security=action.Security))
        if left > EPSILON: parts.append(replace(action, Volume=left, Net=False))
        if self._decisions_ is not None: self._decisions_.follow(action, parts)
        return parts

    def _mandate_at_(self, action: ActionAPI) -> MandateAPI:
        """Finds the mandate an action belongs to: the one it names, else the only one that trades the security it names.

        Args:
            action: The action.

        Raises:
            ValueError: If no mandate has that name or trades that security, or if several trade it.
        """
        if not self._several_ and action.Security in (None, self.mandates[0].Ticker): return self.mandates[0]
        if action.Mandate is not None: named, wanted, known = [mandate for mandate in self.mandates if mandate.Name == action.Mandate], action.Mandate, "mandates"
        else: named, wanted, known = [mandate for mandate in self.mandates if mandate.Ticker == action.Security], action.Security, "securities"
        if len(named) > 1: raise ValueError(f"Action Routing: Refused · {wanted} is traded by several mandates · {' · '.join(mandate.Name for mandate in named)}")
        if not named: raise ValueError(f"Action Routing: Refused · {wanted} is not one of the run's {known} · {' · '.join(mandate.Name if action.Mandate is not None else mandate.Ticker for mandate in self.mandates)}")
        if action.Security not in (None, named[0].Ticker): raise ValueError(f"Action Routing: Refused · {named[0].Name} trades {named[0].Ticker} and not {action.Security}")
        return named[0]

    def _parameters_of_(self, action: ActionAPI) -> Parameter:
        """Returns the parameters of the mandate an action belongs to.

        Args:
            action: The action.
        """
        return self._mandate_at_(action).Parameters if self._several_ else self._parameters_

    def _book_of_(self, action: ActionAPI) -> BookAPI:
        """Returns the book of the mandate an action belongs to.

        Args:
            action: The action.
        """
        return self._mandate_at_(action).Book if self._several_ else self.book

    def _brief_(self, engine: DispatcherAPI) -> list[ActionAPI]:
        """Tells the portfolio of the bars of its own markets that became known by the running cycle, before anything is reviewed.

        Args:
            engine: The dispatcher engine.

        Returns:
            What the portfolio asks for on them; nothing here, as an engine that feeds such markets does it its own way.
        """
        return []

    def _inform_(self, engine: DispatcherAPI, bars: list[tuple]) -> list[ActionAPI]:
        """Tells the portfolio of the bars of one instant, each in its market before its machine hears the first of them.

        Args:
            engine: The dispatcher engine.
            bars: The `(ticker, market name, bar)` of each, in the order they are told.

        Returns:
            What the portfolio asks for on them.
        """
        updates = []
        for ticker, name, bar in bars:
            product = self.portfolio.Products[ticker]
            market, indicator = product.Markets[name], product.Indicators[name]
            market.Bar = bar
            market.update_data(bar)
            indicator.update_data(market)
            updates.append(BarUpdateAPI(Account=self.account, Security=product.Security, Market=market, Technical=indicator.Technical, Fundamental=indicator.Fundamental, Sentimental=indicator.Sentimental, Book=self.portfolio.Book, Bar=bar))
        return [action for update in updates for action in engine.oversee(UpdateID.BarClosed, update, update.Market.Name)]

    @staticmethod
    def _trading_(action: ActionAPI) -> bool:
        """Tells whether an action opens, changes or closes a position or an order.

        Args:
            action: The action.
        """
        return action.ActionID.name.startswith(("Open", "Modify", "Close", "Increase", "Decrease"))

    def _review_(self, engine: DispatcherAPI, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Has the portfolio machine approve or refuse the orders of the mandates, in the run's order; what it orders itself is not asked about.

        Args:
            engine: The dispatcher engine.
            actions: The actions of the mandates and of the portfolio.

        Returns:
            The actions that may go on to the hard limits.
        """
        asked = [action for action in actions if self._trading_(action) and not action.Own]
        if not asked: return actions
        owned, outlooks = sorted(((self._mandate_at_(action), action) for action in asked), key=lambda pair: pair[0].Index), {}
        # A mandate with an order on its way is shown as that order will leave it, so no cap is filled twice before the book knows
        for order in self._underway_: self._outlook_(order.Action, outlooks)
        proposals = [ProposalAPI(Mandate=mandate.Name, Action=action, Signal=mandate.Strategy.Signal) for mandate, action in owned]
        update = ProposalsUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.portfolio.Book, Event=self._event_, Proposals=proposals,
                                    Books={mandate.Name: outlooks.get(mandate.Index, mandate.Book) for mandate in self.mandates}, Markets={mandate.Name: mandate.Market for mandate in self.mandates}, Securities={mandate.Name: mandate.Security for mandate in self.mandates})
        approved = engine.review(UpdateID.Proposals, update)
        for proposal in proposals:
            if not any(action is proposal.Action for action in approved): self._refuse_order_(proposal.Action, proposal.Reason or "Portfolio", "Portfolio")
            elif self._decisions_ is not None: self._decisions_.approve(proposal.Action, "Portfolio")
        return [action for action in actions if not self._trading_(action)] + approved + [action for action in actions if self._trading_(action) and action.Own]

    def _decide_(self, engine: DispatcherAPI, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Passes a cycle's actions through the portfolio and the hard limits, tells every mandate at once what became of its orders and hands on what was said.

        What is answered takes the same way in the same instant, until nobody has anything to add or the rounds the file allows are spent; only then does
        everything that was let through leave, in the order it was decided. Each round tells its refusals, then its approvals, then its messages.

        Args:
            engine: The dispatcher engine.
            actions: The actions the machines produced.

        Returns:
            The actions to send.
        """
        self._answered_, self._refused_ = self._denied_, []
        allowed, messages = self._judge_(engine, actions)
        # Most cycles order and say nothing, and most runs have nobody who waits for an approval
        if not self._refused_ and not messages and not (allowed and self._approving_): return allowed
        running, leaving, told, rounds, turn, late = self._mandate_, [], deque(), self._limit_.Rounds, 0, []
        while True:
            leaving += allowed
            spent = rounds is not None and turn > rounds
            # Past the rounds what is refused is told once, and what answers that is dropped, so the exchange ends
            refused = [*((action, f"RoundsPerInstant {rounds} reached") for action in late), *self._refused_] if not spent or turn - rounds == 1 else []
            told.extend((action, reason, (*self._answered_, action), turn + 1) for action, reason in refused)
            if not spent and self._heeding_(): told.extend((action, None, (), turn + 1) for action in allowed if self._trading_(action))
            if not spent: told.extend((message, listener, (), turn + 1) for message in messages for listener in self._listeners_(message))
            actions = []
            while told and not actions and not engine.IsTerminated:
                action, word, self._answered_, turn = told.popleft()
                actions = self._pass_on_(engine, action, word) if action.ActionID is ActionID.Message else self._tell_(engine, action, word)
            if not actions: break
            self._refused_ = []
            if rounds is not None and turn > rounds: actions, late = self._curtail_(actions, turn - rounds == 1)
            allowed, messages = self._judge_(engine, actions)
        if self._several_: self._enter_(running)
        return leaving

    def _judge_(self, engine: DispatcherAPI, actions: list[ActionAPI]) -> tuple[list[ActionAPI], list[ActionAPI]]:
        """Weighs what was ordered and passes it through the portfolio and the hard limits, keeps what was said apart and takes back what may not wait any more.

        Args:
            engine: The dispatcher engine.
            actions: The actions the machines produced.

        Returns:
            The actions let through, and the messages to hand on, those of the portfolio's review among them.
        """
        messages, waited = [], self._waited_(actions)
        if actions or waited:
            actions, messages = self._apart_([*waited, *actions])
            actions = self._weighted_(self._admitted_(actions), waited)
            if self._reviewing_:
                actions, spoken = self._apart_(self._review_(engine, actions))
                messages = messages + spoken
        allowed = self._limited_(actions)
        if self._halting_ and self._acting_():
            cancels, closes = self._withdrawn_()
            # The waiting orders go first, so none fills while the positions close
            allowed = [*cancels, *allowed, *closes]
        return allowed, messages

    def _waited_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Returns the orders wanted earlier that could not be sent then, which are judged again as they stand; an engine that is never down has none.

        Args:
            actions: What is ordered now.
        """
        return []

    def _apart_(self, actions: list[ActionAPI]) -> tuple[list[ActionAPI], list[ActionAPI]]:
        """Takes out what never leaves the run: what the portfolio decides about a mandate counts at once, for whatever is not judged yet, and the messages are handed over.

        Args:
            actions: The actions.

        Returns:
            The other actions, and the messages.
        """
        if self._decisions_ is not None and self._acting_(): self._note_(actions)
        inner = ActionID.Message, ActionID.Weigh, ActionID.Suspend, ActionID.Resume
        if not any(action.ActionID in inner for action in actions): return actions, []
        for action in actions:
            match action.ActionID:
                case ActionID.Weigh: self._reweigh_(action)
                case ActionID.Suspend: self._suspend_(action)
                case ActionID.Resume: self._readmit_(action)
        return [action for action in actions if action.ActionID not in inner], [action for action in actions if action.ActionID is ActionID.Message]

    def _steered_(self, action: ActionAPI) -> MandateAPI:
        """Returns the mandate a decision of the portfolio is about.

        Args:
            action: The action.

        Raises:
            ValueError: If a mandate and not the portfolio asks for it.
        """
        mandate = self._mandate_at_(action)
        if not action.Own: raise ValueError(f"{action.ActionID.name} {mandate.Name}: Refused · Only the portfolio steers a mandate")
        return mandate

    def _reweigh_(self, action: ActionAPI) -> None:
        """Moves the weight of a mandate, within the portfolio's bounds; nothing it holds is touched.

        Args:
            action: The action, with the mandate and its new weight.

        Raises:
            ValueError: If the weight is not a number of zero or more.
        """
        mandate = self._steered_(action)
        if not 0.0 <= action.Weight < math.inf: raise ValueError(f"Weight {mandate.Name}: Refused · {action.Weight:g} is not a number of zero or more")
        before, mandate.Weight = mandate.Weight, self.portfolio.bound(action.Weight)
        if mandate.Weight != before: self._log_.info(lambda: f"Weight Operation: Moved ({mandate.Name} · From {before:g} to {mandate.Weight:g})")

    def _suspend_(self, action: ActionAPI) -> None:
        """Lets a mandate open nothing until it is resumed.

        Args:
            action: The action, with the mandate and the reason.
        """
        mandate = self._steered_(action)
        if mandate.Suspended is None: self._log_.info(lambda: f"Mandate Operation: Suspended ({' · '.join(filter(None, (mandate.Name, action.Reason)))})")
        mandate.Suspended, self._halting_ = action.Reason, True

    def _readmit_(self, action: ActionAPI) -> None:
        """Lets a suspended mandate open again.

        Args:
            action: The action, with the mandate.
        """
        mandate = self._steered_(action)
        if mandate.Suspended is not None: self._log_.info(lambda: f"Mandate Operation: Resumed ({mandate.Name})")
        mandate.Suspended = None

    def _admitted_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Refuses what a suspended mandate would open or enlarge; it closes, shrinks and protects as before, and the portfolio's own orders for it go.

        Args:
            actions: The actions.

        Returns:
            The actions that may go on.
        """
        if all(mandate.Halt is None for mandate in self.mandates): return actions
        kept, outlooks = [], {}
        for action in actions:
            if not self._trading_(action):
                kept.append(action)
                continue
            mandate, outlook = self._mandate_at_(action), self._outlook_(action, outlooks)
            held = mandate.Halt is not None and not action.Own
            # What a `Net` order closes may go without what it would open
            for part in self._parts_(action, outlook) if held else (action,):
                if held and LimitAPI.adds(part, outlook):
                    self._refuse_order_(part, " · ".join(filter(None, ("Suspended", mandate.Halt))), "Portfolio")
                    continue
                kept.append(part)
                outlook.add(part)
        return kept

    def _withdrawn_(self) -> tuple[list[ActionAPI], list[ActionAPI]]:
        """Takes back the waiting orders of the mandates that may open nothing, those the portfolio or a person suspended and those a reached loss limit or a release holds back, and closes what a limit that closes leaves held.

        It looks on every cycle while there is such a mandate, since an order let through before may only start to wait later. An order that still waits on its mandate's next bar, as when the broker refused, is asked for again.
        One that is already on its way out is left alone.

        Returns:
            The cancellations and the closes.
        """
        news, now = self._limit_.News, self._now_()
        releases = {} if news is None else {mandate.Index: news.window(mandate.Assets, now) for mandate in self.mandates}
        halted = [mandate for mandate in self.mandates if mandate.Halt is not None or mandate.Limit.Reached or self._limit_.Reached or releases.get(mandate.Index)]
        self._halting_ = bool(halted)
        subject = lambda index, action: (index, action.ActionID, getattr(action, "OrderID", None), getattr(action, "PositionID", None))
        asked, before, self._withdrawing_, cancels, closes = {subject(order.Mandate, order.Action) for order in self._underway_}, self._withdrawing_ or {}, {}, [], []
        for mandate in halted:
            named = {"Mandate": mandate.Name, "Security": mandate.Ticker, "Own": True}
            wanted = [getattr(Actions, f"Close{'Buy' if order.IsBuy else 'Sell'}{order.OrderType.name}OrderActionAPI")(OrderID=order.UID, **named) for order in (*mandate.Book.BuyOrders, *mandate.Book.SellOrders)]
            release = releases.get(mandate.Index)
            if mandate.Limit.Closing or self._limit_.Closing or release and news.Closes:
                wanted += [CloseBuyPositionActionAPI(PositionID=position.UID, **named) for position in mandate.Book.BuyPositions]
                wanted += [CloseSellPositionActionAPI(PositionID=position.UID, **named) for position in mandate.Book.SellPositions]
            for action in wanted:
                key = subject(mandate.Index, action)
                self._withdrawing_[key] = self._last_bar_time_(mandate.Market)
                if key in asked or (key in before and before[key] == self._withdrawing_[key]): continue
                (closes if "Position" in action.ActionID.name else cancels).append(action)
                if mandate.Limit.Reached or self._limit_.Reached: self._note_([action], "Limits", "Loss Limit Reached")
                elif release: self._note_([action], "Limits", release)
                else: self._note_([action], "Portfolio", " · ".join(filter(None, ("Suspended", mandate.Halt))))
                self._limit_.count(now)
                mandate.Limit.count(now)
                self._await_(action, self._subtraction_(action, mandate.Book), False, False)
        return cancels, closes

    def _look_(self, mandate: MandateAPI, now: datetime) -> Union[datetime, None]:
        """Returns when a mandate that holds something must be looked at again though no loss limit is reached: as its next news window starts, or at once after a restart, since what its limits hold back may have come while the run was down.

        Args:
            mandate: The mandate.
            now: The moment, naive and in UTC.
        """
        if self._withdrawing_ is None: return now
        return None if self._limit_.News is None else self._limit_.News.next(mandate.Assets, now)

    def _aiming_(self) -> bool:
        """Tells whether the run has anything for the broker side to look for between two events."""
        return self._limiting_ and self._acting_()

    def _aims_(self) -> list[ActionAPI]:
        """Tells the broker side the open results at which the loss limits act and when their day ends or the run wants to look again, those that changed since it was last told, so it can compare them at every tick.

        Once a limit of the account closes, each mandate gets a target of its own that is always reached, so what the broker refuses to close is asked for again only while its product trades.

        Returns:
            The targets to arm.
        """
        targets, now = [], self._now_()
        for mandate in (None, *self.mandates):
            limit, balance = (self._limit_, self.account.Balance) if mandate is None else (mandate.Limit, mandate.Book.Balance)
            level = limit.level() if not self._limit_.Closing else None if mandate is None else math.inf
            until = min((moment for moment in (limit.roll(), None if mandate is None else self._look_(mandate, now)) if moment is not None), default=None)
            target, place = (-math.inf if level is None else level - balance, until), None if mandate is None else mandate.Index
            if self._aimed_.get(place, (-math.inf, None)) == target: continue
            self._aimed_[place] = target
            named = {} if mandate is None else {"Alone": True, "Mandate": mandate.Name, "Security": mandate.Ticker}
            targets.append(EquityBelowTargetActionAPI(Result=target[0], Until=target[1], **named))
        return targets

    def _weighted_(self, actions: list[ActionAPI], waited: Sequence[ActionAPI] = ()) -> list[ActionAPI]:
        """Multiplies what the mandates open by their weights, down to the volume step; the portfolio's own orders and what only closes go as they were given.

        Args:
            actions: The actions.
            waited: Those among them that were weighed when they were wanted.

        Returns:
            The actions with their final volumes, without those that fall below the smallest volume, which are refused.
        """
        if all(mandate.Weight == 1.0 for mandate in self.mandates): return actions
        kept, outlooks = [], {}
        for action in actions:
            if not self._trading_(action):
                kept.append(action)
                continue
            mandate, outlook = self._mandate_at_(action), self._outlook_(action, outlooks)
            if action.Own or not action.ActionID.name.startswith("Open") or mandate.Weight == 1.0 or any(action is each for each in waited):
                kept.append(action)
                outlook.add(action)
                continue
            contract, opened = mandate.Security.Contract, action.Volume
            # Where an order closes the other side first, only what it leaves to open is weighed
            if action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition):
                if self.account.AccountType is AccountType.Netted:
                    before, after = LimitAPI.moves(action, outlook)
                    if after < before: opened = max(-after, 0.0)
                elif action.Net: opened = outlook.offsets(action.Direction, action.Volume)[1]
            closed, weighted, smallest = action.Volume - opened, opened * mandate.Weight, contract.VolumeMin or 0.0
            # A decimal weight may land a hair below a whole step, which would lose one
            weighted = calculate_normalized_volume(weighted, contract, lambda steps: math.floor(steps + EPSILON)) if weighted >= smallest - EPSILON else 0.0
            if self._decisions_ is not None: self._decisions_.weigh(action, closed + weighted)
            if closed + weighted <= EPSILON:
                self._refuse_order_(action, f"Weight {mandate.Weight:g} leaves {opened * mandate.Weight:g} below {smallest:g}", "Portfolio")
                continue
            kept.append(replace(action, Volume=closed + weighted))
            outlook.add(kept[-1])
            if self._decisions_ is not None: self._decisions_.follow(action, kept[-1:])
        return kept

    def _curtail_(self, actions: list[ActionAPI], first: bool) -> tuple[list[ActionAPI], list[ActionAPI]]:
        """Stops an exchange whose rounds are spent; what only takes exposure away still goes.

        Args:
            actions: What was ordered in the last answer.
            first: Whether this is the first answer past the rounds, whose orders are told as refused.

        Returns:
            The actions that may go on, without what was said, and the orders to refuse.
        """
        late, outlooks = [], {}
        for action in actions:
            if not self._trading_(action): continue
            outlook = self._outlook_(action, outlooks)
            if LimitAPI.exits(action, outlook): outlook.add(action)
            else: late.append(action)
        self._note_(late)
        self._note_([action for action in actions if action.ActionID is ActionID.Message], reason=f"RoundsPerInstant {self._limit_.Rounds} reached")
        for action in late if self._decisions_ is not None else (): self._decisions_.refuse(action, "Limits", f"RoundsPerInstant {self._limit_.Rounds} reached")
        if first: self._log_.warning(lambda: f"Exchange Operation: Stopped · More than {self._limit_.Rounds} Rounds in one instant ({self._where_()})")
        return [action for action in actions if action.ActionID is not ActionID.Message and not any(action is each for each in late)], late if first else []

    def _begun_(self, mandate: MandateAPI) -> bool:
        """Tells whether a mandate has a price to act on, so that it can be told something.

        Args:
            mandate: The mandate.
        """
        return True

    def _listeners_(self, message: ActionAPI) -> list[Union[MandateAPI, None]]:
        """Finds who hears a message: whom it names or everyone, but the sender and mandates that have not begun, and then the portfolio, which hears all but its own.

        Args:
            message: The message.

        Returns:
            The mandates in the run's order, and `None` for the portfolio.

        Raises:
            ValueError: If it names nobody of the run.
        """
        sender = None if message.Own else self._mandate_at_(message)
        named = [mandate for mandate in self.mandates if message.To is None or message.To in (mandate.Name, mandate.Strategy.key())]
        if not named and message.To != "Portfolio": raise ValueError(f"Message Routing: Refused · {message.To} is not in the run · {' · '.join(mandate.Name for mandate in self.mandates)}")
        return [mandate for mandate in named if mandate is not sender and self._begun_(mandate)] + ([None] if self._reviewing_ and sender is not None else [])

    def _pass_on_(self, engine: DispatcherAPI, message: ActionAPI, listener: Union[MandateAPI, None]) -> list[ActionAPI]:
        """Hands a message to one listener.

        Args:
            engine: The dispatcher engine.
            message: The message.
            listener: The mandate, or `None` for the portfolio, which is shown the sender's product beside its own book.

        Returns:
            What the listener orders and says in answer.
        """
        sender = None if message.Own else self._mandate_at_(message)
        self._enter_((sender if listener is None else listener).Index)
        self._event_ = UpdateID.Message
        speaker = "Portfolio" if sender is None else sender.Name
        self._log_.debug(lambda: f"Message Operation: Told ({speaker} to {'Portfolio' if listener is None else listener.Name} · {message.Subject})")
        update = MessageUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.portfolio.Book if listener is None else self.book,
                                  From=speaker, To=message.To, Subject=message.Subject, Value=message.Value)
        return engine.deliver(UpdateID.Message, update, listener is None)

    def _heeding_(self) -> bool:
        """Tells whether what is let through is told as approved: some machine waits for it, and it will be sent."""
        return self._approving_ and self._acting_()

    def _acting_(self) -> bool:
        """Tells whether what is let through will be sent."""
        return self._engine_.System.At.Name == "Execution"

    def _tell_(self, engine: DispatcherAPI, action: ActionAPI, reason: Union[str, None]) -> list[ActionAPI]:
        """Tells the mandate an order is for, and the portfolio, what was decided on it.

        Args:
            engine: The dispatcher engine.
            action: The order.
            reason: Why it was refused, or `None` when it was let through.

        Returns:
            What they order in answer.
        """
        mandate = self._mandate_at_(action)
        self._enter_(mandate.Index)
        # A mandate without a price yet hears nothing, though the portfolio may order for it
        tell = engine.perform if self._begun_(mandate) else engine.oversee
        if reason is None:
            self._event_ = UpdateID.Approved
            return tell(UpdateID.Approved, ApprovedUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, Action=action))
        self._event_ = UpdateID.Denied
        self._log_.debug(lambda: f"Action Operation: Denied ({action.ActionID.name} · {self._where_()} · {reason})")
        return tell(UpdateID.Denied, DeniedUpdateAPI(Account=self.account, Security=self.security, Market=self.market, Technical=self.technical, Fundamental=self.fundamental, Sentimental=self.sentimental, Book=self.book, ActionID=action.ActionID, Reason=reason, Action=action))

    @abstractmethod
    def _now_(self) -> datetime:
        """Returns the moment of the running cycle, naive and in UTC."""
        raise NotImplementedError

    def _warn_(self, action: ActionAPI, reason: str) -> None:
        """Reports an order that a hard limit refused to whoever runs the system; its mandate is told by `_decide_`.

        Args:
            action: The action.
            reason: Why.
        """

    def _worth_(self, mandate: Union[MandateAPI, None] = None) -> float:
        """Returns the equity at the moment of the running cycle, for the limits.

        Args:
            mandate: The mandate whose own it is, as if it had the account alone; the account's when `None`.
        """
        return self.portfolio.Book.Equity if mandate is None else mandate.Book.Balance + mandate.Book.UnrealizedPnL

    def _blocked_(self, mandate: MandateAPI) -> Union[str, None]:
        """Tells why every action of a mandate that raises exposure is refused at this moment, whoever ordered it; `None` when nothing holds them back.

        Args:
            mandate: The mandate.
        """
        return None

    def _breached_(self, limit: LimitAPI, text: str) -> None:
        """Logs the loss limits that were just reached.

        Args:
            limit: The limits they belong to.
            text: Whose they are, which ones and at what equity.
        """
        self._log_.info(lambda: f"Limit Operation: Reached ({text})")

    def _raising_(self, actions: Iterable[ActionAPI]) -> list[ActionAPI]:
        """Returns the actions that raise the exposure of their product, each taken after those before it that do not; the run's own actions name no product and raise none.

        Args:
            actions: The actions, none of them on its way yet.
        """
        raising, outlooks = [], {}
        for action in actions:
            if not self._trading_(action): continue
            mandate = self._mandate_at_(action)
            outlook = outlooks.setdefault(mandate.Index, OutlookAPI(mandate))
            if LimitAPI.adds(action, outlook): raising.append(action)
            else: outlook.add(action)
        return raising

    def _watch_(self, equity: float, now: datetime, mandate: Union[MandateAPI, None] = None) -> bool:
        """Has the limits follow the account, or a mandate's own follow its results, and logs the loss limits the equity has reached.

        Args:
            equity: The equity (`_worth_`).
            now: The moment of that equity, naive and in UTC.
            mandate: The mandate whose limits these are; the account's when `None`.

        Returns:
            Whether what the run, or the mandate, holds must close.
        """
        limit, balance = (self._limit_, self.account.Balance) if mandate is None else (mandate.Limit, mandate.Book.Balance)
        limit.track(balance, now)
        reached = limit.breach(equity)
        if reached is not None:
            self._halting_ = True
            self._breached_(limit, " · ".join(filter(None, (None if mandate is None else mandate.Name, reached, f"Equity {equity:.2f}"))))
        return limit.Closing

    def _follow_(self, actions: list[ActionAPI], now: datetime) -> None:
        """Has the limits of the running mandate, and of every other one something is ordered for, follow their results.

        Args:
            actions: The cycle's actions.
            now: The moment of the cycle.
        """
        concerned = {self._mandate_, *(self._mandate_at_(action).Index for action in actions if self._trading_(action))}
        for mandate in (self.mandates[index] for index in sorted(concerned)):
            if mandate.Limit: self._watch_(self._worth_(mandate) if mandate.Limit.Watching else 0.0, now, mandate)

    def _extent_(self) -> tuple[datetime, datetime]:
        """Returns the first and the last moment the news windows must be known for, naive and in UTC; a live run's is now, since it asks again."""
        return self._now_(), self._now_()

    def _look_ahead_(self) -> None:
        """Gives the news windows the calendar of the run, and warns of the weeks it does not hold, in which nothing opens."""
        (start, stop), news = self._extent_(), self._limit_.News
        news.load(CalendarAPI.releases(self._db_, start - timedelta(days=7) - news.Reach, stop + timedelta(days=7) + news.Reach))
        before, self._unknown_ = self._unknown_, news.missing(start, stop)
        if self._unknown_ and self._unknown_ != before:
            weeks = " to ".join(dict.fromkeys((self._unknown_[0], self._unknown_[-1])))
            self._log_.warning(lambda: f"Limit News: Unknown · Nothing Opens In {len(self._unknown_)} Weeks Without A Calendar · {weeks}")

    def _daily_bids_(self, ticker: str, edges: list[int]) -> np.ndarray:
        """Reads the last bid of each of some spans of a product the run trades.

        Args:
            ticker: The product.
            edges: Where each span starts and, last, where the last one ends, in epoch milliseconds.
        """
        return TapeAPI.finals(self._db_, next(mandate.Security.UID for mandate in self.mandates if mandate.Ticker == ticker), edges)

    def _gauge_(self) -> None:
        """Gives the portfolio its risk measures, at the confidence and over the days of the limit when there is one.

        Raises:
            ValueError: If the value at risk is limited and a product has too few days to measure it, so that every order would be refused.
        """
        limit, tickers = self._limit_.VaR, tuple(sorted({mandate.Ticker for mandate in self.mandates}))
        self._view_.Risk = risk = RiskAPI(self._view_, self._daily_bids_, self._now_, self._extent_, *(limit[1:] if limit is not None else ()))
        # Each alone first, so the one that lacks them is named
        for group in dict.fromkeys((*((ticker,) for ticker in tickers), tickers)) if limit is not None else ():
            known = risk.known(group, risk.Days)
            if known < risk.Days: raise ValueError(f"Limit VaR: Refused · {' · '.join(group)} {'share' if len(group) > 1 else 'has'} {known} of the {risk.Days} days before {self._now_():%Y-%m-%d}")

    def _overrun_(self, action: ActionAPI, opening: bool) -> Union[str, None]:
        """Checks an action that raises exposure against its mandate's own limits, over what that mandate holds and awaits.

        Args:
            action: The action.
            opening: Whether it takes a place.

        Returns:
            The reason it breaks one, or `None`.
        """
        mandate = self._mandate_at_(action)
        if not mandate.Limit: return None
        book = mandate.Book
        awaited = sum(order.Opening for order in self._underway_ if order.Mandate == mandate.Index)
        reason = mandate.Limit.refuse(action, StandingAPI(Positions=len(book.BuyPositions) + len(book.SellPositions) + len(book.BuyOrders) + len(book.SellOrders) + awaited), opening)
        return f"Mandate {reason}" if reason is not None else None

    def _spread_of_(self, mandate: MandateAPI, quote: TickAPI) -> float:
        """Returns the spread of a quote, in price.

        Args:
            mandate: The mandate of the quote.
            quote: The quote.
        """
        return quote.Ask.Price - quote.Bid.Price

    def _standing_(self, equity: float) -> StandingAPI:
        """Sums up what the account holds for the limits, with the orders let through that no answer has come for yet; the exposure and the waiting orders' margin only when a limit needs them.

        Args:
            equity: The account's equity.
        """
        book = self.portfolio.Book
        standing = StandingAPI(Positions=len(book.BuyPositions) + len(book.SellPositions) + len(book.BuyOrders) + len(book.SellOrders), Equity=equity)
        if self._limit_.VaR is not None: standing.Values, standing.Assess = self._view_.Risk.values(), self._view_.Risk.assess
        for order in self._underway_: standing.grow(order.Addition, order.Opening)
        if not self._limit_.Measuring: return standing
        standing.Margin += self.account.MarginUsed or 0.0
        for asset, amount in self._view_.Currencies.items(): standing.Exposure[asset] = standing.Exposure.get(asset, 0.0) + amount.Total
        taken = {}
        for mandate in self.mandates:
            for order in (*mandate.Book.BuyOrders, *mandate.Book.SellOrders):
                # Each goes on through the leverage tiers where the ones before it on its side end
                side = mandate.Ticker, order.Direction
                held = taken[side] if side in taken else self._view_.held(mandate.Name, order.Direction)
                standing.Margin += self._view_.margin(mandate.Name, order.Volume, held)
                taken[side] = held + order.Volume
        return standing

    def _taken_(self, mandate: MandateAPI, direction: Direction) -> float:
        """Returns the volume the account has on one side of a mandate's product: held, waiting in an order, or let through with no answer yet.

        Args:
            mandate: The mandate.
            direction: The side.
        """
        waiting = sum(order.Volume for each in self.mandates if each.Ticker == mandate.Ticker for order in (each.Book.BuyOrders if direction is Direction.Buy else each.Book.SellOrders))
        underway = sum(order.Addition.Volume for order in self._underway_ if order.Adds and order.Addition is not None and order.Action.Direction is direction and self.mandates[order.Mandate].Ticker == mandate.Ticker)
        return self._view_.held(mandate.Name, direction) + waiting + underway

    def _addition_(self, action: ActionAPI, book: Union[BookAPI, OutlookAPI], now: datetime) -> Union[AdditionAPI, None]:
        """Works out what an action that raises exposure adds to the account, and the quote it was decided on.

        Args:
            action: The action.
            book: What its mandate holds.
            now: The moment of the cycle.

        Returns:
            The addition, or `None` while its security has no quote.
        """
        mandate = self._mandate_at_(action)
        quote = self._view_.quote(mandate)
        if quote is None: return None
        (before, after), ticker = LimitAPI.moves(action, book), mandate.Security.Ticker
        # A position turned around may end smaller than it was, which frees nothing: what an action gives back counts once it is told
        added = max(abs(after) - before, 0.0)
        margin = self._view_.margin(mandate.Name, added, self._taken_(mandate, action.Direction))
        change = abs(after - before) if action.Direction is Direction.Buy else -abs(after - before)
        return AdditionAPI(Assets=(ticker.BaseAsset, ticker.QuoteAsset), Volume=added, Exposure=self._view_.value(mandate.Name, added), Margin=margin, Spread=self._spread_of_(mandate, quote) / mandate.Security.Contract.PipSize,
                         Age=(now - quote.Timestamp.DateTime).total_seconds(), Ticker=mandate.Ticker, Value=self._view_.value(mandate.Name, change), Waits="Order" in action.ActionID.name)

    def _subtraction_(self, action: ActionAPI, book: Union[BookAPI, OutlookAPI]) -> Union[AdditionAPI, None]:
        """Works out what an action that takes from a position does to the value at risk before it is told: an order the other way that may not fill, so both what is held and what would stay must pass the limit.

        Args:
            action: The action.
            book: What its mandate holds.

        Returns:
            The value, or `None` when the value at risk is not limited or no position gets smaller; a waiting order taken back only lowers it.
        """
        name = action.ActionID.name
        if self._limit_.VaR is None or "Order" in name: return None
        closes = name.startswith("Close")
        position = book.position(action.PositionID) if closes else LimitAPI.held(action, book)
        if position is None: return None
        mandate = self._mandate_at_(action)
        value = self._view_.value(mandate.Name, position.Volume - (0.0 if closes else LimitAPI.moves(action, book)[1]))
        return AdditionAPI(Ticker=mandate.Ticker, Value=-value if position.IsLong else value, Waits=True)

    @staticmethod
    def _confirms_(update_id: UpdateID, action_id: ActionID) -> bool:
        """Tells whether an update is what the broker answers an action that raises exposure with.

        Args:
            update_id: The update.
            action_id: The action.
        """
        told, asked = update_id.name, action_id.name
        if "Order" in asked: return told == asked.replace("Open", "Opened", 1).replace("Modify", "Modified", 1)
        # On a netted account a market order raises the position already held
        if asked.startswith("Open"): return told in (asked.replace("Open", "Opened", 1), f"{asked.replace('Open', 'Increased', 1)}Volume")
        return told == asked.replace("Increase", "Increased", 1).replace("Modify", "Increased", 1)

    def _await_(self, action: ActionAPI, addition: Union[AdditionAPI, None], opening: bool, adds: bool = True) -> None:
        """Counts an order let through from now on, though the book does not hold it before its answer comes.

        Args:
            action: The action.
            addition: What it adds, or `None` when no limit needs it.
            opening: Whether it takes a place.
            adds: Whether it raises exposure.
        """
        self._underway_.append(UnderwayAPI(self._mandate_at_(action).Index, action, addition, opening, adds))

    def _heard_(self, update_id: UpdateID, action_id: Union[ActionID, None] = None) -> Union[ActionAPI, None]:
        """Stops awaiting the first order of the running mandate that an update answers, since the book holds it from here on.

        Args:
            update_id: The update.
            action_id: The action a refusal names.

        Returns:
            The order, or `None` when the update answers none.
        """
        for place, order in enumerate(self._underway_):
            asked = order.Action.ActionID
            if order.Mandate != self._mandate_ or not (asked is action_id if action_id is not None else self._confirms_(update_id, asked)): continue
            del self._underway_[place]
            return order.Action
        return None

    def _fill_(self, order: OrderAPI) -> None:
        """Awaits the position of a waiting order that filled: the book lets go of the order before it is told of the position.

        Args:
            order: The order.
        """
        entry, stop = ViewAPI.levels(order)
        distance = None if entry is None or stop is None else abs(entry - stop) / self.security.Contract.PipSize
        action = (OpenBuyPositionActionAPI if order.Direction == Direction.Buy else OpenSellPositionActionAPI)(PositionType=PositionType.Normal, Volume=order.Volume, StopLoss=distance, TakeProfit=None, Mandate=self.mandates[self._mandate_].Name)
        if LimitAPI.adds(action, self.book): self._await_(action, self._addition_(action, self.book, self._now_()) if self._limit_.Measuring else None, LimitAPI.opens(action, self.book))

    def _refuse_order_(self, action: ActionAPI, reason: str, stage: str) -> bool:
        """Refuses an action before it is sent, to be told to its mandate, unless it is the order whose refusal the mandate is answering: it would be refused and answered without end.

        Args:
            action: The action.
            reason: Why.
            stage: Who refuses it, for the record: `Portfolio` or `Limits`.

        Returns:
            Whether its mandate will be told.
        """
        if self._decisions_ is not None: self._decisions_.refuse(action, stage, reason)
        if action in self._answered_:
            self._log_.warning(lambda: f"Limit Operation: Refused Again · The same order was refused at this instant ({action.ActionID.name} · {reason})")
            return False
        self._refused_.append((action, reason))
        return True

    def _enforce_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Refuses the actions that raise exposure while the run is blocked or a limit would be broken, and every one but an exit once the minute's requests are spent.

        Args:
            actions: The actions.

        Returns:
            The actions that may go.
        """
        kept, now = [], self._now_()
        equity = self._worth_() if self._limit_.Watching or self._limit_.Measuring else 0.0
        # The limits follow the account on every cycle, so a loss booked while nothing opens still counts in its day
        if self.account is not None:
            self._watch_(equity, now)
            self._follow_(actions, now)
        news = self._limit_.News
        if news is not None and not self._halting_: self._halting_ = any(news.window(mandate.Assets, now) for mandate in self.mandates)
        if not actions: return kept
        standing, outlooks = self._standing_(equity), {}
        for action in actions:
            if not self._trading_(action):
                kept.append(action)
                continue
            mandate, outlook = self._mandate_at_(action), self._outlook_(action, outlooks)
            blocked = self._blocked_(mandate)
            # A `Net` order goes out as several requests, and only what it leaves to open adds anything
            for part in self._parts_(action, outlook):
                reason, addition, adds = None, None, LimitAPI.adds(part, outlook)
                # A netted position keeps its place when it is closed and opened again in one instant
                opening = adds and LimitAPI.opens(part, outlook) and LimitAPI.opens(part, mandate.Book)
                if not adds: addition = self._subtraction_(part, outlook)
                elif blocked is None and self._limit_.Measuring: addition = self._addition_(part, outlook, now)
                release = news.near(mandate.Assets, now) if adds and news is not None else None
                if adds: reason = blocked or release or self._limit_.refuse(part, standing, opening, addition) or self._overrun_(part, opening) or ("Denied at this Instant" if part in self._denied_ else None)
                if reason is None and not LimitAPI.exits(part, outlook): reason = self._limit_.full(now) or mandate.Limit.full(now)
                if reason is not None:
                    if self._refuse_order_(part, reason, "Limits"): self._warn_(part, reason)
                    continue
                kept.append(part)
                outlook.add(part)
                # A deployed run passes here without limits too, for its suspensions and its snapshot
                if self._decisions_ is not None and self._limiting_: self._decisions_.approve(part, "Limits")
                self._limit_.count(now)
                mandate.Limit.count(now)
                self._await_(part, addition, opening, adds)
                if adds or addition is not None: standing.grow(addition, opening)
        return kept

    def _limited_(self, actions: list[ActionAPI]) -> list[ActionAPI]:
        """Passes a cycle's actions through the hard limits, the last check before they are sent; before execution nothing trades yet.

        Args:
            actions: The actions the strategies proposed and the portfolio let through.

        Returns:
            The actions that may go.
        """
        # Without a limit the orders still have to be followed, for whoever judges the next one of the instant
        return self._enforce_(actions) if (self._limiting_ or actions and self._tracking_) and self._engine_.System.At.Name == "Execution" else actions

    def _process_actions_(self, actions: list[ActionAPI], terminated: bool = False) -> None:
        """Sends a cycle's actions, then `Complete` or, when the strategy ended, `Shutdown`.

        Args:
            actions: The actions.
            terminated: Whether the strategy has terminated.
        """
        for action in self._offset_(actions):
            if action.ActionID is not ActionID.Complete: self._log_.debug(lambda action=action: self._action_line_(action))
            if self._decisions_ is not None and self._trading_(action):
                self._note_([action])
                self._decisions_.send(action, self._mandate_at_(action).Index)
            self.send_action(action)
        for target in self._aims_() if self._aiming_() and not terminated else ():
            self._log_.debug(lambda target=target: self._action_line_(target))
            self.send_action(target)
        self.send_action(ShutdownActionAPI() if terminated else CompleteActionAPI())

    def _wire_(self, engine: DispatcherAPI) -> None:
        """Checks that the strategies and the portfolio receive every update they wait for, and logs how their machines receive the bars of the markets.

        A machine that would receive several markets without naming one is warned about.

        Args:
            engine: The dispatcher engine.

        Raises:
            ValueError: If a machine of a strategy or of the portfolio waits for an update outside the run's subscription, which live would never arrive.
        """
        # Each strategy asks for its own updates and the portfolio hears what any of them does; the bookkeeping machine is left out, as it books whatever the strategy chose to hear
        listeners = [(machine, [mandate.Strategy]) for mandate in self.mandates for machine in engine.mandate(mandate.Index)[1:]]
        if engine.Portfolio is not None: listeners.append((engine.Portfolio, [mandate.Strategy for mandate in self.mandates]))
        for machine, strategies in listeners:
            waiting = [event.name for event in UpdateID if (stream := Stream.of(event.name)) is not None and not any(stream & strategy.Subscription for strategy in strategies) and machine.wiring(event)]
            if waiting: raise ValueError(f"Strategy Wiring: Refused · {machine.Name} waits for {' · '.join(waiting)} · Add the stream to the Subscription of {type(strategies[0]).__name__}")
        if self.portfolio is not None and self.portfolio.Products and engine.Portfolio is not None and engine.Portfolio.wiring(UpdateID.BarOpened):
            raise ValueError(f"Strategy Wiring: Refused · {engine.Portfolio.Name} waits for a bar to open · A portfolio is told only of the closed bars of its own markets")
        for machine in engine.Deciders:
            markets = list(self.portfolio.Markets if machine is engine.Portfolio else self.markets)
            for event in (UpdateID.BarOpened, UpdateID.BarClosed):
                for state, sources in machine.wiring(event):
                    self._log_.debug(lambda machine=machine, state=state, event=event, sources=sources: f"Strategy Wiring: {'Routed' if sources else 'Every Market'} ({machine.Name} · {state} · {event.name}) · {' · '.join(sources or markets)}")
                    if sources is None and len(markets) > 1: self._log_.warning(lambda machine=machine, state=state, event=event: f"Strategy Wiring: Every Market ({machine.Name} · {state} · {event.name}) · Receives {' · '.join(markets)} · Name a market on the transition if it expects one")

    @classmethod
    def _plain_record_(cls, item, names: tuple) -> dict:
        """Writes the named fields of an object as plain values, for a snapshot.

        Args:
            item: The object.
            names: The fields.

        Returns:
            Enumerations as their names, times as ISO text.
        """
        record = {}
        for name in names:
            value = cls._plain_(getattr(item, name))
            record[name] = value.name if isinstance(value, Enum) else value.isoformat() if isinstance(value, datetime) else value
        return record

    @staticmethod
    def _moment_(value: Union[str, None]) -> Union[datetime, None]:
        """Reads an ISO time back, `None` for an empty value.

        Args:
            value: The text.
        """
        return datetime.fromisoformat(value) if value else None

    def _position_of_(self, mandate: MandateAPI, record: dict) -> PositionAPI:
        """Rebuilds an open position from its record.

        Args:
            mandate: The position's mandate.
            record: The record `_mandate_state_` wrote.
        """
        return PositionAPI(
            UID=record["UID"],
            Account=self.account,
            Security=mandate.Security,
            Status=PositionStatus.Opened,
            Type=PositionType[record["Type"]],
            Direction=Direction[record["Direction"]],
            EntryTimestamp=self._moment_(record["EntryTimestamp"]),
            EntryPrice=record["EntryPrice"],
            Volume=record["Volume"],
            Quantity=record["Quantity"],
            GrossPnL=record["GrossPnL"],
            SpreadPnL=record["SpreadPnL"],
            SlippagePnL=record.get("SlippagePnL"),
            CommissionPnL=record["CommissionPnL"],
            SwapPnL=record["SwapPnL"],
            NetPnL=record["NetPnL"],
            UsedMargin=record["UsedMargin"],
            StopLossPrice=record["StopLossPrice"],
            TakeProfitPrice=record["TakeProfitPrice"],
            Label=record["Label"],
            Comment=record["Comment"]
        )

    def _order_of_(self, mandate: MandateAPI, record: dict) -> OrderAPI:
        """Rebuilds a pending order from its record.

        Args:
            mandate: The order's mandate.
            record: The record `_mandate_state_` wrote.
        """
        return OrderAPI(
            UID=record["UID"],
            Account=self.account,
            Security=mandate.Security,
            Direction=Direction[record["Direction"]],
            OrderType=OrderType[record["OrderType"]],
            Volume=record["Volume"],
            LimitPrice=record["LimitPrice"],
            StopPrice=record["StopPrice"],
            StopLossPrice=record["StopLossPrice"],
            TakeProfitPrice=record["TakeProfitPrice"],
            ExpirationTimestamp=self._moment_(record["ExpirationTimestamp"]),
            Label=record["Label"]
        )

    @staticmethod
    def _last_bar_time_(market: MarketAPI) -> Union[str, None]:
        """Returns the opening time of the last bar a market holds, as ISO text, or `None` for an empty market.

        A market that closed no bar since it started holds its warmup, whose last bar is where a restart has to resume from.

        Args:
            market: The market.
        """
        if market.Bar is not None: return market.Bar.Timestamp.DateTime.isoformat()
        frame = market.dataframe([str(BarAPI.ID.Timestamp)])
        return frame.item(-1, 0).isoformat() if frame.height else None

    def _mandate_state_(self, mandate: MandateAPI) -> dict:
        """Captures a mandate's state: its machines' states, its strategy's memory, its weight and suspension, its own limits and balance, its open positions and orders and the last bar of each market.

        Args:
            mandate: The mandate.
        """
        book = mandate.Book
        positions = sorted(book.BuyPositions + book.SellPositions, key=lambda position: position.UID)
        orders = sorted(book.BuyOrders + book.SellOrders, key=lambda order: order.UID)
        return {
            "Mandate": mandate.Name,
            "Ticker": mandate.Ticker,
            "Machines": [machine.At.Name for machine in self._engine_.mandate(mandate.Index)],
            "Memory": mandate.Strategy.memory(),
            "Weight": mandate.Weight,
            "Given": self._mandate_weights_[mandate.Index],
            "Suspended": mandate.Suspended,
            "Limits": mandate.Limit.memory() if mandate.Limit else None,
            "Balance": book.Balance,
            "Positions": [self._plain_record_(position, ("UID", "Type", "Direction", "EntryTimestamp", "EntryPrice", "Volume", "Quantity", "GrossPnL", "SpreadPnL", "SlippagePnL", "CommissionPnL", "SwapPnL", "NetPnL", "UsedMargin", "StopLossPrice", "TakeProfitPrice", "Label", "Comment")) for position in positions],
            "Orders": [self._plain_record_(order, ("UID", "Direction", "OrderType", "Volume", "LimitPrice", "StopPrice", "StopLossPrice", "TakeProfitPrice", "ExpirationTimestamp", "Label")) for order in orders],
            "Bars": {name: self._last_bar_time_(market) for name, market in mandate.Markets.items()}
        }

    def _dispatcher_(self, system: MachineAPI) -> DispatcherAPI:
        """Builds the engine that runs the machines of every mandate's strategy and of the portfolio.

        Args:
            system: The system machine, a new one or the one of the engine being replaced.

        Returns:
            The engine, its strategy machines at their first states.
        """
        first = self.mandates[0].Strategy
        return DispatcherAPI(
            system_machine=system,
            strategy_machine=first.strategy_management(),
            signal_machine=first.signal_management(),
            risk_machine=first.risk_management(),
            portfolio_machine=self.portfolio.portfolio_management() if self.portfolio is not None else None,
            mandates=[(mandate.Strategy.strategy_management(), mandate.Strategy.signal_management(), mandate.Strategy.risk_management()) for mandate in self.mandates[1:]],
            tags=[(mandate.Name, mandate.Ticker) for mandate in self.mandates] if self._several_ else (),
            reads=[frozenset(mandate.Reads.values()) for mandate in self.mandates],
            apart=self.portfolio is not None and bool(self.portfolio.Products),
            view=self._view_
        )

    def capture(self) -> dict:
        """Captures the state of the run, from which `restore` can bring it back.

        Returns:
            Every mandate's state, the portfolio machine's, the portfolio's memory and the last bar of each market of its own, by product.
        """
        portfolio = self._engine_.Portfolio
        return {
            "Mandates": [self._mandate_state_(mandate) for mandate in self.mandates],
            "Portfolio": portfolio.At.Name if portfolio is not None else None,
            "PortfolioMemory": self.portfolio.memory(),
            "PortfolioBars": {ticker: {name: self._last_bar_time_(market) for name, market in product.Markets.items()} for ticker, product in self.portfolio.Products.items()}
        }

    @staticmethod
    def _by_name_(state: dict) -> dict[str, dict]:
        """Returns the mandates of a captured state by name.

        Args:
            state: What `capture` returned.
        """
        return {record["Mandate"]: record for record in state["Mandates"]}

    def restore(self, state: dict, book: bool = True) -> None:
        """Brings the run back to a captured state.

        Args:
            state: What `capture` returned; a mandate it does not name stays as it is.
            book: Whether to rebuild each mandate's positions and orders; false keeps the book as it is.
        """
        records = self._by_name_(state)
        for mandate in self.mandates:
            if self.account is not None: mandate.Book.Account = self.account
            if (record := records.get(mandate.Name)) is None: continue
            for machine, name in zip(self._engine_.mandate(mandate.Index), record["Machines"]): machine.restore(name)
            mandate.Strategy.recall(record["Memory"])
            # A weight a person has since written in the file wins over what the portfolio made of the earlier one
            if record["Given"] == self._mandate_weights_[mandate.Index]: mandate.Weight = self.portfolio.bound(record["Weight"])
            mandate.Suspended = record["Suspended"]
            if record["Limits"]: mandate.Limit.recall(record["Limits"])
            if book: mandate.Book.restore([self._position_of_(mandate, each) for each in record["Positions"]], [self._order_of_(mandate, each) for each in record["Orders"]], record["Balance"])
        self._halting_ = True
        if state["PortfolioMemory"]: self.portfolio.recall(state["PortfolioMemory"])
        portfolio = self._engine_.Portfolio
        if portfolio is not None and state["Portfolio"] is not None: portfolio.restore(state["Portfolio"])

    @staticmethod
    def _jsonable_(value):
        """Encodes the values a snapshot holds that JSON cannot: times, enumerations and numpy values.

        Args:
            value: The value.

        Raises:
            TypeError: If the value is of another type.
        """
        if isinstance(value, datetime): return value.isoformat()
        if isinstance(value, Enum): return value.name
        if hasattr(value, "tolist"): return value.tolist()
        if hasattr(value, "item"): return value.item()
        raise TypeError(f"Snapshot Encode: Refused · {type(value).__name__}")

    def _saved_state_(self) -> dict:
        """Returns the captured state after a round trip through JSON, as a snapshot stores it."""
        return json.loads(json.dumps(self.capture(), default=self._jsonable_))

    def revive(self) -> None:
        """Replaces each mandate's strategy, and the portfolio, with new ones restored from the captured state, as a restart would.

        The crash laboratory: nothing but the captured state survives.

        Raises:
            RuntimeError: If the restored state differs from the saved one.
        """
        state = self._saved_state_()
        for mandate in self.mandates:
            parameters, old = mandate.Parameters, mandate.Strategy
            strategy = type(old)(money_management=parameters.MoneyManagement, risk_management=parameters.RiskManagement, signal_management=parameters.SignalManagement, technical_management=parameters.TechnicalManagement, fundamental_management=parameters.FundamentalManagement, sentimental_management=parameters.SentimentalManagement, portfolio_management=parameters.PortfolioManagement, market_management=parameters.MarketManagement)
            strategy.Markets = old.Markets
            if self._several_: strategy.tag(mandate.Name)
            strategy.Recording, strategy.Signals = old.Recording, old.Signals
            mandate.Strategy = strategy
            mandate.Weight, mandate.Suspended = self._mandate_weights_[mandate.Index], None
        self.strategy = self.mandates[self._mandate_].Strategy
        before, self.portfolio = self.portfolio, type(self.portfolio)(portfolio_management=self.portfolio.PortfolioManagement)
        self.portfolio.Markets, self.portfolio.Mandates, self.portfolio.Book, self.portfolio.Products = before.Markets, before.Mandates, before.Book, before.Products
        engine = self._dispatcher_(self._engine_.System)
        engine.focus(self._mandate_)
        self._engine_ = engine
        self.restore(state, book=False)
        # A round trip through the snapshot must reproduce the state exactly, or a real restart would resume somewhere else
        if self._saved_state_() != state: raise RuntimeError("Revive Operation: Failed · The restored run differs from the one saved")

    def _structures_(self) -> dict[str, str]:
        """Writes the structure a saved state is restored into: the machines, states and memory fields of each mandate's strategy, by its name, and those of the portfolio, last."""
        parts = {mandate.Name: f"{type(mandate.Strategy).__name__}:" + ";".join(f"{machine.Name}={','.join(machine.states())}" for machine in self._engine_.mandate(mandate.Index)) + ":" + ",".join(mandate.Strategy.memory()) for mandate in self.mandates}
        portfolio = self._engine_.Portfolio
        own = [f"{portfolio.Name}={','.join(portfolio.states())}"] if portfolio is not None else []
        # A portfolio that keeps nothing adds nothing
        if fields := self.portfolio.memory(): own.append(f"{type(self.portfolio).__name__}:{','.join(fields)}")
        return {**parts, "Portfolio": "|".join(own)} if own else parts

    @staticmethod
    def _fingerprint_(text: str) -> str:
        """Returns a short hash of a text."""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def layout(self) -> str:
        """Fingerprints the structure of the run's strategies and of its portfolio: their machines, states and memory fields.

        A saved state is restored only when the fingerprint is the same, so never into a strategy whose structure changed.

        Returns:
            A short hash.
        """
        return self._fingerprint_("|".join(self._structures_().values()))

    def layouts(self) -> dict[str, str]:
        """Fingerprints the structure of each mandate's strategy by its name and that of the portfolio, `Portfolio`, so that a run whose mandates changed can tell which of them did."""
        return {name: self._fingerprint_(text) for name, text in self._structures_().items()}

    def deploy(self) -> None:
        """Runs the strategy: builds the machines and cycles through updates and actions until they all terminate.

        A cycle receives updates, has the portfolio review the actions of a run with one, applies the hard limits, sends what is left and,
        when asked, revives the strategy.

        Raises:
            RuntimeError: If the system shuts down while a machine has not reached its end state.
        """
        if self.strategy is None: return
        for mandate in self.mandates:
            mandate.Strategy.Recording = self._plotting_ or self._exporting_
            mandate.Strategy.Signals = []
            mandate.Strategy._long_bars_ = 0
            mandate.Strategy._short_bars_ = 0
        engine = self._dispatcher_(self.system_management())
        self._reviewing_, self._approving_ = engine.Portfolio is not None, engine.hears(UpdateID.Approved)
        self._engine_ = engine
        # Only a run that delivers something keeps its decisions, so a search costs nothing more
        self._decisions_ = RecordAPI(self.account is not None and self.account.AccountType is AccountType.Netted) if self._reporting_ or self._exporting_ or self._plotting_ else None
        self._wire_(engine)
        # Fresh for each deployment, so a candidate or an episode never starts from the losses of the one before
        self._limit_, self._underway_, self._denied_ = LimitAPI(self._limits_), [], ()
        self._halting_, self._withdrawing_, self._aimed_, self._unknown_ = True, None, {}, []
        if self._limit_.News is not None: self._look_ahead_()
        self._gauge_()
        # A mandate's day begins when the account's does, and its losses count from the same balance
        shared = {key: self._limits_[key] for key in ("Zone", "StartBalance") if key in self._limits_}
        for mandate, own in zip(self.mandates, self._mandate_limits_): mandate.Limit = LimitAPI({**shared, **own})
        self._limiting_ = bool(self._limit_) or any(mandate.Limit for mandate in self.mandates)
        self._tracking_ = self._reviewing_ or self._limit_.Rounds is not None or any(mandate.Weight != 1.0 for mandate in self.mandates)
        self._shutdown_ = False
        while not self._engine_.IsTerminated:
            engine = self._engine_
            self._event_ = None
            actions = self._process_updates_(engine)
            # A machine that never ends would make the loop wait for updates that never come
            if self._shutdown_ and not engine.IsTerminated: raise RuntimeError(f"Strategy Shutdown: Failed · {' · '.join(machine.Name for machine in engine._machines_ if not machine.At.End)} never reached an end state")
            if self.portfolio.Products and not self._shutdown_: actions += self._brief_(engine)
            actions = self._decide_(engine, actions)
            # What only takes exposure away counts within its instant; after it, once it is told
            if self._underway_: self._underway_ = [order for order in self._underway_ if order.Adds]
            self._denied_ = ()
            self._process_actions_(actions, engine.IsTerminated)
            if self._revival_ and not engine.IsTerminated and engine.System.At.Name == "Execution":
                self._cycles_ += 1
                if self._cycles_ % self._revival_ == 0: self.revive()

    @abstractmethod
    def run(self) -> None:
        """Runs the system from start to end."""
        raise NotImplementedError

__all__ = ["SystemType", "SystemAPI"]