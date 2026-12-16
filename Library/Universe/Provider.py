"""The data providers: trading platforms and brokers, identified by abbreviation and platform."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey
from Library.Database.Datapoint import DatapointAPI
from Library.Universe.Universe import UniverseAPI
from Library.Utility.Enumeration import EnumerationAPI

if TYPE_CHECKING: from Library.Database.Database import DatabaseAPI

class Platform(EnumerationAPI):
    """The trading platform a provider runs on."""

    cTrader = 0
    MetaTrader4 = 1
    MetaTrader5 = 2
    NinjaTrader = 3
    QuantConnect = 4
    API = 5

@dataclass
class ProviderAPI(DatapointAPI):
    """A provider row, identified by `Abbreviation(Platform)`.

    Args:
        UID: The identifier; built from the abbreviation and the platform when missing.
        Name: The provider's name.
        Abbreviation: The short name.
        Platform: The trading platform.
    """

    Schema: ClassVar[str] = UniverseAPI.Schema
    Table: ClassVar[str] = "Provider"

    UID: Union[str, None] = None
    Name: Union[str, None] = None
    Abbreviation: Union[str, None] = None
    Platform: Union[Platform, str, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Name: pl.String(),
            self.ID.Abbreviation: pl.String(),
            self.ID.Platform: pl.String(),
            **super().Structure
        }

    @staticmethod
    def normalize(name: str) -> str:
        """Turns a provider name into its compact form: hyphens read as spaces, a trailing Demo or Live dropped and the spaces removed."""
        name = name.replace("-", " ")
        for suffix in (" Demo", " Live"):
            if name.endswith(suffix):
                name = name[:-len(suffix)]
        return name.replace(" ", "")

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """Reads the platform, builds the UID from the abbreviation and the platform when it is missing, then binds the database."""
        self.Platform = Platform.parse(self.Platform)
        if self.Abbreviation and self.Platform and not self.UID:
            self.UID = f"{self.Abbreviation}({self.Platform.name})"
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    def _pull_(self, overload: bool) -> Union[dict, None]:
        """Fills the record from the row whose UID, abbreviation or name matches any of its identifying fields, or whose abbreviation starts the UID.

        Args:
            overload: If True, stored values replace the record's; otherwise they only fill empty ones.

        Returns:
            The stored row, or None when no field identifies one.

        Raises:
            ValueError: When nothing is stored and the platform or the abbreviation is missing.
        """
        clauses, params = [], {}
        if self.UID:
            clauses.append('"UID" = :uid: OR "Abbreviation" = :uid: OR "Name" = :uid: OR POSITION("Abbreviation" IN :uid:) = 1')
            params["uid"] = self.UID
        if self.Name:
            clauses.append('"Name" = :name:')
            params["name"] = self.Name
        if self.Abbreviation:
            clauses.append('"Abbreviation" = :abbr:')
            params["abbr"] = self.Abbreviation
        if not clauses: return None
        row = self._fetch_(condition=" OR ".join(clauses), parameters=params, overload=overload)
        if row:
            self.UID = row.get("UID", self.UID)
            self.Platform = Platform.parse(self.Platform)
        elif self.Platform is None or self.Abbreviation is None:
            raise ValueError(f"Provider '{self.UID or self.Name or self.Abbreviation}' not found in database and lacks required fields for creation.")
        return row