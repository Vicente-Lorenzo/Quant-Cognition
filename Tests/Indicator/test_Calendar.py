"""Tests for `CalendarAPI` and its service: reading the weekly export, value decoding, storage with revision history, and the UID a release keeps."""
import json
import pytest
from datetime import date, datetime, timedelta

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

def serving(patch, *answers) -> tuple:
    """Runs the service on the test database until its answers are spent, and returns how long it waited after each and what it logged."""
    from Script.Data.Calendar import CalendarServiceAPI
    service, waits, notes = CalendarServiceAPI(database="Tests", vault="Tests"), [], []
    reading(patch, *answers)
    def stopped(timeout=None):
        """Ends the service after its last answer, without waiting."""
        waits.append(timeout)
        return len(waits) >= len(answers)
    patch.setattr(service, "stopped", stopped)
    patch.setattr(service, "ready", lambda detail="": notes.append("Ready"))
    for level in ("info", "warning"): patch.setattr(service._log_, level, lambda message, level=level: notes.append((level, message())))
    service.work()
    return waits, notes

def test_the_service_reads_the_week_once_an_hour_and_logs_what_changed(calendar, monkeypatch):
    """The service stores the week, waits an hour, and speaks only of what changed."""
    first, second = (json.dumps([release("2031-01-06T08:30:00-05:00", previous=each)]) for each in ("", "1.2%"))
    waits, notes = serving(monkeypatch, first, first, second)
    assert waits == [3600.0] * 3
    assert [each for each in notes if each[0] == "info"] == [("info", "Calendar Refresh: Updated · 1 Changed Of 1 Releases")] * 2 and notes[1] == "Ready"
    assert CalendarAPI.releases(calendar, datetime(2031, 1, 1), datetime(2031, 2, 1)).height == 1

def test_a_refused_request_never_ends_the_service_which_asks_again_sooner(calendar, monkeypatch):
    """A failure, the first read's too, is a warning, the export is asked again within minutes, and the service is ready once it stored a week."""
    answer = json.dumps([release("2031-01-06T08:30:00-05:00")])
    waits, notes = serving(monkeypatch, OSError("Refused"), "<html></html>", answer)
    assert waits == [300.0, 300.0, 3600.0]
    assert [each[0] for each in notes if each != "Ready"] == ["warning", "warning", "info"] and notes.index("Ready") == 3