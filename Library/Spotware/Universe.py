"""The symbol universe of the Open API: tickers, their term sheets, assets, classes, categories, leverages and the catalog that joins them.

`UniverseAPI.catalog` is the one-row-per-symbol view the Universe tables are built from; the other calls return the raw lists.
"""
from typing import Callable, Union

from Library.Database.Dataframe import pd, pl
from Library.Spotware.Client import ClientAPI
from Library.Spotware.Messages import PROTO_OA_SYMBOL_CHANGED_EVENT
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing

class UniverseAPI(ServiceAPI):
    """The symbol and reference-data calls of a session."""

    def tickers(self,
                archived: bool = False,
                legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the symbols the account sees.

        Args:
            archived: Whether to include archived symbols (which carry only their id, name and description).
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per symbol: `Symbol`, `Ticker`, `BaseAssetId`, `QuoteAssetId`, `CategoryId`, `Description`, `Enabled` and `Archived`.
        """
        def _fetch_():
            """Requests the symbol list and shapes it into a frame."""
            response = self._api_._request_("ProtoOASymbolsListReq", includeArchivedSymbols=bool(archived))
            rows = [{
                "Symbol": symbol.symbolId,
                "Ticker": symbol.symbolName,
                "BaseAssetId": symbol.baseAssetId,
                "QuoteAssetId": symbol.quoteAssetId,
                "CategoryId": symbol.symbolCategoryId,
                "Description": symbol.description,
                "Enabled": symbol.enabled,
                "Archived": False
            } for symbol in response.symbol]
            rows += [{
                "Symbol": symbol.symbolId,
                "Ticker": symbol.name,
                "BaseAssetId": None,
                "QuoteAssetId": None,
                "CategoryId": None,
                "Description": symbol.description,
                "Enabled": False,
                "Archived": True
            } for symbol in response.archivedSymbol]
            return self._api_.frame(rows, legacy=legacy)
        timer, df = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Tickers Operation: Fetched {len(df)} tickers ({timer.result()})")
        return df

    def ticker(self,
               ids: Union[int, list[int]],
               legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the term sheets of some symbols.

        Args:
            ids: The broker's symbol numbers.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per symbol: digits, pip position, lot and volume limits, commissions, swaps, stop distances, trading mode and leverage id.
        """
        symbols = [int(i) for i in self._api_.flatten(ids)]
        def _fetch_():
            """Requests the term sheets and shapes them into a frame, volumes in lots' units."""
            api = self._api_
            response = api._request_("ProtoOASymbolByIdReq", symbolId=symbols)
            rows = [{
                "Symbol": symbol.symbolId,
                "Digits": symbol.digits,
                "PipPosition": symbol.pipPosition,
                "LotSize": api._units_(symbol.lotSize),
                "MinVolume": api._units_(symbol.minVolume),
                "MaxVolume": api._units_(symbol.maxVolume),
                "StepVolume": api._units_(symbol.stepVolume),
                "MaxExposure": symbol.maxExposure,
                "Commission": symbol.commission,
                "CommissionType": api._named_(symbol, "commissionType"),
                "MinCommission": symbol.minCommission,
                "MinCommissionType": api._named_(symbol, "minCommissionType"),
                "MinCommissionAsset": symbol.minCommissionAsset,
                "RolloverCommission": symbol.rolloverCommission,
                "SkipRolloverDays": symbol.skipRolloverDays,
                "PreciseTradingCommissionRate": symbol.preciseTradingCommissionRate,
                "PreciseMinCommission": symbol.preciseMinCommission,
                "SwapLong": symbol.swapLong,
                "SwapShort": symbol.swapShort,
                "SwapCalculationType": api._named_(symbol, "swapCalculationType"),
                "SwapRollover3Days": api._named_(symbol, "swapRollover3Days"),
                "SwapPeriod": symbol.swapPeriod,
                "SwapTime": symbol.swapTime,
                "SkipSwapPeriods": symbol.skipSWAPPeriods,
                "ChargeSwapAtWeekends": symbol.chargeSwapAtWeekends,
                "SlDistance": symbol.slDistance,
                "TpDistance": symbol.tpDistance,
                "GslDistance": symbol.gslDistance,
                "GslCharge": symbol.gslCharge,
                "DistanceSetIn": api._named_(symbol, "distanceSetIn"),
                "TradingMode": api._named_(symbol, "tradingMode"),
                "EnableShortSelling": symbol.enableShortSelling,
                "GuaranteedStopLoss": symbol.guaranteedStopLoss,
                "LeverageId": symbol.leverageId,
                "PnLConversionFeeRate": symbol.pnlConversionFeeRate,
                "ScheduleTimeZone": symbol.scheduleTimeZone
            } for symbol in response.symbol]
            return api.frame(rows, legacy=legacy)
        timer, df = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Ticker Operation: Fetched {len(df)} ticker details ({timer.result()})")
        return df

    def leverages(self, ids: list[int]) -> dict[int, str]:
        """Fetches the dynamic leverage schedules.

        Args:
            ids: The leverage ids; empty ones are skipped.

        Returns:
            The schedule of each id as `volume:leverage` tiers joined by `|`, or `None` for an empty one.
        """
        def _fetch_():
            """Requests each leverage schedule."""
            api, tiers = self._api_, {}
            for identifier in sorted({int(each) for each in ids if each}):
                response = api._request_("ProtoOAGetDynamicLeverageByIDReq", leverageId=identifier)
                tiers[identifier] = "|".join(f"{api._units_(tier.volume):g}:{tier.leverage / 100:g}" for tier in response.leverage.tiers) or None
            return tiers
        timer, tiers = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Leverage Operation: Fetched {len(tiers)} leverage schedules ({timer.result()})")
        return tiers

    def assets(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the assets (currencies).

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per asset: `AssetId`, `Name`, `DisplayName` and `Digits`.
        """
        def _fetch_():
            """Requests the asset list and shapes it into a frame."""
            response = self._api_._request_("ProtoOAAssetListReq")
            rows = [{"AssetId": asset.assetId, "Name": asset.name, "DisplayName": asset.displayName, "Digits": asset.digits} for asset in response.asset]
            return self._api_.frame(rows, legacy=legacy)
        timer, df = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Assets Operation: Fetched {len(df)} assets ({timer.result()})")
        return df

    def classes(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the asset classes.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per class: `AssetClassId` and `Name`.
        """
        def _fetch_():
            """Requests the asset class list and shapes it into a frame."""
            response = self._api_._request_("ProtoOAAssetClassListReq")
            rows = [{"AssetClassId": group.id, "Name": group.name} for group in response.assetClass]
            return self._api_.frame(rows, legacy=legacy)
        timer, df = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Classes Operation: Fetched {len(df)} asset classes ({timer.result()})")
        return df

    def categories(self, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Fetches the symbol categories.

        Args:
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            One row per category: `CategoryId`, `AssetClassId` and `Name`.
        """
        def _fetch_():
            """Requests the category list and shapes it into a frame."""
            response = self._api_._request_("ProtoOASymbolCategoryListReq")
            rows = [{"CategoryId": category.id, "AssetClassId": category.assetClassId, "Name": category.name} for category in response.symbolCategory]
            return self._api_.frame(rows, legacy=legacy)
        timer, df = super()._fetch_(callback=_fetch_)
        self._log_.info(lambda: f"Categories Operation: Fetched {len(df)} categories ({timer.result()})")
        return df

    @staticmethod
    def _primary_(group: Union[str, None]) -> Union[str, None]:
        """Maps an asset class to the framework's primary category.

        Args:
            group: The broker's asset class name.

        Returns:
            `Forex`, `Metal`, `Index`, `Energy`, `Stock`, `ETF` or `Crypto`; an unknown class keeps its own name.
        """
        primaries = {"Forex": "Forex", "Metals": "Metal", "Indices": "Index", "Energies": "Energy", "EU Shares": "Stock", "US Shares": "Stock", "Asia/Pacific Shares": "Stock",
                     "iShares ETFs": "ETF", "Powershares ETFs": "ETF", "Cryptocurrency": "Crypto"}
        return primaries.get(group, group)

    @staticmethod
    def _country_(group: Union[str, None], category: Union[str, None]) -> Union[str, None]:
        """Gives the country of a share or ETF.

        Args:
            group: The broker's asset class name.
            category: The symbol category name.

        Returns:
            `United States` for the US classes, the category for the European and Asian share classes, otherwise `None`.
        """
        if group in ("US Shares", "iShares ETFs", "Powershares ETFs"): return "United States"
        if group in ("EU Shares", "Asia/Pacific Shares") and category and category != "Default Category": return category
        return None

    @staticmethod
    def _mode_(commission: Union[str, None]) -> Union[str, None]:
        """Maps the broker's commission type to the framework's commission mode.

        Args:
            commission: The broker's commission type name.

        Returns:
            The mode, or `None` when unknown.
        """
        modes = {"UsdPerMillionUsd": "BaseAssetPerMillionVolume", "UsdPerLot": "BaseAssetPerOneLot", "PercentageOfValue": "PercentageOfVolume", "QuoteCcyPerLot": "QuoteAssetPerOneLot"}
        return modes.get(commission)

    def catalog(self, archived: bool = False, legacy: Union[bool, Missing] = MISSING) -> Union[pd.DataFrame, pl.DataFrame]:
        """Joins the symbols, their term sheets, assets, classes, categories and leverages into one row per symbol.

        Term sheets are fetched for the non-archived symbols in batches of 100.

        Args:
            archived: Whether to include archived symbols.
            legacy: Whether to return pandas; `MISSING` follows the session.

        Returns:
            The catalog in the framework's own vocabulary (primary category, type, assets, sizes, commission, swap and leverage).
        """
        symbols = self.tickers(archived=archived, legacy=False)
        assets = {row["AssetId"]: row for row in self.assets(legacy=False).iter_rows(named=True)}
        groups = {row["AssetClassId"]: row["Name"] for row in self.classes(legacy=False).iter_rows(named=True)}
        categories = {row["CategoryId"]: (groups.get(row["AssetClassId"]), row["Name"]) for row in self.categories(legacy=False).iter_rows(named=True)}
        current = symbols.filter(~pl.col("Archived"))["Symbol"].to_list()
        specifications = {}
        for start in range(0, len(current), 100):
            for row in self.ticker(current[start:start + 100], legacy=False).iter_rows(named=True): specifications[row["Symbol"]] = row
        leverages = self.leverages([specification.get("LeverageId") for specification in specifications.values()])
        rows = []
        for symbol in symbols.iter_rows(named=True):
            group, category = categories.get(symbol["CategoryId"], (None, None))
            base, quote = assets.get(symbol["BaseAssetId"], {}), assets.get(symbol["QuoteAssetId"], {})
            specification = specifications.get(symbol["Symbol"], {})
            pip = specification.get("PipPosition")
            digits = specification.get("Digits")
            rate, minimum = specification.get("PreciseTradingCommissionRate"), specification.get("PreciseMinCommission")
            scale = 100_000 if specification.get("CommissionType") == "PercentageOfValue" else 100_000_000
            rows.append({
                "Symbol": symbol["Symbol"],
                "Ticker": symbol["Ticker"],
                "Description": symbol["Description"],
                "Primary": self._primary_(group),
                "Type": "Spot" if self._primary_(group) == "Forex" else "CFD",
                "Country": self._country_(group, category),
                "BaseAsset": base.get("Name"),
                "BaseName": base.get("DisplayName"),
                "QuoteAsset": quote.get("Name"),
                "QuoteName": quote.get("DisplayName"),
                "Status": "Archived" if symbol["Archived"] else "Enabled" if symbol["Enabled"] else "Disabled",
                "Digits": digits,
                "PointSize": 10.0 ** -digits if digits is not None else None,
                "PipSize": 10.0 ** -pip if pip is not None else None,
                "LotSize": specification.get("LotSize"),
                "VolumeMin": specification.get("MinVolume"),
                "VolumeMax": specification.get("MaxVolume"),
                "VolumeStep": specification.get("StepVolume"),
                "CommissionMode": self._mode_(specification.get("CommissionType")),
                "Commission": rate / scale if rate is not None else None,
                "MinCommission": minimum / 100_000_000 if minimum is not None else None,
                "MinCommissionAsset": quote.get("Name") if specification.get("MinCommissionType") == "QuoteCurrency" else specification.get("MinCommissionAsset"),
                "ConversionFee": specification.get("PnLConversionFeeRate") / 100 if specification.get("PnLConversionFeeRate") is not None else None,
                "SwapMode": specification.get("SwapCalculationType"),
                "SwapLong": specification.get("SwapLong"),
                "SwapShort": specification.get("SwapShort"),
                "SwapPeriod": specification.get("SwapPeriod"),
                "SwapTime": specification.get("SwapTime"),
                "SwapSkip": specification.get("SkipSwapPeriods"),
                "SwapExtraDay": None if specification.get("SwapRollover3Days") == "None" else specification.get("SwapRollover3Days"),
                "SwapWeekends": specification.get("ChargeSwapAtWeekends"),
                "TradingMode": specification.get("TradingMode"),
                "Leverage": leverages.get(specification.get("LeverageId"))
            })
        self._log_.info(lambda: f"Catalog Operation: Fetched {len(rows)} Symbols · {len(specifications)} Term Sheets")
        return self._api_.frame(rows, legacy=legacy)

    def changes(self, callback: Callable[[list], None]) -> Callable[[], None]:
        """Reports the symbols whose definition the server changes.

        Args:
            callback: Called with the list of changed symbol numbers.

        Returns:
            A function that stops the reports.
        """
        def _handler_(message) -> None:
            """Passes the changed symbols of a change event to the callback.

            Args:
                message: The message from the server.
            """
            if getattr(message, "payloadType", None) != PROTO_OA_SYMBOL_CHANGED_EVENT: return
            callback([int(symbol) for symbol in ClientAPI.payload(message).symbolId])
        self._api_.connect()
        self._api_._subscribe_(_handler_)
        return lambda: self._api_._unsubscribe_(_handler_)