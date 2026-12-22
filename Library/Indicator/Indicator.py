"""The indicator framework: the indicator mode, the composite container and the `IndicatorAPI` that parses and holds a strategy's indicators.

Main classes: `IndicatorMode`, `CompositeAPI` and `IndicatorAPI`.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib import import_module
from typing import Any, TYPE_CHECKING, Union

from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Path import inspect_module
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Indicator.Technical.Technical import TechnicalAPI
    from Library.Indicator.Fundamental.Fundamental import FundamentalAPI
    from Library.Indicator.Sentimental.Sentimental import SentimentalAPI
    from Library.Market.Cursor import CursorAPI
    from Library.Market.Market import MarketAPI

class IndicatorMode(EnumerationAPI):
    """
    How a strategy uses an indicator.

    `Off` ignores it, `Filter` reads its state and `Signal` reads its crossings.
    """

    Off = 0
    Filter = 1
    Signal = 2

class CompositeAPI:
    """
    A named group of indicators that is refreshed together.

    Its window is the largest window among its members.
    """

    def __init__(self, name: str, window: int, mode: IndicatorMode, **indicators) -> None:
        """
        Stores the members and sets the window.

        Args:
            name: The container's name.
            window: The window used when no member has one.
            mode: The container's indicator mode.
            **indicators: The members by attribute name.
        """
        self.Name: str = name
        self.Mode: IndicatorMode = mode
        self._indicators_: list = list(indicators.values())
        self._named_: dict = {}
        for k, v in indicators.items():
            setattr(self, k, v)
        self.Window: int = self._window_() or window

    def __getattr__(self, name: str) -> Any:
        """
        Resolves an attribute that is not a plain member, by the names registered in the container.

        Raises:
            AttributeError: The name is not registered.
        """
        named = self.__dict__.get("_named_")
        if named is not None and name in named: return named[name]
        raise AttributeError(f"{type(self).__name__} has no attribute or market {name!r}")

    def _window_(self) -> int:
        """
        Computes the container's window.

        Returns:
            The largest member window, or 0 when no member has one.
        """
        return max((ind.Window for ind in self._indicators_ if hasattr(ind, "Window")), default=0)

    def init_data(self, market: MarketAPI) -> None:
        """
        Initializes every member that supports it from the market's history.

        Args:
            market: The market.
        """
        for ind in self._indicators_:
            if hasattr(ind, "init_data"): ind.init_data(market)

    def update_data(self, market: MarketAPI) -> None:
        """
        Updates every member that supports it with the latest bar of the market.

        Args:
            market: The market.
        """
        for ind in self._indicators_:
            if hasattr(ind, "update_data"): ind.update_data(market)

    def update_offset(self, offset: int = 1) -> None:
        """
        Shifts every member that supports it back in time.

        Args:
            offset: The number of steps.
        """
        for ind in self._indicators_:
            if hasattr(ind, "update_offset"): ind.update_offset(offset)

@dataclass
class IndicatorAPI:
    """
    The indicators of a strategy, split by kind: technical, fundamental and sentimental.

    The technical indicators are built from their parameters through the catalog of the modules under `Technical`.
    """

    Technical: TechnicalAPI = None
    Fundamental: FundamentalAPI = None
    Sentimental: SentimentalAPI = None

    def __init__(self, technical: Union[dict, None] = None, fundamental: Union[dict, None] = None, sentimental: Union[dict, None] = None):
        """
        Parses the parameters of each kind.

        Args:
            technical: The technical parameters, a mapping from a name to `[acronym, *settings]`.
            fundamental: The fundamental parameters.
            sentimental: The sentimental parameters.
        """
        self.Technical = self.parse_technical(technical)
        self.Fundamental = self.parse_fundamental(fundamental)
        self.Sentimental = self.parse_sentimental(sentimental)

    @staticmethod
    @cache
    def catalog() -> dict:
        """
        Lists the technical indicator modules by acronym.

        Returns:
            A map from each module's name under `Technical` to its dotted module path, built once from the files on disk.
        """
        technical = inspect_module(__file__) / "Technical"
        return {path.stem: f"{__package__}.Technical.{path.parent.name}.{path.stem}"
                for path in sorted(technical.glob("*/*.py")) if not path.stem.startswith("_")}

    @staticmethod
    @cache
    def _resolve_(module: str) -> Union[type, None]:
        """
        Finds the indicator class of a module.

        Args:
            module: The dotted module path.

        Returns:
            The `TechnicalAPI` subclass defined in the module, or None.
        """
        from Library.Indicator.Technical.Technical import TechnicalAPI
        imported = import_module(module)
        return next((member for member in vars(imported).values()
                     if isinstance(member, type) and issubclass(member, TechnicalAPI) and member.__module__ == module), None)

    @staticmethod
    def _parse_(api: type, parameters: Union[dict, None]) -> CompositeAPI:
        """
        Builds an empty container of a kind.

        Args:
            api: The container class.
            parameters: The parameters, unused until the kind has members.

        Returns:
            The container, in `Off` mode.
        """
        return api(name=api.__name__.removesuffix("API"), window=0, mode=IndicatorMode.Off)

    @classmethod
    def resolve_technical(cls, acronym: Any) -> Union[type, None]:
        """
        Resolves an indicator class from its acronym.

        Args:
            acronym: The acronym, which is the module's name (for example `SMA`).

        Returns:
            The class, or None when the acronym is unknown or not text.
        """
        module = cls.catalog().get(acronym) if isinstance(acronym, str) else None
        return cls._resolve_(module) if module is not None else None

    @classmethod
    def parse_technical(cls, parameters: Union[dict, None]) -> TechnicalAPI:
        """
        Builds the technical indicators from their parameters.

        Args:
            parameters: A mapping from a name to `[acronym, *settings]`; entries that are empty or name an unknown acronym are skipped.

        Returns:
            The technical container holding one indicator per entry.
        """
        from Library.Indicator.Technical.Technical import TechnicalAPI
        if not parameters:
            return TechnicalAPI(name="Technical", window=0, mode=IndicatorMode.Off)
        indicators = {}
        for name, config in parameters.items():
            if not config: continue
            indicator = cls.resolve_technical(config[0])
            if indicator is None: continue
            indicators[name] = indicator.compose(name, config)
        return TechnicalAPI(name="Technical", window=0, mode=IndicatorMode.Off, **indicators)

    @classmethod
    def parse_fundamental(cls, parameters: Union[dict, None]) -> FundamentalAPI:
        """
        Builds the fundamental container.

        Args:
            parameters: The fundamental parameters.

        Returns:
            The container.
        """
        from Library.Indicator.Fundamental.Fundamental import FundamentalAPI
        return cls._parse_(FundamentalAPI, parameters)

    @classmethod
    def parse_sentimental(cls, parameters: Union[dict, None]) -> SentimentalAPI:
        """
        Builds the sentimental container.

        Args:
            parameters: The sentimental parameters.

        Returns:
            The container.
        """
        from Library.Indicator.Sentimental.Sentimental import SentimentalAPI
        return cls._parse_(SentimentalAPI, parameters)

    def init_data(self, market: MarketAPI) -> None:
        """
        Initializes the indicators of each kind from the market's history.

        Args:
            market: The market.
        """
        if self.Technical: self.Technical.init_data(market)
        if self.Fundamental: self.Fundamental.init_data(market)
        if self.Sentimental: self.Sentimental.init_data(market)

    def load(self, market: MarketAPI, whole: CursorAPI, results: dict) -> None:
        """
        Computes the technical indicators over a whole run, once per setting, and reads them up to the market's cursor; the other kinds initialize as usual.

        Args:
            market: The market, revealed up to its warmup.
            whole: A cursor over the same bars with every one revealed, which only the calculation reads.
            results: The values computed so far for this market, by the settings of each indicator; the missing ones are added.
        """
        revealed = type(market)(mode=market.mode)
        revealed.init_data(whole)
        for ind in self.Technical._indicators_:
            # An indicator built by hand has no settings to tell it apart by, so it never shares its values
            ind.load(market, revealed, whole.height, {} if ind.Settings is MISSING else results.setdefault(ind.Settings, {}))
        self.Fundamental.init_data(market)
        self.Sentimental.init_data(market)

    def update_data(self, market: MarketAPI) -> None:
        """
        Updates the indicators of each kind with the latest bar of the market.

        Args:
            market: The market.
        """
        if self.Technical: self.Technical.update_data(market)
        if self.Fundamental: self.Fundamental.update_data(market)
        if self.Sentimental: self.Sentimental.update_data(market)