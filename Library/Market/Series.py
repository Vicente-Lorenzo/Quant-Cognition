"""Column views over the market frame: `SeriesAPI` reads a column, a tick group or a bar point by its dotted prefix.

A leaf series is one column; a multiple series groups the columns of a tick (ask, bid, conversions and volume) and a point series
groups an ask, mid and bid tick. Reads count back from the newest row: offset 1 (the default) is the newest row, 2 the one before it.
`MidSeriesAPI` computes the mid of its parent's ask and bid instead of reading a column.
"""
from __future__ import annotations

from typing import Union, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Market.Cursor import CursorAPI
from Library.Market.Price import PriceMode
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Market.Point import PointAPI
    from Library.Market.Tick import TickAPI

class SeriesAPI:
    """A view of the market frame under one column prefix, with last, tail and comparison helpers.

    Kinds: a leaf (one column); a multiple (the columns of a tick); a point (an ask, mid and bid tick under it).
    The frame is shared with the owner through `init_data`; the series never copies it.
    """

    def __init__(self, prefix: str = "", multiple: bool = False, parent: Union[SeriesAPI, None] = None, mode: PriceMode = PriceMode.Bid, point: bool = False) -> None:
        """Builds the series and the child series its kind has.

        Args:
            prefix: The dotted column prefix; empty for a tick at the frame's top level.
            multiple: Whether the series groups the columns of one tick.
            parent: The series that owns this one.
            mode: The price side `Price` resolves to.
            point: Whether the series is a point (three ticks); it is also a multiple.
        """
        self._prefix_: str = prefix
        self._multiple_: bool = multiple or point
        self._point_: bool = point
        self._parent_: Union[SeriesAPI, None] = parent
        self._mode_ = mode
        self._offset_: int = 1
        self._data_: Union[pl.DataFrame, CursorAPI, None] = None
        self._columns_: Union[list[str], None] = None
        p = f"{prefix}." if prefix else ""
        if point:
            self.AskTick = SeriesAPI(f"{p}AskTick", True, self, mode)
            self.MidTick = SeriesAPI(f"{p}MidTick", True, self, mode)
            self.BidTick = SeriesAPI(f"{p}BidTick", True, self, mode)
            self.Ask = self.AskTick.Ask
            self.Mid = self.MidTick.Mid
            self.Bid = self.BidTick.Bid
            self._children_ = [self.AskTick, self.MidTick, self.BidTick]
            self._leaves_ = [self.Ask, self.Bid]
        elif multiple:
            self.Ask = SeriesAPI(f"{p}Ask", False, self, mode)
            self.Mid = MidSeriesAPI(f"{p}Mid", self, mode)
            self.Bid = SeriesAPI(f"{p}Bid", False, self, mode)
            self.AskBaseConversion = SeriesAPI(f"{p}AskBaseConversion", False, self, mode)
            self.BidBaseConversion = SeriesAPI(f"{p}BidBaseConversion", False, self, mode)
            self.AskQuoteConversion = SeriesAPI(f"{p}AskQuoteConversion", False, self, mode)
            self.BidQuoteConversion = SeriesAPI(f"{p}BidQuoteConversion", False, self, mode)
            self.Volume = SeriesAPI(f"{p}Volume", False, self, mode)
            self._children_ = [self.Ask, self.Bid, self.AskBaseConversion, self.BidBaseConversion, self.AskQuoteConversion, self.BidQuoteConversion, self.Volume]
            self._leaves_ = self._children_
        else:
            self._children_ = []
            self._leaves_ = []

    @property
    def Price(self) -> SeriesAPI:
        """The series of the configured price side.

        Returns:
            The ask, mid or bid child of a multiple series by `mode`; a leaf returns itself.
        """
        if not self._multiple_: return self
        return self.Ask if self._mode_ == PriceMode.Ask else self.Mid if self._mode_ == PriceMode.Mid else self.Bid

    def init_data(self, data: Union[pl.DataFrame, CursorAPI]) -> None:
        """Binds the market frame to this series and its children.

        Args:
            data: The frame, or the cursor that reveals it.
        """
        self._data_ = data
        for child in self._children_: child.init_data(data)

    def update_offset(self, offset: int = 1) -> None:
        """Sets which row counts as the latest, for this series and its children.

        Args:
            offset: The row `last(0)` reads, counted back from the end of the frame (1 is the newest row).
        """
        self._offset_ = offset
        for child in self._children_: child.update_offset(offset)

    def _column_(self) -> list[str]:
        """Lists the frame columns the series covers, computed once.

        Returns:
            The prefix for a leaf, otherwise the columns of every child.
        """
        if self._columns_ is None:
            if not self._multiple_:
                self._columns_ = [self._prefix_]
            else:
                cols = []
                for c in self._children_: cols.extend(c._column_())
                self._columns_ = cols
        return self._columns_

    def dataframe(self) -> Union[pl.DataFrame, pl.Series]:
        """Reads the series from the frame.

        Returns:
            A `pl.Series` for a leaf, a `pl.DataFrame` of the covered columns present in the frame for a multiple; empty when the frame is unset or the column absent.
        """
        if self._data_ is None: return pl.DataFrame() if self._multiple_ else pl.Series(self._prefix_, dtype=pl.Float64)
        if self._multiple_:
            columns = set(self._data_.columns)
            return self._data_.select([c for c in self._column_() if c in columns])
        try: return self._data_.get_column(self._prefix_)
        except pl.exceptions.ColumnNotFoundError: return pl.Series(self._prefix_, dtype=pl.Float64)

    def _slice_(self, shift: int, length: int, whole: bool) -> pl.DataFrame:
        """Cuts the frame rows a multiple series reads.

        Args:
            shift: Rows further back than the offset row.
            length: The number of rows wanted.
            whole: Whether to give every column of the frame rather than those the series' ticks are built from.

        Returns:
            Up to `length` rows ending at the row `offset + shift` back from the end; an empty frame when nothing is left.
        """
        if self._data_ is None or self._data_.is_empty(): return pl.DataFrame()
        start = max(0, self._data_.height - self._offset_ - shift - length + 1)
        end = self._data_.height - self._offset_ - shift + 1
        if start >= end or end <= 0: return pl.DataFrame()
        prefixes, columns = MISSING if whole else self._prefixes_(), self._data_.columns
        return self._data_.select([name for name in columns if whole or name.rpartition(".")[0] in prefixes]).slice(start, end - start)

    def _prefixes_(self) -> set[str]:
        """Lists the prefixes whose columns the series' ticks are built from; the top level is one, since a tick falls back to it."""
        return {"", *(child._prefix_ for child in self._children_)} if self._point_ else {"", self._prefix_}

    @staticmethod
    def _tick_(row: dict, prefix: str) -> TickAPI:
        """Builds a tick from a frame row.

        Args:
            row: The row as a dict.
            prefix: The dotted prefix of the tick's columns; empty reads the top-level columns.

        Returns:
            The tick; a column missing under the prefix falls back to the unprefixed one.
        """
        from Library.Market.Tick import TickAPI
        p = f"{prefix}." if prefix else ""
        return TickAPI(UID=row.get(f"{p}UID", row.get("UID")), Timestamp=row.get(f"{p}Timestamp", row.get("Timestamp")), Security=row.get(f"{p}Security", row.get("Security")), Ask=row.get(f"{p}Ask", row.get("Ask")), Bid=row.get(f"{p}Bid", row.get("Bid")), AskBaseConversion=row.get(f"{p}AskBaseConversion", row.get("AskBaseConversion")), BidBaseConversion=row.get(f"{p}BidBaseConversion", row.get("BidBaseConversion")), AskQuoteConversion=row.get(f"{p}AskQuoteConversion", row.get("AskQuoteConversion")), BidQuoteConversion=row.get(f"{p}BidQuoteConversion", row.get("BidQuoteConversion")), Volume=row.get(f"{p}Volume", row.get("Volume")))

    def _item_(self, row: dict) -> Union[TickAPI, PointAPI]:
        """Builds the object a multiple series reads from a row.

        Args:
            row: The row as a dict.

        Returns:
            A tick, or a point of three ticks for a point series.
        """
        if not self._point_: return self._tick_(row, self._prefix_)
        from Library.Market.Point import PointAPI
        return PointAPI(AskTick=self._tick_(row, self.AskTick._prefix_), MidTick=self._tick_(row, self.MidTick._prefix_), BidTick=self._tick_(row, self.BidTick._prefix_))

    def _each_(self, other: Union[SeriesAPI, float, int], method, shift: int, dataframe: bool) -> Union[list[bool], pl.DataFrame]:
        """Applies a comparison to every leaf of two multiple series.

        Args:
            other: The series to compare with.
            method: The comparison, called as `method(leaf, other_leaf, shift)`.
            shift: Rows back from the newest read.
            dataframe: Whether to return a frame keyed by leaf column rather than a list.

        Returns:
            The results in leaf order, or a one-row frame of them.

        Raises:
            ValueError: If `other` is not a multiple series.
        """
        if not isinstance(other, SeriesAPI) or not other._multiple_: raise ValueError("Ambiguous comparison.")
        r = {c._prefix_: method(c, o, shift) for c, o in zip(self._leaves_, other._leaves_)}
        return pl.DataFrame(r) if dataframe else list(r.values())

    def last(self, shift: int = 0, dataframe: bool = False):
        """Reads one row, counted back from the offset row.

        Args:
            shift: Rows further back than the offset row.
            dataframe: For a multiple series, return the row as a frame.

        Returns:
            The value of a leaf, a tick or point (or a frame) for a multiple; `None` when out of range or empty.
        """
        if not self._multiple_:
            s = self.dataframe()
            if isinstance(s, pl.DataFrame) or s.is_empty() or self._offset_ + shift > s.len() or self._offset_ + shift <= 0: return None
            return s[-(self._offset_ + shift)]
        df = self._slice_(shift, 1, dataframe)
        if dataframe: return df
        if df.is_empty(): return None
        return self._item_(df.to_dicts()[0])

    def tail(self, n: int = MISSING, dataframe: bool = False):
        """Reads the rows up to the offset row, in order.

        Args:
            n: The number of rows; `MISSING` reads them all.
            dataframe: For a multiple series, return a frame.

        Returns:
            A `pl.Series` for a leaf, a frame or a list of ticks or points for a multiple; empty when there is nothing.
        """
        if not self._multiple_:
            s = self.dataframe()
            if isinstance(s, pl.DataFrame) or s.is_empty(): return pl.Series(self._prefix_, dtype=pl.Float64)
            end = s.len() - self._offset_ + 1
            return pl.Series(self._prefix_, dtype=pl.Float64) if end <= 0 else s[(0 if n is MISSING else max(0, end - n)):end]
        df = self._slice_(0, n if n is not MISSING else (self._data_.height if self._data_ is not None else 0), dataframe)
        if dataframe: return df
        if df.is_empty(): return []
        return [self._item_(r) for r in df.to_dicts()]

    def over(self, other: Union[SeriesAPI, float, int], shift: int = 0, dataframe: bool = False) -> Union[bool, list[bool], pl.DataFrame]:
        """Tests whether the value is above another.

        Args:
            other: A leaf series or a number; a multiple series compares leaf by leaf.
            shift: Rows back from the newest read.
            dataframe: For a multiple series, return a frame.

        Returns:
            `False` where a value is missing; a list or frame of results for a multiple series.

        Raises:
            ValueError: If a leaf is compared with a multiple series.
        """
        if self._multiple_: return self._each_(other, SeriesAPI.over, shift, dataframe)
        lst = self.last(shift)
        if isinstance(other, SeriesAPI):
            if other._multiple_: raise ValueError("Ambiguous comparison.")
            olst = other.last(shift)
            return lst > olst if lst is not None and olst is not None else False
        return lst > other if lst is not None and other is not None else False

    def under(self, other: Union[SeriesAPI, float, int], shift: int = 0, dataframe: bool = False) -> Union[bool, list[bool], pl.DataFrame]:
        """Tests whether the value is below another.

        Args:
            other: A leaf series or a number; a multiple series compares leaf by leaf.
            shift: Rows back from the newest read.
            dataframe: For a multiple series, return a frame.

        Returns:
            `False` where a value is missing; a list or frame of results for a multiple series.

        Raises:
            ValueError: If a leaf is compared with a multiple series.
        """
        if self._multiple_: return self._each_(other, SeriesAPI.under, shift, dataframe)
        lst = self.last(shift)
        if isinstance(other, SeriesAPI):
            if other._multiple_: raise ValueError("Ambiguous comparison.")
            olst = other.last(shift)
            return lst < olst if lst is not None and olst is not None else False
        return lst < other if lst is not None and other is not None else False

    def crossover(self, other: Union[SeriesAPI, float, int], shift: int = 0, dataframe: bool = False) -> Union[bool, list[bool], pl.DataFrame]:
        """Tests whether the value rose above another: over now and under one row earlier.

        Args:
            other: A leaf series or a number; a multiple series compares leaf by leaf.
            shift: Rows back from the newest read.
            dataframe: For a multiple series, return a frame.

        Returns:
            The result, or a list or frame of results for a multiple series.
        """
        if self._multiple_: return self._each_(other, SeriesAPI.crossover, shift, dataframe)
        return self.over(other, shift) and self.under(other, shift + 1)

    def crossunder(self, other: Union[SeriesAPI, float, int], shift: int = 0, dataframe: bool = False) -> Union[bool, list[bool], pl.DataFrame]:
        """Tests whether the value fell below another: under now and over one row earlier.

        Args:
            other: A leaf series or a number; a multiple series compares leaf by leaf.
            shift: Rows back from the newest read.
            dataframe: For a multiple series, return a frame.

        Returns:
            The result, or a list or frame of results for a multiple series.
        """
        if self._multiple_: return self._each_(other, SeriesAPI.crossunder, shift, dataframe)
        return self.under(other, shift) and self.over(other, shift + 1)

    def __repr__(self) -> str:
        """Renders the series as its frame."""
        return repr(self.dataframe())

class MidSeriesAPI(SeriesAPI):
    """A leaf series computed as the mean of its parent's ask and bid, never stored in the frame."""

    def __init__(self, prefix: str, parent: SeriesAPI, mode: PriceMode) -> None:
        """Builds the series.

        Args:
            prefix: The dotted prefix naming the computed column.
            parent: The multiple series whose ask and bid it averages.
            mode: The price side of the parent.
        """
        super().__init__(prefix, False, parent, mode)

    def dataframe(self) -> pl.Series:
        """Computes the mid of the whole ask and bid columns.

        Returns:
            The mid as a series named by the prefix.
        """
        return ((self._parent_.Ask.dataframe() + self._parent_.Bid.dataframe()) / 2).alias(self._prefix_)

    def last(self, shift: int = 0, dataframe: bool = False) -> Union[float, None]:
        """Computes the mid of one row.

        Args:
            shift: Rows further back than the offset row.
            dataframe: Unused; the result is a number.

        Returns:
            The mid, or `None` when the ask or bid is missing.
        """
        ask, bid = self._parent_.Ask.last(shift), self._parent_.Bid.last(shift)
        return None if ask is None or bid is None else (ask + bid) / 2

    def tail(self, n: int = MISSING, dataframe: bool = False) -> pl.Series:
        """Computes the mid of the newest rows.

        Args:
            n: The number of rows; `MISSING` reads them all.
            dataframe: Unused; the result is a series.

        Returns:
            The mid as a series named by the prefix.
        """
        return ((self._parent_.Ask.tail(n) + self._parent_.Bid.tail(n)) / 2).alias(self._prefix_)