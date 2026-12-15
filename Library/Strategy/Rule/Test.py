"""The test strategy: the trend strategy with scripted follow-up scenarios that exercise targets, resizes and hedges.

Main classes: `ScenarioType` and `TestStrategyAPI`.
"""
from __future__ import annotations

from typing import ClassVar, Any, Callable, Union, TYPE_CHECKING

from Library.Market.Price import Direction
from Library.Book.Position import PositionAPI, PositionMode, PositionType
from Library.Book.Sizing import calculate_normalized_volume
from Library.Protocol.Action import (
    AskBelowTargetActionAPI,
    BidAboveTargetActionAPI,
    CloseBuyPositionActionAPI,
    CloseSellPositionActionAPI,
    IncreaseBuyPositionVolumeActionAPI,
    IncreaseSellPositionVolumeActionAPI,
    ModifyBuyPositionVolumeActionAPI,
    ModifySellPositionVolumeActionAPI,
    ModifyBuyPositionTakeProfitActionAPI,
    ModifySellPositionTakeProfitActionAPI,
    OpenBuyPositionActionAPI,
    OpenSellPositionActionAPI
)
from Library.Protocol.Update import BarUpdateAPI, TickUpdateAPI, DecreasedBuyPositionVolumeUpdateAPI, DecreasedSellPositionVolumeUpdateAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI
from Library.Strategy.Syntax import SweepAPI
from Library.Utility.Enumeration import EnumerationAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class ScenarioType(EnumerationAPI):
    """
    The follow-up an entry of `TestStrategyAPI` runs, chosen in turn per direction.

    `Plain` does nothing more, `Target` widens the take-profit, `Resize` increases then modifies the volume and `Hedge` adds a same-side position,
    an opposite one and then closes the opposite side.
    """

    Plain = 0
    Target = 1
    Resize = 2
    Hedge = 3

class TestStrategyAPI(TrendStrategyAPI):
    """
    A trend strategy whose entries open half-size positions and then, bar by bar, play one scenario on the position to test the engine.

    Each direction cycles through the `ScenarioType` values on successive entries. The scenario steps run on the bars after the entry while the position lives.
    `_net_` marks the hedge's opposite order as netting when the portfolio's position mode is hybrid.
    """

    Defaults: ClassVar[dict] = {
        "Realtime": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': {
                'DrawdownFactor': [1.0],
                'DrawdownThreshold': [0.0],
                'RiskPercentage': [1.0],
                'SizingMode': ['Risk'],
            },
            'PortfolioManagement': {
                'PositionMode': ['Native'],
            },
            'RiskManagement': {
                'ScalingOutPercentage': [50.0],
                'ScalingOutScale': [1.0],
                'StagnationStopLoss': [0],
                'StopLossScale': [1.5],
                'TakeProfitScale': [3.0],
                'TrailingStopLossScale': [1.5],
                'TrailingStopLossStep': [0.25],
            },
            'SentimentalManagement': None,
            'SignalManagement': {
                'BaselineMode': ['Signal', False, 'Signal'],
                'DirectionalEntryThreshold': None,
                'DirectionalExitThreshold': None,
                'Filter1Mode': ['Filter', False, False],
                'Filter2Mode': ['Filter', False, False],
                'VolumeEntryThreshold': None,
                'VolumeExitThreshold': None,
                'VolumeMode': ['Filter', False, False],
            },
            'TechnicalManagement': {
                'ATR': ['ATR', 14],
                'Baseline': ['SMA', 20],
                'Filter1': ['TT'],
                'Filter2': ['TT'],
                'Volume': ['TT'],
            },
        },
        "Optimization": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': {
                'RiskPercentage': [SweepAPI(0.5, 1.0)],
            },
            'PortfolioManagement': {
                'PositionMode': ['Native'],
            },
            'RiskManagement': {
                'TakeProfitScale': [SweepAPI(2.0, 3.0)],
            },
            'SentimentalManagement': None,
            'SignalManagement': None,
            'TechnicalManagement': {
                'Baseline': [SweepAPI('SMA', 'EMA'), SweepAPI(10, 20)],
            },
        },
    }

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
        Reads the take-profit scale and prepares the scenario state.

        Args:
            money_management: The money parameters.
            risk_management: The risk parameters, including `TakeProfitScale`.
            signal_management: The signal parameters.
            technical_management: The technical indicator parameters.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters; `PositionMode` decides whether the hedge nets.
            market_management: The market declaration; None for the run's own security alone.
        """
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        self._take_profit_scale_, = self.RiskManagement.TakeProfitScale
        self._entries_: dict[Direction, int] = {Direction.Buy: 0, Direction.Sell: 0}
        self._scenario_: ScenarioType = ScenarioType.Plain
        self._direction_: Union[Direction, None] = None
        self._volume_: float = 0.0
        self._steps_: list[Callable] = []
        self._net_: bool = PositionMode.parse(self.PortfolioManagement.first("PositionMode", None) if self.PortfolioManagement else None) is PositionMode.Hybrid

    @staticmethod
    def _side_(update: BarUpdateAPI, direction: Direction) -> list:
        """
        Returns the open positions on one side.

        Args:
            update: The bar update carrying the book.
            direction: The side.

        Returns:
            The buy positions for a buy, the sell positions for a sell.
        """
        return update.Book.BuyPositions if direction == Direction.Buy else update.Book.SellPositions

    def _primary_(self, update: BarUpdateAPI) -> Union[PositionAPI, None]:
        """
        Finds the position the scenario works on.

        Args:
            update: The bar update carrying the book.

        Returns:
            The oldest open position on the scenario's side, or None.
        """
        positions = self._side_(update, self._direction_)
        return min(positions, key=lambda position: position.UID) if positions else None

    def _half_(self, update: BarUpdateAPI) -> float:
        """
        Computes half the scenario's entry volume.

        Args:
            update: The bar update carrying the contract.

        Returns:
            Half the volume, normalized to the contract's volume step.
        """
        return calculate_normalized_volume(self._volume_ / 2.0, update.Book.Security.Contract)

    def _distances_(self, update: BarUpdateAPI) -> tuple[float, float]:
        """
        Computes the stop-loss and take-profit distances from the last ATR.

        Args:
            update: The bar update carrying the security.

        Returns:
            The stop-loss and the take-profit distances in pips.
        """
        pips = self._last_position_atr_ / update.Book.Security.Contract.PipSize
        return self._stop_loss_scale_ * pips, self._take_profit_scale_ * pips

    def _open_(self, direction: Direction, update: BarUpdateAPI) -> list:
        """
        Opens a half-size continuation position with the scale-based stop-loss and take-profit.

        Args:
            direction: The side to open.
            update: The bar update.

        Returns:
            The open action.
        """
        stop, target = self._distances_(update)
        action = OpenBuyPositionActionAPI if direction == Direction.Buy else OpenSellPositionActionAPI
        return [action(PositionType=PositionType.Continuation, Volume=self._half_(update), StopLoss=stop, TakeProfit=target)]

    @staticmethod
    def _reached_(position: Union[PositionAPI, None], bid: float, ask: float) -> bool:
        """
        Tells whether a position's take-profit price has been reached by the quote.

        Args:
            position: The position, or None.
            bid: The current bid.
            ask: The current ask.

        Returns:
            True when the bid has reached a buy's take-profit or the ask a sell's; False without a position or take-profit.
        """
        if position is None or position.TakeProfitPrice is None: return False
        return bid >= position.TakeProfitPrice.Price if position.Direction == Direction.Buy else ask <= position.TakeProfitPrice.Price

    def _widen_target_(self, update: BarUpdateAPI, primary: PositionAPI) -> list:
        """
        Moves the take-profit of the scenario's position one ATR further away, unless it has been reached.

        Args:
            update: The bar update.
            primary: The position the scenario works on.

        Returns:
            The take-profit modification, or no actions.
        """
        if primary.TakeProfitPrice is None or self._reached_(primary, update.Bar.ClosePoint.Bid.Price, update.Bar.ClosePoint.Ask.Price): return []
        if self._direction_ == Direction.Buy: return [ModifyBuyPositionTakeProfitActionAPI(PositionID=primary.UID, TakeProfit=primary.TakeProfitPrice.Price + self._last_position_atr_)]
        return [ModifySellPositionTakeProfitActionAPI(PositionID=primary.UID, TakeProfit=primary.TakeProfitPrice.Price - self._last_position_atr_)]

    def _increase_volume_(self, update: BarUpdateAPI, primary: PositionAPI) -> list:
        """
        Increases the volume of the position by half the entry volume, within the contract's maximum.

        Args:
            update: The bar update.
            primary: The position the scenario works on.

        Returns:
            The increase action.
        """
        volume = min(primary.Volume + self._half_(update), update.Book.Security.Contract.VolumeMax)
        if self._direction_ == Direction.Buy: return [IncreaseBuyPositionVolumeActionAPI(PositionID=primary.UID, Volume=volume)]
        return [IncreaseSellPositionVolumeActionAPI(PositionID=primary.UID, Volume=volume)]

    def _modify_volume_(self, update: BarUpdateAPI, primary: PositionAPI) -> list:
        """
        Sets the volume of the position to its volume plus half the entry volume, within the contract's maximum.

        Args:
            update: The bar update.
            primary: The position the scenario works on.

        Returns:
            The modify-volume action.
        """
        volume = min(primary.Volume + self._half_(update), update.Book.Security.Contract.VolumeMax)
        if self._direction_ == Direction.Buy: return [ModifyBuyPositionVolumeActionAPI(PositionID=primary.UID, Volume=volume)]
        return [ModifySellPositionVolumeActionAPI(PositionID=primary.UID, Volume=volume)]

    def _add_same_(self, update: BarUpdateAPI, _: PositionAPI) -> list:
        """
        Opens a second position on the scenario's side.

        Args:
            update: The bar update.
            _: The position the scenario works on, unused.

        Returns:
            The open action.
        """
        return self._open_(self._direction_, update)

    def _add_opposite_(self, update: BarUpdateAPI, _: PositionAPI) -> list:
        """
        Opens a position on the opposite side, netting when the position mode is hybrid.

        Args:
            update: The bar update.
            _: The position the scenario works on, unused.

        Returns:
            The open action.
        """
        actions = self._open_(Direction.Sell if self._direction_ == Direction.Buy else Direction.Buy, update)
        actions[-1].Net = self._net_
        return actions

    def _close_opposite_(self, update: BarUpdateAPI, _: PositionAPI) -> list:
        """
        Closes the positions on the side opposite to the scenario's.

        Args:
            update: The bar update.
            _: The position the scenario works on, unused.

        Returns:
            The close actions.
        """
        return self.close_sell_position(update) if self._direction_ == Direction.Buy else self.close_buy_position(update)

    def _rotate_(self, update: BarUpdateAPI, actions: list, direction: Direction) -> list:
        """
        Starts the next scenario of a direction on an entry.

        Args:
            update: The bar update.
            actions: The entry's actions; the last one is the open action.
            direction: The entry's direction.

        Returns:
            The actions, with the take-profit of the open action widened for the `Target` scenario.
        """
        self._scenario_ = ScenarioType(self._entries_[direction] % len(ScenarioType))
        self._entries_[direction] += 1
        self._direction_, self._volume_ = direction, actions[-1].Volume
        match self._scenario_:
            case ScenarioType.Target:
                actions[-1].TakeProfit = self._distances_(update)[1]
                self._steps_ = [self._widen_target_]
            case ScenarioType.Resize: self._steps_ = [self._increase_volume_, self._modify_volume_]
            case ScenarioType.Hedge: self._steps_ = [self._add_same_, self._add_opposite_, self._close_opposite_]
            case _: self._steps_ = []
        return actions

    def _follow_(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Runs the next scenario step on the position.

        Args:
            update: The bar update.

        Returns:
            The step's actions, or None (and the steps cleared) when the position is gone.
        """
        primary = self._primary_(update)
        if primary is None:
            self._steps_ = []
            return None
        return self._steps_.pop(0)(update, primary)

    def memory(self) -> dict:
        """
        Snapshots the scenario state a restart must recover.

        Returns:
            The base snapshot plus the entry counts, the scenario, its direction and volume and the names of the steps left.
        """
        direction = self._direction_
        return {**super().memory(), "Entries": {side.name: count for side, count in self._entries_.items()}, "Scenario": self._scenario_.name, "Direction": direction.name if direction is not None else None, "Volume": self._volume_, "Steps": [step.__name__ for step in self._steps_]}

    def recall(self, memory: dict) -> None:
        """
        Restores the scenario state from a snapshot.

        Args:
            memory: A snapshot taken by `memory`.
        """
        super().recall(memory)
        self._entries_ = {Direction[name]: count for name, count in memory["Entries"].items()}
        self._scenario_ = ScenarioType[memory["Scenario"]]
        self._direction_ = Direction[memory["Direction"]] if memory["Direction"] else None
        self._volume_ = memory["Volume"]
        self._steps_ = [getattr(self, name) for name in memory["Steps"]]

    def update_position(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Decides the positions of a closed bar: the trend signal first, else the next scenario step.

        Args:
            update: The bar update.

        Returns:
            The actions to run, or None.
        """
        actions = self._signal_position_(update)
        if actions is None and self._steps_: actions = self._follow_(update)
        return self._emit_(update, actions)

    def detected_tsl_buy_action(self, update: TickUpdateAPI) -> list:
        """
        Trails a buy position's stop-loss, unless the position's take-profit has been reached.

        Args:
            update: The tick update.

        Returns:
            The stop-loss modification, or no actions.
        """
        if self._reached_(update.Book.position(self._last_position_id_), update.Tick.Bid.Price, update.Tick.Ask.Price): return []
        return super().detected_tsl_buy_action(update)

    def detected_tsl_sell_action(self, update: TickUpdateAPI) -> list:
        """
        Trails a sell position's stop-loss, unless the position's take-profit has been reached.

        Args:
            update: The tick update.

        Returns:
            The stop-loss modification, or no actions.
        """
        if self._reached_(update.Book.position(self._last_position_id_), update.Tick.Bid.Price, update.Tick.Ask.Price): return []
        return super().detected_tsl_sell_action(update)

    def breakeven_buy_action(self, update: DecreasedBuyPositionVolumeUpdateAPI) -> list:
        """
        Moves a buy position to break-even after scaling out, only when the scale-out closed in profit.

        Args:
            update: The decreased-volume update.

        Returns:
            The stop-loss modification, or no actions.
        """
        if update.Trade.ExitPrice.Price <= update.Position.EntryPrice.Price: return []
        return super().breakeven_buy_action(update)

    def breakeven_sell_action(self, update: DecreasedSellPositionVolumeUpdateAPI) -> list:
        """
        Moves a sell position to break-even after scaling out, only when the scale-out closed in profit.

        Args:
            update: The decreased-volume update.

        Returns:
            The stop-loss modification, or no actions.
        """
        if update.Trade.ExitPrice.Price >= update.Position.EntryPrice.Price: return []
        return super().breakeven_sell_action(update)

    @staticmethod
    def undefine_tsl_buy_action(_: Any) -> list:
        """
        Clears both tick targets once a buy position is gone.

        Args:
            _: The update that ended the position, unused.

        Returns:
            The actions that remove the bid and ask targets.
        """
        return [BidAboveTargetActionAPI(Bid=None), AskBelowTargetActionAPI(Ask=None)]

    @staticmethod
    def undefine_tsl_sell_action(_: Any) -> list:
        """
        Clears both tick targets once a sell position is gone.

        Args:
            _: The update that ended the position, unused.

        Returns:
            The actions that remove the bid and ask targets.
        """
        return [BidAboveTargetActionAPI(Bid=None), AskBelowTargetActionAPI(Ask=None)]

    def open_buy_position(self, update: BarUpdateAPI, position_type: PositionType) -> list:
        """
        Opens a buy position and starts its scenario.

        Args:
            update: The bar update.
            position_type: The type of the new position.

        Returns:
            The actions of the entry.
        """
        return self._rotate_(update, super().open_buy_position(update, position_type), Direction.Buy)

    def open_sell_position(self, update: BarUpdateAPI, position_type: PositionType) -> list:
        """
        Opens a sell position and starts its scenario.

        Args:
            update: The bar update.
            position_type: The type of the new position.

        Returns:
            The actions of the entry.
        """
        return self._rotate_(update, super().open_sell_position(update, position_type), Direction.Sell)

    def close_buy_position(self, update: BarUpdateAPI) -> list:
        """
        Closes every buy position.

        Args:
            update: The bar update carrying the book.

        Returns:
            One close action per buy position.
        """
        return [CloseBuyPositionActionAPI(PositionID=position.UID) for position in update.Book.BuyPositions]

    def close_sell_position(self, update: BarUpdateAPI) -> list:
        """
        Closes every sell position.

        Args:
            update: The bar update carrying the book.

        Returns:
            One close action per sell position.
        """
        return [CloseSellPositionActionAPI(PositionID=position.UID) for position in update.Book.SellPositions]