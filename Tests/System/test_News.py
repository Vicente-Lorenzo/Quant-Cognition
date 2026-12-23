"""Tests for `NewsAPI`, the windows around the releases of a calendar, checked by hand on a small one, and for the hard limit that asks it, on the releases of January 2023."""
import pytest
from datetime import datetime, timedelta

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np, pl
from Library.Indicator.Fundamental.Calendar import CalendarAPI
from Library.Market.Tape import TapeAPI
from Library.System.Limit import LimitAPI
from Library.System.News import NewsAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Tests.System.test_Limit import _backtest_, _costless_, market

RELEASES = [
    (datetime(2026, 1, 7, 13, 15), "USD", "Medium", "ADP Employment Change"),
    (datetime(2026, 1, 7, 15, 0), "USD", "High", "ISM Services PMI"),
    (datetime(2026, 1, 8, 10, 0), "EUR", "Low", "Unemployment Rate"),
    (datetime(2026, 1, 9, 13, 30), "CAD", "High", "Employment Change"),
    (datetime(2026, 1, 9, 13, 30), "USD", "High", "Non-Farm Employment Change"),
    (datetime(2026, 1, 9, 14, 0), "USD", "High", "Factory Orders"),
    (datetime(2026, 1, 10, 12, 0), "All", "High", "G20 Meetings"),
    (datetime(2026, 1, 12, 13, 0), "USD", "Holiday", "Bank Holiday"),
    (datetime(2026, 1, 13, 13, 30), "CNY", "High", "Trade Balance")
]

def _news_(*setting, releases=RELEASES) -> NewsAPI:
    """Builds the windows of a setting on the small calendar, which covers the weeks of 4 and 11 January."""
    news = NewsAPI(NewsAPI.read(list(setting)))
    news.load(pl.DataFrame(releases, schema=["Timestamp", "Currency", "Impact", "Title"], orient="row"))
    return news

@pytest.mark.parametrize("now, near", [
    (datetime(2026, 1, 7, 14, 29, 59), None),
    (datetime(2026, 1, 7, 14, 30), "News USD ISM Services PMI at 15:00"),
    (datetime(2026, 1, 7, 15, 9, 59), "News USD ISM Services PMI at 15:00"),
    (datetime(2026, 1, 7, 15, 10), None)
])
def test_a_window_runs_from_its_start_to_just_before_its_end(now, near):
    """The minutes before count from their first instant on, and those after end with their last."""
    assert _news_("High", 30, 10).near(("EUR", "USD"), now) == near

def test_only_the_releases_of_an_assets_own_currency_and_impact_count():
    """A release counts for its currency, whichever side of the product it is on, from the impact asked for up; a holiday is no release and one of all counts everywhere."""
    news, noon = _news_("Medium", 5, 5), timedelta(minutes=1)
    assert news.near(("USD", "JPY"), datetime(2026, 1, 7, 13, 15)) and _news_("High", 5, 5).near(("USD", "JPY"), datetime(2026, 1, 7, 13, 15)) is None
    assert news.near(("EUR", "GBP"), datetime(2026, 1, 7, 13, 15)) is None and news.near(("EUR", "GBP"), datetime(2026, 1, 8, 10, 0)) is None
    assert _news_("Low", 5, 5).near(("GBP", "EUR"), datetime(2026, 1, 8, 10, 0) + noon) == "News EUR Unemployment Rate at 10:00"
    assert _news_("Low", 5, 5).near(("USD",), datetime(2026, 1, 12, 13, 0)) is None
    assert news.near(("XAU", "GBP"), datetime(2026, 1, 10, 12, 0)) == "News All G20 Meetings at 12:00"
    assert news.near(("USD", "CNH"), datetime(2026, 1, 13, 13, 30)) == "News CNY Trade Balance at 13:30"

def test_windows_that_overlap_leave_no_gap():
    """Two releases half an hour apart hold a product back throughout, each until its own window ends."""
    news = _news_("High", 20, 20)
    assert news.next(("EUR", "USD"), datetime(2026, 1, 9, 9, 0)) == datetime(2026, 1, 9, 13, 10)
    assert news.near(("EUR", "USD"), datetime(2026, 1, 9, 13, 45)) == "News USD Non-Farm Employment Change at 13:30"
    assert news.near(("EUR", "USD"), datetime(2026, 1, 9, 13, 55)) == "News USD Factory Orders at 14:00"
    assert news.next(("EUR", "USD"), datetime(2026, 1, 9, 13, 10)) == datetime(2026, 1, 9, 13, 40)

def test_the_next_window_is_the_first_of_either_currency_after_a_moment():
    """The next start lies after the moment, across the currencies of the product; without another there is none."""
    news = _news_("High", 30, 10)
    assert news.next(("USD", "CAD"), datetime(2026, 1, 7, 14, 29)) == datetime(2026, 1, 7, 14, 30)
    assert news.next(("CAD", "CHF"), datetime(2026, 1, 7, 14, 30)) == datetime(2026, 1, 9, 13, 0)
    assert news.next(("EUR", "GBP"), datetime(2026, 1, 10, 11, 30)) is None

def test_a_start_is_told_once():
    """Each start is due once, however many passed since it was last asked."""
    news = _news_("High", 30, 10)
    assert not news.due(datetime(2026, 1, 7, 14, 0))
    assert news.due(datetime(2026, 1, 7, 14, 30)) and not news.due(datetime(2026, 1, 7, 14, 31))
    assert news.due(datetime(2026, 1, 10, 0, 0)) and not news.due(datetime(2026, 1, 10, 11, 0))
    assert news.due(datetime(2026, 1, 14, 0, 0)) and not news.due(datetime(2027, 1, 1))

def test_a_week_the_calendar_lacks_is_not_known():
    """In a week without a single release nothing can be known, so it holds back every product, but it is no window that begins."""
    news = _news_("High", 30, 10)
    assert news.near(("EUR", "GBP"), datetime(2026, 1, 18, 4, 59)) is None
    assert news.near(("EUR", "GBP"), datetime(2026, 1, 18, 5, 0)) == "News Unknown · No calendar for the week of 2026-01-18"
    assert news.window(("EUR", "GBP"), datetime(2026, 1, 18, 5, 0)) is None and news.next(("EUR", "GBP"), datetime(2026, 1, 13)) is None
    assert news.missing(datetime(2025, 12, 30), datetime(2026, 1, 25, 12)) == ["2025-12-28", "2026-01-18", "2026-01-25"]
    assert news.missing(datetime(2026, 1, 5), datetime(2026, 1, 16)) == []

def test_loading_again_replaces_what_was_known():
    """A release that moved, or was called off, moves its window; one whose start already passed is not told again."""
    news = _news_("High", 30, 10)
    assert news.due(datetime(2026, 1, 7, 14, 30))
    moved = [(datetime(2026, 1, 7, 16, 0), *each[1:]) if each[3] == "ISM Services PMI" else each for each in RELEASES]
    news.load(pl.DataFrame(moved, schema=["Timestamp", "Currency", "Impact", "Title"], orient="row"))
    assert news.near(("USD",), datetime(2026, 1, 7, 15, 0)) is None and news.near(("USD",), datetime(2026, 1, 7, 15, 30))
    assert news.due(datetime(2026, 1, 7, 15, 30)) and not news.due(datetime(2026, 1, 7, 15, 31))

def test_nothing_is_known_before_the_calendar_is_read():
    """Windows without a calendar hold everything back, so a run that failed to read it opens nothing."""
    news = NewsAPI(NewsAPI.read(["High", 30, 30]))
    assert news.near(("USD",), datetime(2026, 1, 7, 15, 0)) == "News Unknown · No calendar for the week of 2026-01-04"

@pytest.mark.parametrize("setting, read", [
    (["High", 30, 30], ["High", 30.0, 30.0]),
    (["medium", "15", "0"], ["Medium", 15.0, 0.0]),
    (["Low", 0, 5, "Stop"], ["Low", 0.0, 5.0]),
    (["High", 30, 30, "Close"], ["High", 30.0, 30.0, "Close"])
])
def test_a_setting_is_read(setting, read):
    """The impact in any case, the minutes and what the start of a window does."""
    assert NewsAPI.read(setting) == read and NewsAPI(read).Closes == (read[-1] == "Close")

@pytest.mark.parametrize("setting, reason", [
    ("High", "High"),
    (["High", 30], "High 30"),
    (["Holiday", 30, 30], "Holiday"),
    (["Huge", 30, 30], "Huge"),
    (["High", -1, 30], "-1"),
    (["High", 30, "soon"], "soon"),
    (["High", 30, True], "True"),
    (["High", 0, 0], "0"),
    (["High", 30, 30, "Sell"], "Sell"),
    (["High", 30, 30, "Close", "Close"], "Close")
])
def test_a_setting_that_means_nothing_is_refused(setting, reason):
    """A limit that would not be respected is refused, with what is wrong."""
    with pytest.raises(ValueError, match="Limit News: Refused") as error: NewsAPI.read(setting)
    assert reason in str(error.value)

def test_the_limit_takes_the_setting_from_the_file_and_from_the_flag():
    """Both are read alike, the flag wins, and it can be given to another command."""
    from argparse import ArgumentParser
    from Library.Utility.Parameter import Parameter
    parser = ArgumentParser()
    LimitAPI.declare(parser)
    section = Parameter({"News": ["Medium", 10, 5]}, "Limit.yml")
    given = parser.parse_args(["--news", "High", "30", "30", "Close"])
    assert LimitAPI.collect(parser.parse_args([]), section) == {"News": ["Medium", 10.0, 5.0]}
    assert LimitAPI.collect(given, section) == {"News": ["High", 30.0, 30.0, "Close"]}
    assert LimitAPI.collect(parser.parse_args(LimitAPI.flags(given))) == LimitAPI.collect(given)
    assert LimitAPI({"News": ["High", 30.0, 30.0]}) and LimitAPI({}).News is None

def _first_(market: dict, ticker: str, moment: datetime) -> datetime:
    """Returns the first tick of a product from a moment on.

    Args:
        market: The securities.
        ticker: The product.
        moment: The moment.
    """
    with PostgresDatabaseAPI(database="Quant") as db: tape = TapeAPI.read(db, market[ticker].UID, moment, moment + timedelta(hours=2))
    return epoch_to_datetime(int(tape.Stamps[int(np.searchsorted(tape.Stamps, datetime_to_epoch(moment)))]))

JOLTS = datetime(2023, 1, 4, 15, 0)

def test_a_window_refuses_what_would_open_and_lets_the_rest_go(market):
    """Half an hour around a release nothing opens or grows, whether it waits or not, while a stop, a smaller volume and a close go; before and after it all goes."""
    steps = ("37 Buy 20000", "38 Buy 10000", "38 SellLimit 10000 50", "38 Increase P1 30000", "38 StopLoss P1 80", "38 Decrease P1 10000", "38 Close P1", "39 Buy 10000")
    system, refused = _backtest_(market, *steps, section={"News": ["High", 30, 30]})
    assert refused == [(name, "News USD ISM Manufacturing PMI at 15:00") for name in ("OpenBuyPosition", "OpenSellLimitOrder", "IncreaseBuyPositionVolume")]
    assert len(system.book.BuyPositions) == 1 and sum(trade.Volume for trade in system.book.BuyTrades) == 20000.0 and not system.book.SellOrders
    free, refused = _backtest_(market, *steps)
    assert refused == [] and len(free.book.SellOrders) == 1

@pytest.mark.parametrize("resolution", ["Auto", "T1"])
@pytest.mark.parametrize("closes", [False, True])
def test_a_window_starts_at_its_first_tick(market, resolution, closes):
    """At the first tick of the window, inside a bar, what waits is cancelled; what is held stays, or closes at that tick when the limit says so."""
    system, refused = _backtest_(market, "30 Buy 10000", "31 BuyLimit 10000 300", "31 SellStop 10000 300", section={"News": ["High", 25, 30, *(["Close"] if closes else [])]}, resolution=resolution)
    start = _first_(market, "EURUSD", JOLTS - timedelta(minutes=25))
    orders = system.book.Orders.to_dicts()
    assert refused == [] and [row["LastUpdateTimestamp"] for row in orders] == [start] * 2 and {str(row["OrderStatus"]) for row in orders} == {"Cancelled"}
    assert [trade.ExitTimestamp.DateTime for trade in system.book.BuyTrades] == ([start] if closes else []) and len(system.book.BuyPositions) == (0 if closes else 1)

def test_a_window_holds_back_only_the_products_its_currency_moves(market):
    """A release of the franc stops nothing of the dollar against the euro or the pound, one of the dollar stops both."""
    swiss = pl.DataFrame([(datetime(2023, 1, 4, 7, 30), "CHF", "High", "CPI m/m"), (datetime(2023, 1, 4, 9, 30), "GBP", "High", "GDP m/m")], schema=["Timestamp", "Currency", "Impact", "Title"], orient="row")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CalendarAPI, "releases", classmethod(lambda cls, db, start, stop: swiss))
        system, refused = _backtest_(market, "31 Buy 10000", "33 Buy 20000", tickers=("EURUSD", "GBPUSD"), section={"News": ["High", 60, 60]})
    assert refused == [("OpenBuyPosition", "News GBP GDP m/m at 09:30")]
    assert [sorted(position.Volume for position in mandate.Book.BuyPositions) for mandate in system.mandates] == [[10000.0, 20000.0], [10000.0]]

def test_two_releases_and_the_end_of_a_day_are_each_met(market):
    """A window that starts while a daily loss has a day of its own to end changes neither, whatever the resolution."""
    steps = ("5 Sell 50000", "14 BuyLimit 10000 400", "45 BuyLimit 10000 400", "70 Sell 20000", "88 Buy 10000")
    given = {"section": {"News": ["Medium", 20, 10, "Close"], "DailyLoss": [1.0, "Close"], "Zone": "Asia/Kolkata"}, "stop": "2023-01-07"}
    runs = []
    for resolution in ("Auto", "T1"):
        system, refused = _backtest_(market, *steps, resolution=resolution, **given)
        runs.append((refused, [(trade.ExitTimestamp.DateTime, trade.ExitPrice.Price, trade.Volume) for trade in system.book.BuyTrades + system.book.SellTrades], [(row["LastUpdateTimestamp"], str(row["OrderStatus"])) for row in system.book.Orders.to_dicts()]))
    assert runs[0] == runs[1] and len(runs[0][1]) >= 2 and len(runs[0][2]) == 2

def test_nothing_opens_in_a_week_the_calendar_lacks(market, caplog):
    """The run opens nothing there, leaves what it holds and what waits alone even when the limit closes, and warns of that week at its start."""
    lacking, warned = CalendarAPI.releases.__func__, []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CalendarAPI, "releases", classmethod(lambda cls, db, start, stop: lacking(cls, db, start, stop).filter(pl.col("Timestamp") < datetime(2023, 1, 8, 5))))
        from Library.Logging import LoggingAPI
        warning = LoggingAPI.warning
        patch.setattr(LoggingAPI, "warning", lambda self, message, *args, **kwargs: (warned.append(message() if callable(message) else message), warning(self, message, *args, **kwargs))[1])
        system, refused = _backtest_(market, "2 Buy 10000", "3 BuyLimit 10000 900", "40 Buy 10000", section={"News": ["High", 30, 30, "Close"]}, start="2023-01-06", stop="2023-01-10")
    assert refused == [("OpenBuyPosition", "News Unknown · No calendar for the week of 2023-01-08")]
    assert "Limit News: Unknown · Nothing Opens In 1 Weeks Without A Calendar · 2023-01-08" in warned

def test_a_run_without_the_limit_reads_no_calendar(market):
    """The calendar is read for the limit alone."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CalendarAPI, "releases", classmethod(lambda cls, *args: pytest.fail("The calendar was read")))
        system, refused = _backtest_(market, "39 Buy 10000", section={"Positions": [3]})
    assert refused == [] and len(system.book.BuyPositions) == 1