from __future__ import annotations

from typing import ClassVar, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Market.Price import Direction
from Library.Protocol.Update import UpdateID, BarUpdateAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI
from Library.Strategy.Syntax import SweepAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class ContextStrategyAPI(TrendStrategyAPI):

    Defaults: ClassVar[dict] = {
        "Realtime": {
            'FundamentalManagement': None,
            'MarketManagement': {
                'Signal': 'H1',
                'Daily': 'D1',
                'Minute': 'M1',
            },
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
                'Signal': {
                    'ATR': ['ATR', 14],
                    'Baseline': ['SMA', 20],
                    'Filter1': ['TT'],
                    'Filter2': ['TT'],
                    'Volume': ['TT'],
                },
                'Daily': {
                    'Trend': ['SMA', 20],
                },
            },
        },
        "Optimization": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': {
                'RiskPercentage': [SweepAPI(0.5, 1.0)],
            },
            'PortfolioManagement': None,
            'RiskManagement': None,
            'SentimentalManagement': None,
            'SignalManagement': None,
            'TechnicalManagement': {
                'Daily': {
                    'Trend': ['SMA', SweepAPI(10, 20)],
                },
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
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        normal_buy, normal_sell = self._normal_entry_buy_, self._normal_entry_sell_
        continuation_buy, continuation_sell = self._continuation_entry_buy_, self._continuation_entry_sell_
        self._normal_entry_buy_ = lambda update: normal_buy(update) and self._agrees_(update, Direction.Buy)
        self._normal_entry_sell_ = lambda update: normal_sell(update) and self._agrees_(update, Direction.Sell)
        self._continuation_entry_buy_ = lambda update: continuation_buy(update) and self._agrees_(update, Direction.Buy)
        self._continuation_entry_sell_ = lambda update: continuation_sell(update) and self._agrees_(update, Direction.Sell)

    @staticmethod
    def _agrees_(update: BarUpdateAPI, direction: Direction) -> bool:
        minute = update.Market.Minute.Bar
        if minute is None: return False
        trend = update.Technical.Daily.Trend
        rising = minute.ClosePoint.Bid.Price > minute.OpenPoint.Bid.Price
        falling = minute.ClosePoint.Bid.Price < minute.OpenPoint.Bid.Price
        return trend.filter_buy() and rising if direction is Direction.Buy else trend.filter_sell() and falling

    def signal_management(self) -> MachineAPI:
        signal_engine = self.machine("Signal Management")

        initialization = signal_engine.state(name="Initialization")
        waiting_signal = signal_engine.state(name="Waiting Signal")
        termination = signal_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=waiting_signal, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        waiting_signal.on(market="Signal", event=UpdateID.BarClosed, action=self.update_position)
        waiting_signal.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return signal_engine