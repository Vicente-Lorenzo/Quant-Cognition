"""Bloomberg Intraday Data interface backed by xbbg BDIB / BDTICK."""
from datetime import date, datetime

from Library.Database.Dataframe import pd, pl
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class IntradayAPI(ServiceAPI):
    """Bloomberg Intraday Data interface (xbbg BDIB single-date bars and BDTICK datetime-range ticks)."""

    def bars(self,
             security: str,
             dt: str | date | datetime,
             interval: int = 1,
             session: str = "allday",
             typ: str = "TRADE",
             legacy: bool | Missing = MISSING) -> pd.DataFrame | pl.DataFrame:
        """
        Fetches intraday bars (BDIB) for a security on a single date (mirrors xbbg's bdib layout).

        Args:
            security: Security ticker.
            dt: The date to fetch (date/datetime or 'YYYY-MM-DD' string).
            interval: Bar interval in minutes.
            session: Trading session - 'allday', 'day', 'am', 'pm', etc.
            typ: Event type - TRADE, BID, ASK, etc.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.

        Returns:
            One row per bar with its timestamp and open, high, low, close and volume.
        """
        return self._api_._engine_(self, "Bars Operation: Fetched", "bars", "bdib", security, dt=dt, interval=interval, session=session, typ=typ, legacy=legacy)

    def ticks(self,
              security: str,
              start: str | date | datetime,
              stop: str | date | datetime,
              event_types: str | list[str] = "TRADE",
              legacy: bool | Missing = MISSING) -> pd.DataFrame | pl.DataFrame:
        """
        Fetches intraday ticks (BDTICK) for a security over a datetime range (mirrors xbbg's bdtick layout).

        Args:
            security: Security ticker.
            start: Start datetime (datetime or 'YYYY-MM-DD HH:MM:SS' string).
            stop: End datetime (datetime or 'YYYY-MM-DD HH:MM:SS' string).
            event_types: Event type or list of event types - TRADE, BID, ASK, etc.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.

        Returns:
            One row per tick with its timestamp, value, size and event type.
        """
        event_types = [event_types] if isinstance(event_types, str) else event_types
        return self._api_._engine_(self, "Ticks Operation: Fetched", "ticks", "bdtick", security, start, stop, event_types=event_types, legacy=legacy)