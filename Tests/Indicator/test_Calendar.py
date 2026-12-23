"""Tests for `CalendarAPI` and its service: reading the weekly export and a saved page, value decoding, storage with revision history, the UID a release keeps, and the figures and weeks filled later."""
import json
import pytest
from datetime import date, datetime, timedelta, timezone

from Library.Database.Dataframe import pl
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

def test_a_release_keeps_its_uid_when_it_moves_within_its_week():
    """A release that moves, or whose values change, is the same one; another week, title, currency or a second one of the week is another, and none is a UID the source gave."""
    held = CalendarAPI._rows_([release("2026-12-23T08:30:00-05:00")])[0]["UID"]
    assert CalendarAPI._rows_([release("2026-12-24T10:00:00-05:00", forecast="2.0%")])[0]["UID"] == held
    others = [CalendarAPI._rows_([each])[0]["UID"] for each in (release("2026-12-30T08:30:00-05:00"), release("2026-12-23T08:30:00-05:00", "CPI m/m"), release("2026-12-23T08:30:00-05:00", currency="CAD"))]
    pair = [row["UID"] for row in CalendarAPI._rows_([release("2026-12-24T08:30:00-05:00"), release("2026-12-23T08:30:00-05:00")])]
    assert pair[0] == held and len({held, *others, pair[1]}) == 5
    assert all(2 ** 48 <= uid < 2 ** 63 for uid in (held, *others, *pair))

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

def test_a_release_is_stored_once_and_each_change_of_its_values_is_dated(calendar):
    """A release is stored once, each change of its values is dated in the history, and one that moves only changes its time."""
    from Library.Indicator.Fundamental.Calendar import CalendarHistoryAPI
    assert CalendarAPI.store(calendar, probe(""), "Tester") == (1, 1)
    assert CalendarAPI.store(calendar, probe(""), "Tester") == (1, 0)
    assert CalendarAPI.store(calendar, probe("1.2%", "2031-01-07T10:00:00-05:00"), "Tester") == (1, 1)
    history = calendar.records(schema=CalendarHistoryAPI.Schema, table=CalendarHistoryAPI.Table, condition='"Calendar" = :uid:', parameters={"uid": probe("")[0]["UID"]}, order='"Timestamp"')
    assert [row["Previous"] for row in history] == [None, "1.2%"]
    held = CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1))
    assert held.select("Timestamp", "Currency", "Impact", "Title").rows() == [(datetime(2031, 1, 7, 15), "USD", "High", "History Probe")]

def test_a_release_takes_the_series_and_the_country_of_the_ones_before_it(calendar):
    """What the export leaves out and an earlier release of that currency and title has is filled in, the latest one's; what is known stays."""
    earlier = {**probe("", "2031-01-06T08:30:00-05:00")[0], "UID": 1, "Event": 77, "Country": "US"}
    CalendarAPI.store(calendar, [earlier], "Tester")
    CalendarAPI.store(calendar, probe("", "2031-02-05T08:30:00-05:00") + probe("", "2031-02-06T08:30:00-05:00", "Another Probe"), "Tester")
    held = CalendarAPI.pull(calendar).filter(pl.col("Timestamp") >= datetime(2031, 2, 1))
    assert held.select("Title", "Event", "Country").rows() == [("History Probe", 77, "US"), ("Another Probe", None, None)]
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

def test_the_export_never_empties_a_figure(calendar):
    """The export has no figures, so storing its week again keeps those known by now and records no change."""
    rows = probe("1.2%")
    CalendarAPI.store(calendar, [{**rows[0], "Actual": "1.5%", "ActualValue": 1.5}], "Tester")
    assert CalendarAPI.store(calendar, rows, "Tester") == (1, 0)
    assert calendar.records(schema=CalendarAPI.Schema, table=CalendarAPI.Table, condition='"UID" = :uid:', parameters={"uid": rows[0]["UID"]})[0]["ActualValue"] == 1.5

def test_the_weeks_without_a_release_are_named(calendar):
    """The gaps are the whole weeks between the first release and now in which nothing came out, never the one that still runs."""
    CalendarAPI.store(calendar, series(906, ["1", "2", "3"], [None, "1", "2"], [0, 1, 4]), "Tester")
    held = lambda now: [gap for gap in CalendarAPI.gaps(calendar, now) if gap.year == 2031]
    assert held(datetime(2031, 2, 6)) == [date(2031, 1, 19), date(2031, 1, 26)]
    assert held(datetime(2031, 2, 20)) == [date(2031, 1, 19), date(2031, 1, 26), date(2031, 2, 9)]

def page(*events: dict) -> str:
    """Builds a saved page of the calendar around its releases."""
    days = [{"date": "Mon", "events": [event]} for event in events]
    return f"<html><script>window.calendarComponentStates = {{}};window.calendarComponentStates[1] = {{\n days: {json.dumps(days)},\n time: 1 }};</script></html>"

def printed(uid: int, moment: datetime, **fields) -> dict:
    """Builds one release as a page gives it."""
    return {"id": uid, "ebaseId": 77, "name": "History Probe", "dateline": int(moment.replace(tzinfo=timezone.utc).timestamp()), "country": "US", "currency": "USD", "impactClass": "icon--ff-impact-red",
            "actual": "1.5%", "forecast": "1.0%", "previous": "1.2%", "revision": "1.3%", "actualBetterWorse": 1, "revisionBetterWorse": 2, **fields}

def test_a_saved_page_fills_a_week_with_its_figures(calendar):
    """A page a person saved holds a week with everything, the figures too, whether the calendar lacked that week or had it from the export."""
    moment = datetime(2031, 1, 6, 13, 30)
    CalendarAPI.store(calendar, probe("1.2%"), "Tester")
    text = page(printed(5, moment), printed(6, moment + timedelta(days=1), name="Holiday Probe [x]", impactClass="icon--ff-impact-gra", actual="", forecast="", previous="", revision=""))
    assert CalendarAPI.store(calendar, CalendarAPI.page(text), "Page") == (2, 2)
    held = CalendarAPI.pull(calendar).filter(pl.col("Timestamp") >= datetime(2031, 1, 1))
    assert held.select("UID", "Event", "Title", "Impact", "Actual", "ActualValue", "Revision", "ActualBetter", "RevisionBetter").rows() == [
        (probe("")[0]["UID"], 77, "History Probe", "High", "1.5%", 1.5, "1.3%", 1, -1), (6, 77, "Holiday Probe [x]", "Holiday", None, None, None, None, None)]
    assert CalendarAPI.store(calendar, CalendarAPI.page(text), "Page") == (2, 0)

@pytest.mark.parametrize("text", ["<html>Just a moment...</html>", "calendarComponentStates[1] = {days: []}", "calendarComponentStates[1] = {days: [{"])
def test_a_page_without_releases_fails_loudly(text):
    """A page that is no calendar is refused, never taken for an empty week."""
    with pytest.raises(ValueError, match="Calendar Page: Failed"): CalendarAPI.page(text)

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

def test_the_history_side_fills_what_is_missing_and_names_the_gaps_once(calendar, monkeypatch):
    """It never asks the source for anything, says what it filled and which weeks are missing, speaks again only when that changes, and outlives a failure."""
    import Script.Data.Calendar as module
    asked = reading(monkeypatch)
    CalendarAPI.store(calendar, series(907, ["1", "2", None, None], [None, "1", "2", "5"], [0, 1, 2, 3]) + series(908, ["1"], [None], [5]), "Tester")
    clock = iter([datetime(2031, 2, 12), datetime(2031, 2, 13), OSError("Down"), datetime(2031, 2, 20)])
    def now():
        """Returns the next moment, or raises it."""
        moment = next(clock)
        if isinstance(moment, Exception): raise moment
        return moment
    monkeypatch.setattr(module, "utc_now", now)
    monkeypatch.setattr(CalendarAPI, "gaps", classmethod(lambda cls, db, now, real=CalendarAPI.gaps.__func__: [gap for gap in real(cls, db, now) if gap.year == 2031]))
    waits, notes = serving(monkeypatch, module.PastServiceAPI(database="Tests", vault="Tests"), 4)
    assert waits == [3600.0, 3600.0, 300.0, 3600.0] and asked == [] and figures(calendar, 907)[2] == ("5", 5.0)
    assert [note for note in notes if note != "Ready"] == [
        ("info", "Calendar History: Filled · 1 Actual Values"),
        ("warning", "Calendar History: Missing · 1 Weeks · 2031-02-02 · Load Their Saved Pages With --pages"),
        ("warning", "Calendar History: Failed · Down")]

@pytest.mark.parametrize("encoding", ["utf-8", "windows-1252"])
def test_saved_pages_are_loaded_all_or_none(calendar, monkeypatch, tmp_path, encoding):
    """The weeks of the files are stored, whichever encoding they were saved in; one file that is missing or no page stores none of them."""
    from Script.Data.Calendar import PastServiceAPI
    good, bad = tmp_path / "dec6.html", tmp_path / "dec13.html"
    good.write_text(page(printed(5, datetime(2031, 1, 6, 13, 30), name="Cr\u00e9dit Probe")).replace("\\u00e9", "\u00e9"), encoding=encoding)
    bad.write_text("<html>Just a moment...</html>", encoding="utf-8")
    service, notes = PastServiceAPI(database="Tests", vault="Tests"), []
    for level in ("info", "failure"): monkeypatch.setattr(service._log_, level, lambda message, level=level: notes.append((level, message())))
    assert not service.load([str(good), str(bad)]) and not service.load([str(good), str(tmp_path / "none.html")])
    assert [level for level, _ in notes] == ["failure"] * 2 and CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1)).is_empty()
    assert service.load([str(good)]) and notes[2] == ("info", "Calendar Page: Stored (dec6.html) · Week 2031-01-05 · 1 Changed Of 1 Releases")
    assert CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1))["Title"].to_list() == ["Cr\u00e9dit Probe"]

def test_the_two_sides_run_apart(monkeypatch):
    """The service keeps one process for each side, so neither waits for the other."""
    from Script.Data.Calendar import CalendarServiceAPI
    service = CalendarServiceAPI(database="Tests", vault="Tests")
    assert service.tracked() == {"Live": "Live", "History": "History"}