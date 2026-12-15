"""Entry point: keeps the Universe tables (providers, tickers, categories, securities and contracts) in step with each demo broker's symbol catalog, daily and whenever the broker announces a change."""
import sys
import time
import threading
from pathlib import Path
from datetime import datetime
from contextlib import ExitStack
from typing import Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI, QueryAPI
from Library.Database.Dataframe import pl
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Universe.Category import CategoryAPI
from Library.Universe.Contract import ContractAPI
from Library.Universe.Provider import ProviderAPI, Platform
from Library.Universe.Security import SecurityAPI, SecurityStatus
from Library.Universe.Ticker import TickerAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Typing import MISSING, Missing
from Script.Data.Service import DataServiceAPI

class UniverseServiceAPI(DataServiceAPI):
    """The long-running service that synchronizes every broker's symbol catalog into the Universe tables."""

    def __init__(self, *, database: str = "Quant", credential: str = "cTrader ID", vault: Union[str, Missing] = MISSING, interval: float = 86_400.0, pause: float = 60.0) -> None:
        """
        Args:
            database: The database to store into.
            credential: The name of the Spotware credential in the vault.
            vault: The database holding the vault; the same as `database` when missing.
            interval: Seconds between two scheduled syncs.
            pause: Seconds between two looks at the schedule and the broker's change flag.
        """
        super().__init__(database=database, credential=credential, vault=vault)
        self._interval_ = interval
        self._pause_ = pause
        self._changed_ = threading.Event()

    @staticmethod
    def by() -> str:
        """Returns the name this service stamps in `UpdatedBy`."""
        return "Universe"

    @staticmethod
    def provider(db: PostgresDatabaseAPI, broker: str) -> str:
        """Returns the provider UID of a broker, creating its row when absent.

        Args:
            db: The open database.
            broker: The broker's name.

        Returns:
            The UID, the normalized broker followed by the platform.
        """
        abbreviation = ProviderAPI.normalize(broker)
        uid = f"{abbreviation}({Platform.cTrader.name})"
        if db.first(schema=ProviderAPI.Schema, table=ProviderAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid}) is None:
            db.upsert(schema=ProviderAPI.Schema, table=ProviderAPI.Table, data=[{"UID": uid, "Name": broker, "Abbreviation": abbreviation, "Platform": Platform.cTrader.name, "UpdatedAt": utc_now(), "UpdatedBy": UniverseServiceAPI.by()}], key=["UID"])
        return uid

    @staticmethod
    def _categories_(db: PostgresDatabaseAPI, frame: pl.DataFrame, tickers: dict, at: datetime, by: str) -> dict:
        """Classifies the tickers that have no category yet and stores the categories that are new.

        Args:
            db: The open database.
            frame: The active catalog.
            tickers: Ticker UID to its stored category.
            at: The time stamped on new rows.
            by: The name stamped on new rows.

        Returns:
            Ticker UID to the category UID assigned.
        """
        known = {row["UID"] for row in db.records(schema=CategoryAPI.Schema, table=CategoryAPI.Table, columns=["UID"])}
        assigned, fresh = {}, {}
        for row in frame.iter_rows(named=True):
            uid = TickerAPI.normalize(row["Ticker"])
            if tickers.get(uid): continue
            category = CategoryAPI.classify(row["Primary"], base=row["BaseName"], quote=row["QuoteName"], country=row["Country"]) if row["Primary"] else None
            if category is None: continue
            assigned[uid] = category.UID
            if category.UID not in known: fresh[category.UID] = {"UID": category.UID, "Primary": category.Primary, "Secondary": category.Secondary, "Alternative": category.Alternative, "UpdatedAt": at, "UpdatedBy": by}
        if fresh: db.upsert(schema=CategoryAPI.Schema, table=CategoryAPI.Table, data=list(fresh.values()), key=["UID"])
        return assigned

    @staticmethod
    def _owners_(db: PostgresDatabaseAPI) -> dict:
        """Returns, per ticker, the provider of its first stored security: the provider that owns the ticker's description."""
        query = QueryAPI(f'SELECT DISTINCT ON ("Ticker") "Ticker", "Provider" FROM {db._target_(SecurityAPI.Schema, SecurityAPI.Table)} ORDER BY "Ticker", "UID"')
        return {row["Ticker"]: row["Provider"] for row in db.executeone(query).fetchall(legacy=False).to_dicts()}

    @staticmethod
    def _tickers_(db: PostgresDatabaseAPI, frame: pl.DataFrame, tickers: dict, assigned: dict, owners: dict, provider: str, at: datetime, by: str) -> None:
        """Upserts the tickers of a catalog.

        A ticker owned by another provider only receives a category; one with a category keeps it and has its description refreshed; any other is created or completed with its assigned category.

        Args:
            db: The open database.
            frame: The active catalog.
            tickers: Ticker UID to its stored category.
            assigned: Ticker UID to the category just assigned.
            owners: Ticker UID to the owning provider.
            provider: The provider being synchronized.
            at: The time stamped on the rows.
            by: The name stamped on the rows.
        """
        described, created, categorized = {}, {}, {}
        for row in frame.iter_rows(named=True):
            uid = TickerAPI.normalize(row["Ticker"])
            values = {"UID": uid, "BaseAsset": row["BaseAsset"], "BaseName": row["BaseName"], "QuoteAsset": row["QuoteAsset"], "QuoteName": row["QuoteName"], "Description": row["Description"], "UpdatedAt": at, "UpdatedBy": by}
            if owners.get(uid, provider) != provider:
                if assigned.get(uid): categorized[uid] = {"UID": uid, "Category": assigned[uid], "UpdatedAt": at, "UpdatedBy": by}
            elif tickers.get(uid): described[uid] = values
            else: created[uid] = {**values, "Category": assigned.get(uid)}
        if described: db.upsert(schema=TickerAPI.Schema, table=TickerAPI.Table, data=list(described.values()), key=["UID"])
        if created: db.upsert(schema=TickerAPI.Schema, table=TickerAPI.Table, data=list(created.values()), key=["UID"])
        if categorized: db.upsert(schema=TickerAPI.Schema, table=TickerAPI.Table, data=list(categorized.values()), key=["UID"])

    @staticmethod
    def _securities_(db: PostgresDatabaseAPI, provider: str, frame: pl.DataFrame, at: datetime, by: str) -> dict:
        """Upserts the securities of a provider: new ones are untracked, known ones are written only when their symbol or status changed.

        Args:
            db: The open database.
            provider: The provider UID.
            frame: The active catalog.
            at: The time stamped on the rows.
            by: The name stamped on the rows.

        Returns:
            Symbol to security UID, for every stored security of the provider.
        """
        stored = {(row["Ticker"], row["Type"]): row for row in db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, condition='"Provider" = :provider:', parameters={"provider": provider})}
        updated, created = [], []
        for row in frame.iter_rows(named=True):
            key = (TickerAPI.normalize(row["Ticker"]), row["Type"])
            values = {"Provider": provider, "Ticker": key[0], "Type": key[1], "Symbol": row["Symbol"], "Status": row["Status"], "UpdatedAt": at, "UpdatedBy": by}
            if key in stored:
                if stored[key]["Symbol"] != row["Symbol"] or stored[key]["Status"] != row["Status"]: updated.append(values)
            else: created.append({**values, "Tracked": False})
        if updated: db.upsert(schema=SecurityAPI.Schema, table=SecurityAPI.Table, data=updated, key=["Provider", "Ticker", "Type"])
        if created: db.upsert(schema=SecurityAPI.Schema, table=SecurityAPI.Table, data=created, key=["Provider", "Ticker", "Type"])
        return {row["Symbol"]: row["UID"] for row in db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, columns=["UID", "Symbol"], condition='"Provider" = :provider:', parameters={"provider": provider})}

    @staticmethod
    def _archive_(db: PostgresDatabaseAPI, provider: str, frame: pl.DataFrame, at: datetime, by: str) -> int:
        """Marks as archived the stored securities that the catalog lists as archived.

        Args:
            db: The open database.
            provider: The provider UID.
            frame: The whole catalog, archived included.
            at: The time stamped on the rows.
            by: The name stamped on the rows.

        Returns:
            The number of securities newly archived.
        """
        symbols = frame.filter(pl.col("Status") == SecurityStatus.Archived.name)["Symbol"].to_list()
        if not symbols: return 0
        stored = db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, condition='"Provider" = :provider:', parameters={"provider": provider})
        archived = [{"Provider": row["Provider"], "Ticker": row["Ticker"], "Type": row["Type"], "Status": SecurityStatus.Archived.name, "UpdatedAt": at, "UpdatedBy": by} for row in stored if row["Symbol"] in set(symbols) and row["Status"] != SecurityStatus.Archived.name]
        if archived: db.upsert(schema=SecurityAPI.Schema, table=SecurityAPI.Table, data=archived, key=["Provider", "Ticker", "Type"])
        return len(archived)

    @staticmethod
    def _contracts_(db: PostgresDatabaseAPI, frame: pl.DataFrame, securities: dict, at: datetime, by: str) -> int:
        """Revises the contract specification of each security of the catalog.

        Args:
            db: The open database.
            frame: The active catalog.
            securities: Symbol to security UID.
            at: The time stamped on the rows.
            by: The name stamped on the rows.

        Returns:
            The number of contracts that were revised.
        """
        revised = 0
        for row in frame.iter_rows(named=True):
            security = securities.get(row["Symbol"])
            if security is not None and ContractAPI.revise(db, security, row, at, by) is not None: revised += 1
        return revised

    @classmethod
    def sync(cls, db: PostgresDatabaseAPI, broker: str, catalog: pl.DataFrame, at: Union[datetime, Missing] = MISSING) -> dict:
        """Writes a broker's catalog into the Universe tables.

        Args:
            db: The open database.
            broker: The broker's name.
            catalog: The broker's catalog, archived symbols included.
            at: The time to stamp; now when missing.

        Returns:
            The provider, the active symbol count and the counts of created tickers, revised contracts and archived securities.
        """
        at, by = utc_now() if at is MISSING else at, cls.by()
        provider = cls.provider(db, broker)
        current = catalog.filter(pl.col("Status") != SecurityStatus.Archived.name)
        tickers = {row["UID"]: row["Category"] for row in db.records(schema=TickerAPI.Schema, table=TickerAPI.Table, columns=["UID", "Category"])}
        assigned = cls._categories_(db, current, tickers, at, by)
        cls._tickers_(db, current, tickers, assigned, cls._owners_(db), provider, at, by)
        securities = cls._securities_(db, provider, current, at, by)
        archived = cls._archive_(db, provider, catalog, at, by)
        revised = cls._contracts_(db, current, securities, at, by)
        return {"Provider": provider, "Symbols": current.height, "Created": sum(1 for uid in assigned if uid not in tickers), "Revised": revised, "Archived": archived}

    def _refresh_(self, api, broker: str) -> dict:
        """Downloads a broker's catalog and synchronizes it.

        Args:
            api: The broker client.
            broker: The broker's name.

        Returns:
            The outcome of `sync`.
        """
        catalog = api.universe.catalog(archived=True, legacy=False)
        with PostgresDatabaseAPI(database=self._database_) as db: outcome = self.sync(db, broker, catalog)
        self._log_.info(lambda: f"Universe Sync: Completed ({outcome['Provider']}) · {outcome['Symbols']} Symbols · {outcome['Created']} New Tickers · {outcome['Revised']} Revised Contracts · {outcome['Archived']} Archived")
        return outcome

    def work(self) -> None:
        """Synchronizes every broker once, then again every `interval` seconds or when a broker announces a change, until stopped.

        Raises:
            LookupError: When no demo account names its broker.
        """
        brokers = self.brokers()
        if not brokers: raise LookupError("Universe Service: Failed · No demo account names its broker")
        with ExitStack() as stack:
            clients = {broker: stack.enter_context(self.client(int(account["AccountId"]))) for broker, account in brokers.items()}
            for broker, api in clients.items(): self._refresh_(api, broker)
            self.ready(" · ".join(brokers))
            # The broker's change notification only sets a flag; the sync itself runs on this thread
            for api in clients.values(): stack.callback(api.universe.changes(lambda symbols: self._changed_.set()))
            last = time.monotonic()
            while not self.stopped(self._pause_):
                due = time.monotonic() - last >= self._interval_
                if not (due or self._changed_.is_set()): continue
                self._changed_.clear()
                for broker, api in clients.items():
                    try: self._refresh_(api, broker)
                    except Exception as error: self._log_.failure(lambda error=error, broker=broker: f"Universe Sync: Failed ({broker}) · {error}")
                last = time.monotonic()

def main(database="Quant") -> int:
    """Runs the Universe service.

    Args:
        database: The database to store into.

    Returns:
        The exit code of the service.
    """
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        return UniverseServiceAPI(database=database).serve()

if __name__ == "__main__":
    raise SystemExit(main())