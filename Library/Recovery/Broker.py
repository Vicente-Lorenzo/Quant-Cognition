from datetime import datetime
from typing import Union

from Library.Credential import VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Spotware import SpotwareAPI
from Library.Spotware.Token import TokenAPI

class BrokerAPI:

    def __init__(self, *, database: str = "Quant", credential: str = "cTrader ID") -> None:
        self._database_ = database
        self._credential_ = credential
        self._vault_ = VaultAPI(database=database, refreshers={"Spotware": TokenAPI.refresh})
        self._token_: Union[str, None] = None

    @staticmethod
    def masked(number: Union[int, str, None]) -> str:
        text = str(number or "")
        return f"…{text[-3:]}" if text else "…"

    def _values_(self) -> dict:
        values = self._vault_.resolve(service="Spotware", name=self._credential_, by=self._vault_.administrator())
        if values is None: raise LookupError(f"Broker Credential: Failed · No Spotware · {self._credential_} credential in the vault")
        return values

    def _renew_(self) -> str:
        administrator = self._vault_.administrator()
        row = next((row for row in self._vault_.credentials(service="Spotware", by=administrator) if row["Name"] == self._credential_), None)
        if row is None: raise LookupError(f"Broker Renew: Failed · No Spotware · {self._credential_} credential in the vault")
        with PostgresDatabaseAPI(database=self._database_) as db:
            db.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")
            try:
                stored = TokenAPI.plain(self._values_().get("AccessToken"))
                if stored == self._token_: self._vault_.rotate(row["UID"])
                self._token_ = TokenAPI.plain(self._values_().get("AccessToken"))
            finally: db.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")
        return self._token_

    def account(self, number: int) -> dict:
        for account in self._values_().get("Accounts") or []:
            if int(account.get("AccountId") or 0) == int(number) or int(account.get("Login") or 0) == int(number): return account
        raise LookupError(f"Broker Account: Failed · {self.masked(number)} is not reached by the {self._credential_} credential")

    def client(self, number: int) -> SpotwareAPI:
        values, account = self._values_(), self.account(number)
        self._token_ = TokenAPI.plain(values.get("AccessToken"))
        host = "live.ctraderapi.com" if account.get("Live") else "demo.ctraderapi.com"
        return SpotwareAPI.of(values, account=int(account["AccountId"]), renew=self._renew_, host=host)

    @staticmethod
    def read(client: SpotwareAPI, since: datetime) -> dict:
        return {
            "Positions": client.book.positions(legacy=False).to_dicts(),
            "Orders": client.book.orders(legacy=False).to_dicts(),
            "History": client.book.orders(start=since, legacy=False).to_dicts(),
            "Deals": client.book.deals(since, legacy=False).to_dicts()
        }