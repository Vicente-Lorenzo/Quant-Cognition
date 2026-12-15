"""The strategy catalog: maps the key in a run's parameters to its strategy class and its portfolio class.

Main class: `CatalogAPI`.
"""
from Library.Strategy.Strategy import StrategyAPI
from Library.Strategy.Rule.NNFX import NNFXStrategyAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI
from Library.Strategy.Rule.Test import TestStrategyAPI
from Library.Strategy.Rule.Context import ContextStrategyAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.Strategy.Hybrid.DDPG import DDPGStrategyAPI
from Library.Strategy.Portfolio import LimitsPortfolioAPI, PortfolioAPI, RotationPortfolioAPI
from Library.Utility.Typing import MISSING

class CatalogAPI:
    """
    The registry of the strategy and portfolio classes a run can name.

    `STRATEGIES` is the full set, `CATALOG` indexes it by `StrategyAPI.key()`, `DEFAULT` is the class an unknown key falls back to,
    and `PORTFOLIOS` lists the selectable portfolio strategies.
    """

    STRATEGIES: tuple[type[StrategyAPI], ...] = (NNFXStrategyAPI, TrendStrategyAPI, TestStrategyAPI, ContextStrategyAPI, ScriptStrategyAPI, DDPGStrategyAPI)
    CATALOG: dict[str, type[StrategyAPI]] = {entry.key(): entry for entry in STRATEGIES}
    DEFAULT: type[StrategyAPI] = TrendStrategyAPI
    PORTFOLIOS: tuple[type[PortfolioAPI], ...] = (LimitsPortfolioAPI, RotationPortfolioAPI)

    @classmethod
    def resolve(cls, key: str) -> type[StrategyAPI]:
        """
        Returns the strategy class registered under a key.

        Args:
            key: The strategy key (the class name without its `StrategyAPI` suffix).

        Returns:
            The registered class, or `DEFAULT` when the key is unknown.
        """
        return cls.CATALOG.get(key, cls.DEFAULT)

    @classmethod
    def portfolio(cls, section) -> type[PortfolioAPI]:
        """
        Returns the portfolio class a run's portfolio section selects.

        Args:
            section: The portfolio parameter section; its first `Portfolio` value names the class.

        Returns:
            `PortfolioAPI` when no portfolio is named, otherwise the matching entry of `PORTFOLIOS`.

        Raises:
            ValueError: The named portfolio is not in `PORTFOLIOS`.
        """
        name = section.first("Portfolio", MISSING) if section else MISSING
        if name is MISSING or name is None: return PortfolioAPI
        known = {entry.key(): entry for entry in cls.PORTFOLIOS}
        if name not in known: raise ValueError(f"Portfolio {name}: Refused · Unknown · Known {' · '.join(known) or 'None'}")
        return known[name]