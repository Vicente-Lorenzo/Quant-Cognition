"""The instrument category: a primary class (Forex, Index and so on), a secondary class and the family they belong to."""
from __future__ import annotations

from dataclasses import dataclass
from typing_extensions import Self
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey
from Library.Database.Datapoint import DatapointAPI
from Library.Universe.Universe import UniverseAPI
from Library.Utility.Datetime import utc_now

if TYPE_CHECKING: from Library.Database.Database import DatabaseAPI

@dataclass
class CategoryAPI(DatapointAPI):
    """A category row, identified by `Primary(Secondary)` when it has a secondary class.

    Args:
        UID: The identifier; built from the primary and secondary classes when missing.
        Primary: The primary class, such as Forex or Stock.
        Secondary: The secondary class, such as Major or a country.
        Alternative: The family, such as Currency or Equity.
    """

    Schema: ClassVar[str] = UniverseAPI.Schema
    Table: ClassVar[str] = "Category"

    UID: Union[str, None] = None
    Primary: Union[str, None] = None
    Secondary: Union[str, None] = None
    Alternative: Union[str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Primary: pl.String(),
            self.ID.Secondary: pl.String(),
            self.ID.Alternative: pl.String(),
            **super().Structure
        }

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """Builds the UID from the primary and secondary classes when it is missing, then binds the database."""
        if not self.UID and self.Primary and self.Secondary:
            self.UID = f"{self.Primary}({self.Secondary})"
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    def _pull_(self, overload: bool) -> Union[dict, None]:
        """Fills the record from the row matching its UID (also against the other three columns) or its primary and secondary classes.

        Args:
            overload: If True, stored values replace the record's; otherwise they only fill empty ones.

        Returns:
            The stored row, or None when there is no database or no key.

        Raises:
            ValueError: When nothing is stored and the primary or secondary class is missing.
        """
        if self._db_ is None: return None
        if not self.UID and not self.Primary: return None
        condition, parameters = None, None
        if self.UID:
            condition = '"UID" = :value: OR "Primary" = :value: OR "Secondary" = :value: OR "Alternative" = :value:'
            parameters = {"value": self.UID}
        elif self.Primary and self.Secondary:
            condition = '"Primary" = :primary: AND "Secondary" = :secondary:'
            parameters = {"primary": self.Primary, "secondary": self.Secondary}
        row = super()._pull_(overload=overload) if condition is None else self._fetch_(condition=condition, parameters=parameters, overload=overload)
        if not row and not condition:
            if self.Primary is None or self.Secondary is None:
                raise ValueError(f"Category '{self.UID or self.Primary}' not found in database and lacks required fields for creation.")
        return row

    @staticmethod
    def _majors_() -> frozenset:
        """Returns the eight major currencies."""
        return frozenset(("USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"))

    @staticmethod
    def _region_(currency: Union[str, None]) -> Union[str, None]:
        """Maps a currency to its region.

        Returns:
            AMER, EMEA or APAC, or None for any other currency.
        """
        for region, currencies in (("AMER", ("USD", "CAD", "BRL", "MXN")), ("EMEA", ("EUR", "GBP", "CHF", "NOK", "SEK", "PLN", "ZAR")), ("APAC", ("JPY", "AUD", "NZD", "HKD", "SGD"))):
            if currency in currencies: return region
        return None

    @staticmethod
    def _family_(primary: str) -> Union[str, None]:
        """Maps a primary class to its family.

        Returns:
            Currency, Equity or Commodity, or None for any other class.
        """
        return {"Forex": "Currency", "Crypto": "Currency", "Index": "Equity", "Stock": "Equity", "ETF": "Equity", "Metal": "Commodity", "Energy": "Commodity"}.get(primary)

    @classmethod
    def classify(cls, primary: str, base: Union[str, None] = None, quote: Union[str, None] = None, country: Union[str, None] = None) -> Self:
        """Derives the category of an instrument from its class and its assets.

        Args:
            primary: The primary class.
            base: The base asset.
            quote: The quote asset.
            country: The country, the secondary class of a stock or an ETF.

        Returns:
            The category; a Forex pair is Major with USD on a side and both currencies major, Minor with both major and no USD, and Exotic otherwise.
        """
        alternative = cls._family_(primary)
        match primary:
            case "Forex":
                majors = cls._majors_()
                secondary = ("Major" if "USD" in (base, quote) else "Minor") if base in majors and quote in majors else "Exotic"
            case "Metal": secondary = "Major" if quote in ("USD", "EUR") else "Minor"
            case "Crypto": secondary = "Major" if base in ("BTC", "ETH") else "Minor"
            case "Energy": secondary = "Major"
            case "Index":
                if quote == "INDEX": secondary, alternative = cls._region_(base), "Currency"
                else: secondary = cls._region_(quote)
            case "Stock" | "ETF": secondary = country
            case _: secondary = None
        uid = f"{primary}({secondary})" if secondary else primary
        if primary == "Index" and secondary: uid += alternative
        return cls(UID=uid, Primary=primary, Secondary=secondary, Alternative=alternative)

    @classmethod
    def store(cls, db: DatabaseAPI, primary: str, secondary: Union[str, None], alternative: Union[str, None], by: str) -> str:
        """Inserts or updates a category.

        Args:
            db: The database.
            primary: The primary class.
            secondary: The secondary class, if any.
            alternative: The family, if any.
            by: Who made the change.

        Returns:
            The category's UID.

        Raises:
            ValueError: When the primary class is empty.
        """
        if not primary or not primary.strip(): raise ValueError("Category Store: Failed · A category needs a primary class")
        primary, secondary, alternative = primary.strip(), (secondary or "").strip() or None, (alternative or "").strip() or None
        uid = f"{primary}({secondary})" if secondary else primary
        db.upsert(schema=cls.Schema, table=cls.Table, data=[{"UID": uid, "Primary": primary, "Secondary": secondary, "Alternative": alternative, "UpdatedAt": utc_now(), "UpdatedBy": by}], key=["UID"])
        return uid