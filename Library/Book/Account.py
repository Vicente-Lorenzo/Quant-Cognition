"""The trading account: `AccountAPI`, the persisted account row with its balance, margin and leverage, and the enumerations of its type, margin mode, stop-out mode and environment."""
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
    """How the account holds positions: `Hedged` keeps buys and sells apart, `Netted` merges them into one per security."""

    Hedged = 0
    Netted = 1

class MarginMode(EnumerationAPI):
    """How the margin of the open positions is combined: `Sum` adds both sides, `Max` takes the larger side, `Net` takes the difference of the sides."""

    Sum = 0
    Max = 1
    Net = 2

class StopOutMode(EnumerationAPI):
    """Which positions a stop out closes: `Fair` the one ranked first by its priced value, `Smart` the same one but only the volume needed, `Loss` the one with the worst P&L, `All` every position."""

    Fair = 0
    Smart = 1
    Loss = 2
    All = 3

class Environment(EnumerationAPI):
    """Where the account lives: a real `Live` account or a `Demo`."""

    Live = 0
    Demo = 1

@dataclass
class AccountAPI(DatapointAPI):
    """
    One account of a provider, as the Book schema stores it.

    The balance, equity, credit and margin fields are in the account currency `Asset`. Provider, environment, account
    type and margin mode are accepted as names or members and kept as members.

    Attributes:
        UID: The identifier.
        Provider: The provider of the account.
        Number: The account number at the provider.
        Timestamp: When the figures were taken.
        Environment: Live or demo.
        AccountType: Hedged or netted.
        MarginMode: How margin is combined.
        Asset: The account currency.
        AssetDigits: The decimals of the account currency.
        Leverage: The leverage.
        Balance: The balance.
        Equity: The equity.
        Credit: The credit.
        MarginUsed: The margin in use.
        MarginFree: The margin left.
        MarginLevel: The equity over the margin used, in percent.
        MarginStopLevel: The margin level that triggers a stop out.
        Tracked: Whether the Book service mirrors the account.
    """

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
        """Returns the table columns and their types."""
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
        """
        Resolves the related provider and the enumerations, then loads the row.

        Args:
            db: The database, or None to stay in memory.
            migrate: Whether to create or alter the table.
            autoload: Whether to load the row at construction.
            autooverload: Whether to overwrite the fields with the loaded row.
            autosave: Whether to save the row at construction.
            provider: The provider, as a name or a member.
            environment: The environment, as a name or a member.
            account_type: The account type, as a name or a member.
            margin_mode: The margin mode, as a name or a member.
        """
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
        """
        Pulls the row and parses its enumerations back into members.

        Args:
            overload: Whether the row overwrites the fields.

        Returns:
            The row, or None when there is none.
        """
        row = super()._pull_(overload=overload)
        if row:
            self._environment_ = Environment.parse(row.get(self.ID.Environment))
            self._account_type_ = AccountType.parse(row.get(self.ID.AccountType))
            self._margin_mode_ = MarginMode.parse(row.get(self.ID.MarginMode))
        return row

    @property
    @overridefield
    def Provider(self) -> Union[ProviderAPI, None]:
        """Returns the provider."""
        return self._provider_
    @Provider.setter
    def Provider(self, val: Union[str, ProviderAPI, None]) -> None:
        """Sets the provider, loading it from the database; None is ignored."""
        if val is not None: self._provider_ = self._relate_(val, ProviderAPI, normalize=ProviderAPI.normalize, db=self._db_, autoload=True)

    @property
    @overridefield
    def Environment(self) -> Union[Environment, None]:
        """Returns the environment."""
        return self._environment_
    @Environment.setter
    def Environment(self, val: Union[Environment, str, None]) -> None:
        """Sets the environment from a name or a member."""
        self._environment_ = Environment.parse(val)

    @property
    @overridefield
    def AccountType(self) -> Union[AccountType, None]:
        """Returns the account type."""
        return self._account_type_
    @AccountType.setter
    def AccountType(self, val: Union[AccountType, str, None]) -> None:
        """Sets the account type from a name or a member."""
        self._account_type_ = AccountType.parse(val)

    @property
    @overridefield
    def MarginMode(self) -> Union[MarginMode, None]:
        """Returns the margin mode."""
        return self._margin_mode_
    @MarginMode.setter
    def MarginMode(self, val: Union[MarginMode, str, None]) -> None:
        """Sets the margin mode from a name or a member."""
        self._margin_mode_ = MarginMode.parse(val)

    @property
    def IsLive(self) -> bool:
        """Tells whether the account is live."""
        return self._environment_ == Environment.Live

    @property
    def IsDemo(self) -> bool:
        """Tells whether the account is a demo."""
        return self._environment_ == Environment.Demo

    @property
    def IsHedged(self) -> bool:
        """Tells whether the account is hedged."""
        return self._account_type_ == AccountType.Hedged

    @property
    def IsNetted(self) -> bool:
        """Tells whether the account is netted."""
        return self._account_type_ == AccountType.Netted

    @property
    def UnrealizedPnL(self) -> Union[float, None]:
        """Returns the equity less the balance, None when either is unknown."""
        if self.Equity is None or self.Balance is None: return None
        return self.Equity - self.Balance

    @property
    def UnrealizedReturn(self) -> Union[float, None]:
        """Returns the unrealized P&L over the balance, None when unknown or the balance is zero."""
        pnl = self.UnrealizedPnL
        if pnl is None or not self.Balance: return None
        return pnl / self.Balance

    @property
    def MarginUsage(self) -> Union[float, None]:
        """Returns the margin used over the equity, in percent."""
        if not self.Equity or self.MarginUsed is None: return None
        return self.MarginUsed / self.Equity * 100.0

    @property
    def FreeMarginRatio(self) -> Union[float, None]:
        """Returns the free margin over the equity."""
        if not self.Equity or self.MarginFree is None: return None
        return self.MarginFree / self.Equity

    @property
    def CreditRatio(self) -> Union[float, None]:
        """Returns the credit over the balance."""
        if not self.Balance or self.Credit is None: return None
        return self.Credit / self.Balance

    @classmethod
    def track(cls, db: DatabaseAPI, uids: list[int], tracked: bool, by: str) -> int:
        """
        Sets the tracked flag of accounts.

        Args:
            db: The database.
            uids: The accounts.
            tracked: Whether the Book service should mirror them.
            by: Who made the change.

        Returns:
            The number of accounts changed.
        """
        if not uids: return 0
        db.update(schema=cls.Schema, table=cls.Table, data={"Tracked": bool(tracked), "UpdatedAt": utc_now(), "UpdatedBy": by}, condition='"UID" = ANY(:uids:)', parameters={"uids": [int(uid) for uid in uids]})
        return len(uids)