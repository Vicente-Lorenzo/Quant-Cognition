from __future__ import annotations

import re
from typing import Union, ClassVar, TYPE_CHECKING
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataframe import pl
from Library.Utility.Enumeration import EnumerationAPI
from Library.Database.Dataclass import overridefield, coerce
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Universe.Category import CategoryAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Typing import MISSING
from Library.Universe.Universe import UniverseAPI

if TYPE_CHECKING: from Library.Database import DatabaseAPI

class ContractType(EnumerationAPI):

    Spot = 0
    CFD = 1
    Option = 2
    Future = 3
    Swap = 4

@dataclass
class TickerAPI(UniverseAPI):

    _FUTURES_PATTERNS_ = (re.compile(r"-F$"), re.compile(r"-[A-Z]{3}\d{2}$"), re.compile(r"(?:(?<=^[A-Z0-9])|(?<=^[A-Z0-9]{2})|(?<=^[A-Z0-9]{3}))[FGHJKMNQUVXZ]\d{1,2}$"), re.compile(r"\d!$"))
    _PREFIX_PATTERN_ = re.compile(r"^[^:]+:")
    _WHITESPACE_PATTERN_ = re.compile(r"\s+")
    _TRIM_PATTERN_ = re.compile(r"[#.+\-_]+$")
    _SUFFIX_LIST_ = sorted([".m", ".micro", ".pro", ".p", ".raw", ".ecn", ".s", ".std", ".i", ".ins", ".z", ".v", ".x", ".plus", "+", "-", "_sb", ".c", ".cfd"], key=len, reverse=True)

    Table: ClassVar[str] = "Ticker"

    UID: Union[str, None] = None
    Category: InitVar[Union[str, CategoryAPI, None]] = field(default=MISSING)
    BaseAsset: Union[str, None] = None
    BaseName: Union[str, None] = None
    QuoteAsset: Union[str, None] = None
    QuoteName: Union[str, None] = None
    Description: Union[str, None] = None

    _category_: Union[CategoryAPI, None] = field(default=None, init=False, repr=False)

    @property
    def Structure(self) -> dict:
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Category: ForeignKey(pl.String, reference=CategoryAPI.reference()),
            self.ID.BaseAsset: pl.String(),
            self.ID.BaseName: pl.String(),
            self.ID.QuoteAsset: pl.String(),
            self.ID.QuoteName: pl.String(),
            self.ID.Description: pl.String(),
            **super().Structure
        }

    @staticmethod
    def normalize(uid: str) -> str:
        uid = TickerAPI._PREFIX_PATTERN_.sub("", uid)
        uid = TickerAPI._WHITESPACE_PATTERN_.sub("", uid)
        uid = TickerAPI._TRIM_PATTERN_.sub("", uid)
        for pattern in TickerAPI._FUTURES_PATTERNS_: uid = pattern.sub("", uid)
        lower_uid = uid.lower()
        for suffix in TickerAPI._SUFFIX_LIST_:
            if lower_uid.endswith(suffix):
                uid = uid[:-len(suffix)]
                break
        return TickerAPI._TRIM_PATTERN_.sub("", uid).upper()

    @staticmethod
    def detect(uid: str) -> ContractType:
        for pattern in TickerAPI._FUTURES_PATTERNS_:
            if pattern.search(uid): return ContractType.Future
        return ContractType.Spot

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool,
                      category: Union[str, CategoryAPI, None]) -> None:
        if self.UID: self.UID = self.normalize(self.UID)
        category = coerce(category)
        self._category_ = self._relate_(category, CategoryAPI, db=db, migrate=migrate, autoload=autoload, autooverload=autooverload)
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    @property
    @overridefield
    def Category(self) -> Union[CategoryAPI, None]:
        return self._category_

    @Category.setter
    def Category(self, val: Union[str, CategoryAPI, None]) -> None:
        if val is not None: self._category_ = self._relate_(val, CategoryAPI, db=self._db_, autoload=True)

    def _pull_(self, overload: bool) -> Union[dict, None]:
        condition, parameters = None, None
        if not self.UID and self.Description:
            condition, parameters = '"Description" = :value:', {"value": self.Description}
        row = super()._pull_(overload=overload) if condition is None else self._fetch_(condition=condition, parameters=parameters, overload=overload)
        if not row and not condition:
            if self.BaseAsset is None and self.QuoteAsset is None:
                raise ValueError(f"Ticker '{self.UID}' not found in database and lacks required fields for creation.")
        return row

    @property
    def Upper(self) -> str:
        return self.UID.upper() if self.UID else ""

    @property
    def Lower(self) -> str:
        return self.UID.lower() if self.UID else ""

    @property
    def Dashed(self) -> Union[str, None]:
        return f"{self.BaseAsset}-{self.QuoteAsset}" if self.BaseAsset and self.QuoteAsset else None

    @property
    def Slashed(self) -> Union[str, None]:
        return f"{self.BaseAsset}/{self.QuoteAsset}" if self.BaseAsset and self.QuoteAsset else None

    @property
    def Underscored(self) -> Union[str, None]:
        return f"{self.BaseAsset}_{self.QuoteAsset}" if self.BaseAsset and self.QuoteAsset else None

    @property
    def Unit(self) -> Union[str, None]:
        return self.BaseAsset if self.BaseAsset and self.BaseAsset.isalpha() else self.UID

    @classmethod
    def categorize(cls, db: DatabaseAPI, tickers: list[str], category: str, by: str) -> int:
        if not tickers: return 0
        if db.first(schema=CategoryAPI.Schema, table=CategoryAPI.Table, condition='"UID" = :uid:', parameters={"uid": category}) is None: raise ValueError(f"Ticker Categorize: Failed · Unknown category {category}")
        db.update(schema=cls.Schema, table=cls.Table, data={"Category": category, "UpdatedAt": utc_now(), "UpdatedBy": by}, condition='"UID" = ANY(:tickers:)', parameters={"tickers": list(tickers)})
        return len(tickers)