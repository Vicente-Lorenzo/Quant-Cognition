"""The Forex Factory economic calendar: reads the current week from its weekly export and any week from its page, stores it with the history of its revisions, fills in the figures that came out later and reads it back.

Main classes: `CalendarAPI` (the releases table and its reader) and `CalendarHistoryAPI` (each release's changes of actual, forecast, previous and revision).
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass
from itertools import count
from typing import ClassVar, Iterator, TYPE_CHECKING
from zoneinfo import ZoneInfo

from Library.Database.Dataframe import pl
from Library.Database.Database import IdentityKey, PrimaryKey, ForeignKey
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Query import QueryAPI
from Library.Utility.Datetime import iso_to_datetime, timestamp_to_datetime, utc_now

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
    _PAGE_: ClassVar[str] = "https://www.forexfactory.com/calendar?week="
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
        Names a release for which the export gives no UID.

        Args:
            sunday: The day that starts its week.
            currency: Its currency.
            title: Its title.
            place: How many UIDs of that week, currency and title are taken.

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
                request = urllib.request.Request(url, headers={"User-Agent": "Calendar/1.0", "Accept": "application/json, text/html"})
                with urllib.request.urlopen(request, timeout=30) as response: raw = response.read()
                try: return raw.decode("utf-8")
                except UnicodeDecodeError: return raw.decode("windows-1252", "replace")
            except Exception as error:
                # A source that refuses is not asked again at once
                if attempt == retries or getattr(error, "code", None) in (401, 403, 429): raise
                time.sleep(backoff * attempt)
        return ""

    @classmethod
    def _rows_(cls, events: list) -> list:
        """
        Turns the releases of the export into table rows.

        Args:
            events: The releases, each with its title, its currency as `country`, its time as `date`, its impact, forecast and previous.

        Returns:
            One row per release in the order of time, keyed by column, with empty values as None and without what the export does not give, the UID included.

        Raises:
            ValueError: A time says no offset.
        """
        moments, rows = [], []
        for event in events:
            moment = iso_to_datetime(event["date"].replace("Z", "+00:00"))
            if moment.tzinfo is None: raise ValueError(f"{event['date']} has no offset")
            moments.append((moment.astimezone(timezone.utc).replace(tzinfo=None), event))
        for moment, event in sorted(moments, key=lambda each: each[0]):
            forecast, previous = event.get("forecast") or None, event.get("previous") or None
            rows.append({
                str(cls.ID.Timestamp): moment,
                str(cls.ID.Currency): event["country"],
                str(cls.ID.Title): event["title"],
                str(cls.ID.Impact): event["impact"] or None,
                str(cls.ID.Forecast): forecast,
                str(cls.ID.Previous): previous,
                str(cls.ID.ForecastValue): cls._value_(forecast),
                str(cls.ID.PreviousValue): cls._value_(previous)
            })
        return rows

    @classmethod
    def _printed_(cls, events: list) -> list:
        """
        Turns the releases of a page into table rows.

        Args:
            events: The releases as the page holds them.

        Returns:
            One row per release in the order of time, keyed by column, with empty values as None and without its UID; `Number` is the source's own number for it.
        """
        impacts = {"icon--ff-impact-red": "High", "icon--ff-impact-ora": "Medium", "icon--ff-impact-yel": "Low", "icon--ff-impact-gra": "Holiday"}
        # The page calls a figure better, neither or worse than expected 1, 0 and 2
        better, rows = {1: 1, 0: 0, 2: -1}, []
        for event in sorted(events, key=lambda each: each["dateline"]):
            moment = timestamp_to_datetime(event["dateline"])
            actual, forecast, previous, revision = (event.get(name) or None for name in ("actual", "forecast", "previous", "revision"))
            rows.append({
                "Number": event["id"],
                str(cls.ID.Timestamp): moment,
                str(cls.ID.Currency): event["currency"],
                str(cls.ID.Country): event.get("country") or None,
                str(cls.ID.Event): event.get("ebaseId"),
                str(cls.ID.Title): event["name"],
                str(cls.ID.Impact): impacts.get(event.get("impactClass")),
                str(cls.ID.Actual): actual,
                str(cls.ID.Forecast): forecast,
                str(cls.ID.Previous): previous,
                str(cls.ID.Revision): revision,
                str(cls.ID.ActualValue): cls._value_(actual),
                str(cls.ID.ForecastValue): cls._value_(forecast),
                str(cls.ID.PreviousValue): cls._value_(previous),
                str(cls.ID.RevisionValue): cls._value_(revision),
                str(cls.ID.ActualBetter): better.get(event.get("actualBetterWorse")) if actual else None,
                str(cls.ID.RevisionBetter): better.get(event.get("revisionBetterWorse")) if revision else None
            })
        return rows

    @classmethod
    def _frame_(cls, rows: list) -> pl.DataFrame:
        """
        Builds a typed frame from rows.

        Args:
            rows: The rows from `_rows_` or `_printed_`.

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

    @classmethod
    def page(cls, week: date) -> list:
        """
        Reads the releases of any week, with the figures that are out.

        Args:
            week: The Sunday that starts it.

        Returns:
            One row per release.

        Raises:
            ValueError: The page holds no releases of that week (blocked or changed).
        """
        text = cls._request_(f"{cls._PAGE_}{week.strftime('%b').lower()}{week.day}.{week.year}")
        try:
            # The page holds its days as one array inside a script, after which more script follows
            place = text.index("[", text.index("days:", text.index("calendarComponentStates[1]")))
            events = [event for day in json.JSONDecoder().raw_decode(text, place)[0] for event in day["events"]]
            rows = cls._printed_(events)
            if not any(cls.sunday(row["Timestamp"]) == week for row in rows): raise ValueError("Not a page of that week")
            return rows
        except (AttributeError, KeyError, TypeError, ValueError) as error: raise ValueError(f"Calendar Read: Failed · The page of {week} carries no releases · Blocked or changed · {error}") from error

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
    def _week_(cls, db: DatabaseAPI, rows: list) -> list:
        """
        Reads the releases stored for the weeks of the rows and those stored under the number the source gives one of them.

        Args:
            db: The database.
            rows: The rows.

        Returns:
            The stored releases, ordered by time.
        """
        moments, day = [row["Timestamp"] for row in rows], timedelta(days=8)
        found = db.records(schema=cls.Schema, table=cls.Table, columns=["UID", "Timestamp", "Currency", "Title", "Actual"], order='"Timestamp", "UID"', condition='"Timestamp" BETWEEN :start: AND :stop: OR "UID" = ANY(:numbers:)',
                           parameters={"start": min(moments) - day, "stop": max(moments) + day, "numbers": [row["Number"] for row in rows if "Number" in row]})
        weeks, numbers = {cls.sunday(moment) for moment in moments}, {row.get("Number") for row in rows}
        return [row for row in found if row["UID"] in numbers or cls.sunday(row["Timestamp"]) in weeks]

    @classmethod
    def _named_(cls, stored: list, rows: list, now: datetime) -> list:
        """
        Gives the rows without a UID the one their release is stored under, else a new one.

        A release may move, and others of its name come and go in its week. It is found again by the source's own number, else by its time, else by its order
        among those of its week, currency and title that are left. One that has its figure is never taken for one still to come.

        Args:
            stored: The stored releases of their weeks, ordered by time.
            rows: The rows, which are left as they are.
            now: The moment, naive and in UTC.

        Returns:
            The rows, without `Number`.
        """
        series, uids = lambda row: (cls.sunday(row["Timestamp"]), row["Currency"], row["Title"]), {row["UID"] for row in stored}
        named = [{**row, "UID": row["Number"]} if row.get("Number") in uids else dict(row) for row in rows]
        taken, left = {row.get("UID") for row in named}, defaultdict(list)
        for each in stored:
            if each["UID"] not in taken: left[series(each)].append(each)
        for alike in (lambda row, each: each["Timestamp"] == row["Timestamp"], lambda row, each: each["Actual"] is None or row["Timestamp"] <= now):
            for row in named:
                same = next((each for each in left[series(row)] if alike(row, each)), None) if "UID" not in row else None
                if same is None: continue
                left[series(row)].remove(same)
                row["UID"] = same["UID"]
        for row in named:
            row.pop("Number", None)
            if "UID" in row: continue
            row["UID"] = next(uid for uid in (cls._uid_(*series(row), place) for place in count()) if uid not in uids)
            uids.add(row["UID"])
        return named

    @classmethod
    def _gone_(cls, stored: list, rows: list, named: list) -> list:
        """
        Finds the stored releases that the source no longer lists in the week it was read for.

        Args:
            stored: The stored releases of the week.
            rows: The rows as they were read; only those without a UID are a read of the source.
            named: The rows with the UID they are stored under.

        Returns:
            The UID of each. One that has its figure is only gone when the rows are of a page, which gives figures; a read that lists fewer than half of what is stored tells of none.
        """
        read = [row for row in rows if "UID" not in row]
        if not read: return []
        week = Counter(cls.sunday(row["Timestamp"]) for row in read).most_common(1)[0][0]
        held, listed, page = [row for row in stored if cls.sunday(row["Timestamp"]) == week], {row["UID"] for row in named}, any("Number" in row for row in read)
        if 2 * sum(row["UID"] in listed for row in held) < len(held): return []
        return [row["UID"] for row in held if row["UID"] not in listed and (page or row["Actual"] is None)]

    @staticmethod
    @contextmanager
    def _alone_(db: DatabaseAPI) -> Iterator[None]:
        """
        Lets one process at a time read what is stored and write what follows from it.

        Args:
            db: The database, whose session holds the lock.

        Yields:
            Once the lock is held.
        """
        db.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key="Calendar Store")
        try: yield
        finally: db.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key="Calendar Store")

    @classmethod
    def store(cls, db: DatabaseAPI, rows: list, by: str) -> tuple[int, int]:
        """
        Stores releases and records the changes of their tracked fields. A figure already known stays when a row has none, since the export gives none.

        Args:
            db: The database.
            rows: The release rows: a whole week as the source lists it now, whose releases it no longer lists are removed, or releases that carry a UID of their own.
            by: The name stored as the author of the update.

        Returns:
            The number of releases stored and the number of those new, changed or removed.
        """
        if not rows: return 0, 0
        with cls._alone_(db): return cls._store_(db, rows, by)

    @classmethod
    def _store_(cls, db: DatabaseAPI, rows: list, by: str) -> tuple[int, int]:
        """
        Stores releases, as `store` says, with nobody else writing meanwhile.

        Args:
            db: The database.
            rows: The release rows.
            by: The name stored as the author of the update.
        """
        held = cls._week_(db, rows)
        named = cls._named_(held, rows, utc_now())
        gone = cls._gone_(held, rows, named)
        if gone: db.remove(schema=cls.Schema, table=cls.Table, condition='"UID" = ANY(:uids:)', parameters={"uids": gone})
        rows = cls._completed_(db, named)
        terms, now, kept = cls._terms_(), utc_now(), ("Actual", "ActualValue", "ActualBetter", "Revision", "RevisionValue", "RevisionBetter")
        stored = {row["UID"]: row for row in db.records(schema=cls.Schema, table=cls.Table, columns=["UID", *dict.fromkeys((*terms, *kept))], condition='"UID" = ANY(:uids:)', parameters={"uids": [row["UID"] for row in rows]})}
        known = lambda row: {name: stored[row["UID"]][name] for name in kept if row.get(name) is None} if row["UID"] in stored else {}
        frame = cls._frame_([{**row, **known(row)} for row in rows]).unique(subset=[str(cls.ID.UID)], keep="last")
        changed = [row for row in frame.iter_rows(named=True) if row["UID"] not in stored or any(row[term] != stored[row["UID"]][term] for term in terms)]
        cls.push(db, frame.with_columns(pl.lit(by).alias(str(cls.ID.UpdatedBy)), pl.lit(now).alias(str(cls.ID.UpdatedAt))))
        cls._date_(db, changed, by, now)
        return frame.height, len(changed) + len(gone)

    @classmethod
    def gaps(cls, db: DatabaseAPI, now: datetime) -> list[date]:
        """
        Finds the weeks the calendar lacks: those between its first release and now, the running one left out, in which it has none at all.

        Args:
            db: The database.
            now: The moment, naive and in UTC.

        Returns:
            The Sunday that starts each of them.
        """
        moments = db.executeone(QueryAPI(f"""SELECT DISTINCT DATE_TRUNC('hour', "Timestamp") AS "Hour" FROM "{cls.Schema}"."{cls.Table}" WHERE "Timestamp" < :now:"""), now=now).fetchall(legacy=False)
        weeks = {cls.sunday(moment) for moment in moments["Hour"].to_list()} if moments.height else set()
        if not weeks: return []
        first = min(weeks)
        return [week for week in (first + timedelta(days=7 * place) for place in range((cls.sunday(now) - first).days // 7)) if week not in weeks]

    @classmethod
    def owing(cls, db: DatabaseAPI, now: datetime) -> list[date]:
        """
        Finds the weeks with a release that is out and was forecast but has no figure yet.

        Args:
            db: The database.
            now: The moment, naive and in UTC; a release counts from ten minutes after its time.

        Returns:
            The Sunday that starts each of them.
        """
        rows = db.records(schema=cls.Schema, table=cls.Table, columns=["Timestamp"], condition='"Actual" IS NULL AND "Forecast" IS NOT NULL AND "Timestamp" < :now:', parameters={"now": now - timedelta(minutes=10)})
        return sorted({cls.sunday(row["Timestamp"]) for row in rows})

    @classmethod
    def settle(cls, db: DatabaseAPI, by: str, now: datetime) -> int:
        """
        Fills in the figures of the releases that came out without one and whose page could not be read: each is what the next release of its series calls the previous.

        Some series call another estimate of the same period their previous. Those stay empty: only a series in which at least three of four figures known
        until now were repeated by the release after them is filled. So does a release whose next one may be missing, over a week the calendar lacks, and one
        whose next calls the previous what the release before it had: it may never have come out.

        Args:
            db: The database.
            by: The name stored as the author of the update.
            now: The moment, naive and in UTC; what comes out later has no figure.

        Returns:
            The number of figures filled in.
        """
        with cls._alone_(db): return cls._settle_(db, by, now)

    @classmethod
    def _settle_(cls, db: DatabaseAPI, by: str, now: datetime) -> int:
        """
        Fills in the figures, as `settle` says, with nobody else writing meanwhile.

        Args:
            db: The database.
            by: The name stored as the author of the update.
            now: The moment, naive and in UTC.
        """
        # A series is one `Event`, whose releases follow each other in time
        frame = db.executeone(QueryAPI(f"""WITH "Pairs" AS (
                SELECT "UID", "Event", "Timestamp", "Actual", "Forecast", "Previous", "Revision",
                    LAG("Actual") OVER "Series" AS "Before", LEAD("Timestamp") OVER "Series" AS "Next", LEAD("Previous") OVER "Series" AS "Figure", LEAD("PreviousValue") OVER "Series" AS "Value"
                FROM "{cls.Schema}"."{cls.Table}" WHERE "Event" IS NOT NULL WINDOW "Series" AS (PARTITION BY "Event" ORDER BY "Timestamp", "UID")),
            "Repeating" AS (SELECT "Event" FROM "Pairs" WHERE "Actual" IS NOT NULL AND "Figure" IS NOT NULL GROUP BY "Event" HAVING AVG(CASE WHEN "Actual" = "Figure" THEN 1.0 ELSE 0.0 END) >= 0.75)
            SELECT "Pairs".* FROM "Pairs" JOIN "Repeating" ON "Repeating"."Event" = "Pairs"."Event" WHERE "Actual" IS NULL AND "Figure" <> "Before" AND "Timestamp" < :now: ORDER BY "Timestamp"
        """), now=now).fetchall(legacy=False)
        gaps, moment = cls.gaps(db, max(now, frame["Next"].max())) if frame.height else [], utc_now()
        due = [row for row in frame.iter_rows(named=True) if not any(cls.sunday(row["Timestamp"]) < gap < cls.sunday(row["Next"]) for gap in gaps)]
        for row in due:
            db.executeone(QueryAPI(f"""UPDATE "{cls.Schema}"."{cls.Table}" SET "Actual" = :figure:, "ActualValue" = :value:, "UpdatedAt" = :moment:, "UpdatedBy" = :by: WHERE "UID" = :uid: AND "Actual" IS NULL"""),
                          figure=row["Figure"], value=row["Value"], moment=moment, by=by, uid=row["UID"])
        cls._date_(db, [{**row, "Actual": row["Figure"]} for row in due], by, moment)
        return len(due)

    @classmethod
    def _date_(cls, db: DatabaseAPI, rows: list, by: str, moment: datetime) -> None:
        """
        Records the tracked fields of the releases that changed.

        Args:
            db: The database.
            rows: The releases, as they are now.
            by: The name stored as the author of the update.
            moment: When they changed.
        """
        if rows: db.upsert(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, key=["Calendar", "Timestamp"], data=[
            {"Calendar": row["UID"], "Timestamp": moment, **{term: row[term] for term in cls._terms_()}, "UpdatedAt": moment, "UpdatedBy": by} for row in rows])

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