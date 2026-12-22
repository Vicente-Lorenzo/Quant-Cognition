"""A tick: one quote of a security at a moment, with its conversion rates to the account currency.

`TickAPI` is a plain dataclass; its UID packs the security and the millisecond (`security << 42 | epoch ms`), the key of `Market.Tick`.
Price fields are `PriceAPI` objects that share the security's contract and take the opposite side as their reference.
"""
from __future__ import annotations

from typing import Union
from datetime import datetime
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI, overridefield, coerce
from Library.Database.Datapoint import DatapointAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Market.Price import PriceAPI
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Typing import MISSING

@dataclass
class TickAPI(DataclassAPI):
    """One ask and bid quote of a security with its volume and the ask and bid conversions of its base and quote currencies.

    The init-only inputs (`Security`, `Timestamp`, prices) are held behind properties. The setters update the existing objects in place
    for a plain `float` or `datetime` (this runs once per engine step) and replace them otherwise.
    """

    UID: Union[int, None] = field(default=None, kw_only=True)
    Security: InitVar[Union[int, str, SecurityAPI, None]] = field(default=MISSING)
    Timestamp: InitVar[Union[datetime, TimestampAPI, None]] = field(default=MISSING)
    Ask: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)
    Bid: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)
    Volume: Union[float, None] = None
    AskBaseConversion: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)
    BidBaseConversion: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)
    AskQuoteConversion: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)
    BidQuoteConversion: InitVar[Union[float, PriceAPI, None]] = field(default=MISSING)

    _security_: Union[SecurityAPI, None] = field(default=None, init=False, repr=False)
    _timestamp_: Union[TimestampAPI, None] = field(default=None, init=False, repr=False)
    _ask_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)
    _bid_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)
    _ask_base_conversion_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)
    _bid_base_conversion_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)
    _ask_quote_conversion_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)
    _bid_quote_conversion_: Union[PriceAPI, None] = field(default=None, init=False, repr=False)

    def __post_init__(self,
                      security: Union[int, str, SecurityAPI, None],
                      timestamp: Union[datetime, TimestampAPI, None],
                      ask: Union[float, PriceAPI, None],
                      bid: Union[float, PriceAPI, None],
                      ask_base_conversion: Union[float, PriceAPI, None],
                      bid_base_conversion: Union[float, PriceAPI, None],
                      ask_quote_conversion: Union[float, PriceAPI, None],
                      bid_quote_conversion: Union[float, PriceAPI, None]) -> None:
        """Builds the security, timestamp and price objects from the init-only inputs and derives the UID.

        Args:
            security: The security, its UID, its name or `None`.
            timestamp: The moment or `None`.
            ask: The ask price or `None`.
            bid: The bid price or `None`.
            ask_base_conversion: The ask rate converting the base currency or `None`.
            bid_base_conversion: The bid rate converting the base currency or `None`.
            ask_quote_conversion: The ask rate converting the quote currency or `None`.
            bid_quote_conversion: The bid rate converting the quote currency or `None`.
        """
        security = coerce(security)
        timestamp = coerce(timestamp)
        ask = coerce(ask)
        bid = coerce(bid)
        ask_base_conversion = coerce(ask_base_conversion)
        bid_base_conversion = coerce(bid_base_conversion)
        ask_quote_conversion = coerce(ask_quote_conversion)
        bid_quote_conversion = coerce(bid_quote_conversion)
        self._security_ = DatapointAPI._relate_(security, SecurityAPI)
        self._timestamp_ = TimestampAPI(DateTime=timestamp) if isinstance(timestamp, datetime) else TimestampAPI.assign(None, timestamp)
        contract = self._security_.Contract if self._security_ is not None else None
        ask = PriceAPI(Price=ask, Reference=None, Contract=contract) if isinstance(ask, float) else PriceAPI.assign(None, ask, None, contract)
        bid = PriceAPI(Price=bid, Reference=None, Contract=contract) if isinstance(bid, float) else PriceAPI.assign(None, bid, None, contract)
        if ask is not None and bid is not None:
            if ask.Reference is None: ask.Reference = bid.Price
            if bid.Reference is None: bid.Reference = ask.Price
        self._ask_, self._bid_ = ask, bid
        self._ask_base_conversion_ = PriceAPI(Price=ask_base_conversion, Reference=None, Contract=contract) if isinstance(ask_base_conversion, float) else PriceAPI.assign(None, ask_base_conversion, None, contract)
        self._bid_base_conversion_ = PriceAPI(Price=bid_base_conversion, Reference=None, Contract=contract) if isinstance(bid_base_conversion, float) else PriceAPI.assign(None, bid_base_conversion, None, contract)
        self._ask_quote_conversion_ = PriceAPI(Price=ask_quote_conversion, Reference=None, Contract=contract) if isinstance(ask_quote_conversion, float) else PriceAPI.assign(None, ask_quote_conversion, None, contract)
        self._bid_quote_conversion_ = PriceAPI(Price=bid_quote_conversion, Reference=None, Contract=contract) if isinstance(bid_quote_conversion, float) else PriceAPI.assign(None, bid_quote_conversion, None, contract)
        self._encode_uid_()

    @staticmethod
    def bits() -> int:
        """Gives the number of low bits of a UID that hold the timestamp.

        Returns:
            42, enough for epoch milliseconds.
        """
        return 42

    @classmethod
    def encode(cls, security: int, timestamp: datetime) -> int:
        """Packs a security and a moment into a UID.

        Args:
            security: The security's UID.
            timestamp: The moment.

        Returns:
            `security << 42` joined with the epoch milliseconds of the moment.
        """
        return (security << cls.bits()) | datetime_to_epoch(timestamp)

    def rate(self, fallback: float = 1.0) -> float:
        """Finds the rate that converts the quote currency into the account's.

        Args:
            fallback: The rate when neither side is known.

        Returns:
            The bid, else the ask, else the fallback.
        """
        for side in (self._bid_quote_conversion_, self._ask_quote_conversion_):
            if side and side.Price is not None: return side.Price
        return fallback

    def _encode_uid_(self) -> None:
        """Sets the UID once both the security and the timestamp are known; otherwise leaves it unchanged."""
        if self._security_ is not None and self._security_.UID is not None and self._timestamp_ is not None and self._timestamp_.DateTime is not None:
            self.UID = self.encode(self._security_.UID, self._timestamp_.DateTime)

    @property
    @overridefield
    def Security(self) -> Union[SecurityAPI, None]:
        """The tick's security."""
        return self._security_
    @Security.setter
    def Security(self, val: Union[int, str, SecurityAPI, None]) -> None:
        """Sets the security, gives its contract to every price and refreshes the UID.

        Args:
            val: The security, its UID or its name; `None` keeps the current one.
        """
        if val is not None: self._security_ = DatapointAPI._relate_(val, SecurityAPI)
        contract = self._security_.Contract if self._security_ is not None else None
        if self._ask_: self._ask_.Contract = contract
        if self._bid_: self._bid_.Contract = contract
        if self._ask_base_conversion_: self._ask_base_conversion_.Contract = contract
        if self._bid_base_conversion_: self._bid_base_conversion_.Contract = contract
        if self._ask_quote_conversion_: self._ask_quote_conversion_.Contract = contract
        if self._bid_quote_conversion_: self._bid_quote_conversion_.Contract = contract
        self._encode_uid_()

    @property
    @overridefield
    def Timestamp(self) -> Union[TimestampAPI, None]:
        """The tick's moment as a `TimestampAPI`."""
        return self._timestamp_
    @Timestamp.setter
    def Timestamp(self, val: Union[datetime, TimestampAPI, None]) -> None:
        """Sets the moment, in place when one exists, and refreshes the UID.

        Args:
            val: A `datetime` or `TimestampAPI`.
        """
        if self._timestamp_ is not None and isinstance(val, datetime): self._timestamp_.DateTime = val
        else: self._timestamp_ = TimestampAPI.assign(self._timestamp_, val)
        self._encode_uid_()

    @property
    @overridefield
    def Ask(self) -> Union[PriceAPI, None]:
        """The ask price."""
        return self._ask_
    @Ask.setter
    def Ask(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the ask, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`; a new price takes the bid as its reference.
        """
        if self._ask_ is not None and isinstance(val, float): self._ask_.Price = val
        else: self._ask_ = PriceAPI.assign(self._ask_, val, self._bid_.Price if self._bid_ else None, self._security_.Contract if self._security_ is not None else None)

    @property
    def InvertedAsk(self) -> Union[float, None]:
        """The reciprocal of the ask, `None` without an ask."""
        return self._ask_.InvertedPrice if self._ask_ is not None else None

    @property
    def Mid(self) -> Union[PriceAPI, None]:
        """The mean of the ask and bid, computed on each read and never stored.

        Returns:
            A new price on the security's contract, or `None` when either side is missing.
        """
        if self._ask_ is None or self._bid_ is None or self._ask_.Price is None or self._bid_.Price is None: return None
        contract = self._security_.Contract if self._security_ is not None else None
        return PriceAPI(Price=(self._ask_.Price + self._bid_.Price) / 2, Reference=None, Contract=contract)

    @property
    @overridefield
    def Bid(self) -> Union[PriceAPI, None]:
        """The bid price."""
        return self._bid_
    @Bid.setter
    def Bid(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the bid, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`; a new price takes the ask as its reference.
        """
        if self._bid_ is not None and isinstance(val, float): self._bid_.Price = val
        else: self._bid_ = PriceAPI.assign(self._bid_, val, self._ask_.Price if self._ask_ else None, self._security_.Contract if self._security_ is not None else None)

    @property
    def InvertedBid(self) -> Union[float, None]:
        """The reciprocal of the bid, `None` without a bid."""
        return self._bid_.InvertedPrice if self._bid_ is not None else None

    @property
    @overridefield
    def AskBaseConversion(self) -> Union[PriceAPI, None]:
        """The ask rate that converts the base currency."""
        return self._ask_base_conversion_
    @AskBaseConversion.setter
    def AskBaseConversion(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the base conversion ask, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`.
        """
        if self._ask_base_conversion_ is not None and isinstance(val, float): self._ask_base_conversion_.Price = val
        else: self._ask_base_conversion_ = PriceAPI.assign(self._ask_base_conversion_, val, None, self._security_.Contract if self._security_ is not None else None)

    @property
    @overridefield
    def BidBaseConversion(self) -> Union[PriceAPI, None]:
        """The bid rate that converts the base currency."""
        return self._bid_base_conversion_
    @BidBaseConversion.setter
    def BidBaseConversion(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the base conversion bid, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`.
        """
        if self._bid_base_conversion_ is not None and isinstance(val, float): self._bid_base_conversion_.Price = val
        else: self._bid_base_conversion_ = PriceAPI.assign(self._bid_base_conversion_, val, None, self._security_.Contract if self._security_ is not None else None)

    @property
    @overridefield
    def AskQuoteConversion(self) -> Union[PriceAPI, None]:
        """The ask rate that converts the quote currency."""
        return self._ask_quote_conversion_
    @AskQuoteConversion.setter
    def AskQuoteConversion(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the quote conversion ask, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`.
        """
        if self._ask_quote_conversion_ is not None and isinstance(val, float): self._ask_quote_conversion_.Price = val
        else: self._ask_quote_conversion_ = PriceAPI.assign(self._ask_quote_conversion_, val, None, self._security_.Contract if self._security_ is not None else None)

    @property
    @overridefield
    def BidQuoteConversion(self) -> Union[PriceAPI, None]:
        """The bid rate that converts the quote currency."""
        return self._bid_quote_conversion_
    @BidQuoteConversion.setter
    def BidQuoteConversion(self, val: Union[float, PriceAPI, None]) -> None:
        """Sets the quote conversion bid, in place for a float when one exists.

        Args:
            val: A float or `PriceAPI`.
        """
        if self._bid_quote_conversion_ is not None and isinstance(val, float): self._bid_quote_conversion_.Price = val
        else: self._bid_quote_conversion_ = PriceAPI.assign(self._bid_quote_conversion_, val, None, self._security_.Contract if self._security_ is not None else None)

    @property
    def Spread(self) -> Union[PriceAPI, None]:
        """The ask minus the bid, computed on each read.

        Returns:
            A price referenced to the ask, or `None` when either side is missing.
        """
        if self._ask_ is None or self._bid_ is None or self._ask_.Price is None or self._bid_.Price is None: return None
        contract = self._security_.Contract if self._security_ is not None else None
        return PriceAPI(Price=self._ask_.Price - self._bid_.Price, Reference=self._ask_.Price, Contract=contract)