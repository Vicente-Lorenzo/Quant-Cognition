"""The exposure portfolio: approves proposals within caps on positions, currency risk and margin usage.

Main classes: `Ranking` (the order proposals compete in) and `ExposureAPI`.
"""
from __future__ import annotations

from typing import Union, TYPE_CHECKING

from Library.Book.Order import OrderAPI
from Library.Book.Position import PositionAPI
from Library.Book.Sizing import calculate_conversion_rate
from Library.Logging import LoggingAPI
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Math import EPSILON

if TYPE_CHECKING:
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

    @staticmethod
    def _rates_(update: ProposalsUpdateAPI, mandate: str) -> tuple[float, float]:
        """
        Reads the conversion rates of a security at the last close.

        Args:
            update: The proposals update carrying the markets.
            mandate: The mandate's name.

        Returns:
            The base and the quote conversion rates to the account currency.
        """
        tick = update.Markets[mandate].Bar.ClosePoint.BidTick
        return calculate_conversion_rate(tick.BidBaseConversion), calculate_conversion_rate(tick.BidQuoteConversion)

    @staticmethod
    def _sides_(update: ProposalsUpdateAPI, mandate: str, direction: Direction) -> tuple[tuple[str, int], tuple[str, int]]:
        """
        Splits a trade into its currency exposures.

        Args:
            update: The proposals update carrying the securities.
            mandate: The mandate's name.
            direction: The trade's direction.

        Returns:
            The `(asset, sign)` of the base (signed as the direction) and of the quote (opposite).
        """
        ticker = update.Securities[mandate].Ticker
        sign = 1 if direction == Direction.Buy else -1
        return (ticker.BaseAsset, sign), (ticker.QuoteAsset, -sign)

    @staticmethod
    def _levels_(item: Union[PositionAPI, OrderAPI]) -> tuple[Union[float, None], Union[float, None]]:
        """
        Reads the entry and stop-loss prices of a position or order.

        Args:
            item: The position or order.

        Returns:
            The entry price (the stop price, else the limit price, for an order) and the stop-loss price; None for a missing level.
        """
        entry = item.EntryPrice if isinstance(item, PositionAPI) else item.StopPrice if item.StopPrice is not None else item.LimitPrice
        return None if entry is None else entry.Price, None if item.StopLossPrice is None else item.StopLossPrice.Price

    def _margin_(self, update: ProposalsUpdateAPI, mandate: str, volume: float) -> float:
        """
        Computes the margin of a volume.

        Args:
            update: The proposals update carrying the securities and account.
            mandate: The mandate's name.
            volume: The volume.

        Returns:
            The margin in the account currency.
        """
        return update.Securities[mandate].Contract.margin(volume, self._rates_(update, mandate)[0], update.Account.Leverage)

    def _exposure_(self, update: ProposalsUpdateAPI, mandate: str, direction: Direction, entry: Union[float, None], stop: Union[float, None], volume: float) -> float:
        """
        Computes the exposure of a trade as the loss at its stop, or its margin when it has no entry or stop.

        Args:
            update: The proposals update.
            mandate: The mandate's name.
            direction: The trade's direction.
            entry: The entry price, or None.
            stop: The stop-loss price, or None.
            volume: The volume.

        Returns:
            The risk in the account currency, never negative.
        """
        if entry is None or stop is None: return self._margin_(update, mandate, volume)
        return max(0.0, entry - stop if direction == Direction.Buy else stop - entry) * volume * self._rates_(update, mandate)[1]

    def _held_risk_(self, update: ProposalsUpdateAPI, mandate: str, item: Union[PositionAPI, OrderAPI]) -> float:
        """
        Computes the risk of a held position or order.

        Args:
            update: The proposals update.
            mandate: The mandate's name.
            item: The position or order.

        Returns:
            The exposure at its stop-loss.
        """
        return self._exposure_(update, mandate, item.Direction, *self._levels_(item), item.Volume)

    def _risk_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> float:
        """
        Computes the risk of an opening proposal.

        Args:
            update: The proposals update.
            proposal: The opening proposal.

        Returns:
            The loss at the stop-loss (in pips for a position) or, when none is set, the margin.
        """
        action, contract = proposal.Action, update.Securities[proposal.Mandate].Contract
        if action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition):
            if action.StopLoss: return action.StopLoss * contract.PipSize * action.Volume * self._rates_(update, proposal.Mandate)[1]
            return self._margin_(update, proposal.Mandate, action.Volume)
        entry = action.LimitPrice if action.ActionID in (ActionID.OpenBuyLimitOrder, ActionID.OpenSellLimitOrder) else action.StopPrice
        return self._exposure_(update, proposal.Mandate, action.Direction, entry, action.StopLoss, action.Volume)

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
        action, mandate = proposal.Action, proposal.Mandate
        entry, stop = self._levels_(item)
        volume = action.Volume if action.ActionID.name.endswith("Volume") else item.Volume
        level = action.StopLoss if action.ActionID.name.endswith("StopLoss") else stop
        risk = self._exposure_(update, mandate, item.Direction, entry, level, volume) - self._exposure_(update, mandate, item.Direction, entry, stop, item.Volume)
        return risk, self._margin_(update, mandate, volume) - self._margin_(update, mandate, item.Volume)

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
        if self._opening_(proposal.Action): return self._risk_(update, proposal), self._margin_(update, proposal.Mandate, proposal.Action.Volume), 1
        item = self._target_(update, proposal)
        if item is None: return None
        risk, margin = self._change_(update, proposal, item)
        return (risk, margin, 0) if risk > EPSILON or margin > EPSILON else None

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
            for side in self._sides_(update, proposal.Mandate, proposal.Action.Direction):
                if risks.get(side, 0.0) + risk > self.MaxCurrencyRisk / 100.0 * (update.Account.Balance or 0.0): return f"MaxCurrencyRisk {self.MaxCurrencyRisk:g}% on {'Long' if side[1] > 0 else 'Short'} {side[0]}"
        if self.MaxMarginUsage is not None and margin / equity * 100.0 > self.MaxMarginUsage: return f"MaxMarginUsage {self.MaxMarginUsage:g}%"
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
        risks = {}
        for mandate, item in held:
            for side in self._sides_(update, mandate, item.Direction): risks[side] = risks.get(side, 0.0) + self._held_risk_(update, mandate, item)
        count, margin, approved = len(held), update.Account.MarginUsed or 0.0, [proposal.Action for proposal in passing]
        for proposal, (risk, needed, adds) in self._rank_([(proposal, cost) for proposal, cost in costs if cost is not None]):
            reason = self._breach_(update, proposal, count, adds, risks, margin + needed, risk)
            if reason is not None:
                proposal.Reason = reason
                self._log_.info(lambda proposal=proposal, reason=reason: f"Portfolio Operation: Rejected ({proposal.Action.ActionID.name} · {proposal.Mandate} · {reason})")
                continue
            approved.append(proposal.Action)
            count, margin = count + adds, margin + needed
            for side in self._sides_(update, proposal.Mandate, proposal.Action.Direction): risks[side] = risks.get(side, 0.0) + risk
        return approved

    def portfolio_management(self) -> MachineAPI:
        """
        Builds the machine that reviews the proposals.

        Returns:
            The portfolio machine.
        """
        return self._reviewer_()

__all__ = ["Ranking", "ExposureAPI"]