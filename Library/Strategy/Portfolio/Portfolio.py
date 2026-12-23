"""The base portfolio strategy: reviews the proposals the mandates make before they become actions.

Main class: `PortfolioAPI`, which passes every proposal through; subclasses restrict or replace them.
"""
from __future__ import annotations

from typing import Any, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Protocol.Action import ActionID
from Library.Protocol.Update import UpdateID
from Library.Strategy.Machine import MarketMachineAPI
from Library.Utility.Math import EPSILON

if TYPE_CHECKING:
    from Library.Book.Book import BookAPI
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Protocol.Action import ActionAPI
    from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI
    from Library.System.Mandate import MandateAPI
    from Library.Utility.Parameter import Parameter

class PortfolioAPI:
    """
    Reviews the proposals of all mandates together, the pass-through base of the portfolio strategies.

    `PortfolioManagement` holds the portfolio parameters, `Markets` the strategy's market table, `Mandates` the run's
    mandates and `Book` the total of their books, which with one mandate is that mandate's own.
    """

    @classmethod
    def key(cls) -> str:
        """
        Returns the portfolio's key.

        Returns:
            The class name without its `API` suffix.
        """
        return cls.__name__.removesuffix("API")

    def __init__(self, portfolio_management: Union[Parameter, None] = None) -> None:
        """
        Stores the portfolio parameters.

        Args:
            portfolio_management: The portfolio parameter section; None for the defaults.
        """
        self.PortfolioManagement: Union[Parameter, None] = portfolio_management
        self._settings_: list[str] = []
        self.Markets: dict = {}
        self.Mandates: list[MandateAPI] = []
        self.Book: Union[BookAPI, None] = None

    def _setting_(self, key: str, default: Any) -> Any:
        """
        Reads a portfolio setting.

        Args:
            key: The parameter name.
            default: The value used when the parameter is absent or None.

        Returns:
            The parameter's first value, or the default.
        """
        if key not in self._settings_: self._settings_.append(key)
        value = self.PortfolioManagement.first(key) if self.PortfolioManagement else None
        return default if value is None else value

    def settings(self) -> tuple[str, ...]:
        """
        Lists the settings this portfolio reads, so that a misspelled one can be refused.

        Returns:
            Their names, in the order they were read.
        """
        return tuple(self._settings_)

    @staticmethod
    def _opening_(action: ActionAPI) -> bool:
        """
        Tells whether an action opens a position or an order.

        Args:
            action: The action to test.

        Returns:
            True for any open action.
        """
        return action.ActionID in (ActionID.OpenBuyPosition, ActionID.OpenSellPosition, ActionID.OpenBuyLimitOrder, ActionID.OpenSellLimitOrder, ActionID.OpenBuyStopOrder, ActionID.OpenSellStopOrder, ActionID.OpenBuyStopLimitOrder, ActionID.OpenSellStopLimitOrder)

    @staticmethod
    def _target_(update: ProposalsUpdateAPI, proposal: ProposalAPI) -> Union[PositionAPI, OrderAPI, None]:
        """
        Finds the position or order a proposal changes.

        Args:
            update: The proposals update carrying the books.
            proposal: The proposal to resolve.

        Returns:
            The position or order a volume or stop-loss action targets, or None for any other action or when it is not in the book.
        """
        action, book = proposal.Action, update.Books.get(proposal.Mandate)
        if book is None: return None
        if action.ActionID.name.endswith(("PositionVolume", "PositionStopLoss")): return next((position for position in (*book.BuyPositions, *book.SellPositions) if position.UID == action.PositionID), None)
        if action.ActionID.name.endswith(("OrderVolume", "OrderStopLoss")): return next((order for order in (*book.BuyOrders, *book.SellOrders) if order.UID == action.OrderID), None)
        return None

    def _grows_(self, update: ProposalsUpdateAPI, proposal: ProposalAPI) -> bool:
        """
        Tells whether a proposal grows the portfolio's exposure.

        Args:
            update: The proposals update carrying the books.
            proposal: The proposal to test.

        Returns:
            True for an opening action or a volume change above the target's current volume.
        """
        if self._opening_(proposal.Action): return True
        target = self._target_(update, proposal)
        return target is not None and proposal.Action.ActionID.name.endswith("Volume") and proposal.Action.Volume > target.Volume + EPSILON

    def _reviewer_(self) -> MarketMachineAPI:
        """
        Builds the portfolio machine: initializing, then reviewing every proposals update until shutdown.

        Returns:
            The portfolio machine, which reviews through `review`.
        """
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
        """
        Builds a market-aware machine for this portfolio.

        Args:
            name: The machine's name.

        Returns:
            An empty machine with one event slot per update and the portfolio's markets.
        """
        return MarketMachineAPI(Name=name, Events=len(UpdateID), Markets=self.Markets)

    def review(self, update: ProposalsUpdateAPI) -> list:
        """
        Reviews the proposals of an update.

        Args:
            update: The proposals update.

        Returns:
            The actions to run; the base approves every proposal.
        """
        return [proposal.Action for proposal in update.Proposals]

    def portfolio_management(self) -> Union[MachineAPI, None]:
        """
        Builds the machine that reviews the proposals.

        Returns:
            The machine, or None when the portfolio has none (the base).
        """
        return None

__all__ = ["PortfolioAPI"]