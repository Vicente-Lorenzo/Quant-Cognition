"""One bar of a timeframe: five points (gap, open, high, low, close) and a volume.

`BarAPI` is a plain dataclass built from a flattened row of the materialized bar frame (`BarAPI.row`) or by hand.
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
from Library.Utility.Typing import MISSING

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