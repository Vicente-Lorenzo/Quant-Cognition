"""Bloomberg Reference Data interface backed by xbbg BDP / BDS."""
from Library.Database.Dataframe import pd, pl
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class ReferenceAPI(ServiceAPI):
    """Bloomberg Reference Data interface (xbbg BDP for point-in-time fields, BDS for bulk/array fields)."""

    def fetch(self,
              securities: str | list[str],
              fields: str | list[str],
              overrides: dict[str, str] | Missing = MISSING,
              legacy: bool | Missing = MISSING) -> pd.DataFrame | pl.DataFrame:
        """
        Fetches point-in-time reference data (BDP) for one security/field or lists of them.

        Args:
            securities: Security ticker or list of tickers.
            fields: Field mnemonic or list of fields.
            overrides: Optional {fieldId: value} override mapping.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.

        Returns:
            Long-format frame with columns "ticker", "field" and "value" (one row per security and field).
        """
        return self._api_._engine_(self, "Fetch Operation: Fetched", "Data Points", "bdp", securities, fields, legacy=legacy, overrides=overrides)

    def bulk(self,
             securities: str | list[str],
             field: str,
             overrides: dict[str, str] | Missing = MISSING,
             legacy: bool | Missing = MISSING) -> pd.DataFrame | pl.DataFrame:
        """
        Fetches bulk reference data (BDS) - array fields that return a whole table per security, such
        as index members (INDX_MEMBERS) or dividend history (DVD_HIST_ALL).

        Args:
            securities: Security ticker or list of tickers.
            field: Bulk field mnemonic (e.g. INDX_MEMBERS, DVD_HIST_ALL).
            overrides: Optional {fieldId: value} override mapping.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.

        Returns:
            One row per bulk record, tagged with "ticker" and "field" columns plus the field's own columns.
        """
        return self._api_._engine_(self, "Bulk Operation: Fetched", "Records", "bds", securities, field, legacy=legacy, overrides=overrides)