"""The Open API client of a broker account, from the credential in the vault."""
from datetime import datetime
from typing import Union

from Library.Credential import VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Spotware import SpotwareAPI
from Library.Spotware.Token import TokenAPI

class BrokerAPI:
    """Opens Spotware Open API clients for the accounts a vault credential reaches, renewing the access token when the broker refuses it.

    Args:
        database: The database holding the vault.
        credential: The name of the Spotware credential.
    """

    def __init__(self, *, database: str = "Quant", credential: str = "cTrader ID") -> None:
        """Binds the vault, with the Spotware token refresher."""
        self._database_ = database
        self._credential_ = credential
        self._vault_ = VaultAPI(database=database, refreshers={"Spotware": TokenAPI.refresh})

    @staticmethod
    def masked(number: Union[int, str, None]) -> str:
        """Shortens an account number to its last three digits, for logs."""
        text = str(number or "")
        return f"…{text[-3:]}" if text else "…"

    def _values_(self) -> dict:
        """Reads the credential's values from the vault.

        Raises:
            LookupError: When the vault has no such credential.
        """
        values = self._vault_.resolve(service="Spotware", name=self._credential_, by=self._vault_.administrator())
        if values is None: raise LookupError(f"Broker Credential: Failed · No Spotware · {self._credential_} credential in the vault")
        return values

    def _renew_(self, refused: Union[str, None]) -> str:
        """Renews the access token.

        Under a database lock per credential, the stored token is rotated only when it is still the refused one, so concurrent callers do not rotate it twice; either way the current token is returned.

        Args:
            refused: The access token the broker refused.

        Returns:
            The current access token.

        Raises:
            LookupError: When the vault has no such credential.
        """
        administrator = self._vault_.administrator()
        row = next((row for row in self._vault_.credentials(service="Spotware", by=administrator) if row["Name"] == self._credential_), None)
        if row is None: raise LookupError(f"Broker Renew: Failed · No Spotware · {self._credential_} credential in the vault")
        with PostgresDatabaseAPI(database=self._database_) as db:
            db.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")
            try:
                if TokenAPI.plain(self._values_().get("AccessToken")) == refused: self._vault_.rotate(row["UID"])
                return TokenAPI.plain(self._values_().get("AccessToken"))
            finally: db.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")

    def account(self, number: int) -> dict:
        """Finds an account of the credential by its account id or its login.

        Raises:
            LookupError: When the credential does not reach the account.
        """
        for account in self._values_().get("Accounts") or []:
            if int(account.get("AccountId") or 0) == int(number) or int(account.get("Login") or 0) == int(number): return account
        raise LookupError(f"Broker Account: Failed · {self.masked(number)} is not reached by the {self._credential_} credential")

    def client(self, number: int) -> SpotwareAPI:
        """Opens a client for an account, on the live or the demo host as the account requires.

        Args:
            number: The account id or login.
        """
        values, account = self._values_(), self.account(number)
        host = "live.ctraderapi.com" if account.get("Live") else "demo.ctraderapi.com"
        return SpotwareAPI.of(values, account=int(account["AccountId"]), renew=self._renew_, host=host)

    @staticmethod
    def read(client: SpotwareAPI, since: datetime) -> dict:
        """Reads the broker's picture of an account.

        Args:
            client: The account's client.
            since: The start of the history and deals.

        Returns:
            The open positions, the pending orders, the order history and the deals, each a list of dictionaries.
        """
        return {
            "Positions": client.book.positions(legacy=False).to_dicts(),
            "Orders": client.book.orders(legacy=False).to_dicts(),
            "History": client.book.orders(start=since, legacy=False).to_dicts(),
            "Deals": client.book.deals(since, legacy=False).to_dicts()
        }