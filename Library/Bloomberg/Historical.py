"""Bloomberg Historical Data interface backed by xbbg BDH."""
from datetime import date, datetime

from Library.Database.Dataframe import pd, pl
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class HistoricalAPI(ServiceAPI):
    """Bloomberg Historical Data interface (xbbg BDH end-of-day time series)."""

    # Bloomberg's periodicity codes, sent as the BDH `Per` option
    _PERIODICITY_ = {"DAILY": "D", "WEEKLY": "W", "MONTHLY": "M", "QUARTERLY": "Q", "YEARLY": "Y"}

    def fetch(self,
              securities: str | list[str],
              fields: str | list[str],
              start: str | date | datetime,
              stop: str | date | datetime | Missing = MISSING,
              timeframe: str = "DAILY",
              overrides: dict[str, str] | Missing = MISSING,
              legacy: bool | Missing = MISSING) -> pd.DataFrame | pl.DataFrame:
        """
        Fetches historical time series (BDH) for one security/field or lists of them.

        Args:
            securities: Security ticker or list of tickers.
            fields: Field mnemonic or list of fields.
            start: Start date/datetime (or 'YYYY-MM-DD' string).
            stop: End date/datetime (defaults to xbbg's today).
            timeframe: Periodicity - DAILY, WEEKLY, MONTHLY, QUARTERLY or YEARLY.
            overrides: Optional {fieldId: value} override mapping.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.

        Returns:
            Long-format frame with columns "ticker", "date", "field" and "value" (one row per security, date and field).

        Raises:
            KeyError: The timeframe is not one of the five names; case does not matter.
        """
        period = self._PERIODICITY_[timeframe.upper()]
        return self._api_._engine_(self, "Fetch Operation: Fetched", "Data Points", "bdh", securities, fields, start, "today" if stop is MISSING else stop, Per=period, legacy=legacy, overrides=overrides)