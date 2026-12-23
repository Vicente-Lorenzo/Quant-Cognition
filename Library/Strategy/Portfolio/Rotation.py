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
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI

if TYPE_CHECKING:
    from Library.Engine import MachineAPI
    from Library.Protocol.Update import BarUpdateAPI, ProposalsUpdateAPI
    from Library.System.Mandate import MandateAPI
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
        self._latest_: Union[int, None] = None
        self._before_: Union[int, None] = None
        self._waiting_: bool = False
        self._closing_: set = set()
        self._log_: LoggingAPI = LoggingAPI("Portfolio Management")

    @property
    def Window(self) -> int:
        """The bars the momentum is measured over."""
        return self.Lookback + 1

    def memory(self) -> dict:
        """
        Snapshots where the rotation stands.

        Returns:
            The base snapshot plus the last two bar counts, whether a rotation is awaited and the positions the last one closes.
        """
        return {**super().memory(), "Latest": self._latest_, "Before": self._before_, "Waiting": self._waiting_, "Closing": sorted(self._closing_)}

    def recall(self, memory: dict) -> None:
        """
        Restores where the rotation stood.

        Args:
            memory: A snapshot taken by `memory`.
        """
        super().recall(memory)
        self._latest_, self._before_, self._waiting_, self._closing_ = memory["Latest"], memory["Before"], memory["Waiting"], set(memory["Closing"])

    def _momentum_(self) -> dict:
        """
        Measures the momentum of every mandate's market.

        Returns:
            The close-to-close return over `Lookback` bars by mandate, leaving out the markets without enough history.
        """
        momentum = {}
        for mandate in self.Mandates:
            closes = mandate.Market.ClosePoints.Price.tail(self.Lookback + 1)
            if closes.len() > self.Lookback and closes[0]: momentum[mandate.Name] = closes[-1] / closes[0] - 1.0
        return momentum

    @staticmethod
    def _place_(mandate: MandateAPI) -> Union[int, None]:
        """
        Counts the bars from the epoch to a mandate's last closed one.

        Args:
            mandate: The mandate.

        Returns:
            The count, in bars of its timeframe, or None before its first bar.
        """
        bar = mandate.Market.Bar
        return None if bar is None else int((bar.Timestamp.DateTime - datetime(1970, 1, 1)).total_seconds() // (bar.Timeframe.Minutes * 60.0))

    def _due_(self) -> bool:
        """
        Tells whether the bar that has just closed completes the one a rotation is due on.

        A rotation is due on every bar whose count is a multiple of `Period`, once every mandate has closed it. One that already let the bar before
        it pass is not waited for, and a later bar of any mandate ends the wait.
        """
        closes = [self._place_(mandate) for mandate in self.Mandates]
        latest = max((close for close in closes if close is not None), default=None)
        if latest is None: return False
        late = latest != self._latest_ and self._waiting_
        if latest != self._latest_: self._before_, self._latest_, self._waiting_ = self._latest_, latest, latest % self.Period == 0
        awaited = any(close is None or (close < latest and (self._before_ is None or close >= self._before_)) for close in closes)
        due, self._waiting_ = late or (self._waiting_ and not awaited), self._waiting_ and awaited
        return due

    def _rotate_(self, update: BarUpdateAPI) -> list:
        """
        Rotates when a rotation is due.

        Longs are the top securities with positive momentum, shorts the bottom ones with negative momentum.

        Args:
            update: The bar that closed.

        Returns:
            Actions that close every position that is not on its target side and open one on each target without a position.
        """
        if not self._due_(): return []
        momentum = self._momentum_()
        ranked = sorted(momentum, key=lambda mandate: -momentum[mandate])
        longs = {mandate for mandate in ranked[:self.Top] if momentum[mandate] > 0.0}
        shorts = {mandate for mandate in ranked[::-1][:self.Top] if momentum[mandate] < 0.0} - longs
        actions = []
        for each in self.Mandates:
            mandate, book, security = each.Name, each.Book, each.Ticker
            target = Direction.Buy if mandate in longs else Direction.Sell if mandate in shorts else None
            actions += [CloseBuyPositionActionAPI(PositionID=position.UID, Mandate=mandate, Security=security) for position in book.BuyPositions if target is not Direction.Buy]
            actions += [CloseSellPositionActionAPI(PositionID=position.UID, Mandate=mandate, Security=security) for position in book.SellPositions if target is not Direction.Sell]
            if target is Direction.Buy and not book.BuyPositions: actions.append(OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=self.Volume, StopLoss=None, TakeProfit=None, Mandate=mandate, Security=security))
            if target is Direction.Sell and not book.SellPositions: actions.append(OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=self.Volume, StopLoss=None, TakeProfit=None, Mandate=mandate, Security=security))
        self._closing_ = {action.PositionID for action in actions if action.ActionID in (ActionID.CloseBuyPosition, ActionID.CloseSellPosition)}
        if actions: self._log_.info(lambda: f"Portfolio Operation: Rotated (Long {' · '.join(sorted(longs)) or 'None'} · Short {' · '.join(sorted(shorts)) or 'None'})")
        return actions

    def review(self, update: ProposalsUpdateAPI) -> list:
        """
        Lets the mandates manage what is held and refuses what would grow it.

        Args:
            update: The proposals update.

        Returns:
            The actions that do not grow exposure or touch a position the last rotation closes.
        """
        for proposal in update.Proposals:
            if self._grows_(update, proposal): proposal.Reason = "Held by Rotation"
            elif getattr(proposal.Action, "PositionID", None) in self._closing_: proposal.Reason = "Closed by Rotation"
        return [proposal.Action for proposal in update.Proposals if proposal.Reason is None]

    def portfolio_management(self) -> MachineAPI:
        """
        Builds the machine that rotates as bars close and reviews the proposals.

        Returns:
            The portfolio machine.

        Raises:
            ValueError: If the mandates trade on several timeframes, whose bars they would not close together, or on tick or Renko bars, which last no fixed time,
                or if the portfolio has markets of its own, since it would then not hear theirs.
        """
        if self.MarketManagement: raise ValueError("Portfolio Rotation: Refused · Follows the bars of its mandates and reads no market of its own")
        # A mandate's first market is the one it trades
        timeframes = {timeframe.UID: timeframe for timeframe in (next(iter(mandate.Timeframes.values())) for mandate in self.Mandates)}
        if len(timeframes) > 1 or any(timeframe.Minutes is None for timeframe in timeframes.values()): raise ValueError(f"Portfolio Rotation: Refused · Counts its period on one timeframe of fixed time, not on {' · '.join(timeframes)}")
        return self._reviewer_(self._rotate_)

__all__ = ["RotationAPI"]