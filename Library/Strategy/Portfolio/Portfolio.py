from __future__ import annotations

from typing import Any, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Protocol.Action import ActionID
from Library.Protocol.Update import UpdateID
from Library.Strategy.Machine import MarketMachineAPI
from Library.Utility.Math import EPSILON

if TYPE_CHECKING:
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Protocol.Action import ActionAPI
    from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI
    from Library.Utility.Parameter import Parameter

class PortfolioAPI:

    @classmethod
    def key(cls) -> str:
        return cls.__name__.removesuffix("PortfolioAPI")

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        self.PortfolioManagement: Union[Parameter, None] = portfolio_management
        self.Markets: dict = {}

    def _setting_(self, key: str, default: Any) -> Any:
        value = self.PortfolioManagement.first(key) if self.PortfolioManagement else None
        return default if value is None else value

    @staticmethod
    def _opening_(action: ActionAPI) -> bool:
        return action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition, ActionID.OpenBuyLimitOrder, ActionID.OpenSellLimitOrder, ActionID.OpenBuyStopOrder, ActionID.OpenSellStopOrder, ActionID.OpenBuyStopLimitOrder, ActionID.OpenSellStopLimitOrder)

    @staticmethod
    def _target_(update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[PositionAPI, OrderAPI, None]:
        action, book = proposal.Action, update.Books.get(proposal.Ticker)
        if book is None: return None
        if action.ActionID.name.endswith(("PositionVolume", "PositionStopLoss")): return next((position for position in (*book.BuyPositions, *book.SellPositions) if position.UID == action.PositionID), None)
        if action.ActionID.name.endswith(("OrderVolume", "OrderStopLoss")): return next((order for order in (*book.BuyOrders, *book.SellOrders) if order.UID == action.OrderID), None)
        return None

    def _grows_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> bool:
        if self._opening_(proposal.Action): return True
        target = self._target_(update, proposal)
        return target is not None and proposal.Action.ActionID.name.endswith("Volume") and proposal.Action.Volume > target.Volume + EPSILON

    def _reviewer_(self) -> MarketMachineAPI:
        portfolio_engine = self.machine("Portfolio Management")

        initialization = portfolio_engine.state(name="Initialization")
        execution = portfolio_engine.state(name="Execution")
        termination = portfolio_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=execution, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        execution.on(event=UpdateID.Proposals, action=self.review)
        execution.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return portfolio_engine

    def machine(self, name: str) -> MarketMachineAPI:
        return MarketMachineAPI(Name=name, Events=len(UpdateID), Markets=self.Markets)

    def review(self, update: ProposalsUpdateAPI) -> list:
        return [proposal.Action for proposal in update.Proposals]

    def portfolio_management(self) -> Union[MachineAPI, None]:
        return None

__all__ = ["PortfolioAPI"]