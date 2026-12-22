"""Tests of `TimeframeAPI`: code normalization, inference and ordering."""
import pytest

from Library.Universe.Timeframe import Timeframe, TimeframeAPI

def test_timeframe_normalize_exact_matches():
    """Timeframe normalize exact matches."""
    assert TimeframeAPI.normalize("DAILY") == "D1"
    assert TimeframeAPI.normalize("D") == "D1"
    assert TimeframeAPI.normalize("DAY") == "D1"
    assert TimeframeAPI.normalize("1D") == "D1"
    assert TimeframeAPI.normalize("WEEKLY") == "W1"
    assert TimeframeAPI.normalize("W") == "W1"
    assert TimeframeAPI.normalize("WEEK") == "W1"
    assert TimeframeAPI.normalize("1W") == "W1"
    assert TimeframeAPI.normalize("MONTHLY") == "MN1"
    assert TimeframeAPI.normalize("MN") == "MN1"
    assert TimeframeAPI.normalize("MONTH") == "MN1"
    assert TimeframeAPI.normalize("1M") == "M1"
    assert TimeframeAPI.normalize("HOURLY") == "H1"
    assert TimeframeAPI.normalize("H") == "H1"
    assert TimeframeAPI.normalize("HOUR") == "H1"
    assert TimeframeAPI.normalize("1H") == "H1"
    assert TimeframeAPI.normalize("60") == "H1"
    assert TimeframeAPI.normalize("60M") == "H1"
    assert TimeframeAPI.normalize("MINUTELY") == "M1"
    assert TimeframeAPI.normalize("M") == "M1"
    assert TimeframeAPI.normalize("MINUTE") == "M1"
    assert TimeframeAPI.normalize("SECONDLY") == "S1"
    assert TimeframeAPI.normalize("S") == "S1"
    assert TimeframeAPI.normalize("SECOND") == "S1"
    assert TimeframeAPI.normalize("1S") == "S1"
    assert TimeframeAPI.normalize("YEARLY") == "Y1"
    assert TimeframeAPI.normalize("Y") == "Y1"
    assert TimeframeAPI.normalize("YEAR") == "Y1"
    assert TimeframeAPI.normalize("1Y") == "Y1"

def test_timeframe_normalize_regex():
    """Timeframe normalize regex."""
    assert TimeframeAPI.normalize("M15") == "M15"
    assert TimeframeAPI.normalize("15M") == "M15"
    assert TimeframeAPI.normalize("H4") == "H4"
    assert TimeframeAPI.normalize("4H") == "H4"

def test_a_long_name_with_a_count_reads_in_its_own_unit():
    """cTrader's long names keep their unit: three months are not three minutes."""
    assert [TimeframeAPI.normalize(name) for name in ("Minute30", "Hour4", "Day2", "Tick10", "MONTH3", "3MONTHS", "2 weeks")] == ["M30", "H4", "D2", "T10", "MN3", "MN3", "W2"]

@pytest.mark.parametrize("name", ["MH1", "HM5", "TT5", "Range10", "HeikinHour4", "X9", "H4M", "4H4", "M0", "later"])
def test_an_unknown_timeframe_is_refused(name):
    """A name that is no timeframe is refused, never read as the nearest unit."""
    assert TimeframeAPI.normalize(name) == name.upper()
    with pytest.raises(ValueError, match="Unknown"): TimeframeAPI(UID=name)

def test_timeframe_initialization(db):
    """Timeframe initialization."""
    tf = TimeframeAPI(UID="60", db=db)
    assert tf.UID == "H1"
    assert tf.Unit == "H"
    assert tf.Value == 1
    assert tf.Minutes == 60.0
    assert tf.Name == "Hour"

def test_timeframe_normalize_ticks():
    """Timeframe normalize ticks."""
    assert TimeframeAPI.normalize("TICK") == "T1"
    assert TimeframeAPI.normalize("TICKS") == "T1"
    assert TimeframeAPI.normalize("T") == "T1"
    assert TimeframeAPI.normalize("1T") == "T1"
    assert TimeframeAPI.normalize("T1") == "T1"
    assert TimeframeAPI.normalize("T50") == "T50"
    assert TimeframeAPI.normalize("50T") == "T50"

def test_timeframe_tick_inference():
    """Timeframe tick inference."""
    tf = TimeframeAPI(UID="T50")
    assert tf.UID == "T50"
    assert tf.Unit == "T"
    assert tf.Value == 50
    assert tf.IsTick is True
    assert tf.Minutes is None
    assert tf.Seconds is None

def test_a_renko_timeframe_has_a_box_and_no_duration():
    """A Renko name reads as unit `R` with its box in pips, has no length in time and sorts between ticks and time."""
    assert [TimeframeAPI.normalize(name) for name in ("Renko10", "R10", "10R", "renko")] == ["R10", "R10", "R10", "R1"]
    renko = TimeframeAPI(UID="Renko10")
    assert (renko.UID, renko.Unit, renko.Value, renko.Name) == ("R10", "R", 10, "Renko10") and renko.IsRenko and not renko.IsTick
    assert renko.Hours is None and renko.Minutes is None and renko.Seconds is None
    assert TimeframeAPI(UID="T1000") < TimeframeAPI(UID="R1") < renko < TimeframeAPI(UID="S1")
    assert not TimeframeAPI(UID="M1").IsRenko

def test_timeframe_comparison():
    """Timeframe comparison."""
    tick, tick50, m1, h1, d1 = (TimeframeAPI(UID=u) for u in ("T1", "T50", "M1", "H1", "D1"))
    assert tick < d1
    assert tick <= d1
    assert tick < tick50
    assert tick50 > tick
    assert m1 < h1
    assert h1 > m1
    assert d1 <= d1
    assert d1 >= h1
    assert d1 > h1
    assert m1 <= d1
    assert (h1 == TimeframeAPI(UID="H1")) is True
    assert (h1 == d1) is False
    assert (h1 == "H1") is False

FAMILIES = {
    "H1": ("Hour", "HOUR", "hourly", "Hourly", "H", "1H", "H1", "h1", "60", "60M", "60m"),
    "D1": ("Daily", "DAILY", "DAY", "Day", "D", "1D", "D1", "d1"),
    "M1": ("Minute", "MINUTELY", "Minutely", "M", "1M", "M1", "m1"),
    "MN1": ("Monthly", "MONTHLY", "MONTH", "Month", "MN", "1MN", "MN1", "mn1"),
    "W1": ("Weekly", "WEEKLY", "WEEK", "Week", "W", "1W", "W1", "w1"),
    "Y1": ("Yearly", "YEARLY", "YEAR", "Y", "1Y", "Y1"),
    "S1": ("Secondly", "SECOND", "S", "1S", "S1"),
    "T1": ("Tick", "TICKS", "T", "1T", "T1"),
}

@pytest.mark.parametrize("canonical, variants", sorted(FAMILIES.items()))
def test_every_spelling_of_a_timeframe_collapses_to_one_uid(canonical, variants):
    """Every spelling of a timeframe collapses to one uid."""
    assert {TimeframeAPI.normalize(variant) for variant in variants} == {canonical}

@pytest.mark.parametrize("canonical", sorted(FAMILIES))
def test_normalize_is_idempotent(canonical):
    """Normalize is idempotent."""
    assert TimeframeAPI.normalize(TimeframeAPI.normalize(canonical)) == canonical

@pytest.mark.parametrize("prefixed, suffixed, canonical", [
    ("4H", "H4", "H4"), ("15M", "M15", "M15"), ("3D", "D3", "D3"),
    ("2W", "W2", "W2"), ("3MN", "MN3", "MN3"), ("12H", "H12", "H12"),
])
def test_a_multiple_reads_the_same_either_way_round(prefixed, suffixed, canonical):
    """A multiple reads the same either way round."""
    assert TimeframeAPI.normalize(prefixed) == canonical
    assert TimeframeAPI.normalize(suffixed) == canonical

def test_whitespace_and_case_never_change_the_answer():
    """Whitespace and case never change the answer."""
    assert TimeframeAPI.normalize("  daily  ") == "D1"
    assert TimeframeAPI.normalize("HoUr") == "H1"

def test_distinct_timeframes_stay_distinct():
    """Distinct timeframes stay distinct."""
    assert len({TimeframeAPI.normalize(uid) for uid in ("H1", "H4", "M1", "M15", "D1", "D3", "W1", "MN1")}) == 8

def test_nothing_normalizes_to_nothing():
    """Nothing normalizes to nothing."""
    assert TimeframeAPI.normalize(None) == ""
    assert TimeframeAPI.normalize("") == ""

CTRADER = ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9", "T10", "T15", "T20", "T25", "T30", "T40", "T50", "T60", "T80", "T90", "T100", "T150", "T200", "T250", "T300", "T500", "T750", "T1000",
           "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10", "M15", "M20", "M30", "M45", "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "D2", "D3", "W1", "MN1")

def test_the_enumeration_is_ctraders_own_list_in_its_order():
    """The enumeration is cTrader's own list in its order."""
    assert Timeframe.names() == list(CTRADER)

@pytest.mark.parametrize("spelling, member", [("Daily", Timeframe.D1), ("Hour", Timeframe.H1), ("h4", Timeframe.H4), ("Weekly", Timeframe.W1), ("Monthly", Timeframe.MN1), ("Tick", Timeframe.T1), ("T10", Timeframe.T10), ("1M", Timeframe.M1)])
def test_normalize_returns_the_member(spelling, member):
    """Normalize returns the member."""
    assert TimeframeAPI.normalize(spelling) is member

def test_a_member_normalizes_to_itself_and_reads_as_its_name():
    """A member normalizes to itself and reads as its name."""
    assert TimeframeAPI.normalize(Timeframe.D1) is Timeframe.D1
    assert Timeframe.D1 == "D1" and f"{Timeframe.D1}" == "D1" and str(Timeframe.D1) == "D1" and type(str(Timeframe.D1)) is str

@pytest.mark.parametrize("spelling, uid", [("T12", "T12"), ("H5", "H5"), ("S1", "S1")])
def test_a_timeframe_cTrader_lacks_still_normalizes_to_its_uid(spelling, uid):
    """A timeframe cTrader lacks still normalizes to its uid."""
    found = TimeframeAPI.normalize(spelling)
    assert found == uid and not isinstance(found, Timeframe)

def test_a_timeframe_built_from_a_member_stores_a_plain_uid():
    """A timeframe built from a member stores a plain uid."""
    timeframe = TimeframeAPI(UID=Timeframe.H4)
    assert timeframe.UID == "H4" and type(timeframe.UID) is str and timeframe.Minutes == 240