"""Tests for `RiskAPI`: value at risk, expected shortfall and stresses of what a run holds, against the same figures worked out from the raw ticks."""
import math
import pytest
from argparse import ArgumentParser
from datetime import datetime, timedelta
from types import SimpleNamespace

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np
from Library.Market.Tape import TapeAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Limit import LimitAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.Risk import RiskAPI
from Library.System.System import SystemAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Tests.System.test_Limit import _backtest_, _costless_, market

DAYS = 30

@pytest.fixture(scope="module")
def sessions(market) -> dict:
    """Works out, from every tick, when each daily bar of three products ended and its last bid."""
    found = {}
    with PostgresDatabaseAPI(database="Quant") as db:
        daily = TimeframeAPI(UID="D1", db=db, autoload=True)
        for ticker in ("EURUSD", "GBPUSD", "USDJPY"):
            tape = TapeAPI.read(db, market[ticker].UID, datetime(2022, 11, 1), datetime(2023, 1, 12))
            bars = tape.bars(daily)
            starts = bars["Timestamp"].to_list()
            found[ticker] = [(start + 86_400_000, float(tape.Bids[close])) for start, close in zip(starts, bars["Close"].to_list())]
    return found

def _results_(sessions: dict, held: dict, now: datetime, days: int) -> list:
    """Works out what each of the last days would have made of some values, one day and one product at a time; these products trade on the same days.

    Args:
        sessions: The daily closes.
        held: The value held of each product, a short below zero, with what waits on each side: `(held, buying, selling)`.
        now: The moment, whose last minute does not count.
        days: How many days.
    """
    stamp, results = datetime_to_epoch(now) - 60_000, {}
    for ticker, (value, buying, selling) in held.items():
        for (_, before), (end, close) in zip(sessions[ticker], sessions[ticker][1:]):
            if end > stamp: continue
            change = close / before - 1.0
            results[end] = results.get(end, 0.0) + value * change + min(0.0, buying * change) + min(0.0, -selling * change)
    return [results[end] for end in sorted(results)[-days:]]

def _tail_(results: list, confidence: float) -> tuple[float, float]:
    """Works out the value at risk and the expected shortfall of some results by hand.

    Args:
        results: The result of each day.
        confidence: The confidence in percent.
    """
    ordered, size = sorted(results), len(results) * (100.0 - confidence) / 100.0
    place = max(1, math.ceil(size - 1e-9))
    whole = sum(ordered[:place - 1]) + (size - (place - 1)) * ordered[place - 1]
    return max(0.0, -ordered[place - 1]), max(0.0, -whole / size)

class _MeasuringAPI_(ScriptStrategyAPI):
    """Script that keeps, at each of its bars, the moment, what is held and what the risk was then."""

    Seen: list = []

    def run(self, update) -> list:
        """Measures, then runs the script.

        Args:
            update: The closed bar.
        """
        risk = update.Portfolio.Risk
        if update.Bar.Timestamp.DateTime.hour in (3, 21):
            held = {name: amount.Net for name, amount in update.Portfolio.Products.items()}
            _MeasuringAPI_.Seen.append((risk._now_(), held, risk.VaR, risk.Shortfall, risk.measure(80.0, 20)))
        return super().run(update)

def _run_(market, *steps, tickers=("EURUSD", "USDJPY"), given=(5.0, 90.0, DAYS), strategy=None, **kwargs):
    """Runs a script with risk settings, by another script when one is given.

    Args:
        market: The securities.
        *steps: The script.
        tickers: The products.
        given: The `VaR` limit.
        strategy: The script's class, whose run is made without the refusals.
        **kwargs: Further settings.
    """
    if strategy is None: return _backtest_(market, *steps, tickers=tickers, section={"VaR": list(given)}, **{**_costless_(), **kwargs})
    with pytest.MonkeyPatch.context() as patch:
        import Tests.System.test_Limit as module
        patch.setattr(module, "ScriptStrategyAPI", strategy)
        return _backtest_(market, *steps, tickers=tickers, section={"VaR": list(given)}, **{**_costless_(), **kwargs})

def test_the_measures_are_those_of_the_last_days(market, sessions):
    """At every moment the value at risk and the shortfall are those of today's holdings over the last whole days before it, never a day still running."""
    _MeasuringAPI_.Seen = []
    _run_(market, "2 Buy 10000", "30 Sell 30000", "50 Close P1", given=(100.0, 90.0, DAYS), strategy=_MeasuringAPI_)
    assert len(_MeasuringAPI_.Seen) >= 12 and any(len(held) == 2 for _, held, *_ in _MeasuringAPI_.Seen)
    for now, held, var, shortfall, other in _MeasuringAPI_.Seen:
        if not held:
            assert (var, shortfall, other) == (0.0, 0.0, (0.0, 0.0))
            continue
        values = {ticker: (net, 0.0, 0.0) for ticker, net in held.items()}
        assert (var, shortfall) == pytest.approx(_tail_(_results_(sessions, values, now, DAYS), 90.0), rel=1e-9)
        assert other == pytest.approx(_tail_(_results_(sessions, values, now, 20), 80.0), rel=1e-9)
        assert 0.0 < var <= shortfall

def test_a_waiting_order_counts_on_the_days_it_would_lose(market, sessions):
    """An order that waits may fill or not, so a buy and a sell waiting beside each other never cover each other."""
    system, _ = _run_(market, "2 Buy 20000", "3 BuyLimit 30000 900", "3 SellLimit 50000 900", tickers=("EURUSD",), given=(100.0, 90.0, DAYS))
    view, now = system._view_, system._now_()
    value = view.value("EURUSD", 1.0)
    expected = _tail_(_results_(sessions, {"EURUSD": (20_000 * value, 30_000 * value, 50_000 * value)}, now, DAYS), 90.0)
    assert (view.Risk.VaR, view.Risk.Shortfall) == pytest.approx(expected, rel=1e-9)
    assert view.Risk.VaR > _tail_(_results_(sessions, {"EURUSD": (0.0, 0.0, 0.0)}, now, DAYS), 90.0)[0]

@pytest.mark.parametrize("confidence, days, var, shortfall", [
    (90.0, 10, 9.0, 9.0),
    (80.0, 10, 7.0, 8.0),
    (75.0, 10, 5.0, (9.0 + 7.0 + 0.5 * 5.0) / 2.5),
    (95.0, 10, 9.0, 9.0),
    (10.0, 10, 0.0, 0.0),
    (50.0, 4, 7.0, 8.0)
])
def test_the_tail_is_cut_to_its_exact_size(confidence, days, var, shortfall):
    """The value at risk is the smallest loss of the worst days, and the shortfall their mean, a part of a day counting as that part; a gain is no risk."""
    assert RiskAPI.tail([12.0, 11.0, 10.0, 2.0, 1.0, 3.0, -7.0, 4.0, -5.0, -9.0][-days:], confidence) == pytest.approx((var, shortfall))

def test_a_product_with_too_few_days_cannot_be_measured(market):
    """Without the days asked for the measure is no number, which no limit lets through, and a run that limits it is refused at its start."""
    system, _ = _run_(market, "2 Buy 10000", tickers=("EURUSD",), given=(100.0, 90.0, DAYS))
    assert all(math.isnan(each) for each in system._view_.Risk.measure(90.0, 5_000))
    with pytest.raises(ValueError, match="Limit VaR: Refused · EURUSD has [0-9]+ of the 5000 days before 2023-01-03"): _run_(market, "2 Buy 10000", tickers=("EURUSD",), given=(100.0, 90.0, 5_000))

@pytest.mark.parametrize("confidence, days", [(0.0, 10), (100.0, 10), (95.0, 1), (95.0, 10.5)])
def test_a_measure_that_means_nothing_is_refused(market, confidence, days):
    """A confidence is a percentage between zero and a hundred, and the days are at least two whole ones."""
    system, _ = _run_(market, "2 Buy 10000", tickers=("EURUSD",), given=(100.0, 90.0, DAYS))
    with pytest.raises(ValueError, match="Risk Measure: Refused"): system._view_.Risk.measure(confidence, days)

def _worth_(system, prices: dict) -> float:
    """Works out what the positions of a run would show at some prices, in dollars.

    Args:
        system: The run.
        prices: The bid and the ask of each product.
    """
    total = 0.0
    for mandate in system.mandates:
        bid, ask = prices[mandate.Ticker]
        for position in (*mandate.Book.BuyPositions, *mandate.Book.SellPositions):
            gross = (bid - position.EntryPrice.Price if position.IsLong else position.EntryPrice.Price - ask) * position.Volume
            total += gross if mandate.Ticker.endswith("USD") else gross / prices["USDJPY"][0]
    return total

@pytest.mark.parametrize("moves, euro, pound, yen", [
    ({"USD": 3.0}, 1 / 1.03, 1 / 1.03, 1.03),
    ({"JPY": -4.0}, 1.0, 1.0, 1 / 0.96),
    ({"EUR": 2.0, "USD": -1.0}, 1.02 / 0.99, 1 / 0.99, 0.99),
    ({"USDJPY": -5.0}, 1.0, 1.0, 0.95),
    ({"EURUSD": 1.5, "USD": 3.0}, 1.015, 1 / 1.03, 1.03),
    ({"CHF": 9.0}, 1.0, 1.0, 1.0)
])
def test_a_stress_moves_currencies_and_products(market, moves, euro, pound, yen):
    """A currency that moves takes every product of it along and the conversion too, a product named moves by itself; the result is that of all positions valued again."""
    system, _ = _run_(market, "2 Buy 10000", "20 Sell 40000", "21 BuyLimit 50000 900", tickers=("EURUSD", "GBPUSD", "USDJPY"), given=(100.0, 90.0, DAYS))
    quotes = {mandate.Ticker: system._view_.quote(mandate) for mandate in system.mandates}
    before = {ticker: (quote.Bid.Price, quote.Ask.Price) for ticker, quote in quotes.items()}
    after = {ticker: tuple(price * factor for price in before[ticker]) for ticker, factor in (("EURUSD", euro), ("GBPUSD", pound), ("USDJPY", yen))}
    # The rate the run converts yen at is one side of the quote or the other, within a spread of this one
    assert system._view_.Risk.stress(moves) == pytest.approx(_worth_(system, after) - _worth_(system, before), rel=2e-4, abs=0.05)
    if "CHF" in moves: assert system._view_.Risk.stress(moves) == 0.0

def test_a_stress_that_leaves_nothing_is_refused(market):
    """A currency can lose no more than all it is worth."""
    system, _ = _run_(market, "2 Buy 10000", tickers=("EURUSD",), given=(100.0, 90.0, DAYS))
    with pytest.raises(ValueError, match="Risk Stress: Refused"): system._view_.Risk.stress({"USD": -100.0})

def test_the_runs_of_a_search_read_the_days_once(market, monkeypatch):
    """Runs over the same span share what the first one read, and one over another span reads its own."""
    from Library.System.Backtesting import BacktestingAPI
    BacktestingAPI._BIDS_CACHE_.clear()
    reads, real = [], TapeAPI.finals.__func__
    monkeypatch.setattr(TapeAPI, "finals", classmethod(lambda cls, db, security, edges: reads.append(security) or real(cls, db, security, edges)))
    given = {"given": (100.0, 90.0, DAYS)}
    runs = [_run_(market, "2 Buy 10000", **given)[0]._view_.Risk.VaR for _ in range(3)]
    assert len(reads) == 2 and runs[0] == runs[1] == runs[2] > 0.0
    _run_(market, "2 Buy 10000", stop="2023-01-05", **given)
    assert len(reads) == 4

def test_a_run_that_never_looks_reads_no_days(market):
    """The daily closes are read when a measure is first asked for, and only then."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(TapeAPI, "finals", classmethod(lambda cls, *args, **kwargs: pytest.fail("The closes were read")))
        system, _ = _backtest_(market, "2 Buy 10000", section={"Positions": [3]})
    assert len(system.book.BuyPositions) == 1

def _gauged_(read, now: datetime, *tickers: str, days: int = 5) -> RiskAPI:
    """Builds the measures of a run that trades some products and holds nothing.

    Args:
        read: Reads the closes.
        now: The moment.
        *tickers: The products.
        days: How many days count.
    """
    view = SimpleNamespace(Mandates={ticker: SimpleNamespace(Ticker=ticker) for ticker in tickers})
    return RiskAPI(view, read, lambda: now, lambda: (now, now), 90.0, days)

def test_a_product_that_trades_at_weekends_thins_out_nobodys_days():
    """A day is one on which every product of the run traded, so the weekends of one are no quiet days of the other, and what it moved over them counts on the Monday."""
    def read(ticker: str, edges: list) -> np.ndarray:
        """Gives prices that rise by one part in a hundred each day, the first product's on the five days of its week only.

        Args:
            ticker: The product.
            edges: The edges asked for.
        """
        days = [datetime(1970, 1, 1) + timedelta(milliseconds=stop) for stop in edges[1:]]
        return np.array([1.01 ** (day - datetime(2023, 1, 1)).days if ticker == "ALWAYS" or day.weekday() < 5 else math.nan for day in days])
    risk = _gauged_(read, datetime(2023, 6, 14, 12), "WEEKDAYS", "ALWAYS", days=10)
    both, alone = risk.assess({"WEEKDAYS": (-1000.0, 0.0, 0.0), "ALWAYS": (0.001, 0.0, 0.0)}), risk.assess({"WEEKDAYS": (-1000.0, 0.0, 0.0)})
    assert both == pytest.approx(alone, rel=1e-5) and alone[0] == pytest.approx(1000.0 * (1.01 ** 3 - 1.0))
    # Two of the ten days span a weekend
    assert sorted(np.round(risk._moves_(("ALWAYS",), 10)[:, 0], 9)) == [0.01] * 10 and sorted(np.round(risk._moves_(("ALWAYS", "WEEKDAYS"), 10)[:, 0], 9)) == [0.01] * 8 + [round(1.01 ** 3 - 1.0, 9)] * 2

def test_days_that_cannot_be_read_are_asked_for_again():
    """While the closes cannot be read the measure is no number, and it is back with the first read that works."""
    answers = [None, None]
    def read(ticker: str, edges: list):
        """Fails while answers are left, then gives a price that falls by one part in a hundred each day.

        Args:
            ticker: The product.
            edges: The edges asked for.
        """
        return answers.pop() if answers else np.array([0.99 ** place for place in range(len(edges) - 1)])
    risk = _gauged_(read, datetime(2023, 6, 14, 12), "EURUSD")
    held = {"EURUSD": (1000.0, 0.0, 0.0)}
    assert math.isnan(risk.assess(held)[0]) and risk.known(("EURUSD",), 5) == 0
    assert risk.assess(held)[0] == pytest.approx(10.0) and risk.known(("EURUSD",), 5) == 5

def test_a_live_run_goes_on_while_the_days_cannot_be_read(monkeypatch):
    """A database that fails for a moment refuses what would open and ends nothing; a backtest, which has nothing without its data, stops."""
    warnings = []
    def fail(self, ticker, edges):
        """Fails as a closed connection does."""
        raise ConnectionError("Closed")
    monkeypatch.setattr(SystemAPI, "_daily_bids_", fail)
    live = object.__new__(RealtimeAPI)
    live._log_ = SimpleNamespace(warning=lambda message: warnings.append(message()))
    assert live._daily_bids_("EURUSD", [0, 1]) is None and warnings == ["Limit VaR: Not Measured · EURUSD has no days · Closed"]

def test_a_live_run_reads_a_session_again_once_it_has_ended():
    """What was read of a session still running is never taken for its close: the days are read again when the next one ends, a minute after it, and not before."""
    clock, reads = [datetime(2023, 1, 4, 15, 0)], []
    def read(ticker: str, edges: list) -> np.ndarray:
        """Gives a price that grows by the hour, known up to this moment only.

        Args:
            ticker: The product.
            edges: The edges asked for.
        """
        reads.append(edges[-1])
        now = datetime_to_epoch(clock[0])
        return np.array([1.0 + min(stop, now) / 1e13 if start < now else math.nan for start, stop in zip(edges, edges[1:])])
    risk = RiskAPI(SimpleNamespace(Mandates={"EURUSD": SimpleNamespace(Ticker="EURUSD")}), read, lambda: clock[0], lambda: (clock[0], clock[0]), 90.0, 5)
    seen = []
    for moment in (datetime(2023, 1, 4, 15, 0), datetime(2023, 1, 4, 21, 59), datetime(2023, 1, 4, 22, 0, 30), datetime(2023, 1, 4, 22, 1), datetime(2023, 1, 5, 12, 0), datetime(2023, 1, 5, 22, 2)):
        clock[0] = moment
        seen.append(risk._moves_(("EURUSD",), 5)[:, 0])
    price = lambda day: 1.0 + datetime_to_epoch(datetime(2023, 1, day, 22)) / 1e13
    assert len(reads) == 3
    assert np.array_equal(seen[0], seen[1]) and np.array_equal(seen[0], seen[2]) and np.array_equal(seen[3], seen[4])
    assert seen[0][-1] == pytest.approx(price(3) / price(2) - 1.0, rel=1e-9) and seen[3][-1] == pytest.approx(price(4) / price(3) - 1.0, rel=1e-9) and seen[5][-1] == pytest.approx(price(5) / price(4) - 1.0, rel=1e-9)

def test_the_limit_takes_the_setting_from_the_file_and_from_the_flag():
    """A percentage alone is over the last 250 days at a confidence of 95, and the flag wins over the file."""
    parser = ArgumentParser()
    LimitAPI.declare(parser)
    given = parser.parse_args(["--max-var", "1.5", "99", "500"])
    assert LimitAPI.collect(parser.parse_args([]), Parameter({"VaR": [2]}, "Limit.yml")) == {"VaR": [2.0, 95.0, 250]}
    assert LimitAPI.collect(parser.parse_args([]), Parameter({"VaR": [2, 97.5]}, "Limit.yml")) == {"VaR": [2.0, 97.5, 250]}
    assert LimitAPI.collect(given, Parameter({"VaR": [2]}, "Limit.yml")) == {"VaR": [1.5, 99.0, 500]}
    assert LimitAPI.collect(parser.parse_args(LimitAPI.flags(given))) == LimitAPI.collect(given)
    assert LimitAPI({"VaR": [2.0, 95.0, 250]}).Measuring and LimitAPI({}).VaR is None

@pytest.mark.parametrize("value", [-1, "two", True, [2, 0], [2, 100], [2, 95, 1], [2, 95, 10.5], [2, 95, 250, 1], [float("nan")], [float("inf")]])
def test_a_limit_that_means_nothing_is_refused(value):
    """A percent, a confidence and days that no measure can have are refused by name."""
    with pytest.raises(ValueError, match="Limit VaR: Refused"): LimitAPI.collect(None, Parameter({"VaR": value}, "Limit.yml"))

def _percent_(market, sessions, now: datetime, equity: float, *values: tuple) -> float:
    """Works out the value at risk of some euro holdings as a percent of an equity.

    Args:
        market: The securities.
        sessions: The daily closes.
        now: The moment.
        equity: The equity.
        *values: What is held, waits to buy and waits to sell.
    """
    return _tail_(_results_(sessions, {"EURUSD": values}, now, DAYS), 90.0)[0] / equity * 100.0

def _refusals_(market, *steps, percent: float, **kwargs) -> tuple:
    """Runs a script under a limit.

    Args:
        market: The securities.
        *steps: The script.
        percent: The limit.
        **kwargs: Further settings.
    """
    return _run_(market, *steps, given=(percent, 90.0, DAYS), **{"tickers": ("EURUSD",), **kwargs})

def test_the_limit_refuses_what_raises_the_risk_above_it(market, sessions):
    """What would take the value at risk above the percent of the equity is refused; what lowers it goes even while it stays above, and so does every exit."""
    now = datetime(2023, 1, 3, 5)
    small, large = (_percent_(market, sessions, now, 10_000.0, volume * 1.055, 0.0, 0.0) for volume in (20_000, 30_000))
    percent = (small + large) / 2.0
    system, refused = _refusals_(market, "2 Buy 20000", "5 Buy 10000", "5 BuyLimit 10000 50", "6 Sell 15000", "7 Buy 10000", "8 Close P1", percent=percent)
    assert [name for name, _ in refused] == ["OpenBuyPosition", "OpenBuyLimitOrder"] and all(reason.startswith("VaR ") and reason.endswith(f"% above {percent:g}%") for _, reason in refused)
    assert len(system.book.BuyTrades) == 1 and len(system.book.SellPositions) == 1 and [position.Volume for position in system.book.BuyPositions] == [10_000.0]

def test_what_lowers_the_risk_goes_while_it_is_above(market, sessions):
    """A limit tightened below what is held lets an opposite position and a close go, and nothing on the same side."""
    now = datetime(2023, 1, 3, 5)
    percent = _percent_(market, sessions, now, 10_000.0, 20_000 * 1.055, 0.0, 0.0) * 1.0001 + 0.05
    # The order of the other product, more of the same against the dollar, takes the risk to the limit's edge and beyond it
    system, refused = _refusals_(market, "2 Buy 20000", "5 Increase P1 21000", "20 Sell 5000", "30 Decrease P1 5000", percent=percent)
    assert not any(name.startswith(("OpenSell", "Decrease")) for name, _ in refused)
    assert len(system.book.SellPositions) == 1 and system.book.BuyPositions[0].Volume <= 21_000.0

def test_orders_of_one_instant_count_together(market, sessions):
    """Two orders that would fit one by one do not fit together, and one that waits counts as it would lose."""
    now = datetime(2023, 1, 3, 5)
    small, large = (_percent_(market, sessions, now, 10_000.0, volume * 1.055, 0.0, 0.0) for volume in (20_000, 40_000))
    _, refused = _refusals_(market, "5 Buy 20000", "5 Buy 20000", percent=(small + large) / 2.0)
    assert [name for name, _ in refused] == ["OpenBuyPosition"]
    _, refused = _refusals_(market, "5 BuyLimit 20000 90", "5 SellStop 20000 90", "5 BuyStop 20000 90", percent=(small + large) / 2.0)
    assert [name for name, _ in refused] in (["OpenBuyStopOrder"], ["OpenSellStopOrder", "OpenBuyStopOrder"])

@pytest.mark.parametrize("account", ["Hedged", "Netted"])
def test_a_close_makes_no_room_in_its_own_instant(market, sessions, account):
    """What closes may still be refused and what opens beside it may not, so both must hold: a position turned into one twice its size is refused, into one of its own size it goes."""
    now = datetime(2023, 1, 3, 10)
    given = {"account": ("EUR", 10_000.0, 30.0, None, account)}
    held, turned = _percent_(market, sessions, now, 10_000.0, 20_000 * 1.055, 0.0, 0.0), _percent_(market, sessions, now, 10_000.0, -20_000 * 1.055, 0.0, 0.0)
    percent = max(held, turned) * 1.1
    assert _percent_(market, sessions, now, 10_000.0, -40_000 * 1.055, 0.0, 0.0) > percent
    system, refused = _refusals_(market, "2 Buy 20000", "10 Close P1", "10 Sell 40000", percent=percent, **given)
    assert [name for name, _ in refused] == ["OpenSellPosition"] and not system.book.SellPositions and len(system.book.BuyTrades) == 1
    system, refused = _refusals_(market, "2 Buy 20000", "10 Close P1", "10 Sell 20000", percent=percent, **given)
    assert refused == [] and [position.Volume for position in system.book.SellPositions] == [20_000.0]
    system, refused = _refusals_(market, "2 Buy 20000", "10 Decrease P1 5000", "10 Sell 40000", percent=percent, **given)
    assert [name for name, _ in refused] == ["OpenSellPosition"] and [position.Volume for position in system.book.BuyPositions] == [5_000.0]

def test_closing_one_side_makes_no_room_for_the_other(market, sessions):
    """Of a long and a short that cover each other the short closes while as much is bought: what stays is twice the long, which is refused as it would be on the next bar."""
    now = datetime(2023, 1, 3, 10)
    percent = _percent_(market, sessions, now, 10_000.0, 20_000 * 1.055, 0.0, 0.0) * 1.1
    for second in (10, 11):
        _, refused = _refusals_(market, "2 Buy 20000", "3 Sell 20000", "10 Close P2", f"{second} Buy 20000", percent=percent)
        assert [name for name, _ in refused] == ["OpenBuyPosition"]

def test_the_other_products_count_too(market, sessions):
    """The measure is the account's, so a second product moves with the first or against it."""
    now = datetime(2023, 1, 3, 5)
    alone = _percent_(market, sessions, now, 10_000.0, 40_000 * 1.055, 0.0, 0.0)
    both = _tail_(_results_(sessions, {"EURUSD": (40_000 * 1.055, 0.0, 0.0), "GBPUSD": (40_000 * 1.195, 0.0, 0.0)}, now, DAYS), 90.0)[0] / 100.0
    assert both > alone
    _, refused = _refusals_(market, "5 Buy 40000", percent=(alone + both) / 2.0, tickers=("EURUSD", "GBPUSD"))
    assert [name for name, _ in refused] == ["OpenBuyPosition"]
    _, refused = _refusals_(market, "5 Buy 40000", percent=both * 1.01 + 0.05, tickers=("EURUSD", "GBPUSD"))
    assert refused == []