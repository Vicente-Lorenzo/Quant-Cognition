"""The file of a run of several strategies: `PlanAPI` reads it and lists the mandates it asks for, each an `EntryAPI`."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Collection, Union

from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Strategy import StrategyAPI
from Library.Strategy.Syntax import SweepAPI
from Library.System.Limit import LimitAPI
from Library.Universe.Ticker import TickerAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.IO import read_yaml
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING, Missing

@dataclass(frozen=True, slots=True)
class EntryAPI:
    """One mandate a file asks for: its name, its strategy, the product it trades, its timeframe, what the file changes in its parameters, its own hard limits, its weight and, for one on trial, the first day of its trial."""

    Name: str
    Strategy: type[StrategyAPI]
    Product: str
    Timeframe: str
    Changes: dict
    Limits: dict = field(default_factory=dict)
    Weight: float = 1.0
    Trial: Union[date, None] = None

class PlanAPI:
    """
    The file given with `--portfolio`: a `Portfolio` that reviews every order, the account's `Limits` and the `Mandates` by name.

    A mandate gives its `Strategy`, its `Products` and its `Timeframe`, and may change any section of the strategy's parameters. It may also have
    `Limits` of its own, over what it alone holds and earns, and a `Weight`, one when missing, that multiplies what it opens: one for all its products or a value for each. Each of its products becomes a mandate of its own, named after both. Whatever the file misspells, repeats or leaves out is refused by name.
    """

    def __init__(self, path: Union[str, Path], trial: Union[str, Missing] = MISSING) -> None:
        """
        Reads the file.

        Args:
            path: The file.
            trial: A mandate on trial to read alone, as if the file held nothing else: without the portfolio and the account's limits, which judge what mandates do together.

        Raises:
            ValueError: If the file is missing, cannot be read or says something it cannot mean.
        """
        self.Path: Path = Path(path)
        if not self.Path.is_file(): raise ValueError(f"Portfolio File: Refused · {self.Path} does not exist")
        try: document = read_yaml(self.Path, safe=False, sets=SweepAPI, unique=True)
        except Exception as error: raise self._refusal_(f"It cannot be read · {' '.join(str(error).split())}") from error
        self.Content: bytes = self.Path.read_bytes()
        self._document_: dict = document
        self._check_("", document, ("Portfolio", "Limits", "Mandates"))
        self.Portfolio: Union[Parameter, None] = self._review_(document.get("Portfolio"))
        self.Limits: dict = self._limits_("Limits", document.get("Limits"))
        entries = [entry for name, body in self._mapping_("Mandates", document.get("Mandates") or {}).items() for entry in self._entries_(f"Mandate {name}", str(name), body)]
        if not entries: raise self._refusal_("It has no mandates")
        known = {}
        for entry in entries:
            # Each mandate has a folder of its own, and some systems do not tell capitals apart in a folder's name
            if entry.Name.casefold() in known: raise self._refusal_(f"{known[entry.Name.casefold()]} and {entry.Name} would share a folder")
            known[entry.Name.casefold()] = entry.Name
        self.Mandates: list[EntryAPI] = [entry for entry in entries if entry.Trial is None]
        self.Trials: list[EntryAPI] = [entry for entry in entries if entry.Trial is not None]
        if trial is not MISSING:
            self.Mandates, self.Portfolio, self.Limits = [entry for entry in self.Trials if entry.Name == trial], None, {}
            if not self.Mandates: raise self._refusal_(f"{trial} is not on trial · {' · '.join(entry.Name for entry in self.Trials) or 'No mandate is'}")
        if not self.Mandates: raise self._refusal_("Every mandate is on trial, so none trades")

    def _refusal_(self, reason: str) -> ValueError:
        """Builds the error that names the file and what is wrong in it."""
        return ValueError(f"Portfolio File: Refused · {reason} · {self.Path.name}")

    def _mapping_(self, place: str, value: Any) -> dict:
        """
        Returns a part of the file that holds names and their settings.

        Args:
            place: The part, for the refusal.
            value: What the file holds there.
        """
        if not isinstance(value, dict): raise self._refusal_(f"{place} is not a list of names, each with its settings")
        return value

    def _check_(self, place: str, given: Collection, known: Collection, whose: str = "") -> None:
        """
        Refuses a key that nothing reads.

        Args:
            place: The part of the file, for the refusal; empty for the file itself.
            given: The keys found there.
            known: The keys that are read.
            whose: Whose keys they are, when naming that says more than listing them.
        """
        for key in given:
            if key not in known: raise self._refusal_(f"{f'{place} · ' if place else ''}{key} is not one of {whose or ' · '.join(known) or 'its settings, for it has none'}")

    def _limits_(self, place: str, section: Union[dict, None]) -> dict:
        """
        Reads a list of hard limits.

        Args:
            place: The part of the file, for the refusal.
            section: What the file holds there; `None` for no limits.

        Returns:
            The limits as `LimitAPI` takes them.
        """
        if not section: return {}
        section = Parameter(self._mapping_(place, section), self.Path)
        try: return LimitAPI.collect(section=section)
        except ValueError as error: raise self._refusal_(f"{place} · {error}") from error

    def _review_(self, section: Union[dict, None]) -> Union[Parameter, None]:
        """
        Reads the portfolio.

        Args:
            section: The `Portfolio` part: its `Strategy`, and settings given alone or as a list.

        Returns:
            The section a strategy's `PortfolioManagement` would hold, or `None` when the file names no portfolio.
        """
        if section is None: return None
        settings = dict(self._mapping_("Portfolio", section))
        name = settings.pop("Strategy", None)
        if not name: raise self._refusal_("Portfolio has no Strategy")
        if not isinstance(name, str): raise self._refusal_(f"Portfolio · Strategy · {name} is not a name")
        found = Parameter({"Portfolio": [name], **{key: value if isinstance(value, (list, dict)) else [value] for key, value in settings.items()}}, self.Path)
        portfolio = CatalogAPI.portfolio(found)(portfolio_management=found)
        self._check_("Portfolio", settings, portfolio.settings(), f"{name}'s settings · {' · '.join(portfolio.settings())}")
        return found

    def _entries_(self, place: str, name: str, body: Any) -> list[EntryAPI]:
        """
        Reads a mandate, once for each of its products.

        Args:
            place: The part of the file, for the refusals.
            name: The mandate's name.
            body: Its settings.
        """
        body = self._mapping_(place, body)
        for key in ("Strategy", "Products", "Timeframe"):
            if not body.get(key): raise self._refusal_(f"{place} has no {key}")
        if str(body["Strategy"]) not in CatalogAPI.CATALOG: raise self._refusal_(f"{place} · {body['Strategy']} is not one of the strategies · {' · '.join(CatalogAPI.CATALOG)}")
        strategy = CatalogAPI.CATALOG[body["Strategy"]]
        sections = list(strategy.defaults("Backtesting"))
        self._check_(place, body, ("Strategy", "Products", "Timeframe", "Weight", "Limits", "Trial", *sections))
        # A moment is a day too for Python, and `Trial: true` would not say since when
        if "Trial" in body and type(body["Trial"]) is not date: raise self._refusal_(f"{place} · Trial · {body['Trial']} is not a day, as 2026-12-23")
        changes = {key: self._mapping_(f"{place} · {key}", body[key]) for key in sections if body.get(key) is not None}
        # The names in the other sections are the author's own: markets and indicators
        for section in ("MoneyManagement", "RiskManagement", "SignalManagement"): self._check_(f"{place} · {section}", changes.get(section, {}), strategy.settings("Backtesting", section))
        # The other settings of that section choose a portfolio and its tickers, which the file gives elsewhere
        self._check_(f"{place} · PortfolioManagement", changes.get("PortfolioManagement", {}), ("PositionMode",))
        limits = self._limits_(f"{place} · Limits", body.get("Limits"))
        self._check_(f"{place} · Limits", limits, ("Volume", "Positions", "Requests", "DailyLoss", "TotalLoss"), "the limits of one mandate · Volume · Positions · Requests · DailyLoss · TotalLoss")
        try: timeframe = str(TimeframeAPI(UID=str(body["Timeframe"])).UID)
        except ValueError as error: raise self._refusal_(f"{place} · {error}") from error
        products = [TickerAPI.normalize(str(product)) for product in (body["Products"] if isinstance(body["Products"], list) else [body["Products"]])]
        given = body.get("Weight", 1.0)
        weights = {TickerAPI.normalize(str(product)): weight for product, weight in given.items()} if isinstance(given, dict) else dict.fromkeys(products, given)
        self._check_(f"{place} · Weight", weights, products)
        wrong = next((weight for weight in weights.values() if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not 0.0 <= weight < math.inf), MISSING)
        if wrong is not MISSING: raise self._refusal_(f"{place} · Weight · {wrong} is not a number of zero or more")
        named = next((product for product in products if re.search(r'[<>:"/\\|?*]', f"{name} {product}")), None)
        if named: raise self._refusal_(f"{place} · {name} {named} cannot name a folder")
        return [EntryAPI(f"{name} {product}", strategy, product, timeframe, changes, limits, float(weights.get(product, 1.0)), body.get("Trial")) for product in products]

    @staticmethod
    def traded(document: dict) -> dict:
        """
        Returns the content of a file without its mandates on trial, which change nothing of what the others do.

        Args:
            document: The content.
        """
        return {**document, "Mandates": {name: body for name, body in document["Mandates"].items() if "Trial" not in body}}

    def weighted(self, weights: dict[str, float]) -> dict:
        """
        Returns the content of the file with other weights and nothing else changed.

        Args:
            weights: The weight of each mandate by its name, that of its product included.

        Returns:
            The content; a mandate of several products gives one weight for each, and one on trial keeps its own.
        """
        mandates = {}
        for name, body in self._document_["Mandates"].items():
            if "Trial" in body:
                mandates[name] = body
                continue
            products = [TickerAPI.normalize(str(product)) for product in (body["Products"] if isinstance(body["Products"], list) else [body["Products"]])]
            found = {product: weights[f"{name} {product}"] for product in products}
            mandates[name] = {**body, "Weight": found if len(products) > 1 else found[products[0]]}
        return {**self._document_, "Mandates": mandates}

    @classmethod
    def _plain_(cls, value: Any) -> Any:
        """
        Writes parameters one way, since a value alone and a list of it mean the same.

        Args:
            value: The parameters, or a value of theirs.
        """
        if isinstance(value, dict): return {key: cls._plain_(each) for key, each in value.items()}
        return value[0] if isinstance(value, list) and len(value) == 1 else value

    def compare(self, parameters: list[Parameter]) -> None:
        """
        Refuses two mandates that would trade the same.

        Args:
            parameters: The resolved parameters of every mandate, in order, so that one that writes a default out is seen to equal another.

        Raises:
            ValueError: If two have the same strategy, product, timeframe, parameters and limits.
        """
        known = []
        for entry, each in zip(self.Mandates, parameters):
            traded = entry.Strategy, entry.Product, entry.Timeframe, entry.Limits, self._plain_(each.data)
            twin = next((name for name, other in known if other == traded), None)
            if twin is not None: raise self._refusal_(f"{twin} and {entry.Name} are the same")
            known.append((entry.Name, traded))

    def portfolio(self, parameters: list[Parameter]) -> Union[Parameter, None]:
        """
        Finds the portfolio of the run: the file's, else the one the mandates' own parameters ask for.

        Args:
            parameters: The resolved parameters of every mandate, in order.

        Raises:
            ValueError: If the file names none and the mandates ask for different ones.
        """
        if self.Portfolio is not None or not parameters: return self.Portfolio
        # What a mandate says about its own positions and tickers is not about the portfolio
        asked = [{key: value for key, value in (each.PortfolioManagement.data if each.PortfolioManagement else {}).items() if key not in ("PositionMode", "Tickers")} for each in parameters]
        other = next((place for place, each in enumerate(asked) if each != asked[0]), None)
        if other is not None: raise self._refusal_(f"{self.Mandates[0].Name} and {self.Mandates[other].Name} ask for different portfolios · name one in it")
        return parameters[0].PortfolioManagement

__all__ = ["EntryAPI", "PlanAPI"]