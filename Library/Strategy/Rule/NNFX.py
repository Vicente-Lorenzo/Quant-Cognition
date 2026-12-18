"""The NNFX money and risk base strategy: position sizing and the stop-loss, scaling-out and trailing-stop machine.

Main class: `NNFXStrategyAPI`. It builds the risk machine but no signal machine; `TrendStrategyAPI` and the other rule strategies add one.
"""
from __future__ import annotations

from typing import ClassVar, Any, Union, TYPE_CHECKING

from Library.Engine.Machine import MachineAPI
from Library.Market.Price import Direction
from Library.Book.Position import PositionType
from Library.Book.Sizing import SizingMode, calculate_conversion_rate, calculate_fixed_fractional_volume, calculate_normalized_volume, calculate_notional_volume
from Library.Protocol.Action import (
    Stream,
    AskBelowTargetActionAPI,
    BidAboveTargetActionAPI,
    OpenBuyPositionActionAPI,
    OpenSellPositionActionAPI,
    DecreaseBuyPositionVolumeActionAPI,
    DecreaseSellPositionVolumeActionAPI,
    ModifyBuyPositionStopLossActionAPI,
    ModifySellPositionStopLossActionAPI,
    CloseBuyPositionActionAPI,
    CloseSellPositionActionAPI
)
from Library.Protocol.Update import (
    UpdateID,
    TickUpdateAPI,
    BarUpdateAPI,
    OpenedBuyPositionUpdateAPI,
    OpenedSellPositionUpdateAPI,
    DecreasedBuyPositionVolumeUpdateAPI,
    DecreasedSellPositionVolumeUpdateAPI,
    ModifiedBuyPositionStopLossUpdateAPI,
    ModifiedSellPositionStopLossUpdateAPI
)
from Library.Strategy.Strategy import StrategyAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class NNFXStrategyAPI(StrategyAPI):
    """
    Sizes positions by volume, balance or risk and manages them after the open.

    Risk management works on the ATR of the entry bar: an optional stop-loss, a scaling out (SO) that closes part of the position and moves the stop to break-even,
    a trailing stop-loss (TSL) and a stagnation stop that closes a position held too many bars. Money management scales the size down while the equity is in drawdown.
    Subscription excludes ticks, since the tick-driven targets are armed explicitly.
    """

    Defaults: ClassVar[dict] = {}

    Subscription = Stream.All & ~Stream.Tick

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
        Reads the money and risk parameters and derives which risk features are active.

        Args:
            money_management: The money parameters (sizing mode, risk percentage, drawdown threshold and factor).
            risk_management: The risk parameters (stop-loss, scaling-out, trailing-stop and stagnation settings).
            signal_management: The signal parameters.
            technical_management: The technical indicator parameters.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters.
            market_management: The market declaration; None for the run's own security alone.
        """
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        self._stop_loss_scale_, = self.RiskManagement.StopLossScale
        self._scaling_out_scale_, = self.RiskManagement.ScalingOutScale
        self._scaling_out_percentage_, = self.RiskManagement.ScalingOutPercentage
        self._trailing_stop_loss_scale_, = self.RiskManagement.TrailingStopLossScale
        self._trailing_stop_loss_step_, = self.RiskManagement.TrailingStopLossStep
        self._stagnation_stop_loss_, = self.RiskManagement.StagnationStopLoss
        self._use_stop_loss_ = self._positive_(self._stop_loss_scale_)
        self._sizing_atr_scale_ = self._stop_loss_scale_ or 0.0
        self._use_scaling_out_ = self._positive_(self._scaling_out_scale_) and self._positive_(self._scaling_out_percentage_)
        self._use_trailing_stop_loss_ = self._positive_(self._trailing_stop_loss_scale_) and self._use_stop_loss_
        self._use_stagnation_ = self._positive_(self._stagnation_stop_loss_)
        self._managed_risk_ = self._use_stop_loss_ or self._use_scaling_out_ or self._use_trailing_stop_loss_ or self._use_stagnation_
        self._drawdown_threshold_, = self.MoneyManagement.DrawdownThreshold
        self._drawdown_factor_, = self.MoneyManagement.DrawdownFactor
        self._sizing_mode_ = SizingMode.parse(self.MoneyManagement.SizingMode[0])
        self._risk_percentage_, = self.MoneyManagement.RiskPercentage
        self._last_position_id_: Union[int, None] = None
        self._last_position_atr_: Union[float, None] = None
        self._last_position_trade_type_: Union[Direction, None] = None
        self._position_bars_held_: int = 0

    @staticmethod
    def _positive_(value: Union[float, None]) -> bool:
        """
        Tells whether a risk setting is switched on.

        Args:
            value: The setting, or None.

        Returns:
            True when the value is set and above zero.
        """
        return value is not None and value > 0.0

    def _risk_scale_(self, update: BarUpdateAPI) -> float:
        """
        Computes the factor that scales the position size while the equity is in drawdown.

        Args:
            update: The bar update carrying the book.

        Returns:
            The drawdown factor once the equity drawdown reaches the threshold (a percent); 1.0 otherwise or when the threshold is off.
        """
        if self._drawdown_threshold_ <= 0.0: return 1.0
        drawdown = update.Book.EquityDrawdown or 0.0
        return self._drawdown_factor_ if drawdown <= -self._drawdown_threshold_ / 100.0 else 1.0

    def _register_(self, update: Union[OpenedBuyPositionUpdateAPI, OpenedSellPositionUpdateAPI]) -> None:
        """
        Registers a newly opened position as the one the risk machine manages.

        Args:
            update: The opened-position update.
        """
        self._last_position_id_ = update.Position.UID
        self._position_bars_held_ = 0

    def _tsl_bid_(self, update: Union[OpenedBuyPositionUpdateAPI, ModifiedBuyPositionStopLossUpdateAPI]) -> float:
        """
        Computes the bid at which the trailing stop of a buy position activates or moves.

        Args:
            update: The update carrying the position and its current stop-loss.

        Returns:
            The stop-loss price plus the trailing scale and step in ATRs, plus one point.
        """
        return update.Position.StopLossPrice.Price + (self._trailing_stop_loss_scale_ + self._trailing_stop_loss_step_) * self._last_position_atr_ + update.Book.Security.Contract.PointSize

    def _tsl_ask_(self, update: Union[OpenedSellPositionUpdateAPI, ModifiedSellPositionStopLossUpdateAPI]) -> float:
        """
        Computes the ask at which the trailing stop of a sell position activates or moves.

        Args:
            update: The update carrying the position and its current stop-loss.

        Returns:
            The stop-loss price minus the trailing scale and step in ATRs, minus one point.
        """
        return update.Position.StopLossPrice.Price - (self._trailing_stop_loss_scale_ + self._trailing_stop_loss_step_) * self._last_position_atr_ - update.Book.Security.Contract.PointSize

    def memory(self) -> dict:
        """
        Snapshots the signal and risk state a restart must recover.

        Returns:
            The base snapshot plus the managed position, its ATR and direction and the bars it has been held.
        """
        direction = self._last_position_trade_type_
        return {**super().memory(), "LastPositionID": self._last_position_id_, "LastPositionATR": self._last_position_atr_, "LastPositionDirection": direction.name if direction is not None else None, "PositionBarsHeld": self._position_bars_held_}

    def recall(self, memory: dict) -> None:
        """
        Restores the signal and risk state from a snapshot.

        Args:
            memory: A snapshot taken by `memory`.
        """
        super().recall(memory)
        self._last_position_id_ = memory["LastPositionID"]
        self._last_position_atr_ = memory["LastPositionATR"]
        self._last_position_trade_type_ = Direction[memory["LastPositionDirection"]] if memory["LastPositionDirection"] else None
        self._position_bars_held_ = memory["PositionBarsHeld"]

    def define_so_buy_action(self, update: OpenedBuyPositionUpdateAPI) -> list:
        """
        Registers an opened buy position and arms the scaling-out target above its entry.

        Args:
            update: The opened-position update.

        Returns:
            The bid target at the entry price plus the scaling-out scale in ATRs.
        """
        self._register_(update)
        return [BidAboveTargetActionAPI(Bid=update.Position.EntryPrice.Price + self._scaling_out_scale_ * self._last_position_atr_)]

    def define_so_sell_action(self, update: OpenedSellPositionUpdateAPI) -> list:
        """
        Registers an opened sell position and arms the scaling-out target below its entry.

        Args:
            update: The opened-position update.

        Returns:
            The ask target at the entry price minus the scaling-out scale in ATRs.
        """
        self._register_(update)
        return [AskBelowTargetActionAPI(Ask=update.Position.EntryPrice.Price - self._scaling_out_scale_ * self._last_position_atr_)]

    def register_open_buy_action(self, update: OpenedBuyPositionUpdateAPI) -> list:
        """
        Registers an opened buy position without arming any target.

        Args:
            update: The opened-position update.

        Returns:
            No actions.
        """
        self._register_(update)
        return []

    def register_open_sell_action(self, update: OpenedSellPositionUpdateAPI) -> list:
        """
        Registers an opened sell position without arming any target.

        Args:
            update: The opened-position update.

        Returns:
            No actions.
        """
        self._register_(update)
        return []

    def define_tsl_open_buy_action(self, update: OpenedBuyPositionUpdateAPI) -> list:
        """
        Registers an opened buy position and arms the trailing-stop target, when scaling out is off.

        Args:
            update: The opened-position update.

        Returns:
            The bid target at which the trailing stop activates.
        """
        self._register_(update)
        return [BidAboveTargetActionAPI(Bid=self._tsl_bid_(update))]

    def define_tsl_open_sell_action(self, update: OpenedSellPositionUpdateAPI) -> list:
        """
        Registers an opened sell position and arms the trailing-stop target, when scaling out is off.

        Args:
            update: The opened-position update.

        Returns:
            The ask target at which the trailing stop activates.
        """
        self._register_(update)
        return [AskBelowTargetActionAPI(Ask=self._tsl_ask_(update))]

    def stagnation_stop_loss_action(self, update: BarUpdateAPI) -> list:
        """
        Counts a bar of the open position and closes it once it has been held for the stagnation limit.

        Args:
            update: The bar update carrying the book.

        Returns:
            The close action of the open position when the limit is reached, otherwise no actions.
        """
        self._position_bars_held_ += 1
        if self._position_bars_held_ < self._stagnation_stop_loss_: return []
        if update.Book.BuyPositions: return self.close_buy_position(update)
        if update.Book.SellPositions: return self.close_sell_position(update)
        return []

    def close_buy_partially_action(self, update: TickUpdateAPI) -> list:
        """
        Scales a buy position out when its target is hit.

        Args:
            update: The tick update carrying the book.

        Returns:
            A full close when the volume to keep (the position volume less the scaling-out percentage) does not shrink the position,
            otherwise the cleared bid target and a decrease to the volume to keep.
        """
        position = update.Book.position(self._last_position_id_)
        volume = calculate_normalized_volume(position.Volume * (1.0 - self._scaling_out_percentage_ / 100), update.Book.Security.Contract)
        if volume >= position.Volume: return [CloseBuyPositionActionAPI(PositionID=self._last_position_id_)]
        return [BidAboveTargetActionAPI(Bid=None), DecreaseBuyPositionVolumeActionAPI(PositionID=self._last_position_id_, Volume=volume)]

    def close_sell_partially_action(self, update: TickUpdateAPI) -> list:
        """
        Scales a sell position out when its target is hit.

        Args:
            update: The tick update carrying the book.

        Returns:
            A full close when the volume to keep (the position volume less the scaling-out percentage) does not shrink the position,
            otherwise the cleared ask target and a decrease to the volume to keep.
        """
        position = update.Book.position(self._last_position_id_)
        volume = calculate_normalized_volume(position.Volume * (1.0 - self._scaling_out_percentage_ / 100), update.Book.Security.Contract)
        if volume >= position.Volume: return [CloseSellPositionActionAPI(PositionID=self._last_position_id_)]
        return [AskBelowTargetActionAPI(Ask=None), DecreaseSellPositionVolumeActionAPI(PositionID=self._last_position_id_, Volume=volume)]

    def breakeven_buy_action(self, update: DecreasedBuyPositionVolumeUpdateAPI) -> list:
        """
        Moves the stop-loss of a buy position to its entry price after scaling out.

        Args:
            update: The decreased-volume update.

        Returns:
            The stop-loss modification.
        """
        return [ModifyBuyPositionStopLossActionAPI(PositionID=self._last_position_id_, StopLoss=update.Position.EntryPrice.Price)]

    def breakeven_sell_action(self, update: DecreasedSellPositionVolumeUpdateAPI) -> list:
        """
        Moves the stop-loss of a sell position to its entry price after scaling out.

        Args:
            update: The decreased-volume update.

        Returns:
            The stop-loss modification.
        """
        return [ModifySellPositionStopLossActionAPI(PositionID=self._last_position_id_, StopLoss=update.Position.EntryPrice.Price)]

    def define_tsl_buy_action(self, update: ModifiedBuyPositionStopLossUpdateAPI) -> list:
        """
        Arms the next trailing-stop target of a buy position after its stop-loss moved.

        Args:
            update: The stop-loss modification update.

        Returns:
            The bid target at which the stop moves next.
        """
        return [BidAboveTargetActionAPI(Bid=self._tsl_bid_(update))]

    def define_tsl_sell_action(self, update: ModifiedSellPositionStopLossUpdateAPI) -> list:
        """
        Arms the next trailing-stop target of a sell position after its stop-loss moved.

        Args:
            update: The stop-loss modification update.

        Returns:
            The ask target at which the stop moves next.
        """
        return [AskBelowTargetActionAPI(Ask=self._tsl_ask_(update))]

    def detected_tsl_buy_action(self, update: TickUpdateAPI) -> list:
        """
        Trails the stop-loss of a buy position when its target is hit.

        Args:
            update: The tick update.

        Returns:
            The stop-loss modification to the bid less the trailing scale in ATRs.
        """
        return [ModifyBuyPositionStopLossActionAPI(PositionID=self._last_position_id_, StopLoss=update.Tick.Bid.Price - self._trailing_stop_loss_scale_ * self._last_position_atr_)]

    def detected_tsl_sell_action(self, update: TickUpdateAPI) -> list:
        """
        Trails the stop-loss of a sell position when its target is hit.

        Args:
            update: The tick update.

        Returns:
            The stop-loss modification to the ask plus the trailing scale in ATRs.
        """
        return [ModifySellPositionStopLossActionAPI(PositionID=self._last_position_id_, StopLoss=update.Tick.Ask.Price + self._trailing_stop_loss_scale_ * self._last_position_atr_)]

    @staticmethod
    def undefine_tsl_buy_action(_: Any) -> list:
        """
        Clears the bid target once a buy position is gone.

        Args:
            _: The update that ended the position, unused.

        Returns:
            The action that removes the target.
        """
        return [BidAboveTargetActionAPI(Bid=None)]

    @staticmethod
    def undefine_tsl_sell_action(_: Any) -> list:
        """
        Clears the ask target once a sell position is gone.

        Args:
            _: The update that ended the position, unused.

        Returns:
            The action that removes the target.
        """
        return [AskBelowTargetActionAPI(Ask=None)]

    def risk_management(self) -> MachineAPI:
        """
        Builds the risk machine.

        The machine waits for a position, then walks `Waiting SO` (the scaling-out target is armed), `Waiting TSL` (the stop sits at break-even
        and the trailing target is armed) and `Waiting Close` (the trailing stop is active) and returns to `No Position` on any close.
        Only the states of the features that are on exist; with no risk feature on, the machine only registers the opened positions.

        Returns:
            The risk machine.
        """
        # With no risk feature on, the machine only registers the opened position, which the close actions still need
        if not self._managed_risk_:
            unmanaged = self.machine("Risk Management")
            idle_initialization = unmanaged.state(name="Initialization")
            idle_waiting = unmanaged.state(name="No Position")
            idle_termination = unmanaged.state(name="Termination", end=True)
            idle_initialization.on(event=UpdateID.Execution, to=idle_waiting, reason="Initialized")
            idle_initialization.on(event=UpdateID.Shutdown, to=idle_termination, reason="Abruptly Terminated")
            idle_waiting.on(event=UpdateID.OpenedBuyPosition, action=self.register_open_buy_action, reason="Opened Buy Position")
            idle_waiting.on(event=UpdateID.OpenedSellPosition, action=self.register_open_sell_action, reason="Opened Sell Position")
            idle_waiting.on(event=UpdateID.Shutdown, to=idle_termination, reason="Safely Terminated")
            return unmanaged
        risk_engine = self.machine("Risk Management")

        initialization = risk_engine.state(name="Initialization")
        waiting_open = risk_engine.state(name="No Position")
        waiting_so = risk_engine.state(name="Waiting SO") if self._use_scaling_out_ else None
        waiting_tsl = risk_engine.state(name="Waiting TSL") if self._use_trailing_stop_loss_ else None
        waiting_close = risk_engine.state(name="Waiting Close")
        termination = risk_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=waiting_open, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        # An opened position enters the first state its features need
        if self._use_scaling_out_:
            waiting_open.on(event=UpdateID.OpenedBuyPosition, action=self.define_so_buy_action, to=waiting_so, reason="Opened Buy Position")
            waiting_open.on(event=UpdateID.OpenedSellPosition, action=self.define_so_sell_action, to=waiting_so, reason="Opened Sell Position")
        elif self._use_trailing_stop_loss_:
            waiting_open.on(event=UpdateID.OpenedBuyPosition, action=self.define_tsl_open_buy_action, to=waiting_tsl, reason="Opened Buy Position")
            waiting_open.on(event=UpdateID.OpenedSellPosition, action=self.define_tsl_open_sell_action, to=waiting_tsl, reason="Opened Sell Position")
        else:
            waiting_open.on(event=UpdateID.OpenedBuyPosition, action=self.register_open_buy_action, to=waiting_close, reason="Opened Buy Position")
            waiting_open.on(event=UpdateID.OpenedSellPosition, action=self.register_open_sell_action, to=waiting_close, reason="Opened Sell Position")
        waiting_open.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        if self._use_scaling_out_:
            waiting_so.on(event=UpdateID.ClosedBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Closed Buy Position")
            waiting_so.on(event=UpdateID.StopLossBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Stop-Loss Hit on Buy Position")
            waiting_so.on(event=UpdateID.TakeProfitBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Take-Profit Hit on Buy Position")
            waiting_so.on(event=UpdateID.MarginCallBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Margin Call on Buy Position")
            waiting_so.on(event=UpdateID.ClosedSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Closed Sell Position")
            waiting_so.on(event=UpdateID.StopLossSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Stop-Loss Hit on Sell Position")
            waiting_so.on(event=UpdateID.TakeProfitSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Take-Profit Hit on Sell Position")
            waiting_so.on(event=UpdateID.MarginCallSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Margin Call on Sell Position")
            waiting_so.on(event=UpdateID.BidAboveTarget, action=self.close_buy_partially_action, reason="Hit SO Activation for Buy Position")
            waiting_so.on(event=UpdateID.AskBelowTarget, action=self.close_sell_partially_action, reason="Hit SO Activation for Sell Position")
            waiting_so.on(event=UpdateID.DecreasedBuyPositionVolume, action=self.breakeven_buy_action, reason="Closed Partially Buy Position")
            waiting_so.on(event=UpdateID.DecreasedSellPositionVolume, action=self.breakeven_sell_action, reason="Closed Partially Sell Position")
            # Without a trailing stop, the break-even move is the last stop change, so the position only waits for its close
            if self._use_trailing_stop_loss_:
                waiting_so.on(event=UpdateID.ModifiedBuyPositionStopLoss, action=self.define_tsl_buy_action, to=waiting_tsl, reason="Moved Buy Position to Break-Even")
                waiting_so.on(event=UpdateID.ModifiedSellPositionStopLoss, action=self.define_tsl_sell_action, to=waiting_tsl, reason="Moved Sell Position to Break-Even")
            else:
                waiting_so.on(event=UpdateID.ModifiedBuyPositionStopLoss, to=waiting_close, reason="Moved Buy Position to Break-Even")
                waiting_so.on(event=UpdateID.ModifiedSellPositionStopLoss, to=waiting_close, reason="Moved Sell Position to Break-Even")
            waiting_so.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        if self._use_trailing_stop_loss_:
            waiting_tsl.on(event=UpdateID.ClosedBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Closed Buy Position")
            waiting_tsl.on(event=UpdateID.StopLossBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Stop-Loss Hit on Buy Position")
            waiting_tsl.on(event=UpdateID.TakeProfitBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Take-Profit Hit on Buy Position")
            waiting_tsl.on(event=UpdateID.MarginCallBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Margin Call on Buy Position")
            waiting_tsl.on(event=UpdateID.ClosedSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Closed Sell Position")
            waiting_tsl.on(event=UpdateID.StopLossSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Stop-Loss Hit on Sell Position")
            waiting_tsl.on(event=UpdateID.TakeProfitSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Take-Profit Hit on Sell Position")
            waiting_tsl.on(event=UpdateID.MarginCallSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Margin Call on Sell Position")
            waiting_tsl.on(event=UpdateID.BidAboveTarget, action=self.detected_tsl_buy_action, reason="Hit TSL Activation for Buy Position")
            waiting_tsl.on(event=UpdateID.AskBelowTarget, action=self.detected_tsl_sell_action, reason="Hit TSL Activation for Sell Position")
            waiting_tsl.on(event=UpdateID.ModifiedBuyPositionStopLoss, action=self.define_tsl_buy_action, to=waiting_close, reason="Activated TSL for Buy Position")
            waiting_tsl.on(event=UpdateID.ModifiedSellPositionStopLoss, action=self.define_tsl_sell_action, to=waiting_close, reason="Activated TSL for Sell Position")
            waiting_tsl.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        waiting_close.on(event=UpdateID.ClosedBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Closed Buy Position")
        waiting_close.on(event=UpdateID.StopLossBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Stop-Loss Hit on Buy Position")
        waiting_close.on(event=UpdateID.TakeProfitBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Take-Profit Hit on Buy Position")
        waiting_close.on(event=UpdateID.MarginCallBuyPosition, action=self.undefine_tsl_buy_action, to=waiting_open, reason="Margin Call on Buy Position")
        waiting_close.on(event=UpdateID.ClosedSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Closed Sell Position")
        waiting_close.on(event=UpdateID.StopLossSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Stop-Loss Hit on Sell Position")
        waiting_close.on(event=UpdateID.TakeProfitSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Take-Profit Hit on Sell Position")
        waiting_close.on(event=UpdateID.MarginCallSellPosition, action=self.undefine_tsl_sell_action, to=waiting_open, reason="Margin Call on Sell Position")
        waiting_close.on(event=UpdateID.BidAboveTarget, action=self.detected_tsl_buy_action, reason="Hit TSL Update for Buy Position")
        waiting_close.on(event=UpdateID.AskBelowTarget, action=self.detected_tsl_sell_action, reason="Hit TSL Update for Sell Position")
        waiting_close.on(event=UpdateID.ModifiedBuyPositionStopLoss, action=self.define_tsl_buy_action, reason="Updated TSL for Buy Position")
        waiting_close.on(event=UpdateID.ModifiedSellPositionStopLoss, action=self.define_tsl_sell_action, reason="Updated TSL for Sell Position")
        waiting_close.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        # The stagnation stop counts bars in the first state an opened position waits in
        if self._use_stagnation_:
            first = waiting_so if self._use_scaling_out_ else waiting_tsl if self._use_trailing_stop_loss_ else waiting_close
            first.on(event=UpdateID.BarClosed, action=self.stagnation_stop_loss_action)

        return risk_engine

    def calculate_position(self, update: BarUpdateAPI) -> tuple:
        """
        Sizes the next position.

        Args:
            update: The bar update carrying the book, the ATR indicator and the closing prices.

        Returns:
            The volume (by the sizing mode, scaled down in drawdown) and the stop-loss in pips (0.0 when the stop-loss is off).
        """
        self._last_position_atr_ = update.Technical.ATR.Result.last()
        pip_size = update.Book.Security.Contract.PipSize
        sl_pips = self._stop_loss_scale_ * self._last_position_atr_ / pip_size if self._use_stop_loss_ else 0.0
        # Risk sizing needs a stop distance even when the stop-loss is off, so it reads the sizing scale instead
        sizing_pips = self._sizing_atr_scale_ * self._last_position_atr_ / pip_size
        size = self._risk_percentage_ * self._risk_scale_(update)
        contract = update.Book.Security.Contract
        tick = update.Bar.ClosePoint.BidTick
        if self._sizing_mode_ == SizingMode.Volume:
            volume = calculate_normalized_volume(size, contract)
        elif self._sizing_mode_ == SizingMode.Balance:
            volume = calculate_notional_volume(size, update.Book.Account, contract, calculate_conversion_rate(tick.BidBaseConversion))
        else:
            volume = calculate_fixed_fractional_volume(size, sizing_pips, update.Book.Account, contract, calculate_conversion_rate(tick.BidQuoteConversion))
        return volume, sl_pips

    def open_buy_position(self, update: BarUpdateAPI, position_type: PositionType) -> list:
        """
        Opens a buy position, closing any sell position first.

        Args:
            update: The bar update.
            position_type: The type of the new position.

        Returns:
            The close action of the open sell position, if any, then the open action.
        """
        self._last_position_trade_type_ = Direction.Buy
        volume, sl_pips = self.calculate_position(update)
        return self.close_sell_position(update) + [OpenBuyPositionActionAPI(PositionType=position_type, Volume=volume, StopLoss=sl_pips if self._use_stop_loss_ else None, TakeProfit=None)]

    def open_sell_position(self, update: BarUpdateAPI, position_type: PositionType) -> list:
        """
        Opens a sell position, closing any buy position first.

        Args:
            update: The bar update.
            position_type: The type of the new position.

        Returns:
            The close action of the open buy position, if any, then the open action.
        """
        self._last_position_trade_type_ = Direction.Sell
        volume, sl_pips = self.calculate_position(update)
        return self.close_buy_position(update) + [OpenSellPositionActionAPI(PositionType=position_type, Volume=volume, StopLoss=sl_pips if self._use_stop_loss_ else None, TakeProfit=None)]

    def close_buy_position(self, update: BarUpdateAPI) -> list:
        """
        Closes the buy position.

        Args:
            update: The bar update carrying the book.

        Returns:
            The close action when a buy position is open, otherwise no actions.
        """
        return [CloseBuyPositionActionAPI(PositionID=self._last_position_id_)] if update.Book.BuyPositions else []

    def close_sell_position(self, update: BarUpdateAPI) -> list:
        """
        Closes the sell position.

        Args:
            update: The bar update carrying the book.

        Returns:
            The close action when a sell position is open, otherwise no actions.
        """
        return [CloseSellPositionActionAPI(PositionID=self._last_position_id_)] if update.Book.SellPositions else []

    def signal_management(self) -> None:
        """
        Returns the signal machine.

        Returns:
            None: the base has no signal; the subclasses build theirs.
        """
        return None