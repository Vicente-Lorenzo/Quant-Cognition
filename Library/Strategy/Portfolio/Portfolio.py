"""The base portfolio strategy: reviews the proposals the mandates make before they become actions.

Main classes: `PortfolioAPI`, which passes every proposal through; subclasses restrict or replace them. `ProductAPI` is what one reads of a product on
the markets of its own.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, Union, TYPE_CHECKING

from Library.Engine import MachineAPI
from Library.Protocol.Action import ActionID
from Library.Protocol.Update import UpdateID
from Library.Strategy.Machine import MarketMachineAPI
from Library.Utility.Math import EPSILON
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Book.Book import BookAPI
    from Library.Book.Order import OrderAPI
    from Library.Book.Position import PositionAPI
    from Library.Protocol.Action import ActionAPI
    from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI
    from Library.Indicator.Fundamental import FundamentalAPI
    from Library.Indicator.Sentimental import SentimentalAPI
    from Library.Indicator.Technical import TechnicalAPI
    from Library.Market.Market import MarketAPI
    from Library.System.Mandate import MandateAPI
    from Library.Universe.Security import SecurityAPI

@dataclass(slots=True)
class ProductAPI:
    """
    What a portfolio reads of one product on the markets of its own: `Markets`, their `Timeframes` and `Indicators` by the market's name.

    `Market`, `Technical`, `Fundamental` and `Sentimental` are the first market's, from which the others are reached by name as a strategy does.
    """

    Ticker: str
    Security: Union[SecurityAPI, None] = None
    Markets: dict = field(default_factory=dict)
    Timeframes: dict = field(default_factory=dict)
    Indicators: dict = field(default_factory=dict)

    @property
    def Market(self) -> MarketAPI:
        """Returns the first market."""
        return next(iter(self.Markets.values()))

    @property
    def Technical(self) -> Union[TechnicalAPI, None]:
        """Returns the technical indicators of the first market."""
        return next(iter(self.Indicators.values())).Technical

    @property
    def Fundamental(self) -> Union[FundamentalAPI, None]:
        """Returns the fundamental indicators of the first market."""
        return next(iter(self.Indicators.values())).Fundamental

    @property
    def Sentimental(self) -> Union[SentimentalAPI, None]:
        """Returns the sentimental indicators of the first market."""
        return next(iter(self.Indicators.values())).Sentimental

class PortfolioAPI:
    """
    Reviews the proposals of all mandates together, the pass-through base of the portfolio strategies.

    `PortfolioManagement` holds the portfolio parameters, `Markets` the market table its machine is wired by, `Mandates` the run's
    mandates and `Book` the total of their books, which with one mandate is that mandate's own.

    A portfolio may read markets of its own, declared as a strategy's are, in its parameters or in `Defaults`: `MarketManagement` and the
    indicator sections. One that names no security covers every product of the run. `Products` then holds what it reads, by ticker, and its machine
    hears the closed bars of those markets in place of the mandates'.

    `MinWeight` and `MaxWeight` bound every weight; by default a weight is any number of zero or more.

    What a portfolio changes while it trades is saved and restored through `memory` and `recall`, as a strategy's is, or a restart loses it.
    """

    Defaults: ClassVar[dict] = {}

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
        self.MinWeight: float = self._setting_("MinWeight", 0.0)
        self.MaxWeight: float = self._setting_("MaxWeight", math.inf)
        if not 0.0 <= self.MinWeight <= self.MaxWeight: raise ValueError(f"Portfolio MinWeight: Refused · {self.MinWeight:g} is not between 0 and the MaxWeight of {self.MaxWeight:g}")
        self.MarketManagement: Union[Parameter, None] = self._declared_("MarketManagement")
        self.TechnicalManagement: Union[Parameter, None] = self._declared_("TechnicalManagement")
        self.FundamentalManagement: Union[Parameter, None] = self._declared_("FundamentalManagement")
        self.SentimentalManagement: Union[Parameter, None] = self._declared_("SentimentalManagement")
        self.Products: dict[str, ProductAPI] = {}
        self.Markets: dict = {}
        self.Mandates: list[MandateAPI] = []
        self.Book: Union[BookAPI, None] = None

    def _declared_(self, key: str) -> Union[Parameter, None]:
        """
        Reads a section of the portfolio's own, its defaults with what the parameters change.

        Args:
            key: The section's name.

        Returns:
            The section, or None when nobody gives one.

        Raises:
            ValueError: The parameters give the section something else than names with their values.
        """
        given = self.PortfolioManagement[key] if self.PortfolioManagement else None
        if given is not None and not isinstance(given, Parameter): raise ValueError(f"Portfolio {key}: Refused · Expected names with their values")
        section = {**self.Defaults.get(key, {}), **(given.data if given else {})}
        return Parameter(section, given.path if given else key) if section else None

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
            Their names, in the order they were read, then the sections of the portfolio's own markets.
        """
        return *self._settings_, "MarketManagement", "TechnicalManagement", "FundamentalManagement", "SentimentalManagement"

    def bound(self, weight: float) -> float:
        """
        Brings a weight within `MinWeight` and `MaxWeight`.

        Args:
            weight: The weight.
        """
        return min(max(weight, self.MinWeight), self.MaxWeight)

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

    def _reviewer_(self, closed: Callable = MISSING) -> MarketMachineAPI:
        """
        Builds the portfolio machine: initializing, then reviewing every proposals update until shutdown.

        Args:
            closed: What to do as a bar closes; nothing when missing.

        Returns:
            The portfolio machine, which reviews through `review`.
        """
        portfolio_engine = self.machine("Portfolio Management")

        initialization = portfolio_engine.state(name="Initialization")
        execution = portfolio_engine.state(name="Execution")
        termination = portfolio_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=execution, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        if closed is not MISSING: execution.on(event=UpdateID.BarClosed, action=closed)
        execution.on(event=UpdateID.Proposals, action=self.review)
        execution.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return portfolio_engine

    @property
    def Window(self) -> int:
        """How many closed bars of a mandate's market it reads at most, which a restart gives back; a first start waits for them. None here."""
        return 0

    def memory(self) -> dict:
        """
        Snapshots what a restart must recover.

        Returns:
            Plain values by name, always the same names; none here.
        """
        return {}

    def recall(self, memory: dict) -> None:
        """
        Restores what `memory` returned.

        Args:
            memory: The snapshot.
        """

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

__all__ = ["ProductAPI", "PortfolioAPI"]