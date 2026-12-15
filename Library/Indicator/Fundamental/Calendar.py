"""The Forex Factory economic calendar: scrapes a week's events, stores them with the history of their revisions and reads them back.

Main classes: `CalendarAPI` (the events table and its scraper) and `CalendarHistoryAPI` (each event's changes of actual, forecast, previous and revision).
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import ClassVar, TYPE_CHECKING

from Library.Logging import LoggingAPI
from Library.Database.Dataframe import pl
from Library.Database.Database import IdentityKey, PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Query import QueryAPI
from Library.Utility.Datetime import timestamp_to_datetime, utc_now, week_start

if TYPE_CHECKING:
    from Library.Database.Database import DatabaseAPI

@dataclass
class CalendarAPI(DatapointAPI):
    """
    The economic calendar events table, with the scraper that fills it.

    `_BASE_` is the page address, `_HEADERS_` the request headers, `_IMPACT_` maps the page's impact icons to levels, `_BETTER_` maps the page's better-or-worse
    flag to 1, 0 and -1 and `_SCALE_` maps a magnitude suffix to its factor. Each text value has a numeric `*Value` twin.
    """

    Schema: ClassVar[str] = "Indicator"
    Table: ClassVar[str] = "Calendar"

    _BASE_: ClassVar[str] = "https://www.forexfactory.com/calendar?week="
    _HEADERS_: ClassVar[dict] = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "close"
    }
    _IMPACT_: ClassVar[dict] = {
        "icon--ff-impact-red": "High",
        "icon--ff-impact-ora": "Medium",
        "icon--ff-impact-yel": "Low",
        "icon--ff-impact-gra": "Holiday"
    }
    _BETTER_: ClassVar[dict] = {1: 1, 0: 0, 2: -1}
    _SCALE_: ClassVar[dict] = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}

    UID: int | None = None
    Timestamp: datetime | None = None
    Currency: str | None = None
    Country: str | None = None
    Event: int | None = None
    Title: str | None = None
    Impact: str | None = None
    Actual: str | None = None
    Forecast: str | None = None
    Previous: str | None = None
    Revision: str | None = None
    ActualValue: float | None = None
    ForecastValue: float | None = None
    PreviousValue: float | None = None
    RevisionValue: float | None = None
    ActualBetter: int | None = None
    RevisionBetter: int | None = None

    @property
    def Structure(self) -> dict:
        """
        Declares the table's columns: the event UID is the primary key.

        Returns:
            The column types by field, with the base stamps.
        """
        return {
            self.ID.UID: PrimaryKey(pl.Int64),
            self.ID.Timestamp: pl.Datetime(),
            self.ID.Currency: pl.String(),
            self.ID.Country: pl.String(),
            self.ID.Event: pl.Int64(),
            self.ID.Title: pl.String(),
            self.ID.Impact: pl.String(),
            self.ID.Actual: pl.String(),
            self.ID.Forecast: pl.String(),
            self.ID.Previous: pl.String(),
            self.ID.Revision: pl.String(),
            self.ID.ActualValue: pl.Float64(),
            self.ID.ForecastValue: pl.Float64(),
            self.ID.PreviousValue: pl.Float64(),
            self.ID.RevisionValue: pl.Float64(),
            self.ID.ActualBetter: pl.Int64(),
            self.ID.RevisionBetter: pl.Int64(),
            **super().Structure
        }

    @staticmethod
    def _url_(day: datetime) -> str:
        """
        Builds the address of the page that holds a day's week.

        Args:
            day: A day of the week.

        Returns:
            The Forex Factory calendar address for that day.
        """
        return f"{CalendarAPI._BASE_}{day.strftime('%b').lower()}{day.day}.{day.year}"

    @classmethod
    def _value_(cls, text: str | None) -> float | None:
        """
        Parses the number in a calendar value such as `1.2K`, `-0.5%` or `<0.1`.

        Args:
            text: The value text; anything after a `|` is ignored.

        Returns:
            The number, scaled by its K, M, B or T suffix; None when the text is empty or not a number.
        """
        if not text: return None
        token = text.split("|")[0].replace(",", "").strip("<> %")
        scale = cls._SCALE_.get(token[-1:].upper(), 1)
        try: return float(token[:-1] if scale != 1 else token) * scale
        except ValueError: return None

    @classmethod
    def _request_(cls, url: str, retries: int = 3, backoff: float = 3.0) -> str:
        """
        Downloads a page, retrying on failure.

        Args:
            url: The address.
            retries: The number of attempts.
            backoff: The wait in seconds, multiplied by the attempt number, between attempts.

        Returns:
            The page text, decoded as UTF-8 or else Windows-1252.

        Raises:
            Exception: The last attempt failed.
        """
        for attempt in range(1, retries + 1):
            try:
                request = urllib.request.Request(url, headers=cls._HEADERS_)
                with urllib.request.urlopen(request, timeout=30) as response:
                    raw = response.read()
                try:
                    return raw.decode("utf-8")
                except UnicodeDecodeError:
                    return raw.decode("windows-1252", "replace")
            except Exception:
                if attempt == retries: raise
                time.sleep(backoff * attempt)
        return ""

    @staticmethod
    def _extract_(html: str) -> list:
        """
        Extracts the days embedded in a page.

        The page holds them as a JavaScript array; the scan counts brackets outside quoted strings to find where the array ends.

        Args:
            html: The page text.

        Returns:
            The decoded list of days, or an empty list when the page has none.
        """
        marker = html.find("calendarComponentStates[1]")
        if marker == -1: return []
        anchor = html.find("days:", marker)
        if anchor == -1: return []
        start = html.find("[", anchor)
        if start == -1: return []
        depth, index, quoted, escaped = 0, start, False, False
        while index < len(html):
            char = html[index]
            if quoted:
                if escaped: escaped = False
                elif char == "\\": escaped = True
                elif char == '"': quoted = False
            elif char == '"': quoted = True
            elif char == "[": depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0: return json.loads(html[start:index + 1])
            index += 1
        return []

    @classmethod
    def _rows_(cls, days: list) -> list:
        """
        Flattens the days into table rows.

        Args:
            days: The decoded days, each with its events.

        Returns:
            One row per event, keyed by column, with empty values as None.
        """
        rows = []
        for day in days:
            for event in day.get("events", []):
                dateline = event.get("dateline")
                actual = event.get("actual") or None
                forecast = event.get("forecast") or None
                previous = event.get("previous") or None
                revision = event.get("revision") or None
                rows.append({
                    str(cls.ID.UID): event.get("id"),
                    str(cls.ID.Timestamp): timestamp_to_datetime(dateline) if dateline else None,
                    str(cls.ID.Event): event.get("ebaseId"),
                    str(cls.ID.Currency): event.get("currency") or None,
                    str(cls.ID.Country): event.get("country") or None,
                    str(cls.ID.Title): event.get("name") or None,
                    str(cls.ID.Impact): cls._IMPACT_.get(event.get("impactClass")),
                    str(cls.ID.Actual): actual,
                    str(cls.ID.Forecast): forecast,
                    str(cls.ID.Previous): previous,
                    str(cls.ID.Revision): revision,
                    str(cls.ID.ActualValue): cls._value_(actual),
                    str(cls.ID.ForecastValue): cls._value_(forecast),
                    str(cls.ID.PreviousValue): cls._value_(previous),
                    str(cls.ID.RevisionValue): cls._value_(revision),
                    str(cls.ID.ActualBetter): cls._BETTER_.get(event.get("actualBetterWorse")) if actual else None,
                    str(cls.ID.RevisionBetter): cls._BETTER_.get(event.get("revisionBetterWorse")) if revision else None
                })
        return rows

    @classmethod
    def _frame_(cls, rows: list) -> pl.DataFrame:
        """
        Builds a typed frame from rows.

        Args:
            rows: The rows from `_rows_`.

        Returns:
            The frame in the table's schema, without the update stamps.
        """
        stamps = (cls.ID.UpdatedAt, cls.ID.UpdatedBy)
        return pl.DataFrame(rows, schema={str(name): kind.dtype if isinstance(kind, PrimaryKey) else kind for name, kind in cls().Structure.items() if name not in stamps})

    @classmethod
    def _page_(cls, day: datetime) -> list:
        """
        Fetches and parses one page.

        Args:
            day: A day of the week to read.

        Returns:
            The page's event rows.

        Raises:
            ValueError: The page carries no calendar data (blocked or changed).
        """
        page = cls._request_(cls._url_(day))
        if "calendarComponentStates" not in page: raise ValueError(f"Calendar Fetch: Failed ({day:%Y-%m-%d}) · The page carries no calendar data · Blocked or changed")
        return cls._rows_(cls._extract_(page))

    @classmethod
    def _within_(cls, rows: list, start: datetime, stop: datetime) -> list:
        """
        Keeps the rows inside a time range.

        Args:
            rows: The rows.
            start: The first moment, inclusive.
            stop: The end of the range, exclusive.

        Returns:
            The rows whose timestamp is in the range, plus the ones with no timestamp.
        """
        stamp = str(cls.ID.Timestamp)
        return [row for row in rows if row[stamp] is None or start <= row[stamp] < stop]

    @classmethod
    def week(cls, day: datetime) -> list:
        """
        Reads the events of the week of a day.

        A page runs Sunday to Saturday while a week here runs Monday to Sunday, so the Monday's page and the Sunday's page are both read.

        Args:
            day: A day of the week.

        Returns:
            The events from Monday through Sunday.
        """
        monday = week_start(day)
        sunday = monday + timedelta(days=6)
        return cls._within_(cls._page_(monday) + cls._page_(sunday), monday, sunday + timedelta(days=1))

    @staticmethod
    def _terms_() -> tuple:
        """
        Names the text fields tracked in the history.

        Returns:
            The actual, forecast, previous and revision fields.
        """
        return "Actual", "Forecast", "Previous", "Revision"

    @classmethod
    def store(cls, db: DatabaseAPI, rows: list, by: str) -> tuple[int, int]:
        """
        Stores events and records the changes of their tracked fields.

        Args:
            db: The database.
            rows: The event rows.
            by: The name stored as the author of the update.

        Returns:
            The number of events stored and the number of them new or changed.
        """
        frame = cls._frame_(rows).filter(pl.col(str(cls.ID.UID)).is_not_null()).unique(subset=[str(cls.ID.UID)], keep="last")
        if frame.is_empty(): return 0, 0
        terms, now = cls._terms_(), utc_now()
        stored = {row["UID"]: row for row in db.records(schema=cls.Schema, table=cls.Table, columns=["UID", *terms], condition='"UID" = ANY(:uids:)', parameters={"uids": frame["UID"].to_list()})}
        changed = [row for row in frame.iter_rows(named=True) if row["UID"] not in stored or any(row[term] != stored[row["UID"]][term] for term in terms)]
        cls.push(db, frame.with_columns(pl.lit(by).alias(str(cls.ID.UpdatedBy)), pl.lit(now).alias(str(cls.ID.UpdatedAt))))
        if changed: db.upsert(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, data=[{"Calendar": row["UID"], "Timestamp": now, **{term: row[term] for term in terms}, "UpdatedAt": now, "UpdatedBy": by} for row in changed], key=["Calendar", "Timestamp"])
        return frame.height, len(changed)

    @classmethod
    def weeks(cls, db: DatabaseAPI) -> set:
        """
        Lists the weeks the table already holds.

        Args:
            db: The database.

        Returns:
            The start of each week with an event.
        """
        frame = db.executeone(QueryAPI(f"""SELECT DISTINCT DATE_TRUNC('week', "Timestamp") AS "Week" FROM "{cls.Schema}"."{cls.Table}" WHERE "Timestamp" IS NOT NULL""")).fetchall(legacy=False)
        return set(frame["Week"].to_list()) if frame.height else set()

    @classmethod
    def incomplete(cls, db: DatabaseAPI, since: datetime, until: datetime) -> set:
        """
        Lists the weeks with an event that has a forecast but no actual yet.

        Args:
            db: The database.
            since: The first moment to check.
            until: The last moment to check.

        Returns:
            The start of each such week.
        """
        frame = db.executeone(QueryAPI(f"""SELECT DISTINCT DATE_TRUNC('week', "Timestamp") AS "Week" FROM "{cls.Schema}"."{cls.Table}"
            WHERE "Timestamp" BETWEEN :since: AND :until: AND "Actual" IS NULL AND "Forecast" IS NOT NULL"""), since=since, until=until).fetchall(legacy=False)
        return set(frame["Week"].to_list()) if frame.height else set()

    @staticmethod
    def push(db: DatabaseAPI, data) -> None:
        """
        Writes events to the table, replacing the ones with the same UID.

        Args:
            db: The database.
            data: The events to write.
        """
        db.upsert(schema=CalendarAPI.Schema, table=CalendarAPI.Table, data=data, key=["UID"])

    @staticmethod
    def pull(db: DatabaseAPI) -> pl.DataFrame:
        """
        Reads the whole table.

        Args:
            db: The database.

        Returns:
            The events ordered by time.
        """
        return db.select(schema=CalendarAPI.Schema, table=CalendarAPI.Table, order='"Timestamp"', legacy=False)

    @classmethod
    def download(cls, db: DatabaseAPI, start: datetime, stop: datetime, by: str = "Calendar", delay: float = 3.0) -> int:
        """
        Downloads and stores the events of a time range, a week at a time.

        Args:
            db: The database.
            start: The first moment.
            stop: The last moment.
            by: The name stored as the author of the update.
            delay: The pause in seconds between pages.

        Returns:
            The number of events stored.
        """
        log = LoggingAPI()
        cls(db=db, migrate=True, autoload=False)
        CalendarHistoryAPI(db=db, migrate=True, autoload=False)
        first, last = week_start(start), week_start(stop) + timedelta(days=7)
        total, monday = 0, first
        while monday <= last:
            rows = cls._within_(cls._page_(monday), first, last)
            total += cls.store(db, rows, by)[0]
            log.debug(lambda moment=monday, count=len(rows): f"Fetch Operation: Retrieved {count} Events ({moment:%Y-%m-%d})")
            monday += timedelta(days=7)
            if monday <= last: time.sleep(delay)
        return total

@dataclass
class CalendarHistoryAPI(DatapointAPI):
    """
    The history of an event's tracked fields: one row each time its actual, forecast, previous or revision changed.

    Rows are deleted with their event.
    """

    Schema: ClassVar[str] = CalendarAPI.Schema
    Table: ClassVar[str] = "CalendarHistory"

    UID: int | None = None
    Calendar: int | None = None
    Timestamp: datetime | None = None
    Actual: str | None = None
    Forecast: str | None = None
    Previous: str | None = None
    Revision: str | None = None

    @property
    def Structure(self) -> dict:
        """
        Declares the table's columns: an identity key, the event as a foreign key and the moment of the change as part of the primary key.

        Returns:
            The column types by field, with the base stamps.
        """
        return {
            self.ID.UID: IdentityKey(pl.Int64),
            self.ID.Calendar: ForeignKey(pl.Int64, reference=CalendarAPI.reference("ON DELETE CASCADE"), primary=True),
            self.ID.Timestamp: PrimaryKey(pl.Datetime),
            self.ID.Actual: pl.String(),
            self.ID.Forecast: pl.String(),
            self.ID.Previous: pl.String(),
            self.ID.Revision: pl.String(),
            **super().Structure
        }