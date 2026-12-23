"""Tests of the book's equity tracking, side equity curves, margin gauges and statistics window."""
from datetime import datetime
from types import SimpleNamespace

from Library.Book.Book import BookAPI

def _book_(balance=10000.0):
    """Builds a book without a database, initialized with an account of the given balance.

    Args:
        balance: The account balance.

    Returns:
        The initialized book.
    """
    book = BookAPI(db=None, migrate=False, autoload=False, autooverload=False)
    book.init_data(account=SimpleNamespace(Balance=balance, MarginUsed=None))
    return book

def _position_(pnl, long=True):
    """Builds a stand-in open position with a given net profit and loss.

    Args:
        pnl: The position net profit and loss.
        long: Whether the position is long (otherwise short).

    Returns:
        A namespace exposing the direction flags and `NetPnL`.
    """
    return SimpleNamespace(IsLong=long, IsShort=not long, NetPnL=SimpleNamespace(PnL=pnl))

def test_equity_equals_balance_when_flat():
    """With no open position the equity equals the balance and all equity statistics are at their starting values."""
    book = _book_(10000.0)
    assert book.Equity == 10000.0
    assert book.InitialBalance == 10000.0
    assert book.EquityPeak == 10000.0 and book.EquityTrough == 10000.0
    assert book.EquityDrawdown == 0.0 and book.EquityRunup == 0.0

def test_equity_includes_unrealized():
    """The equity adds the unrealized profit of open positions to the balance."""
    book = _book_(10000.0)
    book._positions_[1] = _position_(250.0)
    assert book.Equity == 10250.0

def test_peak_holds_and_trough_tracks_drawdown():
    """The equity peak holds after a fall while the trough and drawdown follow it."""
    book = _book_(10000.0)
    book._positions_[1] = _position_(500.0)
    book._track_equity_(book.Equity)
    assert book.EquityPeak == 10500.0
    book._positions_[1] = _position_(-300.0)
    book._track_equity_(book.Equity)
    assert book.EquityPeak == 10500.0
    assert book.EquityTrough == 9700.0
    assert abs(book.EquityDrawdown - (9700.0 / 10500.0 - 1.0)) < 1e-12
    assert book.EquityRunup == 0.0

def test_runup_measures_recovery_from_trough():
    """The run-up measures the recovery from the trough and the drawdown is measured from the new peak."""
    book = _book_(10000.0)
    book._positions_[1] = _position_(-400.0)
    book._track_equity_(book.Equity)
    assert book.EquityTrough == 9600.0
    book._positions_[1] = _position_(200.0)
    book._track_equity_(book.Equity)
    assert abs(book.EquityRunup - (10200.0 / 9600.0 - 1.0)) < 1e-12
    assert abs(book.EquityDrawdown - (10200.0 / 10200.0 - 1.0)) < 1e-12

def test_equity_curve_appends_one_point_per_bar_timestamp():
    """Each bar timestamp appends one point to the total, buy and sell equity curves."""
    book = _book_(10000.0)
    book._equity_stamp_ = datetime(2021, 1, 1)
    book._record_equity_(book.Equity)
    book._equity_stamp_ = datetime(2021, 1, 2)
    book._positions_[1] = _position_(50.0)
    book._positions_[2] = _position_(-20.0, long=False)
    book._record_equity_(book.Equity)
    assert book.EquityCurve.Values == [10000.0, 10030.0]
    assert book.BuyEquityCurve.Values == [10000.0, 10050.0]
    assert book.SellEquityCurve.Values == [10000.0, 9980.0]

def test_equity_curve_restamps_realized_pnl_on_close():
    """Recording again at the same timestamp after a close replaces the point with the realized equity."""
    book = _book_(10000.0)
    book._equity_stamp_ = datetime(2021, 1, 1)
    book._positions_[1] = _position_(100.0)
    book._record_equity_(book.Equity)
    assert book.EquityCurve.Values == [10100.0]
    del book._positions_[1]
    book._account_.Balance += 60.0
    book._realize_(SimpleNamespace(IsLong=True, IsShort=False, NetPnL=SimpleNamespace(PnL=60.0)))
    book._record_equity_(book.Equity)
    assert book.EquityCurve.Values == [10060.0]
    assert book.BuyEquityCurve.Values == [10060.0] and book.BuyRealizedPnL == 60.0

def test_account_return_is_measured_on_the_opening_balance():
    """The account return is the net profit over the opening balance, split by side."""
    book = _book_(10000.0)
    book._account_.Balance += 500.0
    book._realize_(SimpleNamespace(IsLong=False, IsShort=True, NetPnL=SimpleNamespace(PnL=500.0)))
    book._positions_[1] = _position_(500.0)
    assert abs(book.Return - 0.10) < 1e-12
    assert book.SellNetPnL == 500.0 and book.BuyNetPnL == 500.0 and book.NetPnL == 1000.0

def test_risk_free_reaches_every_curve():
    """Setting the risk-free rate on the book sets it on the total, buy and sell curves."""
    book = _book_(10000.0)
    book.RiskFree = 0.02
    assert book.EquityCurve.RiskFree == book.BuyEquityCurve.RiskFree == book.SellEquityCurve.RiskFree == 0.02

def test_statistics_default_to_the_recorded_window():
    """Statistics use the recorded equity window when no dates are given, and produce the full 78-row report."""
    book = _book_(10000.0)
    book._equity_stamp_ = datetime(2021, 1, 1)
    book._record_equity_(book.Equity)
    book._equity_stamp_ = datetime(2022, 1, 1)
    book._account_.Balance += 1000.0
    book._realize_(SimpleNamespace(IsLong=True, IsShort=False, NetPnL=SimpleNamespace(PnL=1000.0)))
    book._record_equity_(book.Equity)
    report = book.calculate_statistics()
    assert report.height == 78
    assert abs(book.AnnualizedReturn - 0.10) < 1e-12 and abs(book.EquityCurve.AnnualizedReturn - 0.10) < 1e-12

def test_trades_known_at_start_are_part_of_the_opening_balance_not_added_twice():
    """Trades already closed when the book starts are removed from the opening balance and counted once."""
    book = BookAPI(db=None, migrate=False, autoload=False, autooverload=False)
    long = SimpleNamespace(IsLong=True, IsShort=False, NetPnL=SimpleNamespace(PnL=500.0))
    book.init_data(account=SimpleNamespace(Balance=10500.0, MarginUsed=None), trades=[long])
    assert book.InitialBalance == 10000.0 and book.BuyRealizedPnL == 500.0
    book._equity_stamp_ = datetime(2021, 1, 1)
    book._record_equity_(book.Equity)
    assert book.EquityCurve.Values == [10500.0]
    assert book.BuyEquityCurve.Values[0] + book.SellEquityCurve.Values[0] - book.InitialBalance == 10500.0

def test_statistics_before_any_bar_are_empty():
    """The statistics report is empty before any bar is recorded."""
    assert _book_(10000.0).calculate_statistics().is_empty()

def test_a_curve_sees_the_extremes_of_a_bar_in_the_order_they_came():
    """A curve is fed the low before the high when the low came first."""
    seen = []
    BookAPI._observe_(SimpleNamespace(observe=lambda *points: seen.append(points)), 2.0, 1.0, 1.5, False)
    assert seen == [(1.0, 2.0, 1.5)]

def test_the_book_gauges_its_margin_and_records_it_at_each_bar():
    """The book tracks the peak used margin and the troughs of free margin and margin level, and records the margin once per bar."""
    book = _book_(1000.0)
    book.Account.MarginUsed = 900.0
    book._positions_[1] = _position_(-200.0)
    book._watch_margin_()
    assert book.UsedMarginPeak == 900.0 and book.FreeMarginTrough == -100.0 and book.MarginLevelTrough == 800.0 / 900.0 * 100.0
    book._gauge_margin_(270.0)
    assert book.FreeMarginTrough == -630.0 and book.MarginLevelTrough == 270.0 / 900.0 * 100.0
    book._equity_stamp_ = datetime(2021, 1, 1)
    book._record_equity_(book.Equity)
    book.Account.MarginUsed = 0.0
    book._record_equity_(book.Equity)
    book._equity_stamp_ = datetime(2021, 1, 2)
    book._record_equity_(book.Equity)
    assert book.MarginTrack == [(datetime(2021, 1, 1), 0.0), (datetime(2021, 1, 2), 0.0)]
    assert book.UsedMarginPeak == 900.0 and book.MarginLevelTrough == 270.0 / 900.0 * 100.0

def test_a_mandate_leaves_the_margin_to_its_account():
    """A mandate's book joined to a total leaves the margin gauges to it, and the total also reports the mandate's stop-outs."""
    total, mandate = _book_(1000.0), _book_(1000.0)
    total.Account = mandate.Account
    total.join("EURUSD", mandate)
    mandate.Account.MarginUsed = 500.0
    mandate._positions_[1] = _position_(-100.0)
    mandate._watch_margin_()
    assert mandate.UsedMarginPeak == 0.0 and mandate.FreeMarginTrough is None
    assert total.UsedMarginPeak == 500.0 and total.FreeMarginTrough == 400.0 and total.MarginLevelTrough == 180.0
    mandate._stop_outs_ = 2
    assert total.StopOuts == 2

def test_a_total_answers_for_every_book_it_joins():
    """The positions and waiting orders of every joined book are read from the total, and each is found by its UID."""
    total, first, second = _book_(), _book_(), _book_()
    position, order = _position_(10.0), SimpleNamespace(IsBuy=True, IsSell=False)
    first._positions_[1], second._orders_[2] = position, order
    total.join("EURUSD", first)
    total.join("USDJPY", second)
    assert total.BuyPositions == [position] and total.SellPositions == [] and total.BuyOrders == [order] and total.SellOrders == []
    assert total.position(1) is position and total.order(2) is order
    assert total.position(2) is None and total.order(1) is None

def test_a_total_corrects_the_moment_a_late_book_closes_after_another_went_on():
    """A book that closes a bar once another is already in the next one still counts in that bar: its point and the later ones become the sum of every book's by then, whatever was read in between."""
    total, first, second = _book_(), _book_(), _book_()
    total.join("EURUSD", first)
    total.join("USDJPY", second)
    moments, flat = [datetime(2024, 1, 1, hour) for hour in range(8, 13)], ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0), (True, True, True))
    for book, moment, value in ((first, 8, 10.0), (second, 8, 1.0), (first, 9, 20.0), (second, 9, 2.0), (first, 10, 30.0), (first, 11, 40.0), (second, 10, 3.0), (second, 11, 4.0), (first, 12, 50.0)):
        for curve in (book.EquityCurve, book.BuyEquityCurve, book.SellEquityCurve): curve.record(datetime(2024, 1, 1, moment), 10_000.0 + value)
        total._add_bar_(datetime(2024, 1, 1, moment), *flat)
        total.EquityCurve.metrics()
    expected = [10_011.0, 10_022.0, 10_033.0, 10_044.0, 10_054.0]
    assert list(total.EquityCurve.Track) == list(total.BuyEquityCurve.Track) == list(total.SellEquityCurve.Track) == list(zip(moments, expected))
    fresh = type(total.EquityCurve)()
    for moment, value in zip(moments, expected): fresh.record(moment, value)
    names = [name for name in fresh.metrics() if "Drawdown" not in name and "Runup" not in name and "Calmar" not in name and "Sterling" not in name]
    assert len(names) > 5 and {name: total.EquityCurve.metrics()[name] for name in names} == {name: fresh.metrics()[name] for name in names}

def test_a_total_records_the_margin_of_a_bar_at_its_first_close():
    """A part of a bar still being walked only updates the margin; the first book to close the bar settles it, and what is ordered after that belongs to the next."""
    total, first, second = _book_(1000.0), _book_(1000.0), _book_(1000.0)
    total.Account = first.Account = second.Account
    total.join("EURUSD", first)
    total.join("USDJPY", second)
    flat = ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0), (True, True, True))
    for moment, used, whole in ((3, 0.0, False), (3, 500.0, True), (3, 800.0, True), (3, 700.0, False), (4, 800.0, False), (4, 900.0, True), (3, 999.0, True)):
        total.Account.MarginUsed = used
        total._add_bar_(datetime(2024, 1, 1, moment), *flat, whole)
    assert total.MarginTrack == [(datetime(2024, 1, 1, 3), 500.0), (datetime(2024, 1, 1, 4), 900.0)]

def test_a_total_never_records_a_moment_before_its_last_one():
    """Bars of two securities that open at different moments reach the total in the order they close, and its curves and margin keep one rising moment each."""
    total, first, second = _book_(), _book_(), _book_()
    total.join("EURUSD", first)
    total.join("USDJPY", second)
    flat = ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0), (True, True, True))
    for pnl, moment in ((10.0, datetime(2024, 1, 1, 10)), (20.0, datetime(2024, 1, 1, 8)), (30.0, datetime(2024, 1, 1, 12))):
        first._positions_[1] = _position_(pnl)
        total._add_bar_(moment, *flat)
    assert list(total.EquityCurve.Track) == [(datetime(2024, 1, 1, 10), 10020.0), (datetime(2024, 1, 1, 12), 10030.0)]
    assert [stamp for stamp, _ in total.BuyEquityCurve.Track] == [stamp for stamp, _ in total.MarginTrack] == [datetime(2024, 1, 1, 10), datetime(2024, 1, 1, 12)]