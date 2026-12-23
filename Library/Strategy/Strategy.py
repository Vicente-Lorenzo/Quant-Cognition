"""The strategy base: `StrategyAPI`, which owns the parameter sections, the signal bookkeeping and the strategy state machine.

The state machine keeps the book, account and indicators current on every update; subclasses add the risk and signal machines.

Main classes: `StrategyType` (the strategy keys mirrored to C#), `Threshold` (a neutral band) and `StrategyAPI`.
"""
from __future__ import annotations

from copy import deepcopy
from abc import ABC, abstractmethod
from typing import Any, ClassVar, NamedTuple, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Strategy.Machine import MarketMachineAPI
from Library.Logging import LoggingAPI
from Library.Book.Order import OrderStatus
from Library.Market.Price import PriceMode
from Library.Protocol.Action import Stream, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import (
    UpdateID,
    AccountUpdateAPI,
    SecurityUpdateAPI,
    TickUpdateAPI,
    BarUpdateAPI,
    OpenedBuyPositionUpdateAPI,
    OpenedSellPositionUpdateAPI,
    IncreasedBuyPositionVolumeUpdateAPI,
    IncreasedSellPositionVolumeUpdateAPI,
    DecreasedBuyPositionVolumeUpdateAPI,
    DecreasedSellPositionVolumeUpdateAPI,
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
    MarginCallDecreasedBuyPositionVolumeUpdateAPI,
    MarginCallDecreasedSellPositionVolumeUpdateAPI,
    MarginCallSellPositionUpdateAPI,
    DeniedUpdateAPI,
    ExceptionUpdateAPI
)
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class StrategyType(EnumerationAPI):
    """
    The strategy kinds, numbered as in the C# enumeration.

    Never renumber: the values are mirrored to C#.
    """

    NNFX = 2
    DDPG = 3
    Trend = 4
    Test = 5
    Context = 6
    Script = 7

class Threshold(NamedTuple):
    """
    A neutral band of a signal: values strictly between `Lower` and `Upper` count as neutral.

    A missing bound is None.
    """

    Lower: Union[float, None] = None
    Upper: Union[float, None] = None

class StrategyAPI(ABC):
    """
    The base of every strategy: it holds the seven parameter sections and builds the machines the engine runs.

    `Subscription` is the update stream it listens to, `Pricing` the price mode, `Recording` whether it records its signals,
    `Defaults` the default parameter sections by run kind, `Extras` the settings read without a default by section, and `_EQUIVALENT_` and `_INHERITS_` relate the run kinds
    (a backtest stands in for a realtime run and refines it).
    """

    Subscription = Stream.All
    Pricing = PriceMode.Bid
    Recording: bool = False
    Defaults: ClassVar[dict] = {}
    Extras: ClassVar[dict] = {}

    _EQUIVALENT_: ClassVar[dict] = {"Backtesting": "Realtime", "Realtime": "Backtesting"}
    _INHERITS_: ClassVar[dict] = {"Backtesting": "Realtime"}

    @classmethod
    def key(cls) -> str:
        """
        Returns the strategy's key.

        Returns:
            The class name without its `StrategyAPI` suffix.
        """
        return cls.__name__.removesuffix("StrategyAPI")

    @classmethod
    def lineage(cls, kind: str) -> tuple:
        """
        Lists the run kinds whose overrides apply to a kind, base first.

        Args:
            kind: The run kind.

        Returns:
            The kind's ancestors followed by the kind itself.
        """
        chain, cursor = [], kind
        while cursor is not None and cursor not in chain:
            chain.append(cursor)
            cursor = cls._INHERITS_.get(cursor)
        return tuple(reversed(chain))

    @classmethod
    def defaults(cls, kind: str) -> dict:
        """
        Returns a copy of the default parameter sections of a run kind.

        Args:
            kind: The run kind; an equivalent kind is used when it has no table of its own.

        Returns:
            The deep-copied defaults, empty when neither kind has any.
        """
        table = cls.Defaults
        if kind in table: return deepcopy(table[kind])
        alias = cls._EQUIVALENT_.get(kind)
        return deepcopy(table[alias]) if alias in table else {}

    @classmethod
    def settings(cls, kind: str, section: str) -> tuple[str, ...]:
        """
        Lists the settings of a section the strategy knows, so that a misspelled one can be refused.

        Args:
            kind: The run kind.
            section: The parameter section.

        Returns:
            Those that have a default, then those of `Extras`.
        """
        return (*(cls.defaults(kind).get(section) or ()), *cls.Extras.get(section, ()))

    def __init__(self,
                 money_management: Parameter,
                 risk_management: Parameter,
                 signal_management: Parameter,
                 technical_management: Parameter,
                 fundamental_management: Parameter,
                 sentimental_management: Parameter,
                 portfolio_management: Parameter,
                 market_management: Union[Parameter, None] = None) -> None:
        """
        Stores the parameter sections and prepares the signal bookkeeping.

        Args:
            money_management: The money parameters.
            risk_management: The risk parameters.
            signal_management: The signal parameters, including the entry and exit thresholds.
            technical_management: The technical indicator parameters.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters.
            market_management: The market declaration; None for the run's own security alone.
        """
        self.MoneyManagement: Parameter = money_management
        self.RiskManagement: Parameter = risk_management
        self.SignalManagement: Parameter = signal_management
        self.TechnicalManagement: Parameter = technical_management
        self.FundamentalManagement: Parameter = fundamental_management
        self.SentimentalManagement: Parameter = sentimental_management
        self.PortfolioManagement: Parameter = portfolio_management
        self.MarketManagement: Union[Parameter, None] = market_management
        self.Markets: dict = {}
        self.Mandate: Union[str, Missing] = MISSING
        self.DirectionalEntryThreshold: Threshold = self._threshold_("DirectionalEntryThreshold")
        self.DirectionalExitThreshold: Threshold = self._threshold_("DirectionalExitThreshold")
        self.VolumeEntryThreshold: Threshold = self._threshold_("VolumeEntryThreshold")
        self.VolumeExitThreshold: Threshold = self._threshold_("VolumeExitThreshold")
        self.Signals: list = []
        self.Signal: Union[float, None] = None
        self._long_bars_: int = 0
        self._short_bars_: int = 0
        self._previous_signal_: Union[float, None] = None
        self._log_: LoggingAPI = LoggingAPI("Strategy Management")

    @staticmethod
    def _type_name_(obj: Any) -> str:
        """
        Names the type of a position or order for logging.

        Args:
            obj: A position or order, or None.

        Returns:
            The type's name, or `Unknown` when there is no object or type.
        """
        return obj.Type.name if obj is not None and obj.Type is not None else "Unknown"

    @staticmethod
    def _neutral_(value: float, threshold: Threshold) -> bool:
        """
        Tells whether a value sits inside a neutral band.

        Args:
            value: The value to test.
            threshold: The band; a missing bound counts as 0.0 and a band with no bound is never neutral.

        Returns:
            True when the value is strictly between the bounds.
        """
        if threshold.Lower is None and threshold.Upper is None: return False
        lower = threshold.Lower if threshold.Lower is not None else 0.0
        upper = threshold.Upper if threshold.Upper is not None else 0.0
        return lower < value < upper

    def _threshold_(self, key: str) -> Threshold:
        """
        Reads a threshold from the signal parameters.

        Args:
            key: The signal parameter holding `[lower, upper]`.

        Returns:
            The threshold, with no bounds when the parameter is absent or empty.
        """
        bounds = self.SignalManagement[key] if self.SignalManagement is not None else None
        if not bounds: return Threshold()
        lower, upper = (list(bounds) + [None, None])[:2]
        return Threshold(Lower=float(lower) if lower is not None else None, Upper=float(upper) if upper is not None else None)

    @staticmethod
    def _signed_volume_(actions: Union[list, None]) -> float:
        """
        Sums the signed volume the actions would open.

        Args:
            actions: The actions to emit, or None.

        Returns:
            The volume of the open actions, positive for buys and negative for sells.
        """
        if not actions: return 0.0
        return sum(action.Direction.value * (action.Volume or 0.0) for action in actions if isinstance(action, (OpenBuyPositionActionAPI, OpenSellPositionActionAPI)))

    @staticmethod
    def _net_exposure_(update: BarUpdateAPI) -> float:
        """
        Measures the net exposure of the book.

        Args:
            update: The bar update carrying the book.

        Returns:
            The buy volume minus the sell volume; 0.0 without a book.
        """
        book = update.Book
        if book is None: return 0.0
        return sum(position.Volume for position in book.BuyPositions) - sum(position.Volume for position in book.SellPositions)

    def _emit_(self, update: BarUpdateAPI, actions: Union[list, None], raw: Union[float, None] = None) -> Union[list, None]:
        """
        Passes the actions of a bar on while recording its exposure and signal.

        Counts the bars spent long or short after the actions, sets the current signal and, when recording,
        appends a row to `Signals`.

        Args:
            update: The bar update being handled.
            actions: The actions the strategy emits.
            raw: The signal value to record; the sign of the exposure when None.

        Returns:
            The actions, unchanged.
        """
        delta = self._signed_volume_(actions)
        exposure = self._net_exposure_(update) + delta
        if exposure > 0.0: self._long_bars_ += 1
        elif exposure < 0.0: self._short_bars_ += 1
        signal = self.Signal = raw if raw is not None else float((exposure > 0.0) - (exposure < 0.0))
        if not self.Recording: return actions
        previous = self._previous_signal_
        self._previous_signal_ = signal
        self.Signals.append((update.Bar.Timestamp.DateTime, signal, signal - previous if previous is not None else 0.0, exposure, delta))
        return actions

    def _log_opened_(self, update: Union[OpenedBuyPositionUpdateAPI, OpenedSellPositionUpdateAPI]) -> None:
        """Logs the opening of a position."""
        self._log_.alert(lambda: f"Opened {update.Direction.name} ({self._type_name_(update.Position)} Position)")

    def _log_increased_volume_(self, update: Union[IncreasedBuyPositionVolumeUpdateAPI, IncreasedSellPositionVolumeUpdateAPI]) -> None:
        """Logs the volume increase of a position."""
        self._log_.alert(lambda: f"Increased {update.Direction.name} Volume ({update.Position.Volume})")

    def _log_decreased_volume_(self, update: Union[DecreasedBuyPositionVolumeUpdateAPI, DecreasedSellPositionVolumeUpdateAPI]) -> None:
        """Logs the volume decrease of a position."""
        self._log_.alert(lambda: f"Decreased {update.Direction.name} Volume ({update.Position.Volume})")

    def _log_modified_stop_loss_(self, update: Union[ModifiedBuyPositionStopLossUpdateAPI, ModifiedSellPositionStopLossUpdateAPI]) -> None:
        """Logs the stop-loss modification of a position."""
        self._log_.alert(lambda: f"Modified {update.Direction.name} Stop-Loss ({self._type_name_(update.Position)} Position)")

    def _log_modified_take_profit_(self, update: Union[ModifiedBuyPositionTakeProfitUpdateAPI, ModifiedSellPositionTakeProfitUpdateAPI]) -> None:
        """Logs the take-profit modification of a position."""
        self._log_.alert(lambda: f"Modified {update.Direction.name} Take-Profit ({self._type_name_(update.Position)} Position)")

    def _log_closed_(self, update: Union[ClosedBuyPositionUpdateAPI, ClosedSellPositionUpdateAPI]) -> None:
        """Logs the closing of a position."""
        self._log_.alert(lambda: f"Closed {update.Direction.name} ({self._type_name_(update.Position)} Position)")

    def _log_stop_loss_(self, update: Union[StopLossBuyPositionUpdateAPI, StopLossSellPositionUpdateAPI]) -> None:
        """Logs a position hit by its stop-loss."""
        self._log_.alert(lambda: f"Stop-Loss Hit on {update.Direction.name} ({self._type_name_(update.Position)} Position)")

    def _log_take_profit_(self, update: Union[TakeProfitBuyPositionUpdateAPI, TakeProfitSellPositionUpdateAPI]) -> None:
        """Logs a position hit by its take-profit."""
        self._log_.alert(lambda: f"Take-Profit Hit on {update.Direction.name} ({self._type_name_(update.Position)} Position)")

    def _log_margin_call_(self, update: Union[MarginCallBuyPositionUpdateAPI, MarginCallSellPositionUpdateAPI]) -> None:
        """Logs a margin call on a position as an error."""
        self._log_.error(lambda: f"Margin Call on {update.Direction.name} ({self._type_name_(update.Position)} Position)")

    def _log_margin_call_decrease_(self, update: Union[MarginCallDecreasedBuyPositionVolumeUpdateAPI, MarginCallDecreasedSellPositionVolumeUpdateAPI]) -> None:
        """Logs the volume a margin call took from a position as an error."""
        self._log_.error(lambda: f"Margin Call Decreased {update.Direction.name} Volume ({update.Trade.Volume} · {update.Position.Volume} Left)")

    def _log_denied_(self, update: DeniedUpdateAPI) -> None:
        """Logs a denied action: as a debug line for a recovery denial, as an error otherwise."""
        if update.Reason == "Recovery": self._log_.debug(lambda: f"Action Denied: {update.ActionID.name} · {update.Reason}")
        else: self._log_.error(lambda: f"Action Denied: {update.ActionID.name} · {update.Reason}")

    def _log_exception_(self, update: ExceptionUpdateAPI) -> None:
        """Logs an exception update."""
        self._log_.exception(lambda: f"Exception: {update.Reason}")

    def memory(self) -> dict:
        """
        Snapshots the signal state a restart must recover.

        Returns:
            The signal, the previous signal and the long and short bar counts.
        """
        return {"Signal": self.Signal, "PreviousSignal": self._previous_signal_, "LongBars": self._long_bars_, "ShortBars": self._short_bars_}

    def recall(self, memory: dict) -> None:
        """
        Restores the signal state from a snapshot.

        Args:
            memory: A snapshot taken by `memory`.
        """
        self.Signal = memory["Signal"]
        self._previous_signal_ = memory["PreviousSignal"]
        self._long_bars_ = memory["LongBars"]
        self._short_bars_ = memory["ShortBars"]

    def tag(self, mandate: str) -> None:
        """
        Tags the strategy with its mandate and logs under it.

        Args:
            mandate: The mandate the strategy trades on.
        """
        self.Mandate = mandate
        self._log_ = LoggingAPI(mandate, "Strategy Management")

    def machine(self, name: str) -> MarketMachineAPI:
        """
        Builds a market-aware machine for this strategy.

        Args:
            name: The machine's name.

        Returns:
            An empty machine with one event slot per update, sharing the strategy's markets and mandate.
        """
        return MarketMachineAPI(Name=name, Events=len(UpdateID), Markets=self.Markets, Mandate=self.Mandate)

    @abstractmethod
    def risk_management(self) -> Union[MachineAPI, None]:
        """
        Builds the machine that manages risk.

        Returns:
            The machine, or None when the strategy has none.
        """
        raise NotImplementedError

    @abstractmethod
    def signal_management(self) -> Union[MachineAPI, None]:
        """
        Builds the machine that produces the trading signal.

        Returns:
            The machine, or None when the strategy has none.
        """
        raise NotImplementedError

    def strategy_management(self) -> Union[MachineAPI, None]:
        """
        Builds the machine that keeps the book, account and indicators current.

        It starts initializing, runs on the first execution update, and ends on an exception or shutdown. On execution it refreshes the data on
        every closed bar and tick, and mirrors each position and order update into the book.

        Returns:
            The strategy machine.
        """
        strategy_engine = self.machine("Strategy Management")

        initialization = strategy_engine.state(name="Initialization")
        execution = strategy_engine.state(name="Execution")
        termination = strategy_engine.state(name="Termination", end=True)

        def init_account(update: AccountUpdateAPI):
            """Stores the account in the book."""
            update.Book.Account = update.Account

        def init_security(update: SecurityUpdateAPI):
            """Stores the security in the book."""
            update.Book.Security = update.Security

        def update_bar(update: BarUpdateAPI):
            """Refreshes the indicators and the book with the closed bar."""
            update.Technical.update_data(update.Market)
            update.Fundamental.update_data(update.Market)
            update.Sentimental.update_data(update.Market)
            spec = self.Markets.get(update.Market.Name)
            # The bars of a product that is only read say nothing of what the positions are worth
            if spec is None or not spec.Securities: update.Book.update_data(update.Bar)

        def update_target(update: TickUpdateAPI):
            """Refreshes the book with the tick."""
            update.Book.update_data(update.Tick)

        def update_opened(update: Union[OpenedBuyPositionUpdateAPI, OpenedSellPositionUpdateAPI]):
            """Books the opened position and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.open_position(None, update.Position)
            self._log_opened_(update)

        def update_increased_volume(update: Union[IncreasedBuyPositionVolumeUpdateAPI, IncreasedSellPositionVolumeUpdateAPI]):
            """Books the increased position volume and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.modify_position(update.Position)
            self._log_increased_volume_(update)

        def update_decreased_volume(update: Union[DecreasedBuyPositionVolumeUpdateAPI, DecreasedSellPositionVolumeUpdateAPI]):
            """Books the decreased position volume as a partial close and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.close_position(update.Position.UID, update.Position, update.Trade)
            self._log_decreased_volume_(update)

        def update_modified_stop_loss(update: Union[ModifiedBuyPositionStopLossUpdateAPI, ModifiedSellPositionStopLossUpdateAPI]):
            """Books the modified stop-loss and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.modify_position(update.Position)
            self._log_modified_stop_loss_(update)

        def update_modified_take_profit(update: Union[ModifiedBuyPositionTakeProfitUpdateAPI, ModifiedSellPositionTakeProfitUpdateAPI]):
            """Books the modified take-profit and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.modify_position(update.Position)
            self._log_modified_take_profit_(update)

        def update_closed(update: Union[ClosedBuyPositionUpdateAPI, ClosedSellPositionUpdateAPI]):
            """Books the closed position and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.close_position(update.Position.UID, None, update.Trade)
            self._log_closed_(update)

        def update_stop_loss(update: Union[StopLossBuyPositionUpdateAPI, StopLossSellPositionUpdateAPI]):
            """Books the position closed by its stop-loss and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.close_position(update.Position.UID, None, update.Trade)
            self._log_stop_loss_(update)

        def update_take_profit(update: Union[TakeProfitBuyPositionUpdateAPI, TakeProfitSellPositionUpdateAPI]):
            """Books the position closed by its take-profit and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.close_position(update.Position.UID, None, update.Trade)
            self._log_take_profit_(update)

        def update_margin_call(update: Union[MarginCallBuyPositionUpdateAPI, MarginCallSellPositionUpdateAPI]):
            """Books the position stopped out by a margin call and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.stop_out(update.Position.UID, None, update.Trade)
            self._log_margin_call_(update)

        def update_margin_call_decrease(update: Union[MarginCallDecreasedBuyPositionVolumeUpdateAPI, MarginCallDecreasedSellPositionVolumeUpdateAPI]):
            """Books the volume a margin call took from a position and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.stop_out(update.Position.UID, update.Position, update.Trade)
            self._log_margin_call_decrease_(update)

        def update_opened_order(update: Any):
            """Books the opened order, marking it accepted unless it has a status, and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Order.OrderStatus = update.Order.OrderStatus or OrderStatus.Accepted
            update.Book.open_order(update.Order)
            self._log_.alert(lambda: f"Opened {update.Order.OrderType.name} {update.Order.Direction.name} Order")

        def update_modified_order(update: Any):
            """Books the modified order and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Book.modify_order(update.Order)
            self._log_.alert(lambda: f"Modified {update.Order.OrderType.name} {update.Order.Direction.name} Order")

        def update_closed_order(update: Any):
            """Books the closed order as rejected when it was, canceled otherwise, and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Order.OrderStatus = OrderStatus.Rejected if update.Order.OrderStatus == OrderStatus.Rejected else OrderStatus.Cancelled
            update.Book.close_order(update.Order)
            self._log_.alert(lambda: f"Closed {update.Order.OrderType.name} {update.Order.Direction.name} Order")

        def update_filled_order(update: Any):
            """Books the filled order and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Order.OrderStatus = OrderStatus.Filled
            update.Book.close_order(update.Order)
            self._log_.alert(lambda: f"Filled {update.Order.OrderType.name} {update.Order.Direction.name} Order")

        def update_expired_order(update: Any):
            """Books the expired order and logs it."""
            update.Book.update_data(update.Bar)
            update.Book.Account = update.Account
            update.Order.OrderStatus = OrderStatus.Expired
            update.Book.close_order(update.Order)
            self._log_.alert(lambda: f"Expired {update.Order.OrderType.name} {update.Order.Direction.name} Order")

        initialization.on(event=UpdateID.Account, action=init_account, reason="Account Initialized")
        initialization.on(event=UpdateID.Security, action=init_security, reason="Security Initialized")
        initialization.on(event=UpdateID.Execution, to=execution, reason="Initialized")
        initialization.on(event=UpdateID.Denied, action=self._log_denied_)
        initialization.on(event=UpdateID.Exception, action=self._log_exception_, to=termination, reason="Exception")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.Account, action=init_account, reason="Account Updated")
        execution.on(event=UpdateID.Security, action=init_security, reason="Security Updated")
        execution.on(event=UpdateID.BarClosed, action=update_bar)
        execution.on(event=UpdateID.AskAboveTarget, action=update_target)
        execution.on(event=UpdateID.AskBelowTarget, action=update_target)
        execution.on(event=UpdateID.BidAboveTarget, action=update_target)
        execution.on(event=UpdateID.BidBelowTarget, action=update_target)

        execution.on(event=UpdateID.OpenedBuyPosition, action=update_opened, reason="Opened Buy Position")
        execution.on(event=UpdateID.OpenedSellPosition, action=update_opened, reason="Opened Sell Position")
        execution.on(event=UpdateID.IncreasedBuyPositionVolume, action=update_increased_volume, reason="Increased Buy Volume")
        execution.on(event=UpdateID.IncreasedSellPositionVolume, action=update_increased_volume, reason="Increased Sell Volume")
        execution.on(event=UpdateID.DecreasedBuyPositionVolume, action=update_decreased_volume, reason="Decreased Buy Volume")
        execution.on(event=UpdateID.DecreasedSellPositionVolume, action=update_decreased_volume, reason="Decreased Sell Volume")
        execution.on(event=UpdateID.ModifiedBuyPositionStopLoss, action=update_modified_stop_loss, reason="Modified Buy Stop-Loss")
        execution.on(event=UpdateID.ModifiedSellPositionStopLoss, action=update_modified_stop_loss, reason="Modified Sell Stop-Loss")
        execution.on(event=UpdateID.ModifiedBuyPositionTakeProfit, action=update_modified_take_profit, reason="Modified Buy Take-Profit")
        execution.on(event=UpdateID.ModifiedSellPositionTakeProfit, action=update_modified_take_profit, reason="Modified Sell Take-Profit")
        execution.on(event=UpdateID.ClosedBuyPosition, action=update_closed, reason="Closed Buy Position")
        execution.on(event=UpdateID.ClosedSellPosition, action=update_closed, reason="Closed Sell Position")
        execution.on(event=UpdateID.StopLossBuyPosition, action=update_stop_loss, reason="Stop-Loss Hit on Buy")
        execution.on(event=UpdateID.StopLossSellPosition, action=update_stop_loss, reason="Stop-Loss Hit on Sell")
        execution.on(event=UpdateID.TakeProfitBuyPosition, action=update_take_profit, reason="Take-Profit Hit on Buy")
        execution.on(event=UpdateID.TakeProfitSellPosition, action=update_take_profit, reason="Take-Profit Hit on Sell")
        execution.on(event=UpdateID.MarginCallBuyPosition, action=update_margin_call, reason="Margin Call on Buy")
        execution.on(event=UpdateID.MarginCallSellPosition, action=update_margin_call, reason="Margin Call on Sell")
        execution.on(event=UpdateID.MarginCallDecreasedBuyPositionVolume, action=update_margin_call_decrease, reason="Margin Call Decreased Buy Volume")
        execution.on(event=UpdateID.MarginCallDecreasedSellPositionVolume, action=update_margin_call_decrease, reason="Margin Call Decreased Sell Volume")

        execution.on(event=UpdateID.OpenedBuyStopOrder, action=update_opened_order, reason="Opened Buy Stop Order")
        execution.on(event=UpdateID.OpenedSellStopOrder, action=update_opened_order, reason="Opened Sell Stop Order")
        execution.on(event=UpdateID.ModifiedBuyStopOrderVolume, action=update_modified_order, reason="Modified Buy Stop Order Volume")
        execution.on(event=UpdateID.ModifiedBuyStopOrderStopPrice, action=update_modified_order, reason="Modified Buy Stop Order Stop-Price")
        execution.on(event=UpdateID.ModifiedBuyStopOrderStopLoss, action=update_modified_order, reason="Modified Buy Stop Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedBuyStopOrderTakeProfit, action=update_modified_order, reason="Modified Buy Stop Order Take-Profit")
        execution.on(event=UpdateID.ModifiedSellStopOrderVolume, action=update_modified_order, reason="Modified Sell Stop Order Volume")
        execution.on(event=UpdateID.ModifiedSellStopOrderStopPrice, action=update_modified_order, reason="Modified Sell Stop Order Stop-Price")
        execution.on(event=UpdateID.ModifiedSellStopOrderStopLoss, action=update_modified_order, reason="Modified Sell Stop Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedSellStopOrderTakeProfit, action=update_modified_order, reason="Modified Sell Stop Order Take-Profit")
        execution.on(event=UpdateID.ClosedBuyStopOrder, action=update_closed_order, reason="Closed Buy Stop Order")
        execution.on(event=UpdateID.ClosedSellStopOrder, action=update_closed_order, reason="Closed Sell Stop Order")
        execution.on(event=UpdateID.FilledBuyStopOrder, action=update_filled_order, reason="Filled Buy Stop Order")
        execution.on(event=UpdateID.FilledSellStopOrder, action=update_filled_order, reason="Filled Sell Stop Order")
        execution.on(event=UpdateID.ExpiredBuyStopOrder, action=update_expired_order, reason="Expired Buy Stop Order")
        execution.on(event=UpdateID.ExpiredSellStopOrder, action=update_expired_order, reason="Expired Sell Stop Order")

        execution.on(event=UpdateID.OpenedBuyLimitOrder, action=update_opened_order, reason="Opened Buy Limit Order")
        execution.on(event=UpdateID.OpenedSellLimitOrder, action=update_opened_order, reason="Opened Sell Limit Order")
        execution.on(event=UpdateID.ModifiedBuyLimitOrderVolume, action=update_modified_order, reason="Modified Buy Limit Order Volume")
        execution.on(event=UpdateID.ModifiedBuyLimitOrderLimitPrice, action=update_modified_order, reason="Modified Buy Limit Order Limit-Price")
        execution.on(event=UpdateID.ModifiedBuyLimitOrderStopLoss, action=update_modified_order, reason="Modified Buy Limit Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedBuyLimitOrderTakeProfit, action=update_modified_order, reason="Modified Buy Limit Order Take-Profit")
        execution.on(event=UpdateID.ModifiedSellLimitOrderVolume, action=update_modified_order, reason="Modified Sell Limit Order Volume")
        execution.on(event=UpdateID.ModifiedSellLimitOrderLimitPrice, action=update_modified_order, reason="Modified Sell Limit Order Limit-Price")
        execution.on(event=UpdateID.ModifiedSellLimitOrderStopLoss, action=update_modified_order, reason="Modified Sell Limit Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedSellLimitOrderTakeProfit, action=update_modified_order, reason="Modified Sell Limit Order Take-Profit")
        execution.on(event=UpdateID.ClosedBuyLimitOrder, action=update_closed_order, reason="Closed Buy Limit Order")
        execution.on(event=UpdateID.ClosedSellLimitOrder, action=update_closed_order, reason="Closed Sell Limit Order")
        execution.on(event=UpdateID.FilledBuyLimitOrder, action=update_filled_order, reason="Filled Buy Limit Order")
        execution.on(event=UpdateID.FilledSellLimitOrder, action=update_filled_order, reason="Filled Sell Limit Order")
        execution.on(event=UpdateID.ExpiredBuyLimitOrder, action=update_expired_order, reason="Expired Buy Limit Order")
        execution.on(event=UpdateID.ExpiredSellLimitOrder, action=update_expired_order, reason="Expired Sell Limit Order")

        execution.on(event=UpdateID.OpenedBuyStopLimitOrder, action=update_opened_order, reason="Opened Buy Stop-Limit Order")
        execution.on(event=UpdateID.OpenedSellStopLimitOrder, action=update_opened_order, reason="Opened Sell Stop-Limit Order")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderVolume, action=update_modified_order, reason="Modified Buy Stop-Limit Order Volume")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderStopPrice, action=update_modified_order, reason="Modified Buy Stop-Limit Order Stop-Price")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderLimitPrice, action=update_modified_order, reason="Modified Buy Stop-Limit Order Limit-Price")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderStopLoss, action=update_modified_order, reason="Modified Buy Stop-Limit Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderTakeProfit, action=update_modified_order, reason="Modified Buy Stop-Limit Order Take-Profit")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderVolume, action=update_modified_order, reason="Modified Sell Stop-Limit Order Volume")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderStopPrice, action=update_modified_order, reason="Modified Sell Stop-Limit Order Stop-Price")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderLimitPrice, action=update_modified_order, reason="Modified Sell Stop-Limit Order Limit-Price")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderStopLoss, action=update_modified_order, reason="Modified Sell Stop-Limit Order Stop-Loss")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderTakeProfit, action=update_modified_order, reason="Modified Sell Stop-Limit Order Take-Profit")
        execution.on(event=UpdateID.ClosedBuyStopLimitOrder, action=update_closed_order, reason="Closed Buy Stop-Limit Order")
        execution.on(event=UpdateID.ClosedSellStopLimitOrder, action=update_closed_order, reason="Closed Sell Stop-Limit Order")
        execution.on(event=UpdateID.FilledBuyStopLimitOrder, action=update_filled_order, reason="Filled Buy Stop-Limit Order")
        execution.on(event=UpdateID.FilledSellStopLimitOrder, action=update_filled_order, reason="Filled Sell Stop-Limit Order")
        execution.on(event=UpdateID.ExpiredBuyStopLimitOrder, action=update_expired_order, reason="Expired Buy Stop-Limit Order")
        execution.on(event=UpdateID.ExpiredSellStopLimitOrder, action=update_expired_order, reason="Expired Sell Stop-Limit Order")
        execution.on(event=UpdateID.ModifiedBuyStopOrderExpiry, action=update_modified_order, reason="Modified Buy Stop Order Expiry")
        execution.on(event=UpdateID.ModifiedSellStopOrderExpiry, action=update_modified_order, reason="Modified Sell Stop Order Expiry")
        execution.on(event=UpdateID.ModifiedBuyLimitOrderExpiry, action=update_modified_order, reason="Modified Buy Limit Order Expiry")
        execution.on(event=UpdateID.ModifiedSellLimitOrderExpiry, action=update_modified_order, reason="Modified Sell Limit Order Expiry")
        execution.on(event=UpdateID.ModifiedBuyStopLimitOrderExpiry, action=update_modified_order, reason="Modified Buy Stop-Limit Order Expiry")
        execution.on(event=UpdateID.ModifiedSellStopLimitOrderExpiry, action=update_modified_order, reason="Modified Sell Stop-Limit Order Expiry")

        execution.on(event=UpdateID.Denied, action=self._log_denied_)
        execution.on(event=UpdateID.Exception, action=self._log_exception_, to=termination, reason="Exception")
        execution.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return strategy_engine