"""The exposure portfolio: approves proposals within caps on positions, currency risk and margin usage, each mandate within its own share.

Main classes: `Ranking` (the order proposals compete in), `TallyAPI` (what is held, as the caps count it) and `ExposureAPI`.
"""
from __future__ import annotations

from copy import copy
from datetime import datetime
from typing import Iterable, Union, TYPE_CHECKING

from Library.Logging import LoggingAPI
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID, ActionAPI, WeighActionAPI
from Library.Protocol.Update import ProposalAPI
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI
from Library.Strategy.Portfolio.Tilt import TiltAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Math import EPSILON
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Engine import MachineAPI
    from Library.Protocol.Update import BarUpdateAPI, ProposalsUpdateAPI
    from Library.System.View import ViewAPI

class Ranking(EnumerationAPI):
    """
    The order in which competing proposals are checked against the limits.

    `Mandate` follows the mandate order, `Signal` the strongest signal first and `Risk` the smallest risk first.
    """

    Mandate = 0
    Signal = 1
    Risk = 2

class TallyAPI:
    """
    What the mandates hold as the caps count it, waiting orders and what a review lets through included.

    `Count` is the number of positions and orders, `Volumes` the volume on each side of a product by mandate and `Risks` the risk on each side of a currency by mandate;
    a side lists every mandate whose product has that currency, at zero when it holds nothing of it.
    """

    def __init__(self, view: ViewAPI) -> None:
        """
        Starts with nothing held.

        Args:
            view: The view of the portfolio, which measures.
        """
        self._view_ = view
        self.Weights: dict[str, float] = {name: each.Weight for name, each in view.Mandates.items()}
        self.Count: int = 0
        self.Volumes: dict[tuple[str, Direction], dict[str, float]] = {}
        self.Risks: dict[tuple[str, Direction], dict[str, float]] = {}
        self._filled_: dict[tuple[str, Direction], float] = {}
        for name in self.Weights:
            for direction in (Direction.Buy, Direction.Sell):
                for side in view.sides(name, direction): self.Risks.setdefault(side, {})[name] = 0.0

    @property
    def Margins(self) -> dict[str, float]:
        """
        The margin of each mandate: its part, by volume, of what each side of its product takes as a whole, so that each leverage tier counts once and who came first does not matter.
        """
        margins = dict.fromkeys(self.Weights, 0.0)
        for held in self.Volumes.values():
            whole = sum(held.values())
            for mandate, volume in held.items():
                if volume: margins[mandate] += self._view_.margin(mandate, whole, 0.0) * volume / whole
        return margins

    def add(self, mandate: str, direction: Direction, risk: float, volume: float, count: int, filled: bool = False) -> None:
        """
        Adds something held, or takes it away with negative numbers.

        Args:
            mandate: The mandate.
            direction: The side of its product.
            risk: The risk.
            volume: The volume.
            count: The positions and orders.
            filled: Whether it stands in the market, so that it covers the other side of its currencies.
        """
        self.Count += count
        held = self.Volumes.setdefault((self._view_.Mandates[mandate].Ticker, direction), {})
        held[mandate] = held.get(mandate, 0.0) + volume
        for side in self._view_.sides(mandate, direction):
            self.Risks[side][mandate] += risk
            if filled: self._filled_[side] = self._filled_.get(side, 0.0) + risk

    def after(self, changes: Iterable[tuple]) -> TallyAPI:
        """
        Returns what would be held after some changes, which leaves this one as it is.

        Args:
            changes: What `add` takes, for each.
        """
        later = copy(self)
        later.Volumes, later.Risks, later._filled_ = {side: dict(held) for side, held in self.Volumes.items()}, {side: dict(held) for side, held in self.Risks.items()}, dict(self._filled_)
        for change in changes: later.add(*change)
        return later

    def net(self, currency: str, direction: Direction) -> float:
        """
        Returns the risk on one side of a currency that its other side does not cover; an order that waits adds to its side but covers nothing yet.

        Args:
            currency: The currency.
            direction: The side.
        """
        return sum(self.Risks[currency, direction].values()) - self._filled_.get((currency, Direction.Sell if direction is Direction.Buy else Direction.Buy), 0.0)

    def share(self, mandate: str, held: dict[str, float], whole: float) -> float:
        """
        Divides a cap by weight among the mandates that can use it. One that already holds more than its share, since weights and prices move, keeps it
        and the others divide what is left, so the cap holds as a whole and nobody gains by asking first.

        Args:
            mandate: The mandate that asks.
            held: What each mandate that can use the cap holds of it.
            whole: The cap.

        Returns:
            The mandate's share, zero when the others already hold the whole cap.
        """
        rest = dict(held)
        while True:
            total = sum(self.Weights[name] for name in rest)
            portion = {name: whole * self.Weights[name] / total if total else 0.0 for name in rest}
            # Written so that a mandate whose holding cannot be measured leaves no share that can
            over = [name for name in rest if name != mandate and not rest[name] <= portion[name]]
            if not over: return 0.0 if portion[mandate] < 0.0 else portion[mandate]
            for name in over: whole -= rest.pop(name)

class ExposureAPI(PortfolioAPI):
    """
    A portfolio that rejects the proposals that would breach a limit.

    Each limit is optional. `MaxCurrencyRisk` caps the risk per currency side (percent of balance) and `MaxMarginUsage` the margin (percent of equity);
    both are shared by weight among the mandates that can use them, and an order is judged against its mandate's share alone. `MaxNetCurrencyRisk` caps
    the risk on a currency that nothing on its other side covers (percent of balance), so it also holds back a close that would uncover a hedge.
    `MaxPositions` caps the open positions and orders of all, and `Ranking` orders the proposals competing for them.

    With a `Tilt` above zero the weights follow performance: every `Period` days each moves by what its mandate made for its risk over the last `Lookback` (`TiltAPI`).
    The portfolio then reads a market of its own, `Days`, the daily bars of every product, and the first to close a day ends it for all.
    """

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        """
        Reads the limits.

        Args:
            portfolio_management: The portfolio parameters: `MaxPositions`, `MaxCurrencyRisk`, `MaxNetCurrencyRisk`, `MaxMarginUsage`, `Ranking`,
                `Tilt` (0), `Lookback` in days (60) and `Period` in days (20).
        """
        super().__init__(portfolio_management)
        self.MaxPositions: Union[int, None] = self._setting_("MaxPositions", None)
        self.MaxCurrencyRisk: Union[float, None] = self._setting_("MaxCurrencyRisk", None)
        self.MaxNetCurrencyRisk: Union[float, None] = self._setting_("MaxNetCurrencyRisk", None)
        self.MaxMarginUsage: Union[float, None] = self._setting_("MaxMarginUsage", None)
        self.Ranking: Ranking = Ranking.parse(self._setting_("Ranking", Ranking.Mandate.name))
        self.Tilt: float = float(self._setting_("Tilt", 0.0))
        self._tilt_: TiltAPI = TiltAPI(self.Tilt, int(self._setting_("Lookback", 60)), int(self._setting_("Period", 20)), (self.MinWeight, self.MaxWeight))
        # Every book is worth what it is at the same instant when a bar of the portfolio's own is heard, and a daily one ends with the session
        if self.Tilt:
            own = self.MarketManagement.data if self.MarketManagement else {}
            if "Days" in own: raise ValueError("Market Days: Refused · The weights that follow performance read their days on a market of this name")
            self.MarketManagement = Parameter({**own, "Days": "D1"}, "MarketManagement")
        self._leaving_: list[tuple] = []
        self._log_: LoggingAPI = LoggingAPI("Portfolio Management")

    def memory(self) -> dict:
        """
        Snapshots the closes that are held back and the days the weights follow.

        Returns:
            The base snapshot plus each of them, with the bar until which it stays wanted, and those days.
        """
        return {**super().memory(), "Tilt": self._tilt_.memory(), "Leaving": [{"Mandate": proposal.Mandate, "Action": proposal.Action.record(), "Signal": proposal.Signal, "Bar": stamp.isoformat()} for proposal, stamp in self._leaving_]}

    def recall(self, memory: dict) -> None:
        """
        Restores the closes that were held back and the days the weights follow.

        Args:
            memory: A snapshot taken by `memory`.
        """
        super().recall(memory)
        self._tilt_.recall(memory["Tilt"])
        self._leaving_ = [(ProposalAPI(Mandate=each["Mandate"], Action=ActionAPI.parse(each["Action"]), Signal=each["Signal"]), datetime.fromisoformat(each["Bar"])) for each in memory["Leaving"]]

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
        Computes the change a modification makes to the risk and the volume.

        Args:
            update: The proposals update.
            proposal: The volume or stop-loss proposal.
            item: The position or order it modifies.

        Returns:
            The risk and the volume added (negative when reduced).
        """
        action, mandate, view = proposal.Action, proposal.Mandate, update.Portfolio
        entry, stop = view.levels(item)
        volume = action.Volume if action.ActionID.name.endswith("Volume") else item.Volume
        level = action.StopLoss if action.ActionID.name.endswith("StopLoss") else stop
        risk = view.risk(mandate, item.Direction, entry, level, volume) - view.risk(mandate, item.Direction, entry, stop, item.Volume)
        return risk, volume - item.Volume

    def _cost_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[tuple[float, float, int], None]:
        """
        Computes what a proposal costs the limits.

        Args:
            update: The proposals update.
            proposal: The proposal.

        Returns:
            The `(risk, volume, added positions)` of an opening proposal or of a modification that adds risk or volume;
            None for a proposal that needs no review.
        """
        if self._opening_(proposal.Action): return self._risk_(update, proposal), proposal.Action.Volume, 1
        item = self._target_(update, proposal)
        if item is None: return None
        risk, volume = self._change_(update, proposal, item)
        # What cannot be measured for want of a rate is not a number, and is reviewed like what adds, unless it plainly takes away
        if (risk <= EPSILON and volume <= EPSILON) or proposal.Action.ActionID.name.endswith("Volume") and volume <= 0.0: return None
        return risk, volume, 0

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

    def _tally_(self, update: ProposalsUpdateAPI) -> TallyAPI:
        """
        Adds up what the mandates hold and have waiting; what was let through and is not filled yet, which has no UID, covers nothing.

        Args:
            update: The proposals update.
        """
        view = update.Portfolio
        tally = TallyAPI(view)
        for mandate, book in update.Books.items():
            for item in (*book.BuyPositions, *book.SellPositions): tally.add(mandate, item.Direction, view.risk(mandate, item.Direction, *view.levels(item), item.Volume), item.Volume, 1, item.UID is not None)
            for item in (*book.BuyOrders, *book.SellOrders): tally.add(mandate, item.Direction, view.risk(mandate, item.Direction, *view.levels(item), item.Volume), item.Volume, 1)
        return tally

    def _freed_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[tuple, None]:
        """
        Computes what a close or a smaller volume gives back.

        Args:
            update: The proposals update.
            proposal: The proposal.

        Returns:
            The position or order it gives back from, and what `TallyAPI.add` takes; None for a proposal that gives nothing back.
        """
        action, mandate, view = proposal.Action, proposal.Mandate, update.Portfolio
        name, book = action.ActionID.name, update.Books[mandate]
        filled = "Position" in name
        if name.startswith("Close"):
            held, uid = ((*book.BuyPositions, *book.SellPositions), action.PositionID) if filled else ((*book.BuyOrders, *book.SellOrders), action.OrderID)
            item = next((each for each in held if each.UID == uid), None)
            return None if item is None else ((mandate, filled, uid), (mandate, item.Direction, -view.risk(mandate, item.Direction, *view.levels(item), item.Volume), -item.Volume, -1, filled))
        item = self._target_(update, proposal) if name.endswith("Volume") else None
        return None if item is None else ((mandate, filled, item.UID), (mandate, item.Direction, *self._change_(update, proposal, item), 0, filled))

    def _uncovered_(self, update: ProposalsUpdateAPI, tally: TallyAPI, changes: list[tuple], opening: bool = False) -> Union[str, None]:
        """
        Finds the limit that some changes would pass together by leaving a currency uncovered; one already past it only counts when it gets worse.

        Args:
            update: The proposals update.
            tally: What is held.
            changes: What `TallyAPI.add` takes, for each.
            opening: Whether they open something, which must be measured; a close is not held back for want of a rate.

        Returns:
            A description of the limit, or None when it holds.
        """
        if self.MaxNetCurrencyRisk is None: return None
        cap, later = self.MaxNetCurrencyRisk / 100.0 * (update.Account.Balance or 0.0), tally.after(changes)
        for currency in dict.fromkeys(side[0] for change in changes for side in update.Portfolio.sides(*change[:2])):
            for direction in (Direction.Buy, Direction.Sell):
                room, net = max(cap, tally.net(currency, direction)) + EPSILON, later.net(currency, direction)
                if (not net <= room) if opening else net > room: return f"MaxNetCurrencyRisk {self.MaxNetCurrencyRisk:g}% on {'Long' if direction is Direction.Buy else 'Short'} {currency}"
        return None

    def _breach_(self, update: ProposalsUpdateAPI, tally: TallyAPI, proposal: ProposalAPI, risk: float, volume: float, adds: int) -> Union[str, None]:
        """
        Finds the limit a proposal would breach.

        Args:
            update: The proposals update.
            tally: What is held, including what was already approved.
            proposal: The proposal.
            risk: The risk it adds.
            volume: The volume it adds.
            adds: The positions and orders it adds.

        Returns:
            A description of the first limit breached, or None when the proposal fits.
        """
        mandate, direction, equity, balance = proposal.Mandate, proposal.Action.Direction, update.Book.Equity, update.Account.Balance or 0.0
        if self.MaxPositions is not None and adds and tally.Count + adds > self.MaxPositions: return f"MaxPositions {self.MaxPositions}"
        if equity <= 0.0: return "No Equity"
        if self.MaxCurrencyRisk is not None:
            for side in update.Portfolio.sides(mandate, direction):
                share = tally.share(mandate, tally.Risks[side], self.MaxCurrencyRisk / 100.0 * balance)
                if not tally.Risks[side][mandate] + risk <= share + EPSILON: return f"MaxCurrencyRisk {self.MaxCurrencyRisk:g}% on {'Long' if side[1] is Direction.Buy else 'Short'} {side[0]} · Share {share / balance * 100.0 if balance else 0.0:.3g}%"
        if self.MaxMarginUsage is not None:
            margins = tally.after([(mandate, direction, risk, volume, adds)]).Margins
            share = tally.share(mandate, margins, self.MaxMarginUsage / 100.0 * equity)
            if not margins[mandate] <= share + EPSILON: return f"MaxMarginUsage {self.MaxMarginUsage:g}% · Share {share / equity * 100.0:.3g}%"
        return self._uncovered_(update, tally, [(mandate, direction, risk, volume, adds)], True)

    def _reject_(self, proposal: ProposalAPI, reason: str) -> None:
        """
        Notes why a proposal is not let through.

        Args:
            proposal: The proposal.
            reason: The limit it would breach.
        """
        proposal.Reason = reason
        self._log_.info(lambda: f"Portfolio Operation: Rejected ({proposal.Action.ActionID.name} · {proposal.Mandate} · {reason})")

    def _release_(self, update: ProposalsUpdateAPI, tally: TallyAPI, proposals: list[ProposalAPI]) -> list:
        """
        Lets through what adds nothing and takes what it gives back out of the tally, except what would leave a currency uncovered.

        Those who may not leave alone leave together once they all want to. A close that is held back stays wanted until the next bar of its mandate.

        Args:
            update: The proposals update.
            tally: What is held.
            proposals: The proposals that need no review.

        Returns:
            The approved actions.
        """
        bar = lambda proposal: update.Markets[proposal.Mandate].Bar.Timestamp.DateTime
        # A mandate may have left the run since it asked
        earlier = [proposal for proposal, stamp in self._leaving_ if proposal.Mandate in update.Markets and stamp == bar(proposal) and not any(proposal.Mandate == each.Mandate and proposal.Action == each.Action for each in proposals)]
        approved, waiting = [], {}
        for proposal in (*earlier, *proposals):
            freed = self._freed_(update, proposal)
            if freed is None:
                if not any(proposal is each for each in earlier): approved.append(proposal.Action)
                continue
            # A position asked to shrink and to close in one review gives itself back once
            change, asked = waiting.get(freed[0], (freed[1], []))
            waiting[freed[0]] = min(change, freed[1], key=lambda each: each[4]), [*asked, proposal]
        while waiting:
            alone = next(([item] for item, (change, _) in waiting.items() if self._uncovered_(update, tally, [change]) is None), None)
            group = alone or list(waiting)
            if alone is None and self._uncovered_(update, tally, [change for change, _ in waiting.values()]) is not None: break
            for item in group:
                change, asked = waiting.pop(item)
                tally.add(*change)
                approved += [proposal.Action for proposal in asked]
        for change, asked in waiting.values():
            for proposal in asked:
                if not any(proposal is each for each in earlier): self._reject_(proposal, self._uncovered_(update, tally, [change]))
        self._leaving_ = [(proposal, bar(proposal)) for _, asked in waiting.values() for proposal in asked if proposal.Action.ActionID.name.startswith("Close")]
        return approved

    def review(self, update: ProposalsUpdateAPI) -> list:
        """
        Reviews the proposals against the limits.

        What adds nothing goes first and gives its room back; the rest are approved in rank order while each one fits, and every rejection is logged.

        Args:
            update: The proposals update.

        Returns:
            The approved actions.
        """
        tally, costs = self._tally_(update), [(proposal, self._cost_(update, proposal)) for proposal in update.Proposals]
        approved = self._release_(update, tally, [proposal for proposal, cost in costs if cost is None])
        for proposal, (risk, volume, adds) in self._rank_([(proposal, cost) for proposal, cost in costs if cost is not None]):
            reason = self._breach_(update, tally, proposal, risk, volume, adds)
            if reason is not None:
                self._reject_(proposal, reason)
                continue
            approved.append(proposal.Action)
            tally.add(proposal.Mandate, proposal.Action.Direction, risk, volume, adds)
        return approved

    def _follow_(self, update: BarUpdateAPI) -> list:
        """
        Moves the weights when a closed bar of the days ends the last one of a period.

        Args:
            update: The closed bar.

        Returns:
            One action for each weight that moves.
        """
        if update.Market.Name != "Days": return []
        members = update.Portfolio.Mandates
        moved = self._tilt_.hear(update.Bar.Timestamp.DateTime, {name: each.Book.Equity for name, each in members.items()}, {name: each.Weight for name, each in members.items()})
        return [WeighActionAPI(Mandate=name, Security=members[name].Ticker, Weight=weight) for name, weight in moved.items()]

    def portfolio_management(self) -> MachineAPI:
        """
        Builds the machine that reviews the proposals and, with a `Tilt`, hears the bars.

        Returns:
            The portfolio machine.
        """
        return self._reviewer_(self._follow_ if self.Tilt else MISSING)

__all__ = ["Ranking", "TallyAPI", "ExposureAPI"]