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

    Lane = 0
    Signal = 1
    Risk = 2

class LimitsPortfolioAPI(PortfolioAPI):

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        super().__init__(portfolio_management)
        self.MaxPositions: Union[int, None] = self._setting_("MaxPositions", None)
        self.MaxCurrencyRisk: Union[float, None] = self._setting_("MaxCurrencyRisk", None)
        self.MaxMarginUsage: Union[float, None] = self._setting_("MaxMarginUsage", None)
        self.Ranking: Ranking = Ranking.parse(self._setting_("Ranking", Ranking.Lane.name))
        self._log_: LoggingAPI = LoggingAPI("Portfolio Management")

    @staticmethod
    def _rates_(update: ProposalsUpdateAPI, ticker: str) -> tuple[float, float]:
        tick = update.Markets[ticker].Bar.ClosePoint.BidTick
        return calculate_conversion_rate(tick.BidBaseConversion), calculate_conversion_rate(tick.BidQuoteConversion)

    @staticmethod
    def _sides_(update: ProposalsUpdateAPI, ticker: str, direction: Direction) -> tuple[tuple[str, int], tuple[str, int]]:
        ticker_ = update.Securities[ticker].Ticker
        sign = 1 if direction == Direction.Buy else -1
        return (ticker_.BaseAsset, sign), (ticker_.QuoteAsset, -sign)

    @staticmethod
    def _levels_(item: Union[PositionAPI, OrderAPI]) -> tuple[Union[float, None], Union[float, None]]:
        entry = item.EntryPrice if isinstance(item, PositionAPI) else item.StopPrice if item.StopPrice is not None else item.LimitPrice
        return None if entry is None else entry.Price, None if item.StopLossPrice is None else item.StopLossPrice.Price

    def _margin_(self, update: ProposalsUpdateAPI, ticker: str, volume: float) -> float:
        return update.Securities[ticker].Contract.margin(volume, self._rates_(update, ticker)[0], update.Account.Leverage)

    def _exposure_(self, update: ProposalsUpdateAPI, ticker: str, direction: Direction, entry: Union[float, None], stop: Union[float, None], volume: float) -> float:
        if entry is None or stop is None: return self._margin_(update, ticker, volume)
        return max(0.0, entry - stop if direction == Direction.Buy else stop - entry) * volume * self._rates_(update, ticker)[1]

    def _held_risk_(self, update: ProposalsUpdateAPI, ticker: str, item: Union[PositionAPI, OrderAPI]) -> float:
        return self._exposure_(update, ticker, item.Direction, *self._levels_(item), item.Volume)

    def _risk_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> float:
        action, contract = proposal.Action, update.Securities[proposal.Ticker].Contract
        if action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition):
            if action.StopLoss: return action.StopLoss * contract.PipSize * action.Volume * self._rates_(update, proposal.Ticker)[1]
            return self._margin_(update, proposal.Ticker, action.Volume)
        entry = action.LimitPrice if action.ActionID in (ActionID.OpenBuyLimitOrder, ActionID.OpenSellLimitOrder) else action.StopPrice
        return self._exposure_(update, proposal.Ticker, action.Direction, entry, action.StopLoss, action.Volume)

    def _change_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI, item: Union[PositionAPI, OrderAPI]) -> tuple[float, float]:
        action, ticker = proposal.Action, proposal.Ticker
        entry, stop = self._levels_(item)
        volume = action.Volume if action.ActionID.name.endswith("Volume") else item.Volume
        level = action.StopLoss if action.ActionID.name.endswith("StopLoss") else stop
        risk = self._exposure_(update, ticker, item.Direction, entry, level, volume) - self._exposure_(update, ticker, item.Direction, entry, stop, item.Volume)
        return risk, self._margin_(update, ticker, volume) - self._margin_(update, ticker, item.Volume)

    def _cost_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[tuple[float, float, int], None]:
        if self._opening_(proposal.Action): return self._risk_(update, proposal), self._margin_(update, proposal.Ticker, proposal.Action.Volume), 1
        item = self._target_(update, proposal)
        if item is None: return None
        risk, margin = self._change_(update, proposal, item)
        return (risk, margin, 0) if risk > EPSILON or margin > EPSILON else None

    def _rank_(self, costs: list) -> list:
        match self.Ranking:
            case Ranking.Signal: return sorted(costs, key=lambda each: (-abs(each[0].Signal or 0.0), each[0].Lane))
            case Ranking.Risk: return sorted(costs, key=lambda each: (each[1][0], each[0].Lane))
        return sorted(costs, key=lambda each: each[0].Lane)

    def _breach_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI, count: int, adds: int, risks: dict, margin: float, risk: float) -> Union[str, None]:
        equity = update.Book.Equity
        if self.MaxPositions is not None and adds and count + adds > self.MaxPositions: return f"MaxPositions {self.MaxPositions}"
        if equity <= 0.0: return "No Equity"
        if self.MaxCurrencyRisk is not None:
            for side in self._sides_(update, proposal.Ticker, proposal.Action.Direction):
                if risks.get(side, 0.0) + risk > self.MaxCurrencyRisk / 100.0 * (update.Account.Balance or 0.0): return f"MaxCurrencyRisk {self.MaxCurrencyRisk:g}% on {'Long' if side[1] > 0 else 'Short'} {side[0]}"
        if self.MaxMarginUsage is not None and margin / equity * 100.0 > self.MaxMarginUsage: return f"MaxMarginUsage {self.MaxMarginUsage:g}%"
        return None

    def review(self, update: ProposalsUpdateAPI) -> list:
        costs = [(proposal, self._cost_(update, proposal)) for proposal in update.Proposals]
        passing = [proposal for proposal, cost in costs if cost is None]
        positions = {proposal.Action.PositionID for proposal in passing if proposal.Action.ActionID in (ActionID.CloseBuyPosition, ActionID.CloseSellPosition)}
        orders = {proposal.Action.OrderID for proposal in passing if proposal.Action.ActionID.name.startswith("Close") and proposal.Action.ActionID.name.endswith("Order")}
        held = [(ticker, item) for ticker, book in update.Books.items() for item in (*book.BuyPositions, *book.SellPositions) if item.UID not in positions]
        held += [(ticker, item) for ticker, book in update.Books.items() for item in (*book.BuyOrders, *book.SellOrders) if item.UID not in orders]
        risks = {}
        for ticker, item in held:
            for side in self._sides_(update, ticker, item.Direction): risks[side] = risks.get(side, 0.0) + self._held_risk_(update, ticker, item)
        count, margin, approved = len(held), update.Account.MarginUsed or 0.0, [proposal.Action for proposal in passing]
        for proposal, (risk, needed, adds) in self._rank_([(proposal, cost) for proposal, cost in costs if cost is not None]):
            reason = self._breach_(update, proposal, count, adds, risks, margin + needed, risk)
            if reason is not None:
                self._log_.info(lambda proposal=proposal, reason=reason: f"Portfolio Operation: Rejected ({proposal.Action.ActionID.name} · {proposal.Ticker} · {reason})")
                continue
            approved.append(proposal.Action)
            count, margin = count + adds, margin + needed
            for side in self._sides_(update, proposal.Ticker, proposal.Action.Direction): risks[side] = risks.get(side, 0.0) + risk
        return approved

    def portfolio_management(self) -> MachineAPI:
        return self._reviewer_()

__all__ = ["Ranking", "LimitsPortfolioAPI"]