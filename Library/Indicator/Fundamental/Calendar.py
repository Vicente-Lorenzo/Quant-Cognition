"""The Forex Factory economic calendar: reads the current week from its weekly export, stores it with the history of its revisions and reads it back.

Main classes: `CalendarAPI` (the releases table and its reader) and `CalendarHistoryAPI` (each release's changes of actual, forecast, previous and revision).
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass
from typing import ClassVar, TYPE_CHECKING
from zoneinfo import ZoneInfo

from Library.Database.Dataframe import pl
from Library.Database.Database import IdentityKey, PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Query import QueryAPI
from Library.Utility.Datetime import iso_to_datetime, utc_now

if TYPE_CHECKING:
    from Library.Database.Database import DatabaseAPI

@dataclass
class CalendarAPI(DatapointAPI):
    """
    The economic calendar's releases table, with the reader that fills it.

    `_SOURCE_` is the address of the weekly export and `_SCALE_` maps a magnitude suffix to its factor. Each text value has a numeric `*Value` twin.
    The export holds the current week only, from Sunday to Saturday in New York, and gives neither an actual nor a revision: those columns are filled for the
    releases stored before 2026-12.
    """

    Schema: ClassVar[str] = "Indicator"
    Table: ClassVar[str] = "Calendar"

    _SOURCE_: ClassVar[str] = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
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
        Declares the table's columns: the release's UID is the primary key.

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
    def sunday(moment: datetime) -> date:
        """
        Returns the day that starts the calendar's week of a moment: a Sunday, in New York.

        Args:
            moment: The moment, naive and in UTC.
        """
        day = moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
        return day - timedelta(days=(day.weekday() + 1) % 7)

    @staticmethod
    def currency(asset: str) -> str:
        """
        Returns the currency whose releases move an asset: its own, and for the offshore yuan the one yuan the calendar names.

        Args:
            asset: The asset.
        """
        return "CNY" if asset == "CNH" else asset

    @staticmethod
    def _uid_(sunday: date, currency: str, title: str, place: int) -> int:
        """
        Names a release, for which the export gives no UID, by what stays when it moves within its week.

        Args:
            sunday: The day that starts its week.
            currency: Its currency.
            title: Its title.
            place: How many of that currency and title come before it in the week.

        Returns:
            The same number every time, from 2 to the power of 48 on, far above the UIDs of the releases the source numbered itself.
        """
        digest = hashlib.blake2b(f"{sunday.isoformat()}|{currency}|{title}|{place}".encode("utf-8"), digest_size=6).digest()
        return (1 << 48) + int.from_bytes(digest, "big")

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
        Downloads a text, retrying on failure.

        Args:
            url: The address.
            retries: The number of attempts.
            backoff: The wait in seconds, multiplied by the attempt number, between attempts.

        Returns:
            The text.

        Raises:
            Exception: The last attempt failed.
        """
        for attempt in range(1, retries + 1):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "Calendar/1.0", "Accept": "application/json"})
                with urllib.request.urlopen(request, timeout=30) as response: return response.read().decode("utf-8")
            except Exception:
                if attempt == retries: raise
                time.sleep(backoff * attempt)
        return ""

    @classmethod
    def _rows_(cls, events: list) -> list:
        """
        Turns the releases of the export into table rows.

        Args:
            events: The releases, each with its title, its currency as `country`, its time as `date`, its impact, forecast and previous.

        Returns:
            One row per release in the order of time, keyed by column, with empty values as None and without what the export does not give.

        Raises:
            ValueError: A time says no offset.
        """
        moments, rows, places = [], [], Counter()
        for event in events:
            moment = iso_to_datetime(event["date"].replace("Z", "+00:00"))
            if moment.tzinfo is None: raise ValueError(f"{event['date']} has no offset")
            moments.append((moment.astimezone(timezone.utc).replace(tzinfo=None), event))
        for moment, event in sorted(moments, key=lambda each: each[0]):
            currency, title, forecast, previous = event["country"], event["title"], event.get("forecast") or None, event.get("previous") or None
            series = cls.sunday(moment), currency, title
            rows.append({
                str(cls.ID.UID): cls._uid_(*series, places[series]),
                str(cls.ID.Timestamp): moment,
                str(cls.ID.Currency): currency,
                str(cls.ID.Title): title,
                str(cls.ID.Impact): event["impact"] or None,
                str(cls.ID.Forecast): forecast,
                str(cls.ID.Previous): previous,
                str(cls.ID.ForecastValue): cls._value_(forecast),
                str(cls.ID.PreviousValue): cls._value_(previous)
            })
            places[series] += 1
        return rows

    @classmethod
    def _frame_(cls, rows: list) -> pl.DataFrame:
        """
        Builds a typed frame from rows.

        Args:
            rows: The rows from `_rows_`.

        Returns:
            The frame in the table's schema, without the update stamps; what a row leaves out is None.
        """
        stamps = (cls.ID.UpdatedAt, cls.ID.UpdatedBy)
        return pl.DataFrame(rows, schema={str(name): kind.dtype if isinstance(kind, PrimaryKey) else kind for name, kind in cls().Structure.items() if name not in stamps})

    @classmethod
    def week(cls) -> list:
        """
        Reads the releases of the current week.

        Returns:
            One row per release, from Sunday to Saturday in New York.

        Raises:
            ValueError: The answer is not a list of releases (blocked or changed).
        """
        answer = cls._request_(cls._SOURCE_)
        try:
            events = json.loads(answer)
            if not isinstance(events, list) or not events: raise ValueError("Not a list of releases")
            return cls._rows_(events)
        except (AttributeError, KeyError, TypeError, ValueError) as error: raise ValueError(f"Calendar Read: Failed · The export carries no releases · Blocked or changed · {error}") from error

    @staticmethod
    def _terms_() -> tuple:
        """
        Names the text fields tracked in the history.

        Returns:
            The actual, forecast, previous and revision fields.
        """
        return "Actual", "Forecast", "Previous", "Revision"

    @classmethod
    def _completed_(cls, db: DatabaseAPI, rows: list) -> list:
        """
        Fills in the series and the country of the releases that lack them, from the latest release of the same currency and title that has them.

        Args:
            db: The database.
            rows: The rows, which are left as they are.

        Returns:
            The rows, with `Event` and `Country` where they are known.
        """
        titles = sorted({row["Title"] for row in rows if row.get("Event") is None})
        if not titles: return rows
        frame = db.executeone(QueryAPI(f"""SELECT DISTINCT ON ("Currency", "Title") "Currency", "Title", "Event", "Country" FROM "{cls.Schema}"."{cls.Table}"
            WHERE "Title" = ANY(:titles:) AND "Event" IS NOT NULL ORDER BY "Currency", "Title", "Timestamp" DESC"""), titles=titles).fetchall(legacy=False)
        known = {(row["Currency"], row["Title"]): {"Event": row["Event"], "Country": row["Country"]} for row in frame.iter_rows(named=True)}
        return [row if row.get("Event") is not None else {**row, **known.get((row["Currency"], row["Title"]), {})} for row in rows]

    @classmethod
    def store(cls, db: DatabaseAPI, rows: list, by: str) -> tuple[int, int]:
        """
        Stores releases and records the changes of their tracked fields.

        Args:
            db: The database.
            rows: The release rows.
            by: The name stored as the author of the update.

        Returns:
            The number of releases stored and the number of them new or changed.
        """
        frame = cls._frame_(cls._completed_(db, rows)).unique(subset=[str(cls.ID.UID)], keep="last")
        if frame.is_empty(): return 0, 0
        terms, now = cls._terms_(), utc_now()
        stored = {row["UID"]: row for row in db.records(schema=cls.Schema, table=cls.Table, columns=["UID", *terms], condition='"UID" = ANY(:uids:)', parameters={"uids": frame["UID"].to_list()})}
        changed = [row for row in frame.iter_rows(named=True) if row["UID"] not in stored or any(row[term] != stored[row["UID"]][term] for term in terms)]
        cls.push(db, frame.with_columns(pl.lit(by).alias(str(cls.ID.UpdatedBy)), pl.lit(now).alias(str(cls.ID.UpdatedAt))))
        if changed: db.upsert(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, data=[{"Calendar": row["UID"], "Timestamp": now, **{term: row[term] for term in terms}, "UpdatedAt": now, "UpdatedBy": by} for row in changed], key=["Calendar", "Timestamp"])
        return frame.height, len(changed)

    @staticmethod
    def push(db: DatabaseAPI, data) -> None:
        """
        Writes releases to the table, replacing the ones with the same UID.

        Args:
            db: The database.
            data: The releases to write.
        """
        db.upsert(schema=CalendarAPI.Schema, table=CalendarAPI.Table, data=data, key=["UID"])

    @staticmethod
    def pull(db: DatabaseAPI) -> pl.DataFrame:
        """
        Reads the whole table.

        Args:
            db: The database.

        Returns:
            The releases ordered by time.
        """
        return db.select(schema=CalendarAPI.Schema, table=CalendarAPI.Table, order='"Timestamp"', legacy=False)

    @classmethod
    def releases(cls, db: DatabaseAPI, start: datetime, stop: datetime) -> pl.DataFrame:
        """
        Reads when the releases of a span come out, both ends included.

        Args:
            db: The database.
            start: The first moment, naive and in UTC.
            stop: The last one.

        Returns:
            Their `Timestamp`, `Currency`, `Impact` and `Title`, ordered by time.
        """
        return db.executeone(QueryAPI(f"""SELECT "Timestamp", "Currency", "Impact", "Title" FROM "{cls.Schema}"."{cls.Table}"
            WHERE "Timestamp" BETWEEN :start: AND :stop: ORDER BY "Timestamp", "UID"
        """), start=start, stop=stop).fetchall(legacy=False)

@dataclass
class CalendarHistoryAPI(DatapointAPI):
    """
    The history of a release's tracked fields: one row each time its actual, forecast, previous or revision changed.

    Rows are deleted with their release.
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
        Declares the table's columns: an identity key, the release as a foreign key and the moment of the change as part of the primary key.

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