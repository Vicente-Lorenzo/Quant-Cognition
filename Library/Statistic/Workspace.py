"""The Dash-free specification of a plot workspace: panes of series and sheets of rows that serialize to one JSON payload.

The enums name the series, axis, format and alignment choices; `PointAPI` holds the point and cell helpers; the `*API` dataclasses (`MarkerAPI`, `LineAPI`, `SpanAPI`, `DealAPI`, `SeriesAPI`, `PaneAPI`, `ColumnAPI`, `SheetAPI`) each render to a plain dictionary through `payload()`; `WorkspaceAPI` gathers them and renders the payload, the self-contained HTML document or a file.
"""
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any
from typing_extensions import Self

from Library.Statistic.Metric import align_series
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Datetime import datetime_to_timestamp
from Library.Utility.Typing import MISSING

class SeriesType(EnumerationAPI):
    """The drawing style of a series."""

    Candlestick = "candlestick"
    Line = "line"
    Area = "area"
    Histogram = "histogram"
    Bar = "bar"
    Baseline = "baseline"

class AxisType(EnumerationAPI):
    """The price axis a series is drawn against."""

    Right = "right"
    Left = "left"

class FormatType(EnumerationAPI):
    """How a pane's values or a column's cells are formatted."""

    Price = "price"
    Signal = "signal"
    Volume = "volume"
    Value = "value"
    Percent = "percent"
    Integer = "integer"
    Text = "text"

class AlignType(EnumerationAPI):
    """The horizontal alignment of a column."""

    Left = "left"
    Right = "right"
    Center = "center"

class PointAPI:
    """Static helpers that build, align, thin and format the points and cells of a payload.

    Points are dictionaries keyed `time` (epoch seconds) with `value`, or `open`, `high`, `low` and `close` for candles.
    """

    _DIGITS_: int = 7

    @staticmethod
    def epoch(stamp) -> int:
        """Converts a timestamp to epoch seconds.

        Args:
            stamp: A number (taken as epoch seconds), a datetime or a date (taken as midnight UTC).

        Returns:
            The epoch seconds.
        """
        if isinstance(stamp, (int, float)): return int(stamp)
        if isinstance(stamp, datetime): return int(datetime_to_timestamp(stamp))
        if isinstance(stamp, date): return int(datetime(stamp.year, stamp.month, stamp.day, tzinfo=timezone.utc).timestamp())
        return int(stamp)

    @classmethod
    def compact(cls, value):
        """Rounds every float of a value, recursing through dictionaries, lists and tuples, to `_DIGITS_` significant digits.

        Rounding shrinks the serialized payload; booleans and other types pass through unchanged.
        """
        if isinstance(value, bool): return value
        if isinstance(value, float): return float(f"{value:.{cls._DIGITS_}g}")
        if isinstance(value, dict): return {key: cls.compact(entry) for key, entry in value.items()}
        if isinstance(value, (list, tuple)): return [cls.compact(entry) for entry in value]
        return value

    @staticmethod
    def unique(points: list) -> list:
        """Sorts points by time and keeps the last point of every timestamp."""
        # Sorted order makes equal timestamps adjacent, so a later point replaces the earlier one
        ordered, seen = [], None
        for point in sorted(points, key=lambda entry: entry["time"]):
            if point["time"] == seen: ordered[-1] = point
            else: ordered.append(point); seen = point["time"]
        return ordered

    @classmethod
    def candles(cls, bars: list) -> list:
        """Builds candle points from bar rows.

        Args:
            bars: Rows whose first five cells are time, open, high, low and close.

        Returns:
            One candle per timestamp, in time order.
        """
        return cls.unique([{"time": cls.epoch(bar[0]), "open": bar[1], "high": bar[2], "low": bar[3], "close": bar[4]} for bar in bars])

    @classmethod
    def volumes(cls, bars: list, index: int = 6) -> list:
        """Builds volume points from bar rows.

        Args:
            bars: Bar rows.
            index: The cell holding the volume.

        Returns:
            One point per timestamp with a volume, in time order; empty when the rows have no such cell or every volume is zero.
        """
        if not bars or len(bars[0]) <= index: return []
        points = [{"time": cls.epoch(bar[0]), "value": bar[index], "color": "traded"}
                  for bar in bars if bar[index] is not None]
        return cls.unique(points) if any(point["value"] for point in points) else []

    @classmethod
    def line(cls, series: list) -> list:
        """Builds line points from timestamp and value pairs.

        Returns:
            One point per timestamp, in time order, without the missing values.
        """
        return cls.unique([{"time": cls.epoch(stamp), "value": value} for stamp, value in series if value is not None])

    @staticmethod
    def conform(series: list, spine: list) -> list:
        """Samples a series on a spine of timestamps, holding the last known value.

        Returns:
            Pairs of spine timestamp and value (None before the first one).
        """
        return list(zip(spine, align_series(spine, series)))

    @staticmethod
    def rebase(series: list, anchor=MISSING, base: float = 100.0) -> list:
        """Rescales a series to start at a base value.

        Args:
            series: Pairs of timestamp and value.
            anchor: The first moment kept, a datetime or a date; earlier entries become None. Everything is kept when missing.
            base: The value the first kept entry is rescaled to.

        Returns:
            The rescaled pairs, with None where the value is missing or before the anchor.
        """
        def before(stamp) -> bool:
            """Tells whether a timestamp is earlier than the anchor."""
            if anchor is MISSING or anchor is None: return False
            return stamp < anchor if isinstance(anchor, datetime) else stamp.date() < anchor
        origin = next((value for stamp, value in series if value and not before(stamp)), None)
        return [(stamp, base * value / origin if origin and value and not before(stamp) else None) for stamp, value in series]

    @staticmethod
    def bound(points: list, lines: list = MISSING):
        """Finds the largest absolute magnitude among points and horizontal lines.

        Args:
            points: Points with a `value`; those without one are skipped.
            lines: `LineAPI` objects or dictionaries with a `price`.

        Returns:
            The largest magnitude, or None when there is none or it is zero.
        """
        extremes = [abs(point["value"]) for point in points if point.get("value") is not None]
        extremes += [abs(line.price if isinstance(line, LineAPI) else line["price"]) for line in lines or ()]
        return max(extremes) or None if extremes else None

    @staticmethod
    def merge(bucket: list, stamp: int) -> dict:
        """Collapses the points of one bucket to a single point.

        Args:
            bucket: Points that are all candles or all values.
            stamp: The time of the result.

        Returns:
            A candle covering the bucket (first open, highest high, lowest low, last close), or the value of the largest magnitude.
        """
        if "close" in bucket[0]:
            return {"time": stamp, "open": bucket[0]["open"], "high": max(entry["high"] for entry in bucket),
                    "low": min(entry["low"] for entry in bucket), "close": bucket[-1]["close"]}
        values = [entry["value"] for entry in bucket if entry.get("value") is not None]
        return {"time": stamp, "value": max(values, key=abs) if values else None}

    @classmethod
    def regrid(cls, points: list, grid: list) -> list:
        """Reduces points onto a coarser grid of timestamps.

        Args:
            points: Points sorted by time.
            grid: The sorted bucket start times.

        Returns:
            One merged point per non-empty bucket; the points unchanged when either input is empty.
        """
        if not points or not grid: return points
        reduced, index, total = [], 0, len(points)
        for position, stamp in enumerate(grid):
            stop = grid[position + 1] if position + 1 < len(grid) else float("inf")
            bucket = []
            while index < total and points[index]["time"] < stop:
                if points[index]["time"] >= stamp: bucket.append(points[index])
                index += 1
            if bucket: reduced.append(cls.merge(bucket, stamp))
        return reduced

    @classmethod
    def decimate(cls, points: list, budget: int) -> list:
        """Thins points to about a budget by regridding them on evenly spaced points of their own.

        Args:
            points: Points sorted by time.
            budget: The most points to keep; zero or less keeps all.
        """
        if budget <= 0 or len(points) <= budget: return points
        stride = len(points) / float(budget)
        return cls.regrid(points, [points[int(position * stride)]["time"] for position in range(budget)])

    @classmethod
    def thin(cls, payload: dict, budget: int) -> dict:
        """Thins every series of a payload onto one shared grid of at most a budget of timestamps.

        A shared grid keeps the panes aligned on the same timestamps; the payload is changed in place.

        Args:
            payload: The payload with `panes` (and optionally `timeline`).
            budget: The most timestamps to keep; zero or less keeps all.

        Returns:
            The same payload.
        """
        panes = payload.get("panes", [])
        stamps = sorted({point["time"] for pane in panes for series in pane.get("series", []) for point in series.get("data", [])})
        if budget <= 0 or len(stamps) <= budget: return payload
        stride = len(stamps) / float(budget)
        grid = [stamps[int(position * stride)] for position in range(budget)]
        for pane in panes:
            for series in pane.get("series", []): series["data"] = cls.regrid(series.get("data", []), grid)
        if "timeline" in payload: payload["timeline"] = [{"time": stamp} for stamp in grid]
        return payload

    @classmethod
    def decimal(cls, value: float) -> str:
        """Formats a float with at most `_DIGITS_` significant digits, thousands separators and no trailing zeros.

        Very large and very small magnitudes use scientific notation.
        """
        if not math.isfinite(value): return str(value)
        magnitude = abs(value)
        if not magnitude: return "0"
        if not 1e-4 <= magnitude < 10.0 ** 15: return f"{value:.{cls._DIGITS_}g}"
        if magnitude >= 1.0: decimals = max(0, cls._DIGITS_ - len(str(int(magnitude))))
        else: decimals = cls._DIGITS_ - 1 - math.floor(math.log10(magnitude))
        text = f"{value:,.{decimals}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    @classmethod
    def cell(cls, value) -> str:
        """Formats a value as sheet cell text.

        Returns:
            An empty string for None, Yes or No for a boolean, grouped digits for an integer, `decimal` for a float, ISO text for a date, the entries joined by a middle dot for a sequence and `str` otherwise.
        """
        if value is None: return ""
        if isinstance(value, bool): return "Yes" if value else "No"
        if isinstance(value, float): return cls.decimal(value)
        if isinstance(value, int): return f"{value:,}"
        if isinstance(value, datetime): return value.isoformat(sep=" ", timespec="seconds")
        if isinstance(value, date): return value.isoformat()
        if isinstance(value, (list, tuple)): return " · ".join(cls.cell(entry) for entry in value)
        return str(value)

@dataclass(kw_only=True)
class SpecAPI:
    """The base of the payload dataclasses: each one renders itself to a dictionary with no missing fields."""

    @staticmethod
    def resolve(value):
        """Renders a value for the payload.

        Returns:
            A spec as its payload, a sequence as a list of resolved entries, an enum as its value and anything else unchanged.
        """
        if isinstance(value, SpecAPI): return value.payload()
        if isinstance(value, (list, tuple)): return [SpecAPI.resolve(entry) for entry in value]
        if isinstance(value, EnumerationAPI): return value.value
        return value

    @staticmethod
    def prune(payload: dict) -> dict:
        """Drops the entries whose value is None."""
        return {key: value for key, value in payload.items() if value is not None}

    def payload(self) -> dict:
        """Renders the spec as a dictionary.

        Raises:
            NotImplementedError: Always, in the base class.
        """
        raise NotImplementedError

@dataclass(kw_only=True)
class MarkerAPI(SpecAPI):
    """A marker on a series: a shape at a time, optionally linked to a deal by its uid."""

    time: int
    position: str = "aboveBar"
    shape: str = "circle"
    color: str = "up"
    size: float = 1.0
    text: str = None
    uid: Any = None

    def payload(self) -> dict:
        """Renders the marker with its time as epoch seconds and without the unset fields."""
        return self.prune({"time": PointAPI.epoch(self.time), "position": self.position, "shape": self.shape,
                           "color": self.color, "size": self.size, "text": self.text, "uid": self.uid})

@dataclass(kw_only=True)
class LineAPI(SpecAPI):
    """A horizontal price line across a pane."""

    price: float
    title: str = None
    color: str = "band"
    style: int = 2

    def payload(self) -> dict:
        """Renders the line without the unset fields."""
        return self.prune({"price": float(self.price), "title": self.title, "color": self.color, "style": self.style})

@dataclass(kw_only=True)
class SpanAPI(SpecAPI):
    """The time span of one trade, from entry to optional exit, with its prices and net result."""

    entry: Any
    exit: Any = None
    direction: str = None
    entryPrice: float = None
    exitPrice: float = None
    net: float = None

    def payload(self) -> dict:
        """Renders the span with its times as epoch seconds (the exit stays None while the trade is open)."""
        return {"direction": self.direction, "entry": PointAPI.epoch(self.entry), "exit": None if self.exit is None else PointAPI.epoch(self.exit),
                "entryPrice": self.entryPrice, "exitPrice": self.exitPrice, "net": self.net}

@dataclass(kw_only=True)
class DealAPI(SpecAPI):
    """The points of one deal on the chart, identified by its uid."""

    uid: Any
    points: list
    color: str = "up"
    side: str = None

    def payload(self) -> dict:
        """Renders the deal with its uid as text and without the unset fields."""
        return self.prune({"uid": str(self.uid), "color": self.color, "side": self.side, "points": self.points})

@dataclass(kw_only=True)
class SeriesAPI(SpecAPI):
    """One series of a pane: its points, drawing style, axis and markers."""

    key: str
    name: str
    data: list = field(default_factory=list)
    kind: SeriesType | str = SeriesType.Line
    color: str = "accent"
    width: int = 2
    axis: AxisType | str = AxisType.Right
    toggle: bool = False
    visible: bool = True
    markers: list = field(default_factory=list)

    def decimate(self, budget: int) -> Self:
        """Thins the series' own points to about a budget.

        Returns:
            The series itself.
        """
        self.data = PointAPI.decimate(self.data, budget)
        return self

    def payload(self) -> dict:
        """Renders the series with its type and axis as text and without the unset fields."""
        return self.prune({"key": self.key, "name": self.name, "type": SeriesType.parse(self.kind).value, "color": self.color,
                           "width": self.width, "axis": AxisType.parse(self.axis).value, "toggle": self.toggle or None,
                           "visible": self.visible, "data": self.data, "markers": self.resolve(self.markers) or None})

@dataclass(kw_only=True)
class PaneAPI(SpecAPI):
    """One chart pane: its series, scale, format, reference lines and labels."""

    id: str
    title: str = None
    scale: str = "time"
    series: list = field(default_factory=list)
    flex: int = 20
    format: FormatType | str = FormatType.Value
    margins: dict = None
    underlay: dict = None
    bound: float = None
    datum: float = None
    lines: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    last: bool = False

    def payload(self) -> dict:
        """Renders the pane with its lines and series resolved and without the unset fields."""
        return self.prune({"id": self.id, "title": self.title, "scale": self.scale, "flex": self.flex, "format": FormatType.parse(self.format).value,
                           "margins": self.margins, "underlay": self.underlay, "bound": self.bound, "datum": self.datum,
                           "lines": self.resolve(self.lines), "labels": self.labels,
                           "series": self.resolve(self.series), "last": self.last})

@dataclass(kw_only=True)
class ColumnAPI(SpecAPI):
    """One column of a sheet: its name, label, alignment and format."""

    name: str
    label: str = None
    align: AlignType | str = None
    format: FormatType | str = None
    width: str = None
    markdown: bool = False
    editable: bool = False

    def payload(self) -> dict:
        """Renders the column with the name as its label when none is given and without the unset fields."""
        align = AlignType.parse(self.align).value if self.align is not None else None
        return self.prune({"name": self.name, "label": self.label or self.name, "align": align,
                           "format": FormatType.parse(self.format).value if self.format is not None else None,
                           "width": self.width, "markdown": self.markdown or None, "editable": self.editable or None})

@dataclass(kw_only=True)
class SheetAPI(SpecAPI):
    """A table of formatted cells with the row keys that link it to deals on the chart."""

    name: str
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    keys: list = field(default_factory=list)
    height: int = None
    shown: int = None

    @classmethod
    def frame(cls, name: str, columns: list, rows: list, key: str = "UID", markdown=(), editable=()) -> Self:
        """Builds a sheet from dictionary rows.

        Args:
            name: The sheet name.
            columns: The column names or `ColumnAPI` objects, in display order.
            rows: Dictionaries keyed by column name.
            key: The row field holding the deal uid(s); never editable.
            markdown: The names of the columns rendered as Markdown.
            editable: The names of the columns the viewer may edit.

        Returns:
            The sheet, with every cell already formatted as text.
        """
        marks, writable = set(markdown or ()), set(editable or ())
        definitions = [column if isinstance(column, ColumnAPI) else ColumnAPI(name=str(column), markdown=str(column) in marks, editable=str(column) in writable and str(column) != key) for column in columns]
        names = [definition.name for definition in definitions]
        body = [[PointAPI.cell(row.get(name)) for name in names] for row in rows]
        links = [cls.identify(row.get(key)) for row in rows] if any(key in row for row in rows) else []
        return cls(name=name, columns=definitions, rows=body, keys=links, height=len(rows), shown=len(body))

    @classmethod
    def records(cls, name: str, rows: list, key: str = "UID") -> Self:
        """Builds a sheet from dictionary rows, taking the columns from the first row.

        Raises:
            IndexError: When there are no rows.
        """
        return cls.frame(name=name, columns=list(rows[0].keys()), rows=rows, key=key)

    @staticmethod
    def identify(value) -> list:
        """Normalizes a row key to a list of texts.

        Returns:
            An empty list for None, the non-missing entries as texts for a sequence and the value as a single text otherwise.
        """
        if value is None: return []
        if isinstance(value, (list, tuple)): return [str(entry) for entry in value if entry is not None]
        return [str(value)]

    def payload(self) -> dict:
        """Renders the sheet with its columns resolved, its height and its shown rows defaulting to the row count."""
        return {"name": self.name, "columns": self.resolve(self.columns), "rows": self.rows, "keys": self.keys,
                "height": self.height if self.height is not None else len(self.rows), "shown": self.shown if self.shown is not None else len(self.rows)}

@dataclass(kw_only=True)
class WorkspaceAPI(SpecAPI):
    """A complete plot workspace: its panes, sheets, trade spans, deals and display options."""

    title: str = None
    description: str = None
    currency: str = None
    headline: str = "growth"
    panes: list = field(default_factory=list)
    sheets: list = field(default_factory=list)
    spans: dict = field(default_factory=dict)
    deals: list = field(default_factory=list)
    markers: bool = True
    dealmap: bool = False
    theme: dict = None
    outbound: dict = None
    edition: dict = None
    navigation: dict = None

    def timeline(self) -> list:
        """Collects every timestamp of the series of the time-scaled panes.

        Returns:
            The sorted unique timestamps as points.
        """
        stamps = set()
        for pane in self.panes:
            if (pane.scale if isinstance(pane, PaneAPI) else pane.get("scale", "time")) != "time": continue
            for series in (pane.series if isinstance(pane, PaneAPI) else pane.get("series", [])):
                data = series.data if isinstance(series, SeriesAPI) else series.get("data", [])
                for point in data: stamps.add(point["time"])
        return [{"time": stamp} for stamp in sorted(stamps)]

    def payload(self) -> dict:
        """Renders the whole workspace as one dictionary.

        Within each scale family the last pane is flagged `last`, which the viewer uses to draw the time axis once; floats are rounded to keep the payload small.
        """
        panes = self.resolve(self.panes)
        for scale in {pane.get("scale", "time") for pane in panes}:
            family = [pane for pane in panes if pane.get("scale", "time") == scale]
            for index, pane in enumerate(family): pane["last"] = index == len(family) - 1
        return PointAPI.compact(self.prune({
            "title": self.title, "description": self.description, "currency": self.currency, "headline": self.headline,
            "panes": panes, "sheets": self.resolve(self.sheets), "deals": self.resolve(self.deals),
            "spans": {key: self.resolve(span) for key, span in self.spans.items()},
            "defaults": {"markers": bool(self.markers), "deals": bool(self.dealmap)},
            "timeline": self.timeline(), "theme": self.theme, "outbound": self.outbound,
            "edition": self.edition, "navigation": self.navigation}))

    def encode(self) -> str:
        """Serializes the payload to compact JSON."""
        return json.dumps(self.payload(), default=str, separators=(",", ":"))

    def document(self) -> str:
        """Builds the self-contained HTML document: the viewer's template with its styles and scripts inlined and the payload embedded.

        The application is imported on use because it locates the viewer's assets and sits above this module.
        """
        from Library.App.V2.App import AppAPI
        read = lambda *parts: AppAPI.Assets.joinpath(*parts).read_text(encoding="utf-8")
        return (read("lightweight.html")
                .replace("__STYLES__", read("Styles", "lightweight.css"))
                .replace("__ARCHIVE__", read("Scripts", "Archive.js"))
                .replace("__LIBRARY__", read("lightweight.js"))
                .replace("__RUNTIME__", read("Scripts", "Lightweight.js"))
                .replace("__PAYLOAD__", self.encode()))

    def render(self, directory, name: str = "Plot", show: bool = False):
        """Writes the document to a file and optionally opens it.

        Args:
            directory: The folder, created if missing.
            name: The file name without extension.
            show: True to open the file in the browser.

        Returns:
            The path written.
        """
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}.html"
        path.write_text(self.document(), encoding="utf-8")
        if show:
            from Library.Utility.Runtime import open_browser
            open_browser(path.as_uri())
        return path

__all__ = ["SeriesType", "AxisType", "FormatType", "AlignType", "PointAPI", "SpecAPI", "MarkerAPI", "LineAPI", "SpanAPI", "DealAPI", "SeriesAPI", "PaneAPI", "ColumnAPI", "SheetAPI", "WorkspaceAPI"]