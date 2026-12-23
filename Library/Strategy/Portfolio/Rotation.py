"""The rotation portfolio: holds the strongest momentum securities long and the weakest short.

Main class: `RotationAPI`.
"""
from __future__ import annotations

from datetime import datetime
from typing import Union, TYPE_CHECKING

from Library.Book.Position import PositionType
from Library.Logging import LoggingAPI
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID, CloseBuyPositionActionAPI, CloseSellPositionActionAPI, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI

if TYPE_CHECKING:
    from Library.Engine import MachineAPI
    from Library.Protocol.Update import ProposalsUpdateAPI
    from Library.Utility.Parameter import Parameter

class RotationAPI(PortfolioAPI):
    """
    A portfolio that periodically ranks the securities by momentum and rotates into the top and bottom of the ranking.

    Proposals that would grow exposure are dropped; the rotation opens and closes positions itself.
    """

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        """
        Reads the rotation settings.

        Args:
            portfolio_management: The portfolio parameters: `Lookback` bars of momentum (20), `Top` securities per side (1),
                `Period` in bars between rotations (1) and the `Volume` of each position (10000.0).
        """
        super().__init__(portfolio_management)
        self.Lookback: int = int(self._setting_("Lookback", 20))
        self.Top: int = int(self._setting_("Top", 1))
        self.Period: int = int(self._setting_("Period", 1))
        self.Volume: float = float(self._setting_("Volume", 10000.0))
        self._log_: LoggingAPI = LoggingAPI("Portfolio Management")

    def _momentum_(self, update: ProposalsUpdateAPI) -> dict:
        """
        Measures the momentum of every market.

        Args:
            update: The proposals update carrying the markets.

        Returns:
            The close-to-close return over `Lookback` bars by mandate, leaving out the markets without enough history.
        """
        momentum = {}
        for mandate, market in update.Markets.items():
            closes = market.ClosePoints.Price.tail(self.Lookback + 1)
            if closes.len() > self.Lookback and closes[0]: momentum[mandate] = closes[-1] / closes[0] - 1.0
        return momentum

    def _due_(self, update: ProposalsUpdateAPI) -> bool:
        """
        Tells whether the current bar starts a rotation period.

        Args:
            update: The proposals update carrying the markets.

        Returns:
            True when the bar's index since the epoch, in bars of its timeframe, is a multiple of `Period`.
        """
        bar = next((market.Bar for market in update.Markets.values() if market.Bar is not None), None)
        return bar is not None and int((bar.Timestamp.DateTime - datetime(1970, 1, 1)).total_seconds() // (bar.Timeframe.Minutes * 60.0)) % self.Period == 0

    def _rotate_(self, update: ProposalsUpdateAPI) -> list:
        """
        Plans the rotation.

        Longs are the top securities with positive momentum, shorts the bottom ones with negative momentum.

        Args:
            update: The proposals update carrying the markets and books.

        Returns:
            Actions that close every position that is not on its target side and open one on each target without a position.
        """
        momentum = self._momentum_(update)
        ranked = sorted(momentum, key=lambda mandate: -momentum[mandate])
        longs = {mandate for mandate in ranked[:self.Top] if momentum[mandate] > 0.0}
        shorts = {mandate for mandate in ranked[::-1][:self.Top] if momentum[mandate] < 0.0} - longs
        actions = []
        for mandate, book in update.Books.items():
            security = update.Securities[mandate].Ticker.UID
            target = Direction.Buy if mandate in longs else Direction.Sell if mandate in shorts else None
            actions += [CloseBuyPositionActionAPI(PositionID=position.UID, Mandate=mandate, Security=security) for position in book.BuyPositions if target is not Direction.Buy]
            actions += [CloseSellPositionActionAPI(PositionID=position.UID, Mandate=mandate, Security=security) for position in book.SellPositions if target is not Direction.Sell]
            if target is Direction.Buy and not book.BuyPositions: actions.append(OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=self.Volume, StopLoss=None, TakeProfit=None, Mandate=mandate, Security=security))
            if target is Direction.Sell and not book.SellPositions: actions.append(OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=self.Volume, StopLoss=None, TakeProfit=None, Mandate=mandate, Security=security))
        if actions: self._log_.info(lambda: f"Portfolio Operation: Rotated (Long {' · '.join(sorted(longs)) or 'None'} · Short {' · '.join(sorted(shorts)) or 'None'})")
        return actions

    def review(self, update: ProposalsUpdateAPI) -> list:
        """
        Reviews the proposals, rotating on a due bar close.

        Args:
            update: The proposals update.

        Returns:
            The proposals' actions that do not grow exposure or touch a position the rotation closes, followed by the rotation's actions.
        """
        rotation = self._rotate_(update) if update.Event is UpdateID.BarClosed and self._due_(update) else []
        # A rotation close supersedes any proposal on the same position
        closed = {action.PositionID for action in rotation if action.ActionID in (ActionID.CloseBuyPosition, ActionID.CloseSellPosition)}
        return [proposal.Action for proposal in update.Proposals if not self._grows_(update, proposal) and getattr(proposal.Action, "PositionID", None) not in closed] + rotation

    def portfolio_management(self) -> MachineAPI:
        """
        Builds the machine that reviews the proposals.

        Returns:
            The portfolio machine.

        Raises:
            ValueError: If the mandates trade on several timeframes, whose bars they would not close together, or on tick or Renko bars, which last no fixed time.
        """
        # A mandate's first market is the one it trades
        timeframes = {timeframe.UID: timeframe for timeframe in (next(iter(mandate.Timeframes.values())) for mandate in self.Mandates)}
        if len(timeframes) > 1 or any(timeframe.Minutes is None for timeframe in timeframes.values()): raise ValueError(f"Portfolio Rotation: Refused · Counts its period on one timeframe of fixed time, not on {' · '.join(timeframes)}")
        return self._reviewer_()

__all__ = ["RotationAPI"]