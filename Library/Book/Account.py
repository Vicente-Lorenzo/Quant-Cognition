from __future__ import annotations

from datetime import datetime
from typing import Union, ClassVar, TYPE_CHECKING
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataframe import pl
from Library.Database.Database import PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Book.Book import BookAPI
from Library.Database.Dataclass import overridefield, coerce
from Library.Utility.Enumeration import EnumerationAPI
from Library.Universe.Provider import ProviderAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Typing import MISSING

if TYPE_CHECKING: from Library.Database import DatabaseAPI

class AccountType(EnumerationAPI):

    Hedged = 0
    Netted = 1

class MarginMode(EnumerationAPI):

    Sum = 0
    Max = 1
    Net = 2

class StopOutMode(EnumerationAPI):

    Fair = 0
    Smart = 1
    Loss = 2
    All = 3

class Environment(EnumerationAPI):

    Live = 0
    Demo = 1

@dataclass
class AccountAPI(DatapointAPI):

    Schema: ClassVar[str] = BookAPI.Schema
    Table: ClassVar[str] = "Account"

    UID: Union[int, None] = None
    Provider: InitVar[Union[str, ProviderAPI, None]] = field(default=MISSING)
    Number: Union[int, None] = None
    Timestamp: Union[datetime, None] = None
    Environment: InitVar[Union[Environment, str, None]] = field(default=MISSING)
    AccountType: InitVar[Union[AccountType, str, None]] = field(default=MISSING)
    MarginMode: InitVar[Union[MarginMode, str, None]] = field(default=MISSING)
    Asset: Union[str, None] = None
    AssetDigits: Union[int, None] = None
    Leverage: Union[float, None] = None
    Balance: Union[float, None] = None
    Equity: Union[float, None] = None
    Credit: Union[float, None] = None
    MarginUsed: Union[float, None] = None
    MarginFree: Union[float, None] = None
    MarginLevel: Union[float, None] = None
    MarginStopLevel: Union[float, None] = None
    Tracked: Union[bool, None] = None

    _provider_: Union[ProviderAPI, None] = field(default=None, init=False, repr=False)
    _environment_: Union[Environment, None] = field(default=None, init=False, repr=False)
    _account_type_: Union[AccountType, None] = field(default=None, init=False, repr=False)
    _margin_mode_: Union[MarginMode, None] = field(default=None, init=False, repr=False)

    @property
    def Structure(self) -> dict:
        return {
            self.ID.UID: PrimaryKey(pl.Int64),
            self.ID.Provider: ForeignKey(pl.String, reference=ProviderAPI.reference()),
            self.ID.Number: pl.Int64(),
            self.ID.Timestamp: pl.Datetime(),
            self.ID.Environment: pl.String(),
            self.ID.AccountType: pl.String(),
            self.ID.MarginMode: pl.String(),
            self.ID.Asset: pl.String(),
            self.ID.AssetDigits: pl.Int64(),
            self.ID.Leverage: pl.Float64(),
            self.ID.Balance: pl.Float64(),
            self.ID.Equity: pl.Float64(),
            self.ID.Credit: pl.Float64(),
            self.ID.MarginUsed: pl.Float64(),
            self.ID.MarginFree: pl.Float64(),
            self.ID.MarginLevel: pl.Float64(),
            self.ID.MarginStopLevel: pl.Float64(),
            self.ID.Tracked: pl.Boolean(),
            **super().Structure
        }

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool,
                      provider: Union[str, ProviderAPI, None],
                      environment: Union[Environment, str, None],
                      account_type: Union[AccountType, str, None],
                      margin_mode: Union[MarginMode, str, None]) -> None:
        provider = coerce(provider)
        environment = coerce(environment)
        account_type = coerce(account_type)
        margin_mode = coerce(margin_mode)
        self._provider_ = self._relate_(provider, ProviderAPI, normalize=ProviderAPI.normalize, db=db, migrate=migrate, autoload=autoload, autooverload=autooverload)
        self._environment_ = Environment.parse(environment) if environment is not MISSING else None
        self._account_type_ = AccountType.parse(account_type) if account_type is not MISSING else None
        self._margin_mode_ = MarginMode.parse(margin_mode) if margin_mode is not MISSING else None
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    def _pull_(self, overload: bool) -> Union[dict, None]:
        row = super()._pull_(overload=overload)
        if row:
            self._environment_ = Environment.parse(row.get(self.ID.Environment))
            self._account_type_ = AccountType.parse(row.get(self.ID.AccountType))
            self._margin_mode_ = MarginMode.parse(row.get(self.ID.MarginMode))
        return row

    @property
    @overridefield
    def Provider(self) -> Union[ProviderAPI, None]:
        return self._provider_
    @Provider.setter
    def Provider(self, val: Union[str, ProviderAPI, None]) -> None:
        if val is not None: self._provider_ = self._relate_(val, ProviderAPI, normalize=ProviderAPI.normalize, db=self._db_, autoload=True)

    @property
    @overridefield
    def Environment(self) -> Union[Environment, None]:
        return self._environment_
    @Environment.setter
    def Environment(self, val: Union[Environment, str, None]) -> None:
        self._environment_ = Environment.parse(val)

    @property
    @overridefield
    def AccountType(self) -> Union[AccountType, None]:
        return self._account_type_
    @AccountType.setter
    def AccountType(self, val: Union[AccountType, str, None]) -> None:
        self._account_type_ = AccountType.parse(val)

    @property
    @overridefield
    def MarginMode(self) -> Union[MarginMode, None]:
        return self._margin_mode_
    @MarginMode.setter
    def MarginMode(self, val: Union[MarginMode, str, None]) -> None:
        self._margin_mode_ = MarginMode.parse(val)

    @property
    def IsLive(self) -> bool:
        return self._environment_ == Environment.Live

    @property
    def IsDemo(self) -> bool:
        return self._environment_ == Environment.Demo

    @property
    def IsHedged(self) -> bool:
        return self._account_type_ == AccountType.Hedged

    @property
    def IsNetted(self) -> bool:
        return self._account_type_ == AccountType.Netted

    @property
    def UnrealizedPnL(self) -> Union[float, None]:
        if self.Equity is None or self.Balance is None: return None
        return self.Equity - self.Balance

    @property
    def UnrealizedReturn(self) -> Union[float, None]:
        pnl = self.UnrealizedPnL
        if pnl is None or not self.Balance: return None
        return pnl / self.Balance

    @property
    def MarginUsage(self) -> Union[float, None]:
        if not self.Equity or self.MarginUsed is None: return None
        return self.MarginUsed / self.Equity * 100.0

    @property
    def FreeMarginRatio(self) -> Union[float, None]:
        if not self.Equity or self.MarginFree is None: return None
        return self.MarginFree / self.Equity

    @property
    def CreditRatio(self) -> Union[float, None]:
        if not self.Balance or self.Credit is None: return None
        return self.Credit / self.Balance

    @classmethod
    def track(cls, db: DatabaseAPI, uids: list[int], tracked: bool, by: str) -> int:
        if not uids: return 0
        db.update(schema=cls.Schema, table=cls.Table, data={"Tracked": bool(tracked), "UpdatedAt": utc_now(), "UpdatedBy": by}, condition='"UID" = ANY(:uids:)', parameters={"uids": [int(uid) for uid in uids]})
        return len(uids)