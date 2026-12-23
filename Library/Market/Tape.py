"""The tick tape: one security's ticks as four arrays, the `Market.Tick` hypertable behind them and the bars built from them.

`TapeAPI` reads a window of ticks (in parallel, optionally into shared memory), writes it back, builds bars on demand,
routes the currency conversions and materializes bars with their ticks as a frame. `ShareAPI` owns the shared blocks a parent
hands to its workers. Prices are stored as integers in 1/100 000 and read as floats.
"""
from __future__ import annotations

from typing import Union
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor

from Library.Database.Dataframe import np, pl
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime, utc_now
from Library.Utility.Memory import BlockAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(frozen=True)
class TapeAPI:
    """One security's ticks as four aligned arrays: epoch-millisecond stamps, asks, bids and volumes.

    Attributes:
        Security: The security's UID.
        Stamps: The tick moments in epoch milliseconds, ascending.
        Asks: The ask prices.
        Bids: The bid prices.
        Volumes: The tick volumes; a tick without a stored size counts the sides that moved (1 or 2).
        Bounds: The `(low, high)` epoch milliseconds the tape was read for, or `None` for a derived view.
        Memory: The shared block the arrays live in, or `None` for private arrays.
    """

    Security: int
    Stamps: np.ndarray
    Asks: np.ndarray
    Bids: np.ndarray
    Volumes: np.ndarray
    Bounds: Union[tuple[int, int], None] = None
    Memory: Union[BlockAPI, None] = field(default=None, repr=False, compare=False)

    @staticmethod
    def _table_() -> str:
        """Names the tick table, quoted."""
        return '"Market"."Tick"'

    @staticmethod
    def _interval_() -> int:
        """Gives the hypertable's chunk length.

        Returns:
            31 days in milliseconds.
        """
        return 31 * 86_400_000

    @staticmethod
    def _row_() -> np.dtype:
        """Gives the layout of one price row in a binary read: big-endian UID, ask and bid as 64-bit integers."""
        return np.dtype([("UID", ">i8"), ("Ask", ">i8"), ("Bid", ">i8")])

    @staticmethod
    def _size_() -> np.dtype:
        """Gives the layout of one size row in a binary read: big-endian UID and a 64-bit float volume."""
        return np.dtype([("UID", ">i8"), ("Volume", ">f8")])

    @staticmethod
    def _bounds_(security: int) -> tuple[int, int]:
        """Gives the range of UIDs a security owns.

        Args:
            security: The security's UID.

        Returns:
            The lowest and highest possible UID of the security.
        """
        return security << TickAPI.bits(), ((security + 1) << TickAPI.bits()) - 1

    @staticmethod
    def _chunks_(low: int, high: int, size: int = 4_000_000) -> list[tuple[int, int]]:
        """Splits an index range into pieces of at most a given size.

        Args:
            low: The first index.
            high: The end index.
            size: The largest piece.

        Returns:
            The `(start, stop)` pairs covering the range; the last stops at `high`.
        """
        return [(start, min(start + size, high)) for start in range(low, high, size)]

    @staticmethod
    def _moments_(stamps: np.ndarray) -> pl.Series:
        """Converts epoch milliseconds to a microsecond datetime series.

        Args:
            stamps: The stamps in epoch milliseconds.
        """
        return pl.Series(stamps).cast(pl.Datetime("ms")).cast(pl.Datetime("us"))

    @staticmethod
    def _length_(timeframe: TimeframeAPI) -> timedelta:
        """Gives the longest a bar of a timeframe can last.

        Args:
            timeframe: The timeframe.

        Returns:
            The timeframe's duration, or one day for a tick timeframe, whose bars never cross a session day.

        Raises:
            ValueError: If the timeframe is Renko, whose bricks last as long as the price stays between two levels.
        """
        if timeframe.IsRenko: raise ValueError(f"Timeframe {timeframe.UID}: Refused · A Brick Has No Longest Duration")
        return timedelta(days=1) if timeframe.IsTick else timedelta(seconds=timeframe.Seconds)

    @staticmethod
    def _day_() -> TimeframeAPI:
        """Gives the timeframe of a session day, from which tick bars count."""
        return TimeframeAPI(UID="D1")

    @classmethod
    def _spans_(cls, low: int, high: int) -> list[tuple[int, int]]:
        """Splits a UID range at the hypertable's chunk boundaries so that each piece is one chunk's read.

        Args:
            low: The first UID.
            high: The last UID.

        Returns:
            The inclusive `(low, high)` pairs in order; empty when `high < low`.
        """
        if high < low: return []
        interval = cls._interval_()
        starts = [low, *range((low // interval + 1) * interval, high + 1, interval)]
        return list(zip(starts, [*(start - 1 for start in starts[1:]), high]))

    @staticmethod
    def _zone_(first: int, last: int, zone: str) -> tuple[np.ndarray, np.ndarray]:
        """Finds where a time zone's offset from UTC changes over a span of stamps.

        The offsets are sampled on a 15-minute grid, which is finer than any change of offset.

        Args:
            first: The first stamp in epoch milliseconds.
            last: The last stamp in epoch milliseconds.
            zone: The time zone name.

        Returns:
            The grid stamps at which a constant offset starts and the offsets (local minus UTC) in milliseconds.
        """
        step = 900_000
        grid = np.arange(first // step * step, last + step, step, dtype=np.int64)
        offsets = pl.Series(grid).cast(pl.Datetime("ms")).dt.replace_time_zone("UTC").dt.convert_time_zone(zone).dt.replace_time_zone(None).cast(pl.Int64).to_numpy() - grid
        change = np.flatnonzero(np.diff(offsets)) + 1
        return np.concatenate((grid[:1], grid[change])), np.concatenate((offsets[:1], offsets[change]))

    @staticmethod
    def _bucket_(session: np.ndarray, timeframe: TimeframeAPI) -> np.ndarray:
        """Gives the bar each session-shifted stamp falls in.

        Args:
            session: Stamps in epoch milliseconds already shifted onto the session clock.
            timeframe: The timeframe.

        Returns:
            The bar number: months or years since the epoch for `MN` and `Y`, weeks starting on the session's Monday for `W`, otherwise the count of timeframe lengths.
        """
        value, day = timeframe.Value or 1, 86_400_000
        match timeframe.Unit:
            case "MN": return session.astype("datetime64[ms]").astype("datetime64[M]").astype(np.int64) // value
            case "Y": return session.astype("datetime64[ms]").astype("datetime64[Y]").astype(np.int64) // value
            case "W": return (session - 4 * day) // (value * 7 * day)
            case _: return session // round(timeframe.Seconds * 1000)

    @staticmethod
    def _origins_(keys: np.ndarray, timeframe: TimeframeAPI) -> np.ndarray:
        """Inverts `_bucket_`: gives the session-clock stamp at which each bar opens.

        Args:
            keys: The bar numbers `_bucket_` returned.
            timeframe: The timeframe.

        Returns:
            The opens in epoch milliseconds on the session clock.
        """
        value, day = timeframe.Value or 1, 86_400_000
        match timeframe.Unit:
            case "MN": return (keys * value).astype("datetime64[M]").astype("datetime64[ms]").astype(np.int64)
            case "Y": return (keys * value).astype("datetime64[Y]").astype("datetime64[ms]").astype(np.int64)
            case "W": return keys * value * 7 * day + 4 * day
            case _: return keys * round(timeframe.Seconds * 1000)

    @staticmethod
    def _first_(values: np.ndarray, reduce: np.ufunc, starts: np.ndarray, lengths: np.ndarray) -> np.ndarray:
        """Finds the first occurrence of each bar's extreme.

        A bar of 1 024 ticks or more costs one `argmax` or `argmin`; shorter bars (on average) are cheaper as one pass over the whole array.

        Args:
            values: The series to search.
            reduce: `np.maximum` for the highs, `np.minimum` for the lows.
            starts: The index at which each bar starts.
            lengths: The tick count of each bar.

        Returns:
            The index in `values` of each bar's first extreme.
        """
        if lengths.sum() >= 1024 * lengths.size:
            pick = np.argmax if reduce is np.maximum else np.argmin
            return np.fromiter((start + pick(values[start:start + length]) for start, length in zip(starts.tolist(), lengths.tolist())), dtype=np.int64, count=starts.size)
        hits = np.flatnonzero(values == np.repeat(reduce.reduceat(values, starts), lengths))
        return hits[np.searchsorted(hits, starts)]

    @classmethod
    def _view_(cls, security: int, memory: BlockAPI, size: int, bounds: tuple[int, int], writeable: bool) -> TapeAPI:
        """Wraps a shared block as a tape without copying.

        The block holds the stamps, asks, bids and volumes one after the other, 8 bytes per tick each.

        Args:
            security: The security's UID.
            memory: The block.
            size: The tick count.
            bounds: The window the tape was read for.
            writeable: Whether the arrays may be written (the creator decodes into them, a worker only reads).

        Returns:
            The tape.
        """
        stamps = np.frombuffer(memory.buf, dtype=np.int64, count=size, offset=0)
        asks = np.frombuffer(memory.buf, dtype=np.float64, count=size, offset=8 * size)
        bids = np.frombuffer(memory.buf, dtype=np.float64, count=size, offset=16 * size)
        volumes = np.frombuffer(memory.buf, dtype=np.float64, count=size, offset=24 * size)
        stamps.flags.writeable = asks.flags.writeable = bids.flags.writeable = volumes.flags.writeable = writeable
        return cls(Security=security, Stamps=stamps, Asks=asks, Bids=bids, Volumes=volumes, Bounds=bounds, Memory=memory)

    @classmethod
    def _allocate_(cls, security: int, size: int, bounds: tuple[int, int], shared: bool) -> TapeAPI:
        """Creates the arrays of a tape about to be filled.

        Args:
            security: The security's UID.
            size: The tick count.
            bounds: The window the tape is read for.
            shared: Whether to put the arrays in a new shared block; an empty tape is never shared.

        Returns:
            The tape with uninitialized arrays.
        """
        if not shared or not size: return cls(Security=security, Stamps=np.empty(size, dtype=np.int64), Asks=np.empty(size), Bids=np.empty(size), Volumes=np.empty(size), Bounds=bounds)
        return cls._view_(security, BlockAPI(create=True, size=32 * size), size, bounds, True)

    @classmethod
    def _part_(cls, db: PostgresDatabaseAPI, low: int, high: int) -> tuple[np.ndarray, np.ndarray]:
        """Reads the ticks of a UID range in two binary values.

        Args:
            db: The open connection.
            low: The first UID.
            high: The last UID.

        Returns:
            The price rows (UID, ask, bid) and the size rows (UID, volume) of the ticks that report a size; both empty when nothing is stored.
        """
        row = db.binary(QueryAPI(f'''SELECT STRING_AGG(INT8SEND("UID") || INT8SEND("Ask") || INT8SEND("Bid"), CAST('' AS BYTEA) ORDER BY "UID") AS "Rows",
            STRING_AGG(INT8SEND("UID") || FLOAT8SEND("Volume"), CAST('' AS BYTEA) ORDER BY "UID") FILTER (WHERE "Volume" IS NOT NULL) AS "Sizes"
            FROM {cls._table_()} WHERE "UID" BETWEEN :low: AND :high:'''), low=low, high=high)
        rows = np.frombuffer(row[0], dtype=cls._row_()) if row and row[0] else np.empty(0, dtype=cls._row_())
        sizes = np.frombuffer(row[1], dtype=cls._size_()) if row and row[1] else np.empty(0, dtype=cls._size_())
        return rows, sizes

    @classmethod
    def _parts_(cls, db: PostgresDatabaseAPI, spans: list, workers: int) -> list:
        """Reads several UID ranges, on sibling connections in threads when `workers` allows.

        Args:
            db: The open connection, used as is for a serial read.
            spans: The inclusive `(low, high)` ranges.
            workers: The number of connections to read on.

        Returns:
            The `_part_` result of each range in order of range.
        """
        if workers <= 1 or len(spans) <= 1: return [cls._part_(db, *span) for span in spans]
        count = min(workers, len(spans))
        def work(group: list) -> list:
            """Reads one group of ranges on its own sibling connection.

            Args:
                group: The ranges.

            Returns:
                The `(range, part)` pair of each.
            """
            with db.sibling() as sibling: return [(span, cls._part_(sibling, *span)) for span in group]
        with ThreadPoolExecutor(max_workers=count) as pool: results = [item for items in pool.map(work, [spans[index::count] for index in range(count)]) for item in items]
        return [part for _, part in sorted(results, key=lambda item: item[0][0])]

    @classmethod
    def _previous_(cls, db: PostgresDatabaseAPI, security: int, low: int) -> Union[tuple, None]:
        """Reads the last quote before a UID.

        It looks an hour back first and only then to the start of the security, so that the scan names few chunks.

        Args:
            db: The open connection.
            security: The security's UID.
            low: The UID to look before.

        Returns:
            The `(ask, bid)` row in 1/100 000, or `None` when the security has no earlier tick.
        """
        floor, _ = cls._bounds_(security)
        for bottom in dict.fromkeys((max(floor, low - 3_600_000), floor)):
            frame = db.executeone(QueryAPI(f'SELECT "Ask", "Bid" FROM {cls._table_()} WHERE "UID" < :low: AND "UID" >= :floor: ORDER BY "UID" DESC LIMIT 1'), low=low, floor=bottom).fetchall(legacy=False)
            if frame.height: return frame.row(0)
        return None

    def _decode_(self, part: tuple, offset: int, lead: Union[tuple, None]) -> None:
        """Decodes one part into its place in the arrays.

        Where no size is stored a tick's volume is the number of sides that moved since the tick before it.

        Args:
            part: The price rows and the size rows.
            offset: The index at which the part starts.
            lead: The `(ask, bid)` row before the part, or `None` when it has no earlier tick (the first tick then counts both sides).
        """
        rows, sizes = part
        stop, asks, bids = offset + rows.size, rows["Ask"], rows["Bid"]
        np.bitwise_and(rows["UID"], (1 << TickAPI.bits()) - 1, out=self.Stamps[offset:stop])
        np.divide(asks, 100_000.0, out=self.Asks[offset:stop])
        np.divide(bids, 100_000.0, out=self.Bids[offset:stop])
        moved = self.Volumes[offset:stop]
        moved[1:] = (asks[1:] != asks[:-1]).astype(np.float64) + (bids[1:] != bids[:-1])
        moved[0] = 2.0 if lead is None else float(lead[0] != asks[0]) + float(lead[1] != bids[0])
        if sizes.size: moved[np.searchsorted(rows["UID"], sizes["UID"])] = sizes["Volume"]

    def _starts_(self, pool: ThreadPoolExecutor, edges: np.ndarray, shifts: np.ndarray, timeframe: TimeframeAPI) -> tuple[np.ndarray, np.ndarray]:
        """Finds where each bar starts.

        The tape is split where the zone's offset changes and cut into pieces for threads; a bar that runs across a piece boundary is not split.

        Args:
            pool: The thread pool.
            edges: The stamps at which a constant zone offset starts.
            shifts: The offset of each stretch plus the session shift, in milliseconds.
            timeframe: The timeframe.

        Returns:
            The tick index at which each bar starts and the bar number of each.
        """
        bounds = np.concatenate(([0], np.searchsorted(self.Stamps, edges[1:], side="left"), [self.Stamps.size]))
        pieces = [(low, high, shifts[index]) for index in range(bounds.size - 1) for low, high in self._chunks_(int(bounds[index]), int(bounds[index + 1]))]
        def work(piece: tuple) -> tuple:
            """Finds the bar starts inside one piece.

            Args:
                piece: The `(low, high, shift)` of the piece.

            Returns:
                The start indexes after the first tick, their bar numbers, and the first and last bar number of the piece.
            """
            low, high, shift = piece
            keys = self._bucket_(self.Stamps[low:high] + shift, timeframe)
            inner = np.flatnonzero(keys[1:] != keys[:-1]) + 1
            return low + inner, keys[inner], keys[0], keys[-1]
        starts, heads, last = [], [], None
        for (low, _, _), (inner, keys, first, final) in zip(pieces, pool.map(work, pieces)):
            if last is None or first != last:
                starts.append(np.array([low], dtype=np.int64))
                heads.append(np.array([first], dtype=np.int64))
            starts.append(inner)
            heads.append(keys)
            last = final
        return np.concatenate(starts), np.concatenate(heads)

    @staticmethod
    def _counted_(days: np.ndarray, size: int, count: int) -> np.ndarray:
        """Cuts each session day into groups of ticks, the day's last one possibly short.

        Args:
            days: The tick index at which each session day starts.
            size: The number of ticks.
            count: The ticks in a group.

        Returns:
            The tick index at which each group starts.
        """
        groups = -(-np.diff(np.append(days, size)) // count)
        return np.repeat(days - count * (np.cumsum(groups) - groups), groups) + count * np.arange(groups.sum(), dtype=np.int64)

    def _bricks_(self, pool: ThreadPoolExecutor, box: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Cuts the bids into Renko bricks, the same ones wherever the tape starts.

        What came before the tape leaves a few states that fit its first price. All are followed until they agree, and the bricks count
        from there, less the first one, which may have opened before the tape.

        Args:
            pool: The thread pool.
            box: The box in points.

        Returns:
            The tick at which each brick opens, the tick that completes it, and its opening and closing levels in points.
        """
        def work(piece: tuple) -> tuple:
            """Finds the ticks of one piece that reach or leave a level, the only ones that can close a brick.

            Args:
                piece: The `(low, high)` of the piece.

            Returns:
                Their indexes and their prices in boxes, rounded down and up.
            """
            first = max(piece[0] - 1, 0)
            points = np.rint(self.Bids[first:piece[1]] * 100_000).astype(np.int64)
            under, over = points // box, -(-points // box)
            moved = np.flatnonzero((under[1:] != under[:-1]) | (over[1:] != over[:-1])) + 1
            return first + moved, under[moved], over[moved]
        origin = round(float(self.Bids[0]) * 100_000)
        states = self.states(origin // box, -(-origin // box))
        visits = zip(*(np.concatenate(each).tolist() for each in zip(*pool.map(work, self._chunks_(0, self.Bids.size)))))
        for _, under, over in visits:
            states = {(closes[-1], closes.step) if (closes := self.closes(level, side, under, over)) else (level, side) for level, side in states}
            if len(states) == 1: break
        ends, levels, sides = [], [], []
        # The loop above leaves the visits at the tick where the states agreed, so this one starts right after it
        if len(states) == 1:
            level, side = states.pop()
            for index, under, over in visits:
                closes = self.closes(level, side, under, over)
                if not closes: continue
                level, side = closes[-1], closes.step
                ends.extend([index] * len(closes))
                levels.extend(closes)
                sides.extend([side] * len(closes))
        ends, levels, sides = (np.array(each, dtype=np.int64) for each in (ends, levels, sides))
        # A brick opens on the tick after the last one's end; several completed by one tick hold that tick alone
        return np.minimum(ends[:-1] + 1, ends[1:]), ends[1:], (levels - sides)[1:] * box, levels[1:] * box

    def _extremes_(self, pool: ThreadPoolExecutor, starts: np.ndarray) -> dict:
        """Finds each bar's highs, lows and volume.

        Bars are processed in up to 64 blocks in threads.

        Args:
            pool: The thread pool.
            starts: The tick index at which each bar starts.

        Returns:
            The tick index of the first highest and lowest ask, mid (ask + bid) and bid of each bar, and its summed volume, by column name.
        """
        count, size = starts.size, self.Stamps.size
        columns = {name: np.empty(count, dtype=np.int64) for name in ("HighAsk", "HighMid", "HighBid", "LowAsk", "LowMid", "LowBid")}
        columns["Volume"] = np.empty(count)
        bounds = np.linspace(0, count, min(count, 64) + 1).astype(np.int64)
        def work(index: int) -> None:
            """Fills the columns for one block of bars.

            Args:
                index: The block.
            """
            first, last = int(bounds[index]), int(bounds[index + 1])
            if first == last: return
            low, high = int(starts[first]), int(starts[last]) if last < count else size
            local = starts[first:last] - low
            lengths = np.diff(np.append(local, high - low))
            asks, bids = self.Asks[low:high], self.Bids[low:high]
            mids = asks + bids
            for name, values, reduce in (("HighAsk", asks, np.maximum), ("HighMid", mids, np.maximum), ("HighBid", bids, np.maximum), ("LowAsk", asks, np.minimum), ("LowMid", mids, np.minimum), ("LowBid", bids, np.minimum)):
                columns[name][first:last] = self._first_(values, reduce, local, lengths) + low
            columns["Volume"][first:last] = np.add.reduceat(self.Volumes[low:high], local)
        list(pool.map(work, range(bounds.size - 1)))
        return columns

    def _brick_extremes_(self, pool: ThreadPoolExecutor, starts: np.ndarray, ends: np.ndarray) -> dict:
        """Finds the highs, lows and volume of bricks, of which several can hold one same tick.

        Args:
            pool: The thread pool.
            starts: The tick at which each brick opens.
            ends: The tick that completes each brick.

        Returns:
            The columns `_extremes_` gives.
        """
        columns = {**{name: ends.copy() for name in ("HighAsk", "HighMid", "HighBid", "LowAsk", "LowMid", "LowBid")}, "Volume": self.Volumes[ends]}
        if not ends.size: return columns
        # The bricks that end on ticks of their own follow one another without a gap, as bars do; the rest are one tick each
        first, own = int(starts[0]), np.diff(ends, prepend=-1) > 0
        found = self.slice(first, int(ends[-1]))._extremes_(pool, starts[own] - first)
        for name, values in found.items(): columns[name][own] = values if name == "Volume" else values + first
        return columns

    @classmethod
    def empty(cls, security: int) -> TapeAPI:
        """Creates a tape without ticks.

        Args:
            security: The security's UID.
        """
        return cls(Security=security, Stamps=np.empty(0, dtype=np.int64), Asks=np.empty(0), Bids=np.empty(0), Volumes=np.empty(0))

    @classmethod
    def create(cls, db: PostgresDatabaseAPI) -> None:
        """Creates the tick table: a hypertable of 31-day chunks, compressed by security and UID, if it does not exist.

        Args:
            db: The open connection.
        """
        table = cls._table_()
        db.executeone(QueryAPI("CREATE EXTENSION IF NOT EXISTS timescaledb"))
        db.executeone(QueryAPI('CREATE SCHEMA IF NOT EXISTS "Market"'))
        db.executeone(QueryAPI(f'''CREATE TABLE IF NOT EXISTS {table} ("UID" BIGINT NOT NULL, "Security" INTEGER NOT NULL REFERENCES {SecurityAPI.reference()},
            "Ask" BIGINT NOT NULL, "Bid" BIGINT NOT NULL, "Volume" DOUBLE PRECISION, "UpdatedAt" TIMESTAMPTZ, "UpdatedBy" VARCHAR, PRIMARY KEY ("UID"))'''))
        db.executeone(QueryAPI(f"SELECT create_hypertable('{table}', by_range('UID', {cls._interval_()}), if_not_exists => TRUE)"))
        compressed = db.executeone(QueryAPI("SELECT compression_enabled FROM timescaledb_information.hypertables WHERE hypertable_schema = 'Market' AND hypertable_name = 'Tick'")).fetchall(legacy=False)
        if not compressed.height or not compressed.item():
            db.executeone(QueryAPI(f'''ALTER TABLE {table} SET (timescaledb.compress, timescaledb.compress_segmentby = '"Security"', timescaledb.compress_orderby = '"UID"')'''))
        db.executeone(QueryAPI(f'ALTER TABLE {table} ALTER COLUMN "UID" SET STATISTICS 1000, ALTER COLUMN "Security" SET STATISTICS 1000'))

    @staticmethod
    def merge(asks: pl.DataFrame, bids: pl.DataFrame, carry: Union[tuple, None] = None) -> pl.DataFrame:
        """Merges the two sides of a feed into one row per millisecond.

        The last quote of a millisecond wins on each side; a side that did not quote carries its previous value forward,
        and a first row with no previous value takes `carry`.

        Args:
            asks: The ask ticks with `Timestamp` and `Ask` columns.
            bids: The bid ticks with `Timestamp` and `Bid` columns.
            carry: The `(ask, bid)` in 1/100 000 before the first tick, or `None`.

        Returns:
            The rows `Stamp` (epoch milliseconds), `Ask` and `Bid` (1/100 000); rows still missing a side are dropped.
        """
        stamp = str(TickAPI.ID.Timestamp)
        def side(frame: pl.DataFrame, column: str, other: str) -> pl.DataFrame:
            """Turns one side's frame into rows of the merged layout.

            Args:
                frame: The side's ticks.
                column: The side's price column.
                other: The other side's column, filled with nulls.

            Returns:
                The rows `Stamp`, `Ask` and `Bid` in 1/100 000.
            """
            return frame.select(pl.col(stamp).dt.epoch("ms").alias("Stamp"), (pl.col(column) * 100_000).round().cast(pl.Int64).alias(column), pl.lit(None, dtype=pl.Int64).alias(other)).select("Stamp", "Ask", "Bid")
        merged = pl.concat([side(asks, "Ask", "Bid"), side(bids, "Bid", "Ask")]).sort("Stamp", maintain_order=True)
        merged = merged.group_by("Stamp", maintain_order=True).agg(pl.col("Ask").drop_nulls().last(), pl.col("Bid").drop_nulls().last())
        merged = merged.with_columns(pl.col("Ask").forward_fill(), pl.col("Bid").forward_fill())
        if carry is not None: merged = merged.with_columns(pl.col("Ask").fill_null(int(carry[0])), pl.col("Bid").fill_null(int(carry[1])))
        return merged.drop_nulls()

    @classmethod
    def previous(cls, db: PostgresDatabaseAPI, security: int, moment: datetime) -> Union[tuple, None]:
        """Reads the last quote before a moment.

        Args:
            db: The open connection.
            security: The security's UID.
            moment: The moment to look before.

        Returns:
            The `(ask, bid)` row in 1/100 000, or `None`.
        """
        return cls._previous_(db, security, TickAPI.encode(security, moment))

    @classmethod
    def finals(cls, db: PostgresDatabaseAPI, security: int, edges: list[int]) -> np.ndarray:
        """Reads the last bid of each of some spans that follow each other, and none of the ticks before it.

        Args:
            db: The open connection.
            security: The security's UID.
            edges: Where each span starts and, last, where the last one ends, in epoch milliseconds.

        Returns:
            One bid per span, not a number where it has no tick.
        """
        floor, _ = cls._bounds_(security)
        found, spans = np.full(max(len(edges) - 1, 0), np.nan), list(enumerate(zip(edges, edges[1:])))
        # A name for every span lets each one look at its own chunk alone; a few hundred at a time keep the plan short
        for group in (spans[first:first + 200] for first in range(0, len(spans), 200)):
            parts = (f'(SELECT {place} AS "Span", "Bid" FROM {cls._table_()} WHERE "UID" >= {floor + start} AND "UID" < {floor + stop} ORDER BY "UID" DESC LIMIT 1)' for place, (start, stop) in group)
            frame = db.executeone(QueryAPI(" UNION ALL ".join(parts))).fetchall(legacy=False)
            if frame.height: found[frame["Span"].to_numpy()] = frame["Bid"].to_numpy() / 100_000.0
        return found

    @classmethod
    def _rows_(cls, security: int, frame: pl.DataFrame, by: str) -> pl.DataFrame:
        """Builds the table rows of a merged frame, stamped with the writer and the time.

        Args:
            security: The security's UID.
            frame: The rows `Stamp`, `Ask` and `Bid`.
            by: The writer's name.
        """
        return frame.select((pl.col("Stamp") + (security << TickAPI.bits())).alias("UID"), pl.lit(security, dtype=pl.Int32).alias("Security"), "Ask", "Bid",
                            pl.lit(f"{utc_now():%Y-%m-%d %H:%M:%S.%f}+00:00").alias("UpdatedAt"), pl.lit(by).alias("UpdatedBy"))

    @staticmethod
    def _covering_(db: PostgresDatabaseAPI, low: int, high: int) -> list[str]:
        """Names the chunks that overlap a UID range.

        Deleting through the chunks rather than the hypertable locks only those chunks.

        Args:
            db: The open connection.
            low: The first UID.
            high: The last UID.

        Returns:
            The quoted chunk names.
        """
        frame = db.executeone(QueryAPI("""SELECT QUOTE_IDENT(chunk_schema) || '.' || QUOTE_IDENT(chunk_name) AS "Chunk" FROM timescaledb_information.chunks WHERE hypertable_schema = 'Market' AND hypertable_name = 'Tick'
            AND range_start_integer <= :high: AND range_end_integer > :low:"""), low=low, high=high).fetchall(legacy=False)
        return frame["Chunk"].to_list() if frame.height else []

    @classmethod
    def write(cls, db: PostgresDatabaseAPI, security: int, frame: pl.DataFrame, start: datetime, stop: datetime, by: str) -> int:
        """Replaces a window of a security's ticks in one transaction.

        The window is deleted from the chunks that cover it and the rows are copied in.

        Args:
            db: The open connection.
            security: The security's UID.
            frame: The rows `Stamp`, `Ask` and `Bid`; rows outside `[start, stop)` are ignored.
            start: The window's first moment.
            stop: The window's end, exclusive.
            by: The writer's name.

        Returns:
            The number of rows written.

        Raises:
            BaseException: Whatever the write raised, after the transaction is rolled back.
        """
        low, high = datetime_to_epoch(start), datetime_to_epoch(stop)
        frame = frame.filter((pl.col("Stamp") >= low) & (pl.col("Stamp") < high))
        first, last = TickAPI.encode(security, start), TickAPI.encode(security, stop) - 1
        db.executeone(QueryAPI("BEGIN"))
        try:
            for chunk in cls._covering_(db, first, last): db.executeone(QueryAPI(f'DELETE FROM {chunk} WHERE "UID" BETWEEN :low: AND :high:'), low=first, high=last)
            if not frame.is_empty(): db.copy(schema="Market", table="Tick", data=cls._rows_(security, frame, by))
            db.executeone(QueryAPI("COMMIT"))
        except BaseException:
            with suppress(Exception): db.executeone(QueryAPI("ROLLBACK"))
            raise
        return frame.height

    @classmethod
    def extend(cls, db: PostgresDatabaseAPI, security: int, frame: pl.DataFrame, start: datetime, by: str) -> int:
        """Upserts the rows of a live window from a moment on.

        Args:
            db: The open connection.
            security: The security's UID.
            frame: The rows `Stamp`, `Ask` and `Bid`; earlier rows are ignored.
            start: The first moment kept.
            by: The writer's name.

        Returns:
            The number of rows written.
        """
        frame = frame.filter(pl.col("Stamp") >= datetime_to_epoch(start))
        if not frame.is_empty(): db.upsert(schema="Market", table="Tick", data=cls._rows_(security, frame, by), key=["UID"])
        return frame.height

    @classmethod
    def append(cls, db: PostgresDatabaseAPI, states: dict, by: str) -> int:
        """
        Saves live states of any number of securities in one transaction.

        Args:
            db: The open connection.
            states: The (ask, bid) pair of each (security, epoch milliseconds), prices in 1/100 000.
            by: The writer's name.

        Returns:
            The number of rows written.
        """
        if not states: return 0
        # Every writer goes through the rows in the same order, so two that overlap wait for each other instead of deadlocking
        rows = [((security << TickAPI.bits()) + stamp, security, ask, bid) for (security, stamp), (ask, bid) in sorted(states.items())]
        frame = pl.DataFrame(rows, schema={"UID": pl.Int64, "Security": pl.Int32, "Ask": pl.Int64, "Bid": pl.Int64}, orient="row")
        db.upsert(schema="Market", table="Tick", data=frame.with_columns(pl.lit(f"{utc_now():%Y-%m-%d %H:%M:%S.%f}+00:00").alias("UpdatedAt"), pl.lit(by).alias("UpdatedBy")), key=["UID"])
        return len(rows)

    @classmethod
    def compress(cls, db: PostgresDatabaseAPI, security: int, before: datetime) -> int:
        """Compresses a security's chunks that end before a moment and are not yet compressed.

        Args:
            db: The open connection.
            security: The security's UID.
            before: The moment before which chunks are compressed.

        Returns:
            The number of chunks found uncompressed.
        """
        low, high = TickAPI.encode(security, datetime(1970, 1, 1)), TickAPI.encode(security, before)
        chunks = db.executeone(QueryAPI("""SELECT QUOTE_IDENT(chunk_schema) || '.' || QUOTE_IDENT(chunk_name) AS "Chunk" FROM timescaledb_information.chunks WHERE hypertable_schema = 'Market' AND hypertable_name = 'Tick'
            AND NOT is_compressed AND range_start_integer >= :low: AND range_end_integer <= :high: ORDER BY range_start_integer"""), low=low, high=high).fetchall(legacy=False)
        for chunk in chunks["Chunk"].to_list() if chunks.height else []: db.executeone(QueryAPI(f"SELECT compress_chunk('{chunk}', if_not_compressed => TRUE)"))
        return chunks.height

    @classmethod
    def _leg_(cls, db: PostgresDatabaseAPI, security: SecurityAPI, leg: tuple[int, bool, str], tape: TapeAPI, workers: int, shelf: Union[dict, Missing]) -> tuple[TapeAPI, bool]:
        """Reads the quotes that one leg of a currency conversion needs.

        Args:
            db: The open connection.
            security: The security the tape belongs to.
            leg: The `(security UID, inverse, ticker)` of the leg.
            tape: The tape to convert; the leg covers its span plus a week before it.
            workers: The connections to read on.
            shelf: The tapes already in memory by security, or `MISSING`.

        Returns:
            The leg's tape and whether its quotes are inverted; the security's own tape is reused when it is the leg.

        Raises:
            ValueError: If the leg has no quote at or before the tape's first tick.
        """
        uid, inverse, ticker = leg
        if uid == security.UID: return tape, inverse
        source = cls.read(db, uid, epoch_to_datetime(int(tape.Stamps[0])) - timedelta(days=7), epoch_to_datetime(int(tape.Stamps[-1])), workers=workers, shelf=(shelf or {}).get(uid, MISSING))
        if not source.Stamps.size or source.Stamps[0] > tape.Stamps[0]: raise ValueError(f"Conversion {ticker}: Failed · Due to no quote before {epoch_to_datetime(int(tape.Stamps[0]))}")
        return source, inverse

    @staticmethod
    def route(db: PostgresDatabaseAPI, security: SecurityAPI, asset: str, account: str, bridge: Union[str, Missing] = MISSING) -> list[tuple[int, bool, str]]:
        """Finds the pairs that convert one currency into another.

        Args:
            db: The open connection.
            security: A security of the provider whose pairs are used.
            asset: The currency to convert.
            account: The currency to convert into.
            bridge: A currency to go through when no direct pair exists; `MISSING` takes the first one alphabetically.

        Returns:
            The `(security UID, inverse, ticker)` of each leg: none for equal currencies, one for a direct pair (in either direction), two through a bridge.

        Raises:
            ValueError: If no pair or bridge connects the currencies, or the named bridge does not.
        """
        if asset == account: return []
        pairs, legs = SecurityAPI.pairs(db, security.Provider.UID, [asset, account]).rows(), {}
        for uid, ticker, base, quote in pairs: legs.setdefault((quote, base), (uid, True, ticker))
        for uid, ticker, base, quote in pairs: legs[base, quote] = (uid, False, ticker)
        if (asset, account) in legs: return [legs[asset, account]]
        bridges = sorted(middle for first, middle in legs if first == asset and (middle, account) in legs)
        if bridge and bridge not in bridges: raise ValueError(f"Conversion {asset} to {account}: Failed · Due to no chain through {bridge}")
        if not bridges: raise ValueError(f"Conversion {asset} to {account}: Failed · Due to no pair and no bridge")
        middle = bridge or bridges[0]
        return [legs[asset, middle], legs[middle, account]]

    @classmethod
    def compose(cls, first: tuple[TapeAPI, bool], second: tuple[TapeAPI, bool]) -> TapeAPI:
        """Chains two conversion legs into one tape of rates.

        Args:
            first: The first leg's tape and whether it is inverted.
            second: The second leg's tape and whether it is inverted.

        Returns:
            A tape of security 0 with the product of the rates at every moment either leg quoted, from the first moment both have; its volumes are zero.
        """
        stamps = np.union1d(first[0].Stamps, second[0].Stamps)
        (first_asks, first_bids), (second_asks, second_bids) = cls.rates(stamps, first), cls.rates(stamps, second)
        known = ~(np.isnan(first_asks) | np.isnan(second_asks))
        return TapeAPI(Security=0, Stamps=stamps[known], Asks=(first_asks * second_asks)[known], Bids=(first_bids * second_bids)[known], Volumes=np.zeros(int(known.sum())))

    @classmethod
    def source(cls, db: PostgresDatabaseAPI, security: SecurityAPI, asset: str, account: str, tape: TapeAPI, workers: int = 32, shelf: Union[dict, Missing] = MISSING, bridge: Union[str, Missing] = MISSING) -> Union[tuple[TapeAPI, bool], None]:
        """Reads the conversion from one currency to another as a tape.

        Args:
            db: The open connection.
            security: The security the tape belongs to.
            asset: The currency to convert.
            account: The currency to convert into.
            tape: The tape to convert.
            workers: The connections to read on.
            shelf: The tapes already in memory by security, or `MISSING`.
            bridge: A currency to go through, as in `route`.

        Returns:
            The tape and whether it is inverted (read it through `rates`), or `None` when no conversion is needed.
        """
        sources = [cls._leg_(db, security, leg, tape, workers, shelf) for leg in cls.route(db, security, asset, account, bridge)]
        if not sources: return None
        return sources[0] if len(sources) == 1 else (cls.compose(*sources), False)

    @staticmethod
    def securities(db: PostgresDatabaseAPI) -> list[int]:
        """Lists the securities that have ticks, from the chunk metadata.

        Args:
            db: The open connection.

        Returns:
            The securities' UIDs in order.
        """
        frame = db.executeone(QueryAPI(f'''SELECT DISTINCT range_start_integer >> {TickAPI.bits()} AS "Security" FROM timescaledb_information.chunks WHERE hypertable_schema = 'Market' AND hypertable_name = 'Tick' ORDER BY 1''')).fetchall(legacy=False)
        return frame["Security"].to_list() if frame.height else []

    @classmethod
    def first(cls, db: PostgresDatabaseAPI, security: int) -> Union[datetime, None]:
        """Finds a security's first tick.

        Args:
            db: The open connection.
            security: The security's UID.

        Returns:
            The moment, or `None` when it has no ticks.
        """
        low, high = cls._bounds_(security)
        uid = db.executeone(QueryAPI(f'SELECT MIN("UID") AS "UID" FROM {cls._table_()} WHERE "UID" BETWEEN :low: AND :high:'), low=low, high=high).fetchall(legacy=False).item()
        return epoch_to_datetime(uid - low) if uid is not None else None

    @classmethod
    def read(cls, db: PostgresDatabaseAPI, security: int, start: datetime, stop: datetime, workers: int = 32, shelf: Union[TapeAPI, Missing] = MISSING, shared: bool = False) -> TapeAPI:
        """Reads a window of a security's ticks into a tape, as `gather` does for several.

        Args:
            db: The open connection.
            security: The security's UID.
            start: The window's first moment.
            stop: The window's last moment.
            workers: The connections and threads to use.
            shelf: A tape in memory; when it covers the window, the window is cut from it and the database is not read.
            shared: Whether to decode into a new shared block.

        Returns:
            The tape; empty when the window holds no ticks.
        """
        bounds = datetime_to_epoch(start), datetime_to_epoch(stop)
        if shelf is not MISSING and shelf.covers(*bounds): return shelf.cut(*bounds)
        return cls.gather(db, {security: (start, stop)}, workers, shared)[security]

    @classmethod
    def gather(cls, db: PostgresDatabaseAPI, windows: dict, workers: int = 32, shared: bool = False) -> dict[int, TapeAPI]:
        """Reads windows of several securities' ticks together, each into a tape of its own.

        Each 31-day chunk is one binary read, fetched on up to `workers` connections in all and decoded in threads into preallocated arrays.

        Args:
            db: The open connection.
            windows: The first and the last moment to read, by security.
            workers: The connections and threads to use.
            shared: Whether to decode each into a new shared block.

        Returns:
            The tapes by security; one whose window holds no ticks is empty.
        """
        # The parts come back in the order of their UIDs, which begin with the security
        spans = {security: cls._spans_(TickAPI.encode(security, windows[security][0]), TickAPI.encode(security, windows[security][1])) for security in sorted(windows)}
        fetched, tapes = deque(cls._parts_(db, [span for group in spans.values() for span in group], workers)), {}
        for security, group in spans.items():
            # Each part is let go of once decoded, so the raw rows and the tapes are never all in memory
            parts = [part for part in (fetched.popleft() for _ in group) if part[0].size]
            offsets = np.cumsum([0, *(rows.size for rows, _ in parts)])
            tape = tapes[security] = cls._allocate_(security, int(offsets[-1]), tuple(datetime_to_epoch(moment) for moment in windows[security]), shared)
            if not parts: continue
            leads = [cls._previous_(db, security, group[0][0]), *((int(rows["Ask"][-1]), int(rows["Bid"][-1])) for rows, _ in parts[:-1])]
            with ThreadPoolExecutor(max_workers=max(1, min(workers, len(parts)))) as pool: list(pool.map(lambda index: tape._decode_(parts[index], int(offsets[index]), leads[index]), range(len(parts))))
        return tapes

    def slice(self, first: int, last: int) -> TapeAPI:
        """Takes a view of a range of ticks.

        Args:
            first: The first index.
            last: The last index, inclusive.

        Returns:
            A tape that shares the arrays and has no bounds.
        """
        return TapeAPI(Security=self.Security, Stamps=self.Stamps[first:last + 1], Asks=self.Asks[first:last + 1], Bids=self.Bids[first:last + 1], Volumes=self.Volumes[first:last + 1], Memory=self.Memory)

    def covers(self, low: int, high: int) -> bool:
        """Tells whether the tape was read for a whole window.

        Args:
            low: The window's first stamp.
            high: The window's last stamp.
        """
        return self.Bounds is not None and self.Bounds[0] <= low and high <= self.Bounds[1]

    def cut(self, low: int, high: int) -> TapeAPI:
        """Takes a view of the ticks inside a window of stamps.

        Args:
            low: The first stamp, inclusive.
            high: The last stamp, inclusive.

        Returns:
            A tape that shares the arrays and is bound to the window.
        """
        first, last = int(np.searchsorted(self.Stamps, low, side="left")), int(np.searchsorted(self.Stamps, high, side="right"))
        return TapeAPI(Security=self.Security, Stamps=self.Stamps[first:last], Asks=self.Asks[first:last], Bids=self.Bids[first:last], Volumes=self.Volumes[first:last], Bounds=(low, high), Memory=self.Memory)

    def handle(self) -> tuple:
        """Describes the tape for another process.

        Returns:
            The security, the shared block's name (`None` when private), the tick count and the bounds; `attach` reverses it.
        """
        return self.Security, self.Memory.name if self.Memory is not None else None, self.Stamps.size, self.Bounds

    @classmethod
    def attach(cls, handle: tuple) -> TapeAPI:
        """Opens a read-only view of a tape from its handle.

        Args:
            handle: What `handle` returned in the owning process.

        Returns:
            The tape; empty when the handle names no block.
        """
        security, name, size, bounds = handle
        if name is None: return cls(Security=security, Stamps=np.empty(0, dtype=np.int64), Asks=np.empty(0), Bids=np.empty(0), Volumes=np.empty(0), Bounds=bounds)
        return cls._view_(security, BlockAPI(name=name), size, bounds, False)

    def frame(self) -> pl.DataFrame:
        """Gives the ticks as a frame with `Timestamp`, `Ask`, `Bid` and `Volume` columns."""
        return pl.DataFrame({"Timestamp": self._moments_(self.Stamps), "Ask": self.Asks, "Bid": self.Bids, "Volume": self.Volumes})

    @staticmethod
    def rates(stamps: np.ndarray, source: Union[tuple[TapeAPI, bool], None]) -> tuple[np.ndarray, np.ndarray]:
        """Gives the conversion rate in force at each stamp.

        Args:
            stamps: The stamps in epoch milliseconds.
            source: A tape and whether it is inverted, or `None` for no conversion.

        Returns:
            The ask and bid rates: the latest quote at or before each stamp (reciprocals, with the sides swapped, when inverted);
            ones for `None`; `NaN` where no quote precedes the stamp.
        """
        if source is None: return np.ones(stamps.size), np.ones(stamps.size)
        tape, inverse = source
        if not tape.Stamps.size: return np.full(stamps.size, np.nan), np.full(stamps.size, np.nan)
        index = np.searchsorted(tape.Stamps, stamps, side="right") - 1
        found, index = index >= 0, np.maximum(index, 0)
        asks, bids = np.where(found, tape.Asks[index], np.nan), np.where(found, tape.Bids[index], np.nan)
        return (1.0 / bids, 1.0 / asks) if inverse else (asks, bids)

    @staticmethod
    def box(timeframe: TimeframeAPI, pip: float) -> int:
        """Gives the height of a Renko brick in points.

        Args:
            timeframe: The timeframe.
            pip: The security's pip size.
        """
        return max(round((timeframe.Value or 1) * pip * 100_000), 1)

    @staticmethod
    def states(under: int, over: int) -> set[tuple[int, int]]:
        """Gives every state the bricks can be in at a price when nothing before it is known.

        Args:
            under: The price in boxes, rounded down.
            over: The price in boxes, rounded up.

        Returns:
            The level the last brick can have closed at, in boxes, each with its direction, 1 up or -1 down.
        """
        return {(level, 1) for level in range(under, over + 2)} | {(level, -1) for level in range(under - 1, over + 1)}

    @staticmethod
    def closes(level: int, side: int, under: int, over: int) -> range:
        """Gives the levels at which one price closes bricks: every box further on, or, from two boxes back, every box the other way.

        Args:
            level: The level the last brick closed at, in boxes.
            side: The last brick's direction, 1 up or -1 down.
            under: The price in boxes, rounded down.
            over: The price in boxes, rounded up.

        Returns:
            The closing levels in order, stepping by the direction; empty when the price closes none.
        """
        if under > level and (side > 0 or under > level + 1): return range(level + (1 if side > 0 else 2), under + 1)
        if over < level and (side < 0 or over < level - 1): return range(level - (1 if side < 0 else 2), over - 1, -1)
        return range(0)

    def bars(self, timeframe: TimeframeAPI, zone: str = "America/New_York", roll: int = 17, workers: int = 32, pip: Union[float, Missing] = MISSING) -> pl.DataFrame:
        """Builds the bars of a timeframe as tick indexes.

        Bars follow the clock of `zone` shifted so that the session day starts at `roll` o'clock; a bar is labeled by its open in UTC.
        Tick bars count again from the first tick of each session day, so they do not depend on where the tape starts.
        Renko bricks are built on the bid and turn after two boxes; only completed ones are given.

        Args:
            timeframe: The timeframe.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.
            workers: The threads to use.
            pip: The security's pip size, which only Renko needs: its box is a number of pips.

        Returns:
            One row per bar: `Timestamp` (epoch milliseconds), `Gap` (the tick before the bar, the first tick for the first bar), `Open`, the first highest and lowest `Ask`, `Mid` and `Bid`, `Close`, `Known` (all tick indexes)
            and `Volume`; empty for a tape without ticks. `Known` is the tick at which the bar is known to be complete: the one that completes a brick, the first one after any other bar (the tape's size when it has none).
            Bricks add their `OpenLevel` and `CloseLevel`, the prices they are drawn between.

        Raises:
            ValueError: If the timeframe is Renko and there is no pip size.
        """
        if timeframe.IsRenko and not pip: raise ValueError(f"Timeframe {timeframe.UID}: Refused · No Pip Size")
        size, shift, levels = self.Stamps.size, (24 - roll) * 3_600_000, {}
        indexes = ("Gap", "Open", "HighAsk", "HighMid", "HighBid", "LowAsk", "LowMid", "LowBid", "Close", "Known")
        if not size: return pl.DataFrame(schema={"Timestamp": pl.Int64, **{name: pl.Int64 for name in indexes}, "Volume": pl.Float64, **({"OpenLevel": pl.Float64, "CloseLevel": pl.Float64} if timeframe.IsRenko else {})})
        with ThreadPoolExecutor(max_workers=workers) as pool:
            if timeframe.IsRenko:
                starts, known, opens, closes = self._bricks_(pool, self.box(timeframe, pip))
                extremes, levels = self._brick_extremes_(pool, starts, known), {"OpenLevel": opens / 100_000, "CloseLevel": closes / 100_000}
                ends = known
            else:
                edges, offsets = self._zone_(int(self.Stamps[0]), int(self.Stamps[-1]), zone)
                starts, heads = self._starts_(pool, edges, offsets + shift, self._day_() if timeframe.IsTick else timeframe)
                if timeframe.IsTick: starts = self._counted_(starts, size, timeframe.Value or 1)
                extremes, known = self._extremes_(pool, starts), np.append(starts[1:], size)
                ends = known - 1
        if timeframe.Seconds is None:
            labels = self.Stamps[starts]
        else:
            origins = self._origins_(heads, timeframe)
            fallback = origins - shift - offsets[np.searchsorted(edges, self.Stamps[starts], side="right") - 1]
            labels = pl.Series(origins - shift).cast(pl.Datetime("ms")).dt.replace_time_zone(zone, ambiguous="earliest", non_existent="null").dt.convert_time_zone("UTC").dt.replace_time_zone(None).cast(pl.Int64).fill_null(pl.Series(fallback)).to_numpy()
        return self._indexed_(labels, starts, ends, known, extremes, levels)

    @staticmethod
    def _indexed_(labels: Union[np.ndarray, pl.Series], starts: np.ndarray, ends: np.ndarray, known: np.ndarray, extremes: dict, levels: dict) -> pl.DataFrame:
        """Puts bars together as the frame of tick indexes that `bars` gives.

        Args:
            labels: The bars' opens in epoch milliseconds.
            starts: The first tick of each bar.
            ends: The last tick of each bar.
            known: The tick at which each bar is known to be complete.
            extremes: The columns of `_extremes_`.
            levels: The columns only a brick has.
        """
        return pl.DataFrame({
            "Timestamp": labels,
            "Gap": np.maximum(starts - 1, 0),
            "Open": starts,
            "HighAsk": extremes["HighAsk"],
            "HighMid": extremes["HighMid"],
            "HighBid": extremes["HighBid"],
            "LowAsk": extremes["LowAsk"],
            "LowMid": extremes["LowMid"],
            "LowBid": extremes["LowBid"],
            "Close": ends,
            "Known": known,
            "Volume": extremes["Volume"],
            **levels
        })

    def split(self, starts: np.ndarray, labels: np.ndarray, workers: int = 32) -> pl.DataFrame:
        """Builds the bars that lie between chosen ticks, each up to the next one and the last to the tape's end.

        Args:
            starts: The first tick of each bar, in order.
            labels: The open each bar is named by, in epoch milliseconds.
            workers: The threads to use.

        Returns:
            The frame that `bars` gives, without a brick's levels.
        """
        known = np.append(starts[1:], self.Stamps.size)[:starts.size]
        with ThreadPoolExecutor(max_workers=workers) as pool: extremes = self._extremes_(pool, starts)
        return self._indexed_(labels, starts, known - 1, known, extremes, {})

    @classmethod
    def floor(cls, moment: datetime, timeframe: TimeframeAPI, zone: str = "America/New_York", roll: int = 17) -> datetime:
        """Gives the open of the bar that contains a moment, or of the session day that does for a tick or Renko timeframe.

        Args:
            moment: The moment.
            timeframe: The timeframe.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.

        Returns:
            The open in UTC; a read from there cuts the same bars of time and ticks as any longer one.
        """
        frame = cls._day_() if timeframe.Seconds is None else timeframe
        one = cls(Security=0, Stamps=np.array([datetime_to_epoch(moment)], dtype=np.int64), Asks=np.zeros(1), Bids=np.zeros(1), Volumes=np.zeros(1))
        return epoch_to_datetime(int(one.bars(frame, zone, roll, workers=1)["Timestamp"][0]))

    def settled(self, bars: pl.DataFrame, timeframe: TimeframeAPI, moment: datetime, zone: str = "America/New_York", roll: int = 17) -> pl.Series:
        """Tells which bars were complete at a moment, from what was known then.

        A bar of time is complete once the clock leaves it, a brick once its last tick came, and a tick bar once its last tick came or its session day ended.

        Args:
            bars: The bars of `bars`.
            timeframe: The timeframe.
            moment: The moment.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.

        Returns:
            Whether each bar was complete.
        """
        ended = pl.Series(self.Stamps[bars["Close"].to_numpy()] < datetime_to_epoch(moment), dtype=pl.Boolean)
        if timeframe.IsRenko: return ended
        past = bars["Timestamp"] < datetime_to_epoch(self.floor(moment, timeframe, zone, roll))
        return past | ended & (bars["Close"] - bars["Open"] + 1 == (timeframe.Value or 1)) if timeframe.IsTick else past

    @classmethod
    def reach(cls, start: datetime, stop: datetime, timeframe: TimeframeAPI, zone: str = "America/New_York", roll: int = 17) -> tuple[datetime, datetime]:
        """Gives the window of ticks needed to build the bars of a period.

        Args:
            start: The first moment.
            stop: The last moment.
            timeframe: The timeframe.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.

        Returns:
            The `floor` of the start and a moment past the last bar's end (one bar and two days after `stop`).
        """
        return cls.floor(start, timeframe, zone, roll), stop + cls._length_(timeframe) + timedelta(days=2)

    @classmethod
    def origin(cls, db: PostgresDatabaseAPI, security: int, timeframe: TimeframeAPI, start: datetime, zone: str = "America/New_York", roll: int = 17, workers: int = 32, shelf: Union[TapeAPI, Missing] = MISSING, pip: Union[float, Missing] = MISSING) -> datetime:
        """Gives the moment from which the ticks must be read to build the bars of a period.

        Args:
            db: The open connection, which only Renko reads.
            security: The security's UID.
            timeframe: The timeframe.
            start: The period's first moment.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.
            workers: The connections and threads to use.
            shelf: A tape in memory to read from.
            pip: The security's pip size, which only Renko needs.
        """
        # Bricks are known only some way into a read, so theirs starts where the last one before the period was found
        if timeframe.IsRenko: return epoch_to_datetime(cls.before(db, security, timeframe, start, 1, zone, roll, workers, shelf, pip)[0].Bounds[0])
        return cls.floor(start, timeframe, zone, roll)

    @classmethod
    def span(cls, db: PostgresDatabaseAPI, security: int, timeframe: TimeframeAPI, start: datetime, stop: datetime, zone: str = "America/New_York", roll: int = 17, workers: int = 32, shelf: Union[TapeAPI, Missing] = MISSING, bars: Union[pl.DataFrame, Missing] = MISSING, pip: Union[float, Missing] = MISSING) -> tuple[TapeAPI, pl.DataFrame]:
        """Reads the ticks and builds the bars of a period.

        Args:
            db: The open connection.
            security: The security's UID.
            timeframe: The timeframe.
            start: The first moment.
            stop: The last moment.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.
            workers: The connections and threads to use.
            shelf: A tape in memory to read from.
            bars: Bars already built for the tape; `MISSING` builds them.
            pip: The security's pip size, which only Renko needs.

        Returns:
            The tape and the bars that open at or before `stop` (including the one containing `start`).
        """
        window = (cls.origin(db, security, timeframe, start, zone, roll, workers, shelf, pip), stop) if timeframe.IsRenko else cls.reach(start, stop, timeframe, zone, roll)
        tape = cls.read(db, security, *window, workers, shelf)
        if bars is not MISSING: return tape, bars
        bars = tape.bars(timeframe, zone, roll, workers, pip)
        return tape, bars.filter((pl.col("Timestamp") <= datetime_to_epoch(stop)) & ~tape.settled(bars, timeframe, start, zone, roll))

    @classmethod
    def behind(cls, timeframe: TimeframeAPI, stop: datetime, count: int, zone: str = "America/New_York", roll: int = 17) -> tuple[datetime, timedelta]:
        """Estimates how far back the last bars complete at a moment go; `before` reads that far first.

        Args:
            timeframe: The timeframe.
            stop: The moment.
            count: The number of bars.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.

        Returns:
            The moment the bars end at and the time to read before it.
        """
        # A tick bar or a brick can end at any tick, so the ticks are read up to the moment, and how far back `count` bars go is only known by reading
        if timeframe.Seconds is None: return stop, timedelta(days=4)
        return cls.floor(stop, timeframe, zone, roll), cls._length_(timeframe) * count * 1.5 + timedelta(days=4)

    @classmethod
    def before(cls, db: PostgresDatabaseAPI, security: int, timeframe: TimeframeAPI, stop: datetime, count: int, zone: str = "America/New_York", roll: int = 17, workers: int = 32, shelf: Union[TapeAPI, Missing] = MISSING, pip: Union[float, Missing] = MISSING) -> tuple[TapeAPI, pl.DataFrame]:
        """Reads the last bars complete at a moment.

        The window grows (doubling) until it holds `count` bars or reaches the security's first tick.

        Args:
            db: The open connection.
            security: The security's UID.
            timeframe: The timeframe.
            stop: The moment.
            count: The number of bars.
            zone: The time zone of the session clock.
            roll: The hour in that zone at which the session day starts.
            workers: The connections and threads to use.
            shelf: A tape in memory to read from.
            pip: The security's pip size, which only Renko needs.

        Returns:
            The tape and up to `count` bars; fewer when the history is shorter, none for a count of zero.
        """
        if count <= 0:
            tape = cls.empty(security)
            return tape, tape.bars(timeframe, zone, roll, pip=pip)
        (stop, reach), first = cls.behind(timeframe, stop, count, zone, roll), MISSING
        while True:
            begin = cls.floor(stop - reach, timeframe, zone, roll)
            tape = cls.read(db, security, begin, stop - timedelta(milliseconds=1), workers, shelf)
            bars = tape.bars(timeframe, zone, roll, workers, pip)
            bars = bars.filter(tape.settled(bars, timeframe, stop, zone, roll))
            if bars.height >= count: return tape, bars.tail(count)
            if first is MISSING: first = cls.first(db, security)
            if first is None or begin <= first: return tape, bars.tail(count)
            reach *= 2

    def materialize(self, bars: pl.DataFrame, timeframe: TimeframeAPI, base: Union[tuple, None, Missing] = MISSING, quote: Union[tuple, None, Missing] = MISSING) -> pl.DataFrame:
        """Expands bars into the flattened frame the strategy reads.

        Each point (gap, open, high, low, close) gets the ticks of its ask, mid and bid side, each tick a set of columns named `<Point>.<Side>.<Column>`;
        a tick shared by several points is built once.

        Args:
            bars: The bars of `bars`, as tick indexes.
            timeframe: The timeframe the bars belong to.
            base: The conversion source of the base currency, `None` for rates of 1, or `MISSING` for no rates.
            quote: The conversion source of the quote currency, with the same meaning.

        Returns:
            The frame with the point columns, `Volume`, `Security`, `Timeframe` and `Timestamp`.
        """
        from Library.Market.Bars import BarsAPI
        return BarsAPI.cut(self, bars, SecurityAPI(UID=self.Security), timeframe, base, quote).frame()

class ShareAPI:
    """Owns the shared blocks a parent publishes to its workers and frees them."""

    def __init__(self, tapes: list[TapeAPI]) -> None:
        """Takes the tapes to share.

        Args:
            tapes: The tapes, each read with `shared=True`.
        """
        self._tapes_ = tapes

    @staticmethod
    def attach(handles: list[tuple]) -> dict[int, TapeAPI]:
        """Opens the tapes a parent shared, in a worker.

        Args:
            handles: The handles `handles` returned.

        Returns:
            The read-only tapes by security.
        """
        return {handle[0]: TapeAPI.attach(handle) for handle in handles}

    def handles(self) -> list[tuple]:
        """Gives the handles to pass to the workers."""
        return [tape.handle() for tape in self._tapes_]

    def tapes(self) -> dict[int, TapeAPI]:
        """Gives the shared tapes by security."""
        return {tape.Security: tape for tape in self._tapes_}

    def size(self) -> int:
        """Gives the bytes the blocks hold."""
        return sum(32 * tape.Stamps.size for tape in self._tapes_)

    def close(self) -> None:
        """Frees the blocks: unlinks each and releases the mapping unless a view still holds it."""
        blocks = [tape.Memory for tape in self._tapes_ if tape.Memory is not None]
        self._tapes_ = []
        for block in blocks:
            block.unlink()
            try: block.close()
            except BufferError: pass