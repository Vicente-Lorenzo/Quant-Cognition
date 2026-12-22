"""One bar of a timeframe: five points (gap, open, high, low, close) and a volume.

`BarAPI` is a plain dataclass built from a flattened row of the materialized bar frame (`BarAPI.row`), from a table of bars (`BarsAPI`) or by hand.
`MarkAPI` holds the plain numbers of a bar that the engine walks and the book marks positions with.
"""
from datetime import datetime
from typing import Union, ClassVar
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI, overridefield, coerce
from Library.Database.Datapoint import DatapointAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Market.Point import PointAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Typing import MISSING

@dataclass(slots=True)
class MarkAPI:
    """The numbers of a bar that move a position: its close, and the highs and lows of each side with the rate that converts them.

    `Timestamp` is the bar's open and `Close` the time of its last tick; `Opened` and `Closed` are its first and last ticks in epoch
    milliseconds. A rate converts the quote currency into the account's. `AskFirst` and `BidFirst` tell whether that side's high came
    no later than its low.
    """

    Timestamp: datetime
    Opened: int
    Closed: int
    Close: datetime
    Ask: float
    Bid: float
    Rate: float
    HighAsk: float
    HighAskRate: float
    HighBid: float
    HighBidRate: float
    LowAsk: float
    LowAskRate: float
    LowBid: float
    LowBidRate: float
    AskFirst: bool
    BidFirst: bool

@dataclass
class BarAPI(DataclassAPI):
    """A bar of one security and timeframe, opening at `Timestamp`.

    The five points hold the bar's gap (the previous close), open, high, low and close, each with an ask, a mid and a bid tick.
    `Security`, `Timeframe` and `Timestamp` are init-only inputs held behind properties.
    """

    _flatten_: ClassVar[tuple[str, ...]] = ("GapPoint", "OpenPoint", "HighPoint", "LowPoint", "ClosePoint")

    Security: InitVar[Union[int, SecurityAPI, None]] = field(default=MISSING)
    Timeframe: InitVar[Union[str, TimeframeAPI, None]] = field(default=MISSING)
    Timestamp: InitVar[Union[datetime, TimestampAPI, None]] = field(default=MISSING)
    GapPoint: Union[PointAPI, None] = None
    OpenPoint: Union[PointAPI, None] = None
    HighPoint: Union[PointAPI, None] = None
    LowPoint: Union[PointAPI, None] = None
    ClosePoint: Union[PointAPI, None] = None
    Volume: Union[float, None] = None

    _security_: Union[SecurityAPI, None] = field(default=None, init=False, repr=False)
    _timeframe_: Union[TimeframeAPI, None] = field(default=None, init=False, repr=False)
    _timestamp_: Union[TimestampAPI, None] = field(default=None, init=False, repr=False)

    def __post_init__(self,
                      security: Union[int, SecurityAPI, None],
                      timeframe: Union[str, TimeframeAPI, None],
                      timestamp: Union[datetime, TimestampAPI, None]) -> None:
        """Relates the init-only inputs to their objects.

        Args:
            security: The security, its UID or `None`.
            timeframe: The timeframe, its name or `None`.
            timestamp: The bar's open or `None`.
        """
        security = coerce(security)
        timeframe = coerce(timeframe)
        timestamp = coerce(timestamp)
        self._security_ = DatapointAPI._relate_(security, SecurityAPI)
        self._timeframe_ = DatapointAPI._relate_(timeframe, TimeframeAPI)
        self._timestamp_ = TimestampAPI.assign(None, timestamp)

    def _ticks_(self) -> list:
        """Lists every tick the five points hold, skipping missing points and ticks.

        Returns:
            The ticks in point order (gap, open, high, low, close), each point's ask, mid and bid; a tick shared by two sides repeats.
        """
        return [tick for point in (self.GapPoint, self.OpenPoint, self.HighPoint, self.LowPoint, self.ClosePoint) if point is not None for tick in (point.AskTick, point.MidTick, point.BidTick) if tick is not None]

    @staticmethod
    def _rose_(high: Union[TickAPI, None], low: Union[TickAPI, None]) -> bool:
        """Tells whether a high came no later than a low, so the bar went up first.

        Args:
            high: The tick at the high.
            low: The tick at the low.
        """
        return high is not None and low is not None and high.Timestamp is not None and low.Timestamp is not None and high.Timestamp.DateTime <= low.Timestamp.DateTime

    def marks(self) -> MarkAPI:
        """Reads the numbers that mark a position to the bar; a side without a high or a low takes its close, and a missing rate the close's or 1."""
        last, high, low, opened = self.ClosePoint.BidTick, self.HighPoint, self.LowPoint, self.OpenPoint
        ask, bid, rate, close = self.ClosePoint.Ask.Price, self.ClosePoint.Bid.Price, last.rate(), last.Timestamp.DateTime
        high_ask, high_bid = (high.AskTick, high.BidTick) if high else (None, None)
        low_ask, low_bid = (low.AskTick, low.BidTick) if low else (None, None)
        return MarkAPI(
            Timestamp=self.Timestamp.DateTime,
            Opened=datetime_to_epoch(opened.BidTick.Timestamp.DateTime if opened else close),
            Closed=datetime_to_epoch(close),
            Close=close,
            Ask=ask,
            Bid=bid,
            Rate=rate,
            HighAsk=high_ask.Ask.Price if high_ask else ask,
            HighAskRate=high_ask.rate(rate) if high_ask else rate,
            HighBid=high_bid.Bid.Price if high_bid else bid,
            HighBidRate=high_bid.rate(rate) if high_bid else rate,
            LowAsk=low_ask.Ask.Price if low_ask else ask,
            LowAskRate=low_ask.rate(rate) if low_ask else rate,
            LowBid=low_bid.Bid.Price if low_bid else bid,
            LowBidRate=low_bid.rate(rate) if low_bid else rate,
            AskFirst=self._rose_(high_ask, low_ask),
            BidFirst=self._rose_(high_bid, low_bid)
        )

    def walk(self) -> list[tuple[int, float, float]]:
        """Lists the ticks a walk of the bar visits, as `(epoch milliseconds, ask, bid)`: its open, the extremes of each side and its close, in time order and each moment once."""
        ticks = {tick.Timestamp.DateTime: tick for tick in (self.OpenPoint.BidTick, self.HighPoint.AskTick, self.HighPoint.BidTick, self.LowPoint.AskTick, self.LowPoint.BidTick, self.ClosePoint.BidTick)}
        return [(datetime_to_epoch(stamp), ticks[stamp].Ask.Price, ticks[stamp].Bid.Price) for stamp in sorted(ticks)]

    @property
    @overridefield
    def Security(self) -> Union[SecurityAPI, None]:
        """The bar's security."""
        return self._security_
    @Security.setter
    def Security(self, val: Union[int, SecurityAPI, None]) -> None:
        """Sets the security and propagates it to every tick of the bar.

        Args:
            val: The security or its UID; `None` keeps the current one.
        """
        if val is not None: self._security_ = DatapointAPI._relate_(val, SecurityAPI)
        for tick in self._ticks_(): tick.Security = self._security_

    @property
    @overridefield
    def Timeframe(self) -> Union[TimeframeAPI, None]:
        """The bar's timeframe."""
        return self._timeframe_
    @Timeframe.setter
    def Timeframe(self, val: Union[str, TimeframeAPI, None]) -> None:
        """Sets the timeframe.

        Args:
            val: The timeframe or its name; `None` keeps the current one.
        """
        if val is not None: self._timeframe_ = DatapointAPI._relate_(val, TimeframeAPI)

    @property
    @overridefield
    def Timestamp(self) -> Union[TimestampAPI, None]:
        """The bar's open as a `TimestampAPI`."""
        return self._timestamp_
    @Timestamp.setter
    def Timestamp(self, val: Union[datetime, TimestampAPI, None]) -> None:
        """Sets the bar's open in place when one exists.

        Args:
            val: A `datetime` or `TimestampAPI`; `None` and `MISSING` keep the current one.
        """
        self._timestamp_ = TimestampAPI.assign(self._timestamp_, val)

    @classmethod
    def row(cls, row: dict, security: Union[SecurityAPI, None], timeframe: Union[TimeframeAPI, None]) -> "BarAPI":
        """Builds a bar from one flattened row of the materialized bar frame.

        Args:
            row: The row as a dict keyed by dotted names such as `HighPoint.AskTick.Ask`, plus `Timestamp` and `Volume`.
            security: The security every tick belongs to.
            timeframe: The bar's timeframe.

        Returns:
            The bar; ticks the point shares between its sides (equal timestamps) are one object.
        """
        def tick(prefix: str) -> TickAPI:
            """Builds the tick whose columns start with a prefix.

            Args:
                prefix: The dotted column prefix, such as `OpenPoint.BidTick`.

            Returns:
                The tick.
            """
            return TickAPI(
                Security=security,
                Timestamp=row.get(f"{prefix}.Timestamp"),
                Ask=row.get(f"{prefix}.Ask"),
                Bid=row.get(f"{prefix}.Bid"),
                AskBaseConversion=row.get(f"{prefix}.AskBaseConversion"),
                BidBaseConversion=row.get(f"{prefix}.BidBaseConversion"),
                AskQuoteConversion=row.get(f"{prefix}.AskQuoteConversion"),
                BidQuoteConversion=row.get(f"{prefix}.BidQuoteConversion"),
                Volume=row.get(f"{prefix}.Volume")
            )
        def point(prefix: str) -> PointAPI:
            """Builds the point whose columns start with a prefix, sharing a tick between sides that name the same timestamp.

            Args:
                prefix: The dotted column prefix, such as `HighPoint`.

            Returns:
                The point; the bid tick is built first and reused for the ask and mid sides when their timestamps equal its own.
            """
            bid = tick(f"{prefix}.BidTick")
            ask_stamp, mid_stamp, bid_stamp = row[f"{prefix}.AskTick.Timestamp"], row[f"{prefix}.MidTick.Timestamp"], row[f"{prefix}.BidTick.Timestamp"]
            ask = bid if ask_stamp == bid_stamp else tick(f"{prefix}.AskTick")
            return PointAPI(AskTick=ask, MidTick=bid if mid_stamp == bid_stamp else ask if mid_stamp == ask_stamp else tick(f"{prefix}.MidTick"), BidTick=bid)
        return cls(
            Security=security,
            Timeframe=timeframe,
            Timestamp=row.get("Timestamp"),
            GapPoint=point("GapPoint"),
            OpenPoint=point("OpenPoint"),
            HighPoint=point("HighPoint"),
            LowPoint=point("LowPoint"),
            ClosePoint=point("ClosePoint"),
            Volume=row.get("Volume")
        )