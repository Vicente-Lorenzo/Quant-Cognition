"""The trend-following rule strategy: entries and exits from the baseline, filter and volume indicators of the NNFX method.

Main class: `TrendStrategyAPI`, which adds the indicator signal machine to the NNFX risk base.
"""
from __future__ import annotations

from typing import ClassVar, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Indicator.Indicator import IndicatorMode
from Library.Market.Price import Direction
from Library.Book import PositionType
from Library.Protocol.Update import UpdateID, BarUpdateAPI
from Library.Strategy.Rule.NNFX import NNFXStrategyAPI
from Library.Strategy.Syntax import SweepAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class TrendStrategyAPI(NNFXStrategyAPI):
    """
    Trades the signals of a baseline and up to two filters and a volume indicator, with the NNFX risk management.

    Each indicator has a mode triple in the signal parameters: how it gates a normal entry, a continuation entry and a normal exit.
    A mode is `Signal` (the indicator's crossing), `Filter` (its state) or off. A normal entry needs every gate on and opens against no open position
    on that side; a normal exit needs any gate on the opposite side; a continuation entry re-enters in the direction of the last position.
    `Defaults` holds the default parameters of the realtime and optimization runs.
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
            'PortfolioManagement': None,
            'RiskManagement': {
                'ScalingOutPercentage': [50.0],
                'ScalingOutScale': [1.0],
                'StagnationStopLoss': [0],
                'StopLossScale': [1.5],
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
                'RiskPercentage': [SweepAPI(0.5, 1.0, 1.5, 2.0)],
            },
            'PortfolioManagement': None,
            'RiskManagement': {
                'StopLossScale': [SweepAPI(1.0, 1.5, 2.0, 2.5)],
            },
            'SentimentalManagement': None,
            'SignalManagement': None,
            'TechnicalManagement': {
                'Baseline': [SweepAPI('SMA', 'EMA'), 'Auto'],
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
        Builds the entry and exit conditions from the signal modes.

        Args:
            money_management: The money parameters.
            risk_management: The risk parameters.
            signal_management: The signal parameters: the mode triple of the baseline, both filters and the volume indicator.
            technical_management: The technical indicator parameters.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters.
            market_management: The market declaration; None for the run's own security alone.
        """
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        modes = {
            "Baseline": self.SignalManagement.BaselineMode,
            "Filter1": self.SignalManagement.Filter1Mode,
            "Filter2": self.SignalManagement.Filter2Mode,
            "Volume": self.SignalManagement.VolumeMode
        }
        normal_entries_buy = []
        normal_entries_sell = []
        continuation_entries_buy = []
        continuation_entries_sell = []
        normal_exits_buy = []
        normal_exits_sell = []
        for technical_name, (normal_entry_mode, continuation_entry_mode, normal_exit_mode) in modes.items():
            if gates := self._gates_(technical_name, normal_entry_mode):
                normal_entries_buy.append(gates[0])
                normal_entries_sell.append(gates[1])
            if gates := self._gates_(technical_name, continuation_entry_mode):
                continuation_entries_buy.append(gates[0])
                continuation_entries_sell.append(gates[1])
            if gates := self._gates_(technical_name, normal_exit_mode):
                normal_exits_buy.append(gates[1])
                normal_exits_sell.append(gates[0])
        self._normal_entry_buy_ = lambda update: all(f(update) for f in normal_entries_buy) if normal_entries_buy else False
        self._normal_entry_sell_ = lambda update: all(f(update) for f in normal_entries_sell) if normal_entries_sell else False
        self._continuation_entry_buy_ = lambda update: all(f(update) for f in continuation_entries_buy) if continuation_entries_buy else False
        self._continuation_entry_sell_ = lambda update: all(f(update) for f in continuation_entries_sell) if continuation_entries_sell else False
        self._normal_exit_buy_ = lambda update: any(f(update) for f in normal_exits_buy) if normal_exits_buy else False
        self._normal_exit_sell_ = lambda update: any(f(update) for f in normal_exits_sell) if normal_exits_sell else False

    @staticmethod
    def _gates_(name: str, mode) -> Union[tuple, None]:
        """
        Builds the buy and sell gates of one indicator.

        Args:
            name: The indicator's name in the technical section.
            mode: The mode, `Filter` or `Signal`; anything else (such as False) switches the gate off.

        Returns:
            The buy and the sell condition, each taking a bar update; None when the gate is off.
        """
        match mode:
            case IndicatorMode.Filter.name: return lambda update: getattr(update.Technical, name).filter_buy(update.Market), lambda update: getattr(update.Technical, name).filter_sell(update.Market)
            case IndicatorMode.Signal.name: return lambda update: getattr(update.Technical, name).signal_buy(update.Market), lambda update: getattr(update.Technical, name).signal_sell(update.Market)
        return None

    def update_position(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Decides the positions of a closed bar and records the signal.

        Args:
            update: The bar update.

        Returns:
            The actions to run, or None.
        """
        return self._emit_(update, self._signal_position_(update))

    def _signal_position_(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Decides the action of a closed bar, in priority order: normal entries, normal exits, continuation entries.

        Args:
            update: The bar update carrying the book and indicators.

        Returns:
            The actions of the first rule that fires, or None.
        """
        # Priority: normal entries, normal exits, then continuation entries; an entry closes the opposite side itself
        if not update.Book.BuyPositions and self._normal_entry_buy_(update):
            return self.open_buy_position(update, PositionType.Normal)
        if not update.Book.SellPositions and self._normal_entry_sell_(update):
            return self.open_sell_position(update, PositionType.Normal)
        if update.Book.BuyPositions and self._normal_exit_buy_(update):
            return self.close_buy_position(update)
        if update.Book.SellPositions and self._normal_exit_sell_(update):
            return self.close_sell_position(update)
        if not update.Book.BuyPositions and self._last_position_trade_type_ == Direction.Buy and self._continuation_entry_buy_(update):
            return self.open_buy_position(update, PositionType.Continuation)
        if not update.Book.SellPositions and self._last_position_trade_type_ == Direction.Sell and self._continuation_entry_sell_(update):
            return self.open_sell_position(update, PositionType.Continuation)
        return None

    def signal_management(self) -> MachineAPI:
        """
        Builds the signal machine, which decides on every closed bar.

        Returns:
            The signal machine.
        """
        signal_engine = self.machine("Signal Management")

        initialization = signal_engine.state(name="Initialization")
        waiting_signal = signal_engine.state(name="Waiting Signal")
        termination = signal_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=waiting_signal, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        waiting_signal.on(event=UpdateID.BarClosed, action=self.update_position)
        waiting_signal.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return signal_engine