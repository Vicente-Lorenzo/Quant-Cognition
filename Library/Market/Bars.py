"""`BarsAPI`: the bars of a run as plain numbers, from which a column, a frame or a single `BarAPI` is built when asked for.

A bar is nine ticks: its gap, open and close, and the three highs and the three lows of the ask, the mid and the bid. The table keeps
their times, prices, volumes and conversion rates in arrays, under a kilobyte a bar, where the objects of a bar take twenty-five.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI, MarkAPI
from Library.Market.Point import PointAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Market.Timestamp import TimestampAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import epoch_to_datetime
from Library.Utility.Typing import MISSING, Missing

@dataclass(init=False, repr=False, eq=False)
class _Bar_(BarAPI):
    """A bar of a table: its marks are read from the numbers, and each of its points is built when first read."""

    def __init__(self, bars: BarsAPI, index: int) -> None:
        """Points at a row of the table.

        Args:
            bars: The table.
            index: The row.
        """
        self._bars_ = bars
        self._index_ = index
        self._security_ = bars.Security
        self._timeframe_ = bars.Timeframe
        self._timestamp_ = TimestampAPI(DateTime=epoch_to_datetime(int(bars.Labels[index])))
        self.Volume = float(bars.Volumes[index])

    # A cached property leaves the field in place, so the bar exports as one built in full
    @cached_property
    def GapPoint(self) -> PointAPI:
        """The close before the bar."""
        return self._bars_.point("GapPoint", self._index_)

    @cached_property
    def OpenPoint(self) -> PointAPI:
        """The bar's first tick."""
        return self._bars_.point("OpenPoint", self._index_)

    @cached_property
    def HighPoint(self) -> PointAPI:
        """The ticks with the highest ask, mid and bid."""
        return self._bars_.point("HighPoint", self._index_)

    @cached_property
    def LowPoint(self) -> PointAPI:
        """The ticks with the lowest ask, mid and bid."""
        return self._bars_.point("LowPoint", self._index_)

    @cached_property
    def ClosePoint(self) -> PointAPI:
        """The bar's last tick."""
        return self._bars_.point("ClosePoint", self._index_)

    @cached_property
    def _marks_(self) -> MarkAPI:
        """The bar's plain numbers."""
        return self._bars_.marks(self._index_)

    def marks(self) -> MarkAPI:
        """Reads the bar's plain numbers from the table, once."""
        return self._marks_

    def walk(self) -> list[tuple[int, float, float]]:
        """Lists the ticks a walk of the bar visits, read from the table."""
        return self._bars_.walk(self._index_)

class BarsAPI:
    """A table of bars, read by row as `BarAPI` or by column as the frame a market reads.

    The first axis of `Stamps`, `Asks`, `Bids`, `Sizes` and of the rates `Base` and `Quote` is the tick: gap, open, high ask, high mid, high bid,
    low ask, low mid, low bid and close; the second is the bar. `Labels` are the bars' opens and `Volumes` their volumes.
    """

    def __init__(self,
                 security: SecurityAPI,
                 timeframe: TimeframeAPI,
                 labels: np.ndarray,
                 volumes: np.ndarray,
                 stamps: np.ndarray,
                 asks: np.ndarray,
                 bids: np.ndarray,
                 sizes: np.ndarray,
                 base: tuple | Missing,
                 quote: tuple | Missing) -> None:
        """Holds the numbers.

        Args:
            security: The security.
            timeframe: The bars' timeframe.
            labels: The bars' opens in epoch milliseconds.
            volumes: The bars' volumes.
            stamps: The ticks' times in epoch milliseconds.
            asks: The ticks' asks.
            bids: The ticks' bids.
            sizes: The ticks' volumes.
            base: The ask and bid rates of the base currency at each tick, or `MISSING`.
            quote: The ask and bid rates of the quote currency at each tick, or `MISSING`.
        """
        self.Security = security
        self.Timeframe = timeframe
        self.Labels = labels
        self.Volumes = volumes
        self.Stamps = stamps
        self.Asks = asks
        self.Bids = bids
        self.Sizes = sizes
        self.Base = base
        self.Quote = quote
        self._places_ = {"GapPoint": (0, 0, 0), "OpenPoint": (1, 1, 1), "HighPoint": (2, 3, 4), "LowPoint": (5, 6, 7), "ClosePoint": (8, 8, 8)}

    @classmethod
    def cut(cls, tape: TapeAPI, bars: pl.DataFrame, security: SecurityAPI, timeframe: TimeframeAPI, base: tuple | None | Missing = MISSING, quote: tuple | None | Missing = MISSING) -> BarsAPI:
        """Picks the ticks of bars out of a tape, which is not kept.

        Args:
            tape: The tape.
            bars: The bars of `TapeAPI.bars`, as tick indexes.
            security: The security.
            timeframe: The bars' timeframe.
            base: The conversion source of the base currency, `None` for rates of 1, or `MISSING` for no rates.
            quote: The conversion source of the quote currency, with the same meaning.
        """
        index = np.stack([bars[name].to_numpy() for name in ("Gap", "Open", "HighAsk", "HighMid", "HighBid", "LowAsk", "LowMid", "LowBid", "Close")])
        stamps, asks, bids = tape.Stamps[index], tape.Asks[index], tape.Bids[index]
        # A brick opens and closes on its levels, with the spread of the tick that reached them
        if "OpenLevel" in bars.columns:
            for tick, level in ((1, "OpenLevel"), (8, "CloseLevel")):
                spread = asks[tick] - bids[tick]
                bids[tick] = bars[level].to_numpy()
                asks[tick] = bids[tick] + spread
        def rated(source: tuple | None | Missing) -> tuple | Missing:
            """Reads a source's rates at every tick; rates of 1 take no memory."""
            if source is MISSING: return MISSING
            if source is None: return np.broadcast_to(1.0, stamps.shape), np.broadcast_to(1.0, stamps.shape)
            return tuple(rates.reshape(stamps.shape) for rates in TapeAPI.rates(stamps.ravel(), source))
        return cls(security, timeframe, bars["Timestamp"].to_numpy(), bars["Volume"].to_numpy(), stamps, asks, bids, tape.Volumes[index], rated(base), rated(quote))

    @classmethod
    def of(cls, frame: pl.DataFrame, security: SecurityAPI, timeframe: TimeframeAPI) -> BarsAPI:
        """Reads a table back from a frame of its columns.

        Args:
            frame: The frame, as `frame` gives it.
            security: The security.
            timeframe: The bars' timeframe.
        """
        ticks = ("GapPoint.BidTick", "OpenPoint.BidTick", "HighPoint.AskTick", "HighPoint.MidTick", "HighPoint.BidTick", "LowPoint.AskTick", "LowPoint.MidTick", "LowPoint.BidTick", "ClosePoint.BidTick")
        def gathered(field: str) -> np.ndarray:
            """Stacks one field of the nine ticks."""
            return np.stack([frame[f"{tick}.{field}"].to_numpy() for tick in ticks])
        def rated(currency: str) -> tuple | Missing:
            """Stacks the rates of a currency, `MISSING` when the frame holds none."""
            return MISSING if frame[f"{ticks[-1]}.Bid{currency}Conversion"].null_count() else (gathered(f"Ask{currency}Conversion"), gathered(f"Bid{currency}Conversion"))
        stamps = np.stack([frame[f"{tick}.Timestamp"].dt.epoch("ms").to_numpy() for tick in ticks])
        return cls(security, timeframe, frame["Timestamp"].dt.epoch("ms").to_numpy(), frame["Volume"].to_numpy(), stamps, gathered("Ask"), gathered("Bid"), gathered("Volume"), rated("Base"), rated("Quote"))

    def slice(self, start: int, stop: int | Missing = MISSING) -> BarsAPI:
        """Gives a part of the table, which shares its numbers.

        Args:
            start: The first bar.
            stop: The bar after the last; `MISSING` goes to the end.
        """
        part = slice(start, None if stop is MISSING else stop)
        base, quote = (rates if rates is MISSING else tuple(side[:, part] for side in rates) for rates in (self.Base, self.Quote))
        return BarsAPI(self.Security, self.Timeframe, self.Labels[part], self.Volumes[part], self.Stamps[:, part], self.Asks[:, part], self.Bids[:, part], self.Sizes[:, part], base, quote)

    @property
    def columns(self) -> list[str]:
        """The names of the frame's columns, in order."""
        fields = ("UID", "Volume", "Security", "Timestamp", "Ask", "Bid", "AskBaseConversion", "BidBaseConversion", "AskQuoteConversion", "BidQuoteConversion")
        return [f"{point}.{side}.{field}" for point in self._places_ for side in ("AskTick", "MidTick", "BidTick") for field in fields] + ["Volume", "Security", "Timeframe", "Timestamp"]

    def column(self, name: str) -> pl.Series:
        """Builds one column of the frame.

        Args:
            name: Its name, such as `HighPoint.AskTick.Ask` or `Volume`.
        """
        *path, field = name.split(".")
        if not path:
            match field:
                case "Volume": return pl.Series(name, self.Volumes)
                case "Security": return pl.repeat(self.Security.UID, len(self), dtype=pl.Int64, eager=True).alias(name)
                case "Timeframe": return pl.repeat(self.Timeframe.UID, len(self), dtype=pl.String, eager=True).alias(name)
                case "Timestamp": return self._moments_(name, self.Labels)
        tick = self._places_[path[0]][("AskTick", "MidTick", "BidTick").index(path[1])]
        match field:
            case "UID": return pl.Series(name, (self.Security.UID << TickAPI.bits()) | self.Stamps[tick])
            case "Volume": return pl.Series(name, self.Sizes[tick])
            case "Security": return pl.repeat(self.Security.UID, len(self), dtype=pl.Int64, eager=True).alias(name)
            case "Timestamp": return self._moments_(name, self.Stamps[tick])
            case "Ask": return pl.Series(name, self.Asks[tick])
            case "Bid": return pl.Series(name, self.Bids[tick])
        rates = self.Base if "Base" in field else self.Quote
        if rates is MISSING: return pl.repeat(None, len(self), dtype=pl.Float64, eager=True).alias(name)
        return pl.Series(name, np.ascontiguousarray(rates[0 if field.startswith("Ask") else 1][tick]))

    @staticmethod
    def _moments_(name: str, stamps: np.ndarray) -> pl.Series:
        """Converts epoch milliseconds to a microsecond datetime column.

        Args:
            name: The column's name.
            stamps: The stamps.
        """
        return pl.Series(name, stamps).cast(pl.Datetime("ms")).cast(pl.Datetime("us"))

    def frame(self) -> pl.DataFrame:
        """Builds every column, the flattened frame a market reads."""
        return pl.DataFrame([self.column(name) for name in self.columns])

    def _tick_(self, tick: int, index: int) -> TickAPI:
        """Builds one tick of a bar.

        Args:
            tick: The tick's place among the nine.
            index: The bar.
        """
        base, quote = ((None, None) if rates is MISSING else (float(rates[0][tick, index]), float(rates[1][tick, index])) for rates in (self.Base, self.Quote))
        return TickAPI(Security=self.Security, Timestamp=epoch_to_datetime(int(self.Stamps[tick, index])), Ask=float(self.Asks[tick, index]), Bid=float(self.Bids[tick, index]),
                       AskBaseConversion=base[0], BidBaseConversion=base[1], AskQuoteConversion=quote[0], BidQuoteConversion=quote[1], Volume=float(self.Sizes[tick, index]))

    def point(self, name: str, index: int) -> PointAPI:
        """Builds one point of a bar; sides whose ticks came at the same time share one, the bid's first.

        Args:
            name: The point, such as `HighPoint`.
            index: The bar.
        """
        ask, mid, bid = self._places_[name]
        ask_stamp, mid_stamp, bid_stamp = self.Stamps[ask, index], self.Stamps[mid, index], self.Stamps[bid, index]
        bid_tick = self._tick_(bid, index)
        ask_tick = bid_tick if ask_stamp == bid_stamp else self._tick_(ask, index)
        return PointAPI(AskTick=ask_tick, MidTick=bid_tick if mid_stamp == bid_stamp else ask_tick if mid_stamp == ask_stamp else self._tick_(mid, index), BidTick=bid_tick)

    def opening(self, index: int, first: TickAPI) -> BarAPI:
        """Builds a bar as it stands when it opens: its first tick alone, with no volume yet.

        Args:
            index: The row.
            first: The tick. The row's own open will not do: a brick's is a level that depends on the side it goes on to take.
        """
        point = PointAPI(AskTick=first, MidTick=first, BidTick=first)
        return BarAPI(Security=self.Security, Timeframe=self.Timeframe, Timestamp=epoch_to_datetime(int(self.Labels[index])), GapPoint=self.point("GapPoint", index),
                      OpenPoint=point, HighPoint=point, LowPoint=point, ClosePoint=point, Volume=0.0)

    def marks(self, index: int) -> MarkAPI:
        """Reads the plain numbers the engine and the book need of a bar.

        Args:
            index: The bar.
        """
        stamps, asks, bids = self.Stamps[:, index].tolist(), self.Asks[:, index].tolist(), self.Bids[:, index].tolist()
        rates = [1.0] * 9 if self.Quote is MISSING else self.Quote[1][:, index].tolist()
        # Sides whose ticks came at the same time read the bid's, as the point's shared tick does
        high, low = 4 if stamps[2] == stamps[4] else 2, 7 if stamps[5] == stamps[7] else 5
        return MarkAPI(Timestamp=epoch_to_datetime(int(self.Labels[index])), Opened=stamps[1], Closed=stamps[8], Close=epoch_to_datetime(stamps[8]), Ask=asks[8], Bid=bids[8], Rate=rates[8],
                       HighAsk=asks[high], HighAskRate=rates[high], HighBid=bids[4], HighBidRate=rates[4], LowAsk=asks[low], LowAskRate=rates[low], LowBid=bids[7], LowBidRate=rates[7],
                       AskFirst=stamps[2] <= stamps[5], BidFirst=stamps[4] <= stamps[7])

    def walk(self, index: int) -> list[tuple[int, float, float]]:
        """Lists the ticks a walk of a bar visits, as `(epoch milliseconds, ask, bid)`: its open, the extremes of each side and its close, in time order and each moment once.

        Args:
            index: The bar.
        """
        stamps, asks, bids = self.Stamps[:, index].tolist(), self.Asks[:, index].tolist(), self.Bids[:, index].tolist()
        ticks = {stamps[tick]: tick for tick in (1, 2, 4, 5, 7, 8)}
        return [(stamp, asks[ticks[stamp]], bids[ticks[stamp]]) for stamp in sorted(ticks)]

    def __len__(self) -> int:
        """The number of bars."""
        return self.Labels.size

    def __getitem__(self, index: int) -> BarAPI:
        """Gives a bar, whose points are built when read.

        Args:
            index: The bar; a negative one counts from the end.

        Raises:
            IndexError: If there is no such bar.
        """
        place = index + len(self) if index < 0 else index
        if not 0 <= place < len(self): raise IndexError(f"Bar {index}: Refused · {len(self)} Bars")
        return _Bar_(self, place)

    def __iter__(self) -> Iterator[BarAPI]:
        """Goes through the bars."""
        return (_Bar_(self, index) for index in range(len(self)))