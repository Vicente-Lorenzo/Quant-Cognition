"""Tests for `CalendarAPI` and its service: reading the weekly export and the page of a week, value decoding, storage with revision history, the UID a release keeps, and the figures and weeks filled later."""
import json
import pytest
from datetime import date, datetime, timedelta, timezone
from threading import Thread

from Library.Database.Dataframe import pl
from Library.Database.Query import QueryAPI
from Library.Indicator.Fundamental.Calendar import CalendarAPI

def release(moment: str, title: str = "CPI y/y", currency: str = "USD", impact: str = "High", forecast: str = "", previous: str = "") -> dict:
    """Builds one release as the export gives it."""
    return {"title": title, "country": currency, "date": moment, "impact": impact, "forecast": forecast, "previous": previous}

def reading(patch, *answers) -> list:
    """Has the export answer with these texts, one each time it is asked, and returns the addresses asked for."""
    asked, left = [], list(answers)
    def request(cls, url, **_):
        """Gives the next answer, or raises it."""
        asked.append(url)
        answer = left.pop(0)
        if isinstance(answer, Exception): raise answer
        return answer
    patch.setattr(CalendarAPI, "_request_", classmethod(request))
    return asked

@pytest.mark.parametrize("text, expected", [
    (None, None),
    ("", None),
    ("Pass", None),
    ("0.3%", 0.3),
    ("-0.4%", -0.4),
    ("2.50%", 2.5),
    ("<0.1%", 0.1),
    ("38.4", 38.4),
    ("-3.1", -3.1),
    ("1,234.5", 1234.5),
    ("215K", 215e3),
    ("18.2K", 18.2e3),
    ("3.0M", 3e6),
    ("-77.6B", -77.6e9),
    ("3.06T", 3.06e12),
    ("3.09|1.0", 3.09)
])
def test_value(text, expected):
    """Calendar values decode to numbers, with K, M, B and T suffixes scaled and non-numbers left empty."""
    assert CalendarAPI._value_(text) == (pytest.approx(expected) if expected is not None else None)

def test_the_week_is_read_from_the_export(monkeypatch):
    """A release keeps its currency, title, impact and values, empty ones as none, and the export says nothing of the actual."""
    asked = reading(monkeypatch, json.dumps([release("2026-12-23T08:30:00-05:00", "GDP m/m", "CAD", "High", "0.2%", "-0.3%"), release("2026-12-25T08:00:00-05:00", "Bank Holiday", "USD", "Holiday")]))
    first, second = CalendarAPI._frame_(CalendarAPI.week()).iter_rows(named=True)
    assert len(asked) == 1 and asked[0].endswith("ff_calendar_thisweek.json")
    assert (first["Timestamp"], first["Currency"], first["Title"], first["Impact"]) == (datetime(2026, 12, 23, 13, 30), "CAD", "GDP m/m", "High")
    assert (first["Forecast"], first["ForecastValue"], first["Previous"], first["PreviousValue"]) == ("0.2%", 0.2, "-0.3%", -0.3)
    assert first["Actual"] is None and first["ActualValue"] is None
    assert (second["Impact"], second["Forecast"], second["Previous"]) == ("Holiday", None, None)

@pytest.mark.parametrize("moment, utc", [
    ("2026-01-13T08:30:00-05:00", datetime(2026, 1, 13, 13, 30)),
    ("2026-07-14T08:30:00-04:00", datetime(2026, 7, 14, 12, 30)),
    ("2026-09-18T12:00:00+01:00", datetime(2026, 9, 18, 11, 0)),
    ("2026-11-05T12:00:00Z", datetime(2026, 11, 5, 12, 0))
])
def test_a_release_is_stored_at_its_utc_instant(moment, utc):
    """A release is stored at its UTC instant, whatever offset the export writes it with."""
    stamp = CalendarAPI._rows_([release(moment)])[0]["Timestamp"]
    assert stamp == utc and stamp.tzinfo is None

@pytest.mark.parametrize("moment, sunday", [
    (datetime(2026, 12, 20, 4, 59), date(2026, 12, 13)),
    (datetime(2026, 12, 20, 5, 0), date(2026, 12, 20)),
    (datetime(2026, 12, 23, 12, 0), date(2026, 12, 20)),
    (datetime(2026, 7, 5, 4, 0), date(2026, 7, 5))
])
def test_a_week_of_the_calendar_starts_on_sunday_in_new_york(moment, sunday):
    """The calendar's week starts at midnight of Sunday in New York, in either daylight-saving regime."""
    assert CalendarAPI.sunday(moment) == sunday

@pytest.mark.parametrize("answer", ["<html>Just a moment</html>", "[]", "{}", '[{"title": "CPI"}]', '[{"title": "CPI", "country": "USD", "date": "2026-12-23T08:30:00", "impact": "High"}]'])
def test_an_export_without_releases_fails_loudly(monkeypatch, answer):
    """What is no list of releases raises, an empty week and a time without its offset too."""
    reading(monkeypatch, answer)
    with pytest.raises(ValueError, match="Calendar Read: Failed"): CalendarAPI.week()

def test_the_offshore_yuan_moves_on_the_releases_of_china():
    """The calendar names one yuan, which both of its markets follow; any other asset is its own."""
    assert (CalendarAPI.currency("CNH"), CalendarAPI.currency("USD"), CalendarAPI.currency("XAU")) == ("CNY", "USD", "XAU")

def probe(previous: str, moment: str = "2031-01-06T08:30:00-05:00", title: str = "History Probe") -> list:
    """Builds the rows of one test release with the given previous value and time."""
    return CalendarAPI._rows_([release(moment, title, "USD", "High", "1.0%", previous)])

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Keeps every test from asking the real source."""
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: pytest.fail("A test asked the real source"))

@pytest.fixture
def calendar():
    """Provides a test database with the calendar tables, cleared of the test releases, all in 2031, before and after the test."""
    from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
    from Library.Indicator.Fundamental.Calendar import CalendarHistoryAPI
    condition = '"Timestamp" >= CAST(\'2031-01-01\' AS TIMESTAMP)'
    with PostgresDatabaseAPI(database="Tests") as db:
        CalendarAPI(db=db, migrate=True, autoload=False)
        CalendarHistoryAPI(db=db, migrate=True, autoload=False)
        db.remove(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition=condition)
        try: yield db
        finally: db.remove(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition=condition)

def uid(title: str = "History Probe", place: int = 0) -> int:
    """Returns the UID a test release of the first week of 2031 gets, the one of its title that is so many after the first."""
    return CalendarAPI._uid_(date(2031, 1, 5), "USD", title, place)

def held(db) -> list:
    """Returns the UID, the time and the figure of the test releases, in the order of time."""
    return CalendarAPI.pull(db).filter(pl.col("Timestamp") >= datetime(2031, 1, 1)).sort("Timestamp", "UID").select("UID", "Timestamp", "Actual").rows()

def export(*moments, title: str = "History Probe") -> list:
    """Builds the rows of the export for the releases of one title at these times of January 2031, `(day, hour, minute)` in UTC."""
    return CalendarAPI._rows_([release(f"2031-01-{day:02d}T{hour:02d}:{minute:02d}:00Z", title) for day, hour, minute in moments])

def test_a_release_keeps_its_uid_when_it_moves_within_its_week(calendar):
    """A release that moves, or whose values change, is the same one; another week, title, currency or a second one of the week is another, and none is a UID the source gave."""
    CalendarAPI.store(calendar, export((7, 13, 30)), "Tester")
    CalendarAPI.store(calendar, CalendarAPI._rows_([release("2031-01-08T10:00:00-05:00", "History Probe", forecast="2.0%")]), "Tester")
    assert held(calendar) == [(uid(), datetime(2031, 1, 8, 15), None)]
    week = [release("2031-01-08T10:00:00-05:00", "History Probe"), release("2031-01-07T10:00:00-05:00", "History Probe"), release("2031-01-08T10:00:00-05:00", "Another Probe"), release("2031-01-08T10:00:00-05:00", "History Probe", "CAD")]
    CalendarAPI.store(calendar, CalendarAPI._rows_(week), "Tester")
    CalendarAPI.store(calendar, export((15, 15, 0)), "Tester")
    rows = held(calendar)
    assert (uid(), datetime(2031, 1, 8, 15), None) in rows and (uid(place=1), datetime(2031, 1, 7, 15), None) in rows
    assert len({row[0] for row in rows}) == 5 and all(2 ** 48 <= row[0] < 2 ** 63 for row in rows)

def out(db, monkeypatch, *moments, now: datetime = datetime(2031, 1, 8)) -> None:
    """Stores the releases of one title at these times as a page gives them, the first with its figure, with the clock at this moment."""
    import Library.Indicator.Fundamental.Calendar as module
    monkeypatch.setattr(module, "utc_now", lambda: now)
    stamps = [datetime(2031, 1, day, hour, minute) for day, hour, minute in moments]
    CalendarAPI.store(db, CalendarAPI._printed_([printed(place, stamp, actual="" if place else "9.0K") for place, stamp in enumerate(stamps)]), "Page")

@pytest.mark.parametrize("before, after, figures", [
    (((7, 13, 15), (9, 13, 15)), ((9, 13, 15),), {(7, 13, 15): "9.0K", (9, 13, 15): None}),
    (((7, 13, 15),), ((7, 13, 14), (7, 13, 15)), {(7, 13, 14): None, (7, 13, 15): "9.0K"}),
    (((7, 13, 15), (9, 13, 15)), ((7, 13, 15), (10, 13, 15)), {(7, 13, 15): "9.0K", (10, 13, 15): None}),
    (((7, 13, 15),), ((10, 13, 15),), {(7, 13, 15): "9.0K", (10, 13, 15): None}),
    (((7, 13, 15),), ((7, 13, 16),), {(7, 13, 16): "9.0K"})
], ids=["one out goes", "one comes before", "one to come moves", "one to come alone", "one out is corrected"])
def test_a_figure_stays_with_its_release_when_others_of_its_name_come_and_go(calendar, monkeypatch, before, after, figures):
    """Among the releases of one title in a week each is found again by its time, else by its order, and one that is out is never taken for one still to come."""
    out(calendar, monkeypatch, *before)
    CalendarAPI.store(calendar, export(*after), "Export")
    assert {moment: figure for _, moment, figure in held(calendar)} == {datetime(2031, 1, day, hour, minute): figure for (day, hour, minute), figure in figures.items()}

def test_a_release_the_source_no_longer_lists_goes(calendar, monkeypatch):
    """One called off leaves the calendar and counts as a change; one that is out leaves it only when a page, which has the figures, lacks it too; other weeks stay."""
    out(calendar, monkeypatch, (7, 13, 15), (9, 13, 15), (10, 13, 15))
    for week in (((15, 13, 15),), ((7, 13, 15), (9, 13, 15), (10, 13, 15))): CalendarAPI.store(calendar, export(*week), "Export")
    assert CalendarAPI.store(calendar, export((7, 13, 15), (9, 13, 15)), "Export") == (2, 1)
    assert CalendarAPI.store(calendar, export((9, 13, 15)), "Export") == (1, 0)
    assert [moment.day for _, moment, _ in held(calendar)] == [7, 9, 15]
    CalendarAPI.store(calendar, CalendarAPI._printed_([printed(8, datetime(2031, 1, 9, 13, 15), actual="")]), "Page")
    assert [moment.day for _, moment, _ in held(calendar)] == [9, 15]

def test_a_read_that_lacks_most_of_its_week_takes_nothing_away(calendar):
    """A read that lists fewer than half of the releases stored for its week is taken for a broken one: what it lists is stored, and nothing goes."""
    CalendarAPI.store(calendar, export((6, 13, 0), (7, 13, 0), (8, 13, 0)), "Export")
    assert CalendarAPI.store(calendar, export((6, 13, 0)), "Export") == (1, 0) and len(held(calendar)) == 3
    assert CalendarAPI.store(calendar, export((6, 13, 0), (7, 13, 0)), "Export") == (2, 1) and len(held(calendar)) == 2

def test_a_figure_stored_by_the_other_side_meanwhile_is_kept(calendar):
    """One side stores at a time, so what the other one has just written is seen, never written over."""
    from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
    CalendarAPI.store(calendar, probe(""), "Export")
    def late() -> None:
        """Stores the export's week from a connection of its own."""
        with PostgresDatabaseAPI(database="Tests") as db: CalendarAPI.store(db, probe("1.2%"), "Export")
    side = Thread(target=late, daemon=True)
    calendar.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key="Calendar Store")
    try:
        side.start()
        side.join(1.0)
        assert side.is_alive()
        calendar.executeone(QueryAPI(f'UPDATE "{CalendarAPI.Schema}"."{CalendarAPI.Table}" SET "Actual" = :figure: WHERE "UID" = :uid:'), figure="1.5%", uid=uid())
    finally: calendar.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key="Calendar Store")
    side.join(20.0)
    row = calendar.records(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid()})[0]
    assert not side.is_alive() and (row["Actual"], row["Previous"]) == ("1.5%", "1.2%")

def test_a_release_is_stored_once_and_each_change_of_its_values_is_dated(calendar):
    """A release is stored once, each change of its values is dated in the history, and one that moves only changes its time."""
    from Library.Indicator.Fundamental.Calendar import CalendarHistoryAPI
    assert CalendarAPI.store(calendar, probe(""), "Tester") == (1, 1)
    assert CalendarAPI.store(calendar, probe(""), "Tester") == (1, 0)
    assert CalendarAPI.store(calendar, probe("1.2%", "2031-01-07T10:00:00-05:00"), "Tester") == (1, 1)
    history = calendar.records(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, condition='"Calendar" = :uid:', parameters={"uid": uid()}, order='"Timestamp"')
    assert [row["Previous"] for row in history] == [None, "1.2%"]
    found = CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1))
    assert found.select("Timestamp", "Currency", "Impact", "Title").rows() == [(datetime(2031, 1, 7, 15), "USD", "High", "History Probe")]

def test_a_release_takes_the_series_and_the_country_of_the_ones_before_it(calendar):
    """What the export leaves out and an earlier release of that currency and title has is filled in, the latest one's; what is known stays."""
    earlier = {**probe("", "2031-01-06T08:30:00-05:00")[0], "UID": 1, "Event": 77, "Country": "US"}
    CalendarAPI.store(calendar, [earlier], "Tester")
    CalendarAPI.store(calendar, probe("", "2031-02-05T08:30:00-05:00") + probe("", "2031-02-06T08:30:00-05:00", "Another Probe"), "Tester")
    found = CalendarAPI.pull(calendar).filter(pl.col("Timestamp") >= datetime(2031, 2, 1))
    assert found.select("Title", "Event", "Country").rows() == [("History Probe", 77, "US"), ("Another Probe", None, None)]
    assert "Event" not in probe("")[0]

def test_the_releases_of_a_span_come_in_order_with_both_ends(calendar):
    """The span holds both its ends, in the order of time."""
    moments = [datetime(2031, 1, 6, 13, 30) + timedelta(days=7 * each) for each in range(4)]
    for moment in reversed(moments): CalendarAPI.store(calendar, probe("", f"{moment.isoformat()}Z"), "Tester")
    assert CalendarAPI.releases(calendar, moments[1], moments[2])["Timestamp"].to_list() == moments[1:3]

def series(event: int, figures: list, previous: list, weeks: list = None) -> list:
    """Builds a weekly series of the calendar's early 2031 as an older source stored it, each release with its figure and what it calls the previous one."""
    weeks = list(range(len(figures))) if weeks is None else weeks
    moments = [datetime(2031, 1, 6, 13, 30) + timedelta(days=7 * week) for week in weeks]
    return [{"UID": event * 1000 + week, "Event": event, "Currency": "USD", "Country": "US", "Title": f"Series {event}", "Impact": "High", "Timestamp": moment, "Actual": figure,
             "ActualValue": CalendarAPI._value_(figure), "Previous": before, "PreviousValue": CalendarAPI._value_(before)} for week, moment, figure, before in zip(weeks, moments, figures, previous)]

def figures(db, event: int) -> list:
    """Returns the figures a series holds, in the order of time."""
    return [(row["Actual"], row["ActualValue"]) for row in db.records(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition='"Event" = :event:', parameters={"event": event}, order='"Timestamp"')]

def test_a_missing_figure_is_taken_from_the_next_release(calendar):
    """A release without its figure gets what the next one of its series calls the previous, dated in the history, and only once."""
    from Library.Indicator.Fundamental.Calendar import CalendarHistoryAPI
    CalendarAPI.store(calendar, series(901, ["1.0%", "1.1%", "1.2%", None, None], [None, "1.0%", "1.1%", "1.2%", "1.4%"]), "Tester")
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 3, 1)) == 1
    assert figures(calendar, 901)[2:] == [("1.2%", 1.2), ("1.4%", 1.4), (None, None)]
    history = calendar.records(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, condition='"Calendar" = :uid:', parameters={"uid": 901003}, order='"Timestamp"')
    assert [(row["Actual"], row["Previous"], row["UpdatedBy"]) for row in history] == [(None, "1.2%", "Tester"), ("1.4%", "1.2%", "Backfill")]
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 3, 1)) == 0

def test_a_figure_that_cannot_be_known_stays_empty(calendar):
    """Nothing is taken for a series that calls another estimate its previous, for a new one, for a release to come, or over a week the calendar lacks."""
    CalendarAPI.store(calendar, series(902, ["1.0%", "1.1%", "1.2%", None, None], [None, "3.0%", "3.1%", "3.2%", "3.4%"]), "Tester")
    CalendarAPI.store(calendar, series(903, [None, None], [None, "1.0%"]), "Tester")
    CalendarAPI.store(calendar, series(904, ["5.0%", "5.1%", None, None], [None, "5.0%", "5.1%", "5.7%"], [0, 1, 2, 8]), "Tester")
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 4, 1)) == 0
    assert figures(calendar, 902)[3] == figures(calendar, 903)[0] == figures(calendar, 904)[2] == (None, None)
    CalendarAPI.store(calendar, series(905, ["7.0%", "7.1%", None, None], [None, "7.0%", "7.1%", "7.2%"]), "Tester")
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 1, 20)) == 0
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 1, 21)) == 1

def test_a_release_that_may_never_have_happened_gets_no_figure(calendar):
    """When the next release calls the previous what the one before had already said, nothing tells whether this one came out unchanged or never did."""
    CalendarAPI.store(calendar, series(916, ["3.6%", "3.7%", None, None], [None, "3.6%", "3.7%", "3.7%"]), "Tester")
    CalendarAPI.store(calendar, series(917, ["1", "2", None, None, None], [None, "1", "2", "2", "2"]), "Tester")
    assert CalendarAPI.settle(calendar, "Backfill", datetime(2031, 4, 1)) == 0
    assert figures(calendar, 916)[2] == figures(calendar, 917)[2] == figures(calendar, 917)[3] == (None, None)

def test_the_export_never_empties_a_figure(calendar):
    """The export has no figures, so storing its week again keeps those known by now and records no change."""
    rows = probe("1.2%")
    CalendarAPI.store(calendar, [{**rows[0], "Actual": "1.5%", "ActualValue": 1.5}], "Tester")
    assert CalendarAPI.store(calendar, rows, "Tester") == (1, 0)
    assert calendar.records(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid()})[0]["ActualValue"] == 1.5

def test_the_weeks_without_a_release_are_named(calendar):
    """The gaps are the whole weeks between the first release and now in which nothing came out, never the one that still runs."""
    CalendarAPI.store(calendar, series(906, ["1", "2", "3"], [None, "1", "2"], [0, 1, 4]), "Tester")
    held = lambda now: [gap for gap in CalendarAPI.gaps(calendar, now) if gap.year == 2031]
    assert held(datetime(2031, 2, 6)) == [date(2031, 1, 19), date(2031, 1, 26)]
    assert held(datetime(2031, 2, 20)) == [date(2031, 1, 19), date(2031, 1, 26), date(2031, 2, 9)]

def page(*events: dict) -> str:
    """Builds a page of the calendar around its releases."""
    days = [{"date": "Mon", "events": [event]} for event in events]
    return f"<html><script>window.calendarComponentStates = {{}};window.calendarComponentStates[1] = {{\n days: {json.dumps(days)},\n time: 1 }};</script></html>"

def printed(uid: int, moment: datetime, **fields) -> dict:
    """Builds one release as a page gives it."""
    return {"id": uid, "ebaseId": 77, "name": "History Probe", "dateline": int(moment.replace(tzinfo=timezone.utc).timestamp()), "country": "US", "currency": "USD", "impactClass": "icon--ff-impact-red",
            "actual": "1.5%", "forecast": "1.0%", "previous": "1.2%", "revision": "1.3%", "actualBetterWorse": 1, "revisionBetterWorse": 2, **fields}

def test_a_page_gives_a_week_its_figures(calendar, monkeypatch):
    """A page holds a week with everything, the figures too, and is stored once whether the calendar lacked that week or had it from the export."""
    moment, week = datetime(2031, 1, 6, 13, 30), date(2031, 1, 5)
    CalendarAPI.store(calendar, probe("1.2%"), "Tester")
    text = page(printed(5, moment), printed(6, moment + timedelta(days=1), name="Holiday Probe [x]", impactClass="icon--ff-impact-gra", actual="", forecast="", previous="", revision=""))
    asked = reading(monkeypatch, text, text)
    assert CalendarAPI.store(calendar, CalendarAPI.page(week), "Page") == (2, 2) and asked == ["https://www.forexfactory.com/calendar?week=jan5.2031"]
    found = CalendarAPI.pull(calendar).filter(pl.col("Timestamp") >= datetime(2031, 1, 1))
    assert found.select("UID", "Event", "Title", "Impact", "Actual", "ActualValue", "Revision", "ActualBetter", "RevisionBetter").rows() == [
        (uid(), 77, "History Probe", "High", "1.5%", 1.5, "1.3%", 1, -1), (uid("Holiday Probe [x]"), 77, "Holiday Probe [x]", "Holiday", None, None, None, None, None)]
    assert CalendarAPI.store(calendar, CalendarAPI.page(week), "Page") == (2, 0)

def test_a_week_is_stored_once_whichever_way_it_is_read_first(calendar, monkeypatch):
    """A page read before the export, and one of a week an older source stored under its own numbers, both keep one row per release."""
    moment = datetime(2031, 1, 6, 13, 30)
    CalendarAPI.store(calendar, [{**series(913, ["1.5%"], [None])[0], "UID": 9, "Title": "Old Probe"}], "Tester")
    reading(monkeypatch, page(printed(5, moment), printed(9, moment, name="Old Probe", ebaseId=913)))
    CalendarAPI.store(calendar, CalendarAPI.page(date(2031, 1, 5)), "Page")
    CalendarAPI.store(calendar, probe("1.2%"), "Export")
    found = CalendarAPI.pull(calendar).filter(pl.col("Timestamp") >= datetime(2031, 1, 1)).sort("UID")
    assert found.select("UID", "Title", "Actual").rows() == [(9, "Old Probe", "1.5%"), (uid(), "History Probe", "1.5%")]

@pytest.mark.parametrize("text", ["<html>Just a moment...</html>", "calendarComponentStates[1] = {days: []}", "calendarComponentStates[1] = {days: [{", None])
def test_a_page_without_the_releases_of_its_week_fails_loudly(monkeypatch, text):
    """A page that is no calendar, or that of another week, is refused, never taken for an empty week."""
    reading(monkeypatch, page(printed(5, datetime(2031, 1, 13, 13, 30))) if text is None else text)
    with pytest.raises(ValueError, match="Calendar Read: Failed · The page of 2031-01-05"): CalendarAPI.page(date(2031, 1, 5))

def test_a_source_that_refuses_is_asked_once(monkeypatch):
    """A refusal is never answered with another request at once, unlike a connection that broke."""
    import urllib.request
    from urllib.error import HTTPError, URLError
    asked = []
    def broken(error):
        """Has every request fail with an error."""
        def request(request, timeout):
            """Notes the client's name and fails."""
            asked.append(request.get_header("User-agent"))
            raise error
        monkeypatch.setattr(urllib.request, "urlopen", request)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    broken(HTTPError("", 403, "Forbidden", None, None))
    with pytest.raises(HTTPError): CalendarAPI._request_("https://nowhere")
    assert asked == ["Calendar/1.0"]
    broken(URLError("Down"))
    with pytest.raises(URLError): CalendarAPI._request_("https://nowhere")
    assert len(asked) == 4

def test_the_weeks_that_owe_a_figure_are_named(calendar):
    """A week owes one when a release that was forecast is out for ten minutes without it; what nobody forecast, such as a speech, owes nothing."""
    rows = series(909, [None, "2", None, None], ["1", "1", "2", "3"], [0, 1, 2, 3])
    for row in rows[:3]: row["Forecast"] = "2"
    CalendarAPI.store(calendar, rows, "Tester")
    held = lambda now: [week for week in CalendarAPI.owing(calendar, now) if week.year == 2031]
    assert held(datetime(2031, 1, 20, 13, 35)) == [date(2031, 1, 5)] and held(datetime(2031, 2, 20)) == [date(2031, 1, 5), date(2031, 1, 19)]

def serving(patch, service, rounds: int) -> tuple:
    """Runs a side of the service until it waited so many times, and returns how long each time and what it logged."""
    waits, notes = [], []
    def stopped(timeout=None):
        """Ends the side after its last round, without waiting."""
        waits.append(timeout)
        return len(waits) >= rounds
    patch.setattr(service, "stopped", stopped)
    patch.setattr(service, "ready", lambda detail="": notes.append("Ready"))
    for level in ("info", "warning"): patch.setattr(service._log_, level, lambda message, level=level: notes.append((level, message())))
    service.work()
    return waits, notes

def test_the_live_side_reads_the_week_again_and_again_and_logs_what_changed(calendar, monkeypatch):
    """It stores the week, waits a quarter of an hour, and speaks only of what changed."""
    from Script.Data.Calendar import WeekServiceAPI
    first, second = (json.dumps([release("2031-01-06T08:30:00-05:00", previous=each)]) for each in ("", "1.2%"))
    reading(monkeypatch, first, first, second)
    waits, notes = serving(monkeypatch, WeekServiceAPI(database="Tests", vault="Tests"), 3)
    assert waits == [900.0] * 3
    assert [each for each in notes if each[0] == "info"] == [("info", "Calendar Refresh: Updated · 1 Changed Of 1 Releases")] * 2 and notes[1] == "Ready"
    assert CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1)).height == 1

def test_a_refused_request_never_ends_the_live_side_which_asks_again_sooner(calendar, monkeypatch):
    """A failure, the first read's too, is a warning, the export is asked again within minutes, and the side is ready once it stored a week."""
    from Script.Data.Calendar import WeekServiceAPI
    reading(monkeypatch, OSError("Refused"), "<html></html>", json.dumps([release("2031-01-06T08:30:00-05:00")]))
    waits, notes = serving(monkeypatch, WeekServiceAPI(database="Tests", vault="Tests"), 3)
    assert waits == [300.0, 300.0, 900.0]
    assert [each[0] for each in notes if each != "Ready"] == ["warning", "warning", "info"] and notes.index("Ready") == 3

@pytest.fixture
def past(calendar, monkeypatch):
    """Provides a history side that sees only the test releases, and a clock that gives it these moments."""
    import Script.Data.Calendar as module
    for name in ("gaps", "owing"):
        monkeypatch.setattr(CalendarAPI, name, classmethod(lambda cls, db, now, real=getattr(CalendarAPI, name).__func__: [week for week in real(cls, db, now) if week.year == 2031]))
    def of(*moments):
        """Builds the side."""
        clock = iter(moments)
        monkeypatch.setattr(module, "utc_now", lambda: next(clock))
        return module.PastServiceAPI(database="Tests", vault="Tests")
    return of

def test_the_history_side_downloads_what_is_missing(calendar, monkeypatch, past):
    """It asks for the weeks without a release and for those that owe a figure, oldest first with a pause between, and an old one only once however little its page gave."""
    rows = series(910, ["1", None, "3", None], [None, "1", "2", None], [0, 1, 3, 4]) + series(915, [None], [None], [5])
    rows[1]["Forecast"] = "2"
    CalendarAPI.store(calendar, rows, "Tester")
    asked = reading(monkeypatch, page(printed(910001, datetime(2031, 1, 13, 13, 30), ebaseId=910, actual="")), page(printed(7, datetime(2031, 1, 21, 13, 30), ebaseId=911)))
    waits, notes = serving(monkeypatch, past(datetime(2031, 2, 5), datetime(2031, 2, 6)), 3)
    assert [each.rsplit("=")[-1] for each in asked] == ["jan12.2031", "jan19.2031"] and waits == [5.0, 3600.0, 3600.0]
    assert ("info", "Calendar History: Downloaded · Week 2031-01-19 · 1 Changed Of 1 Releases") in notes and CalendarAPI.gaps(calendar, datetime(2031, 2, 5)) == []

def test_the_history_side_reads_the_coming_week_ahead(calendar, monkeypatch, past):
    """The next week is there before it starts, and the running one when the live side has not stored it, each asked for only while it has nothing."""
    CalendarAPI.store(calendar, series(914, ["1"], [None]), "Tester")
    asked = reading(monkeypatch, page(printed(1, datetime(2031, 1, 14, 13, 30), actual="", forecast="")), page(printed(2, datetime(2031, 1, 21, 13, 30), actual="", forecast="")))
    serving(monkeypatch, past(datetime(2031, 1, 12, 23), datetime(2031, 1, 13)), 3)
    assert [each.rsplit("=")[-1] for each in asked] == ["jan12.2031", "jan19.2031"]

def test_a_refused_page_leaves_the_rest_of_the_round_and_tells_the_gap_once(calendar, monkeypatch, past):
    """The figures are then taken from the next releases, the missing weeks are named once, and the source is asked again only at the next round."""
    CalendarAPI.store(calendar, series(907, ["1", "2", None, None], [None, "1", "2", "5"], [0, 1, 2, 3]) + series(908, ["1", None, None], [None, None, None], [5, 6, 7]), "Tester")
    asked = reading(monkeypatch, OSError("HTTP Error 403: Forbidden"), "<html>Just a moment...</html>")
    waits, notes = serving(monkeypatch, past(datetime(2031, 2, 12), datetime(2031, 2, 13)), 2)
    assert len(asked) == 2 and waits == [3600.0, 3600.0] and figures(calendar, 907)[2] == ("5", 5.0)
    assert [note for note in notes if note != "Ready"][:3] == [("warning", "Calendar History: Not Downloaded · HTTP Error 403: Forbidden"),
        ("info", "Calendar History: Filled · 1 Actual Values From The Next Release"), ("warning", "Calendar History: Missing · 1 Weeks · 2031-02-02")]
    assert len(notes) == 6 and notes[4][1].startswith("Calendar History: Not Downloaded")

def test_a_week_whose_page_fails_waits_behind_the_others(calendar, monkeypatch, past):
    """A page that cannot be read ends its round, and in the next one every other week goes before it."""
    CalendarAPI.store(calendar, series(918, ["1"], [None], [0]) + series(919, ["1"], [None], [4]), "Tester")
    good = [page(printed(20 + place, datetime(2031, 1, 1, 13, 30) + timedelta(days=day - 1), ebaseId=77 + place)) for place, day in enumerate((21, 28, 41))]
    asked = reading(monkeypatch, "<html></html>", *good, "<html></html>")
    serving(monkeypatch, past(datetime(2031, 2, 5), datetime(2031, 2, 6)), 5)
    assert [each.rsplit("=")[-1] for each in asked] == ["jan12.2031", "jan19.2031", "jan26.2031", "feb9.2031", "jan12.2031"]

def test_a_failure_of_the_database_is_tried_again_sooner(calendar, monkeypatch, past):
    """Whatever else goes wrong is a warning, and the round comes again within minutes."""
    def broken(cls, db, by, now):
        """Fails as a database that went away."""
        raise ConnectionError("Down")
    CalendarAPI.store(calendar, series(912, ["1", None], [None, None]), "Tester")
    asked = reading(monkeypatch)
    monkeypatch.setattr(CalendarAPI, "settle", classmethod(broken))
    waits, notes = serving(monkeypatch, past(datetime(2031, 1, 8)), 1)
    assert asked == [] and waits == [300.0] and notes == [("warning", "Calendar History: Failed · Down")]

def test_the_two_sides_run_apart(monkeypatch):
    """The service keeps one process for each side, so neither waits for the other."""
    from Script.Data.Calendar import CalendarServiceAPI
    service = CalendarServiceAPI(database="Tests", vault="Tests")
    assert service.tracked() == {"Live": "Live", "History": "History"}