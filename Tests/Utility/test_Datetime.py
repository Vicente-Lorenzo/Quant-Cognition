"""Tests for `Library.Utility.Datetime`: parsing, epoch conversion, time-zone conversion across daylight saving, zone names and week arithmetic."""
import pytest

from datetime import date, datetime, timedelta, timezone

from Library.Utility.Datetime import EPOCH, MICROSECOND, MILLISECOND, Weekday, datetime_to_epoch, epoch_to_datetime, local_to_utc, parse_datetime, saturday_shift_datetime, utc_to_local, week_start, weekday_shift_datetime, zones

def test_parse_datetime_formats():
    """ISO, day-first and slash dates parse to the same midnight, and date or datetime inputs pass through."""
    assert parse_datetime("2023-01-01") == datetime(2023, 1, 1)
    assert parse_datetime("01-01-2023") == datetime(2023, 1, 1)
    assert parse_datetime("2023/01/01") == datetime(2023, 1, 1)
    assert parse_datetime(date(2023, 1, 1)) == datetime(2023, 1, 1)
    assert parse_datetime(datetime(2023, 1, 1, 12)) == datetime(2023, 1, 1, 12)

def test_parse_datetime_end_of_day():
    """`end_of_day` moves a bare date to its last microsecond, for strings and dates alike."""
    end = parse_datetime("2023-01-01", end_of_day=True)
    assert (end.hour, end.minute, end.second, end.microsecond) == (23, 59, 59, 999999)
    assert parse_datetime(date(2023, 1, 1), end_of_day=True) == end

def test_parse_datetime_end_of_day_keeps_a_given_time():
    """`end_of_day` leaves a string that carries its own time, fractional seconds included, unchanged."""
    assert parse_datetime("2026-10-09 19:00:29", end_of_day=True) == datetime(2026, 10, 9, 19, 0, 29)
    assert parse_datetime("2023-12-29T19:00:00.250000", end_of_day=True) == datetime(2023, 12, 29, 19, 0, 0, 250000)

def test_epoch_to_datetime_inverts_datetime_to_epoch():
    """Epoch 0 is 1970-01-01, and a microsecond round trip returns the exact datetime."""
    assert epoch_to_datetime(0) == datetime(1970, 1, 1)
    dt = datetime(2023, 6, 15, 9, 30, 0, 123456)
    assert epoch_to_datetime(datetime_to_epoch(dt, unit=MICROSECOND), unit=MICROSECOND) == dt

def test_datetime_constants():
    """The epoch and unit constants hold their expected values."""
    assert EPOCH == datetime(1970, 1, 1)
    assert MILLISECOND == timedelta(milliseconds=1)
    assert MICROSECOND == timedelta(microseconds=1)

def test_zone_conversions_follow_each_zones_daylight_saving():
    """Conversions use the offset in force on the date: New York is UTC-4 in July and UTC-5 in January."""
    assert local_to_utc(datetime(2026, 7, 1, 9), "America/New_York") == datetime(2026, 7, 1, 13)
    assert local_to_utc(datetime(2026, 1, 15, 9), "America/New_York") == datetime(2026, 1, 15, 14)
    assert utc_to_local(datetime(2026, 7, 1, 13), "America/New_York") == datetime(2026, 7, 1, 9)
    # London summer time crosses midnight into the next day
    assert utc_to_local(datetime(2026, 7, 1, 23, 30), "Europe/London") == datetime(2026, 7, 2, 0, 30)

def test_an_empty_zone_means_the_system_zone():
    """An empty string, None and an omitted zone all convert with the system zone."""
    moment = datetime(2026, 7, 1, 4)
    assert local_to_utc(moment, "") == local_to_utc(moment, None) == local_to_utc(moment)
    assert utc_to_local(moment, "") == utc_to_local(moment)

def test_zones_are_sorted_and_carry_utc():
    """The zone list is sorted and includes UTC and a common named zone."""
    names = zones()
    assert "UTC" in names and "America/New_York" in names
    assert list(names) == sorted(names)

def test_zones_offer_only_names_a_browser_accepts():
    """The zone list drops names a browser rejects: the `Factory` placeholder and any lowercase segment."""
    names = zones()
    assert "Factory" not in names
    assert all(part[:1].isupper() for name in names for part in name.split("/"))

def _repeated_(zone):
    """Finds a clock-back transition of `zone` within 36 hours after 2026-10-24 12:00 UTC.

    Args:
        zone: The zone to scan; None for the system zone.

    Returns:
        The naive UTC moment the offset drops and the width of the repeated hour, or None when the zone repeats no hour then.
    """
    # Scans in 15-minute steps and compares the offset just before and at each step
    for minute in range(15, 36 * 60, 15):
        moment = datetime(2026, 10, 24, 12, tzinfo=timezone.utc) + timedelta(minutes=minute)
        before, after = (moment - timedelta(minutes=15)).astimezone(zone).utcoffset(), moment.astimezone(zone).utcoffset()
        if after < before: return moment.replace(tzinfo=None), before - after
    return None

def test_utc_to_local_marks_the_second_pass_of_a_repeated_hour():
    """Two UTC moments that share a London wall-clock time get fold 0 and 1, so the second converts back exactly."""
    # London repeats 01:00-02:00 on 2026-10-25: 00:30 and 01:30 UTC both read 01:30 local
    first, second = datetime(2026, 10, 25, 0, 30), datetime(2026, 10, 25, 1, 30)
    assert utc_to_local(first, "Europe/London") == utc_to_local(second, "Europe/London") == datetime(2026, 10, 25, 1, 30)
    assert (utc_to_local(first, "Europe/London").fold, utc_to_local(second, "Europe/London").fold) == (0, 1)
    assert local_to_utc(utc_to_local(second, "Europe/London"), "Europe/London") == second

def test_utc_to_local_marks_the_second_pass_in_the_system_zone():
    """The fold marking and exact round trip also hold in the system zone, when it repeats an hour around that date."""
    repeated = _repeated_(None)
    if repeated is None: pytest.skip("System zone repeats no hour around 2026-10-25")
    transition, width = repeated
    # Two moments half the repeated width either side of the transition read the same wall-clock time
    first, second = transition - width / 2, transition + width / 2
    assert utc_to_local(first) == utc_to_local(second)
    assert (utc_to_local(first).fold, utc_to_local(second).fold) == (0, 1)
    assert (local_to_utc(utc_to_local(first)), local_to_utc(utc_to_local(second))) == (first, second)

@pytest.mark.parametrize("moment, monday", [
    (datetime(2026, 9, 21), datetime(2026, 9, 21)),
    (datetime(2026, 9, 21, 0, 0, 0, 1), datetime(2026, 9, 21)),
    (datetime(2026, 9, 24, 13, 30), datetime(2026, 9, 21)),
    (datetime(2026, 9, 27, 23, 59, 59), datetime(2026, 9, 21)),
    (datetime(2026, 9, 28), datetime(2026, 9, 28)),
    (datetime(2027, 1, 2, 12), datetime(2026, 12, 28))
])
def test_a_week_starts_on_monday(moment, monday):
    """Any moment from Monday 00:00 to Sunday 23:59:59 maps to that Monday's midnight, across a year end too."""
    assert week_start(moment) == monday and week_start(moment).weekday() == Weekday.Monday.value

@pytest.mark.parametrize("today", [datetime(2026, 9, 28, 15, 30) + timedelta(days=offset) for offset in range(7)])
@pytest.mark.parametrize("shift", [-2, -1, 0, 1, 2])
def test_a_weekday_shift_counts_monday_to_sunday_weeks(today, shift):
    """From any day of the week, a shift lands on the weekday of the Monday-to-Sunday week `shift` weeks away, keeping the time."""
    monday = today - timedelta(days=today.weekday())
    for wd in Weekday: assert weekday_shift_datetime(wd, shift, today) == monday + timedelta(days=wd.value + 7 * shift)

def test_a_weekday_shift_on_that_weekday_is_this_last_or_next_weeks():
    """On a Saturday, shifts -1, 0 and 1 give last Saturday, the same day and next Saturday."""
    saturday = datetime(2026, 10, 3, 12)
    assert [saturday_shift_datetime(shift, saturday) for shift in (-1, 0, 1)] == [datetime(2026, 9, 26, 12), saturday, datetime(2026, 10, 10, 12)]