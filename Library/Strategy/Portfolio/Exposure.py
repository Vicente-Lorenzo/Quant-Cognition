"""The exposure portfolio: approves proposals within caps on positions, currency risk and margin usage.

Main classes: `Ranking` (the order proposals compete in) and `ExposureAPI`.
"""
from __future__ import annotations

from typing import Union, TYPE_CHECKING

from Library.Logging import LoggingAPI
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Math import EPSILON

if TYPE_CHECKING:
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Engine import MachineAPI
    from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI
    from Library.Utility.Parameter import Parameter

class Ranking(EnumerationAPI):
    """
    The order in which competing proposals are checked against the limits.

    `Mandate` follows the mandate order, `Signal` the strongest signal first and `Risk` the smallest risk first.
    """

    Mandate = 0
    Signal = 1
    Risk = 2

class ExposureAPI(PortfolioAPI):
    """
    A portfolio that rejects the proposals that would breach a limit.

    Each limit is optional: `MaxPositions` caps the open positions and orders, `MaxCurrencyRisk` the risk per currency side
    (percent of balance) and `MaxMarginUsage` the margin used (percent of equity). `Ranking` orders the proposals competing for the room.
    """

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        """
        Reads the limits.

        Args:
            portfolio_management: The portfolio parameters: `MaxPositions`, `MaxCurrencyRisk`, `MaxMarginUsage` and `Ranking`.
        """
        super().__init__(portfolio_management)
        self.MaxPositions: Union[int, None] = self._setting_("MaxPositions", None)
        self.MaxCurrencyRisk: Union[float, None] = self._setting_("MaxCurrencyRisk", None)
        self.MaxMarginUsage: Union[float, None] = self._setting_("MaxMarginUsage", None)
        self.Ranking: Ranking = Ranking.parse(self._setting_("Ranking", Ranking.Mandate.name))
        self._log_: LoggingAPI = LoggingAPI("Portfolio Management")

    def _risk_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> float:
        """
        Computes the risk of an opening proposal.

        Args:
            update: The proposals update.
            proposal: The opening proposal.

        Returns:
            The loss at the stop-loss (in pips for a position) or, when none is set, the margin.
        """
        action, view = proposal.Action, update.Portfolio
        if action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition):
            # A market order gives its stop as a distance from the price it will have, so only the distance counts
            distance = action.StopLoss * update.Securities[proposal.Mandate].Contract.PipSize if action.StopLoss else None
            return view.risk(proposal.Mandate, Direction.Buy, distance, 0.0, action.Volume)
        entry = action.LimitPrice if action.ActionID in (ActionID.OpenBuyLimitOrder, ActionID.OpenSellLimitOrder) else action.StopPrice
        return view.risk(proposal.Mandate, action.Direction, entry, action.StopLoss, action.Volume)

    def _change_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI, item: Union[PositionAPI, OrderAPI]) -> tuple[float, float]:
        """
        Computes the change a modification makes to the risk and the margin.

        Args:
            update: The proposals update.
            proposal: The volume or stop-loss proposal.
            item: The position or order it modifies.

        Returns:
            The risk and the margin added (negative when reduced).
        """
        action, mandate, view = proposal.Action, proposal.Mandate, update.Portfolio
        entry, stop = view.levels(item)
        volume = action.Volume if action.ActionID.name.endswith("Volume") else item.Volume
        level = action.StopLoss if action.ActionID.name.endswith("StopLoss") else stop
        risk = view.risk(mandate, item.Direction, entry, level, volume) - view.risk(mandate, item.Direction, entry, stop, item.Volume)
        return risk, view.margin(mandate, volume) - view.margin(mandate, item.Volume)

    def _cost_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[tuple[float, float, int], None]:
        """
        Computes what a proposal costs the limits.

        Args:
            update: The proposals update.
            proposal: The proposal.

        Returns:
            The `(risk, margin, added positions)` of an opening proposal or of a modification that adds risk or margin;
            None for a proposal that needs no review.
        """
        if self._opening_(proposal.Action): return self._risk_(update, proposal), update.Portfolio.margin(proposal.Mandate, proposal.Action.Volume), 1
        item = self._target_(update, proposal)
        if item is None: return None
        risk, margin = self._change_(update, proposal, item)
        # What cannot be measured for want of a rate is not a number, and is reviewed like what adds
        return None if risk <= EPSILON and margin <= EPSILON else (risk, margin, 0)

    def _rank_(self, costs: list) -> list:
        """
        Orders the proposals that compete for the limits; ties keep the order they came in, which is the run's order of mandates.

        Args:
            costs: The `(proposal, (risk, margin, added))` pairs.

        Returns:
            The pairs ordered by `Ranking`.
        """
        match self.Ranking:
            case Ranking.Signal: return sorted(costs, key=lambda each: -abs(each[0].Signal or 0.0))
            case Ranking.Risk: return sorted(costs, key=lambda each: each[1][0])
        return costs

    def _breach_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI, count: int, adds: int, risks: dict, margin: float, risk: float) -> Union[str, None]:
        """
        Finds the limit a proposal would breach.

        Args:
            update: The proposals update.
            proposal: The proposal.
            count: The positions and orders held, including those already approved.
            adds: The positions and orders the proposal adds.
            risks: The risk held per currency side.
            margin: The margin used if the proposal is approved.
            risk: The risk the proposal adds.

        Returns:
            A description of the first limit breached, or None when the proposal fits.
        """
        equity = update.Book.Equity
        if self.MaxPositions is not None and adds and count + adds > self.MaxPositions: return f"MaxPositions {self.MaxPositions}"
        if equity <= 0.0: return "No Equity"
        if self.MaxCurrencyRisk is not None:
            for side in update.Portfolio.sides(proposal.Mandate, proposal.Action.Direction):
                if not risks.get(side, 0.0) + risk <= self.MaxCurrencyRisk / 100.0 * (update.Account.Balance or 0.0): return f"MaxCurrencyRisk {self.MaxCurrencyRisk:g}% on {'Long' if side[1] is Direction.Buy else 'Short'} {side[0]}"
        if self.MaxMarginUsage is not None and not margin / equity * 100.0 <= self.MaxMarginUsage: return f"MaxMarginUsage {self.MaxMarginUsage:g}%"
        return None

    def review(self, update: ProposalsUpdateAPI) -> list:
        """
        Reviews the proposals against the limits.

        Proposals that need no review pass at once and the closes among them free their room; the rest are approved in rank order
        while each one fits, and every rejection is logged.

        Args:
            update: The proposals update.

        Returns:
            The approved actions.
        """
        costs = [(proposal, self._cost_(update, proposal)) for proposal in update.Proposals]
        passing = [proposal for proposal, cost in costs if cost is None]
        # Closes that pass free their position or order, so the held set below leaves out what is about to close
        positions = {proposal.Action.PositionID for proposal in passing if proposal.Action.ActionID in (ActionID.CloseBuyPosition, ActionID.CloseSellPosition)}
        orders = {proposal.Action.OrderID for proposal in passing if proposal.Action.ActionID.name.startswith("Close") and proposal.Action.ActionID.name.endswith("Order")}
        held = [(mandate, item) for mandate, book in update.Books.items() for item in (*book.BuyPositions, *book.SellPositions) if item.UID not in positions]
        held += [(mandate, item) for mandate, book in update.Books.items() for item in (*book.BuyOrders, *book.SellOrders) if item.UID not in orders]
        risks, view = {}, update.Portfolio
        for mandate, item in held:
            for side in view.sides(mandate, item.Direction): risks[side] = risks.get(side, 0.0) + view.risk(mandate, item.Direction, *view.levels(item), item.Volume)
        count, margin, approved = len(held), update.Account.MarginUsed or 0.0, [proposal.Action for proposal in passing]
        for proposal, (risk, needed, adds) in self._rank_([(proposal, cost) for proposal, cost in costs if cost is not None]):
            reason = self._breach_(update, proposal, count, adds, risks, margin + needed, risk)
            if reason is not None:
                proposal.Reason = reason
                self._log_.info(lambda proposal=proposal, reason=reason: f"Portfolio Operation: Rejected ({proposal.Action.ActionID.name} · {proposal.Mandate} · {reason})")
                continue
            approved.append(proposal.Action)
            count, margin = count + adds, margin + needed
            for side in view.sides(proposal.Mandate, proposal.Action.Direction): risks[side] = risks.get(side, 0.0) + risk
        return approved

    def portfolio_management(self) -> MachineAPI:
        """
        Builds the machine that reviews the proposals.

        Returns:
            The portfolio machine.
        """
        return self._reviewer_()

__all__ = ["Ranking", "ExposureAPI"]