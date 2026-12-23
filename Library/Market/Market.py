"""`MarketAPI`: the market frame a strategy reads, with a series per tick group, bar point and volume.

The frame holds ticks or flattened bars. Live, it grows by `update_data`; offline, a `CursorAPI` holds the whole run and `advance` reveals
it bar by bar. `pull_ticks` and `pull_bars` read a window of the tape from the database.
"""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Union, ClassVar, TYPE_CHECKING

from Library.Database.Dataframe import pl
from Library.Database.Datapoint import DatapointAPI
from Library.Market.Cursor import CursorAPI
from Library.Market.Price import PriceMode
from Library.Market.Series import SeriesAPI
from Library.Market.Tape import TapeAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Typing import MISSING, Missing

if TYPE_CHECKING:
    from Library.Database.Database import DatabaseAPI
    from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
    from Library.Market.Tick import TickAPI
    from Library.Market.Bar import BarAPI

@dataclass(kw_only=True)
class MarketAPI(DatapointAPI):
    """The strategy-facing market: one polars frame of ticks or bars and the `SeriesAPI` views over it.

    `Ticks` reads a tick frame; `GapPoints`, `OpenPoints`, `HighPoints`, `LowPoints`, `ClosePoints` and `Volume` read a bar frame.
    `mode` is the price side that each series' `Price` resolves to. Names registered in `_named_` read as attributes.
    """

    Schema: ClassVar[str] = "Market"
    Table: ClassVar[str] = "Market"

    mode: PriceMode = field(default=PriceMode.Bid, repr=False)
    _offset_: int = field(default=1, init=False)
    _data_: Union[pl.DataFrame, CursorAPI, None] = field(default=None, init=False)

    def __post_init__(self,
                      db: Union[DatabaseAPI, None],
                      migrate: bool,
                      autoload: bool,
                      autooverload: bool,
                      autosave: bool) -> None:
        """Builds the series views and then initializes the datapoint.

        Args:
            db: The database or `None`.
            migrate: Whether to migrate the table.
            autoload: Whether to load the row on construction.
            autooverload: Whether to overload the row on construction.
            autosave: Whether to save on change.
        """
        self.Ticks = SeriesAPI("", multiple=True, mode=self.mode)
        self.GapPoints = SeriesAPI("GapPoint", point=True, mode=self.mode)
        self.OpenPoints = SeriesAPI("OpenPoint", point=True, mode=self.mode)
        self.HighPoints = SeriesAPI("HighPoint", point=True, mode=self.mode)
        self.LowPoints = SeriesAPI("LowPoint", point=True, mode=self.mode)
        self.ClosePoints = SeriesAPI("ClosePoint", point=True, mode=self.mode)
        self.Volume = SeriesAPI("Volume", multiple=False, mode=self.mode)
        self.Name: Union[str, None] = None
        self.Bar: Union[BarAPI, None] = None
        self._named_: dict = {}
        super().__post_init__(db=db, migrate=migrate, autoload=autoload, autooverload=autooverload, autosave=autosave)

    def __getattr__(self, name: str) -> Any:
        """Resolves a registered market name as an attribute.

        Args:
            name: The attribute asked for.

        Returns:
            The object registered under that name.

        Raises:
            AttributeError: If the name is neither an attribute nor a registered market.
        """
        named = self.__dict__.get("_named_")
        if named is not None and name in named: return named[name]
        raise AttributeError(f"{type(self).__name__} has no attribute or market {name!r}")

    def _bind_(self, bar: bool) -> None:
        """Binds the frame to the series that read it.

        Args:
            bar: Whether the frame holds bars (the point and volume series) rather than ticks (the tick series).
        """
        if bar:
            self.GapPoints.init_data(self._data_)
            self.OpenPoints.init_data(self._data_)
            self.HighPoints.init_data(self._data_)
            self.LowPoints.init_data(self._data_)
            self.ClosePoints.init_data(self._data_)
            self.Volume.init_data(self._data_)
        else:
            self.Ticks.init_data(self._data_)

    @staticmethod
    def pull_ticks(db: PostgresDatabaseAPI, security: int, start: datetime, stop: datetime) -> pl.DataFrame:
        """Reads a window of ticks from the tape.

        Args:
            db: The open connection.
            security: The security's UID.
            start: The window's first moment.
            stop: The window's last moment.

        Returns:
            The ticks as a frame.
        """
        return TapeAPI.read(db, security, start, stop).frame()

    @staticmethod
    def pull_bars(db: PostgresDatabaseAPI, security: int, timeframe: Union[str, TimeframeAPI], start: Union[datetime, Missing] = MISSING, stop: Union[datetime, Missing] = MISSING, limit: Union[int, Missing] = MISSING) -> pl.DataFrame:
        """Builds bars from the tape, either between two moments or the last bars before one.

        Args:
            db: The open connection.
            security: The security's UID.
            timeframe: The timeframe or its name.
            start: The first moment, for a window read.
            stop: The last moment, or the moment to count back from with `limit`.
            limit: The number of bars before `stop`; when given it replaces `start`.

        Returns:
            The flattened bar frame with its tick columns.
        """
        timeframe = timeframe if isinstance(timeframe, TimeframeAPI) else TimeframeAPI(UID=timeframe)
        if limit is not MISSING:
            tape, bars = TapeAPI.before(db, security, timeframe, stop, int(limit))
        else:
            tape, bars = TapeAPI.span(db, security, timeframe, start, stop)
            bars = bars.filter(pl.col("Timestamp") >= datetime_to_epoch(start))
        return tape.materialize(bars, timeframe)

    @property
    def Cursor(self) -> Union[CursorAPI, Missing]:
        """The cursor that reveals an offline market; `MISSING` for one that grows bar by bar."""
        return self._data_ if isinstance(self._data_, CursorAPI) else MISSING

    def dataframe(self, columns: Union[list[str], Missing] = MISSING) -> pl.DataFrame:
        """Gives the market frame.

        Args:
            columns: The columns wanted, of which those the frame lacks are left out; `MISSING` gives them all.

        Returns:
            The frame, empty before any data is bound.
        """
        if self._data_ is None: return pl.DataFrame()
        if columns is not MISSING: return self._data_.select([name for name in columns if name in self._data_.columns])
        return self._data_.select(self._data_.columns) if isinstance(self._data_, CursorAPI) else self._data_

    def head(self, n: int = MISSING) -> pl.DataFrame:
        """Gives the first rows of the frame.

        Args:
            n: The number of rows; `MISSING` gives the whole frame.
        """
        return self.dataframe().head(n) if n is not MISSING else self.dataframe()

    def tail(self, n: int = MISSING) -> pl.DataFrame:
        """Gives the last rows of the frame.

        Args:
            n: The number of rows; `MISSING` gives the whole frame.
        """
        return self.dataframe().tail(n) if n is not MISSING else self.dataframe()

    def last(self, shift: int = 0) -> pl.DataFrame:
        """Gives one row of the frame, counted back from the offset row.

        Args:
            shift: Rows further back than the offset row.

        Returns:
            The row as the frame's indexer returns it.
        """
        return self.dataframe()[-(self._offset_ + shift)]

    def init_data(self, data: Union[pl.DataFrame, CursorAPI]) -> None:
        """Replaces the frame and binds it to the series.

        Args:
            data: The frame of ticks, or of bars when it has a timeframe column; a cursor over one to reveal it row by row.
        """
        from Library.Market.Bar import BarAPI
        self._data_ = data if isinstance(data, CursorAPI) else data.rechunk()
        self._bind_(str(BarAPI.ID.Timeframe) in data.columns)

    def update_data(self, data: Union[TickAPI, BarAPI, pl.DataFrame]) -> None:
        """Starts the frame from the first data and appends every later one; a market on a cursor already holds its bars, so it reveals the next one.

        Args:
            data: A tick, a bar or a frame; a frame is a bar frame when it has a timeframe column.
        """
        if self.Cursor is not MISSING: return self.advance()
        from Library.Market.Bar import BarAPI
        if isinstance(data, pl.DataFrame):
            df, bar = data, str(BarAPI.ID.Timeframe) in data.columns
        else:
            df, bar = pl.DataFrame([data.dict(flatten=True)], strict=False), isinstance(data, BarAPI)
        if self._data_ is None or self._data_.width == 0:
            # A first row without rates would leave their columns with no type, and the first rates after it with nowhere to go
            self._data_ = df.with_columns(pl.col("^.*Conversion$").cast(pl.Float64)).rechunk()
            self._bind_(bar)
        else:
            self._data_.extend(df)

    def advance(self, count: int = 1) -> None:
        """Reveals the next rows of a market bound to a cursor.

        Args:
            count: How many.

        Raises:
            IndexError: If the table has fewer left.
        """
        self._data_.advance(count)

    def update_offset(self, offset: int = 1) -> None:
        """Sets the row that counts as the latest, in every series.

        Args:
            offset: The row counted back from the end of the frame (1 is the newest).
        """
        self._offset_ = offset
        self.Ticks.update_offset(offset)
        self.GapPoints.update_offset(offset)
        self.OpenPoints.update_offset(offset)
        self.HighPoints.update_offset(offset)
        self.LowPoints.update_offset(offset)
        self.ClosePoints.update_offset(offset)
        self.Volume.update_offset(offset)

    def __repr__(self) -> str:
        """Renders the market as its frame."""
        return repr(self.dataframe())