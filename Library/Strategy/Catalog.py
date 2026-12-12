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

    STRATEGIES: tuple[type[StrategyAPI], ...] = (NNFXStrategyAPI, TrendStrategyAPI, TestStrategyAPI, ContextStrategyAPI, ScriptStrategyAPI, DDPGStrategyAPI)
    CATALOG: dict[str, type[StrategyAPI]] = {entry.key(): entry for entry in STRATEGIES}
    DEFAULT: type[StrategyAPI] = TrendStrategyAPI
    PORTFOLIOS: tuple[type[PortfolioAPI], ...] = (LimitsPortfolioAPI, RotationPortfolioAPI)

    @classmethod
    def resolve(cls, key: str) -> type[StrategyAPI]:
        return cls.CATALOG.get(key, cls.DEFAULT)

    @classmethod
    def portfolio(cls, section) -> type[PortfolioAPI]:
        name = section.first("Portfolio", MISSING) if section else MISSING
        if name is MISSING or name is None: return PortfolioAPI
        known = {entry.key(): entry for entry in cls.PORTFOLIOS}
        if name not in known: raise ValueError(f"Portfolio {name}: Refused · Unknown · Known {' · '.join(known) or 'None'}")
        return known[name]