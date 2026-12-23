"""Tests for `BacktestingAPI`: spread, commission and swap models, the roll schedule, stop levels, currency conversion, intrabar walking and its gate, dataset caching and sharing, account settings, deliverable scoping and the worker payload."""
import pytest
import random

from collections import deque
from datetime import datetime
from types import SimpleNamespace

from Library.Database.Dataframe import np, pl
from Library.Indicator.Indicator import IndicatorAPI
from Library.Book.Book import BookAPI
from Library.Market.Bars import BarsAPI
from Library.Market.Clock import ClockAPI
from Library.Market.Market import MarketAPI
from Library.Market.Price import Direction
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.System.Backtesting import BacktestingAPI, DatasetAPI
from Library.System.Limit import LimitAPI
from Library.System.Learning import LearningAPI
from Library.System.Optimization import OptimizationAPI
from Library.System.System import SystemAPI
from Library.Protocol.Update import UpdateID
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Universe.Contract import CommissionType, CommissionMode, ContractAPI, SpreadType, SwapType, SwapMode
from Library.Utility.Datetime import Weekday, datetime_to_epoch, epoch_to_datetime
from Library.Utility.Math import quantize
from Library.Utility.Progress import ProgressAPI
from Library.Utility.Typing import MISSING

def _table_(size: int) -> BarsAPI:
    """Build a table of minute bars of one tick each.

    Args:
        size: The bars.
    """
    stamps, prices = datetime_to_epoch(datetime(2020, 1, 1)) + 60_000 * np.arange(size, dtype=np.int64), np.linspace(1.1, 1.2, size)
    tape = TapeAPI(Security=1, Stamps=stamps, Asks=prices + 0.0001, Bids=prices, Volumes=np.ones(size))
    return BarsAPI.cut(tape, tape.bars(TimeframeAPI(UID="M1")), SecurityAPI(UID=1), TimeframeAPI(UID="M1"), None, None)

def _clock_(size: int) -> ClockAPI:
    """Build the clock of a run that walks some minute bars of one tick each, after one bar it already knows.

    Args:
        size: The bars walked.
    """
    stamps = datetime_to_epoch(datetime(2020, 1, 1)) + 60_000 * np.arange(size + 1, dtype=np.int64)
    tape = TapeAPI(Security=1, Stamps=stamps, Asks=np.ones(size + 1), Bids=np.ones(size + 1), Volumes=np.ones(size + 1))
    return ClockAPI(tape, {"M1": tape.bars(TimeframeAPI(UID="M1"))}, int(stamps[0]))

def _dataset_(**overrides):
    """Build a dataset with empty defaults.

    Args:
        **overrides: Fields that replace the defaults.

    Returns:
        The dataset.
    """
    bars = overrides.get("ExecutionBars", _table_(0))
    fields = dict(
        WarmupBars={},
        MarketBars={"M1": bars},
        ExecutionBars=bars,
        Clock=_clock_(len(bars)),
        Ticks=TapeAPI.empty(1),
        Conversions=(None, None)
    )
    fields.update(overrides)
    return DatasetAPI(**fields)

def _nights_(engine, entry, exit):
    """Count the swap rolls between two moments.

    Args:
        engine: Test engine.
        entry: Entry moment.
        exit: Exit moment.

    Returns:
        The number of nights charged.
    """
    stamps, days = engine._rolls_
    return int(days[np.searchsorted(stamps, datetime_to_epoch(entry), side="right"):np.searchsorted(stamps, datetime_to_epoch(exit), side="left")].sum())

def _contract_():
    """Build an EURUSD-like contract with swap in pips rolling at 20:59 UTC and triple on Wednesday.

    Returns:
        The contract.
    """
    return ContractAPI(PointSize=0.00001, PipSize=0.0001, LotSize=100000, Commission=45.0, CommissionMode=CommissionMode.BaseAssetPerMillionVolume, SwapLong=-2.445, SwapShort=-0.105, SwapMode=SwapMode.Pips, SwapPeriod=24, SwapTime=1259, SwapExtraDay=Weekday.Wednesday, SwapWeekends=False)

class _Price_:
    """Stub price that wraps a value."""

    def __init__(self, price):
        """Wrap a price.

        Args:
            price: Price value.
        """
        self.Price = price

class _Position_:
    """Stub position with a direction and optional stop levels."""

    def __init__(self, direction, stop_loss=None, take_profit=None):
        """Build the position.

        Args:
            direction: Side of the position.
            stop_loss: Stop loss price, or `None`.
            take_profit: Take profit price, or `None`.
        """
        self.Direction = direction
        self.StopLossPrice = _Price_(stop_loss) if stop_loss is not None else None
        self.TakeProfitPrice = _Price_(take_profit) if take_profit is not None else None

def _engine_(spread=(SpreadType.Accurate, None), commission=(CommissionType.Accurate, None), swap=(SwapType.Accurate, None, None)):
    """Build a bare backtesting engine with a contract, a roll schedule and fee models, and no data.

    Args:
        spread: Spread type and value.
        commission: Commission type and value.
        swap: Swap type, long value and short value.

    Returns:
        The engine.
    """
    engine = object.__new__(BacktestingAPI)
    engine._contract_ = _contract_()
    engine._start_, engine._stop_ = datetime(2015, 1, 1), datetime(2024, 1, 1)
    engine._rolls_ = engine._schedule_()
    engine._rng_ = random.Random(1)
    engine._spread_type_, engine._spread_value_ = spread
    engine._commission_type_, engine._commission_value_ = commission
    engine._swap_type_, engine._swap_long_, engine._swap_short_ = swap
    engine._account_asset_, engine._base_asset_, engine._quote_asset_ = "EUR", "EUR", "USD"
    engine._digits_, engine._account_digits_ = 5, 2
    engine._orders_, engine._relative_, engine._account_stop_out_, engine._trailing_, engine._armed_, engine._margin_calls_ = {}, {}, 0.0, {}, [], ()
    engine._limit_, engine.mandates, engine._mandate_ = LimitAPI({}), [SimpleNamespace(Limit=LimitAPI({}))], 0
    engine._ticking_, engine._openings_, engine._built_, engine._raw_, engine._passed_ = False, deque(), (None, None), None, 0
    return engine

def test_spread_points():
    """A points spread is a fixed number of points above the bid."""
    engine = _engine_(spread=(SpreadType.Points, 2.0))
    assert engine._spread_value_amount_(1.10005, 1.10000) == pytest.approx(2.0 * 0.00001)
    assert engine._effective_ask_bid_(1.10005, 1.10000) == pytest.approx((1.10000 + 2.0 * 0.00001, 1.10000))

def test_spread_percentage():
    """A percentage spread is that percentage of the bid."""
    engine = _engine_(spread=(SpreadType.Percentage, 0.01))
    assert engine._spread_value_amount_(1.2, 1.1) == pytest.approx(0.01 / 100.0 * 1.1)

def test_spread_accurate_takes_the_tape():
    """An accurate spread is the recorded ask minus bid, and prices pass through unchanged."""
    engine = _engine_(spread=(SpreadType.Accurate, None))
    assert engine._spread_value_amount_(1.10005, 1.10000) == pytest.approx(1.10005 - 1.10000)
    assert engine._effective_ask_bid_(1.10005, 1.10000) == (1.10005, 1.10000)

def test_spread_random_bounded_and_reproducible():
    """A random spread stays within its bound and repeats for the same seed."""
    engine = _engine_(spread=(SpreadType.Random, 3.0))
    values = [engine._spread_value_amount_(1.1, 1.1) for _ in range(100)]
    assert all(0.0 <= v <= 3.0 * 0.00001 for v in values)
    assert _engine_(spread=(SpreadType.Random, 3.0))._spread_value_amount_(1.1, 1.1) == values[0]

def test_commission_points():
    """A points commission charges the points on the volume, converted to the account currency."""
    engine = _engine_(commission=(CommissionType.Points, 1.0))
    assert engine._commission_(10000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(10000.0 * (-1.0 * 0.00001) * (1.0 / 1.1))

def test_commission_percentage():
    """A percentage commission charges that percentage of the volume."""
    engine = _engine_(commission=(CommissionType.Percentage, 1.0))
    assert engine._commission_(10000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(-1.0 / 100.0 * 10000.0)

def test_commission_amount():
    """An amount commission charges the same amount per deal."""
    engine = _engine_(commission=(CommissionType.Amount, 5.0))
    assert engine._commission_(10000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(-5.0)

def test_commission_per_unit_is_charged_on_the_volume_in_the_account_currency():
    """A per-unit commission charges on the volume, in the account currency."""
    engine = _engine_(commission=(CommissionType.Units, 0.000035))
    assert engine._commission_(100000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(-3.5)
    assert engine._commission_(250000.0, 150.0, 1.0, 1.0 / 150.0) == pytest.approx(-8.75)

def test_commission_per_lot_is_the_same_amount_on_every_pair():
    """A per-lot commission charges the same amount on every pair."""
    engine = _engine_(commission=(CommissionType.Lots, 3.5))
    assert engine._commission_(100000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(-3.5)
    assert engine._commission_(250000.0, 150.0, 1.0, 1.0 / 150.0) == pytest.approx(-8.75)

def test_commission_accurate_base_per_million():
    """An accurate base-asset-per-million commission follows the contract."""
    engine = _engine_()
    assert engine._commission_(10000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(10000.0 * (-45.0 / 1_000_000) * 1.0)

def test_commission_accurate_per_lot():
    """An accurate per-lot commission follows the contract."""
    engine = _engine_()
    engine._contract_.CommissionMode = CommissionMode.BaseAssetPerOneLot
    assert engine._commission_(100000.0, 1.1, 1.0, 1.0 / 1.1) == pytest.approx(1.0 * -45.0 * 1.0)

def test_commission_accurate_percentage_of_value():
    """An accurate percentage-of-volume commission follows the contract."""
    engine = _engine_()
    engine._contract_.CommissionMode, engine._contract_.Commission = CommissionMode.PercentageOfVolume, 0.01
    assert engine._commission_(10.0, 4000.0, 1.0, 0.9) == pytest.approx(-0.0001 * 10.0 * 4000.0 * 0.9)

def test_commission_minimum_is_charged_per_side_in_its_asset():
    """The minimum commission is charged per side, in its own asset, converted to the account currency."""
    engine = _engine_()
    engine._contract_.CommissionMode, engine._contract_.Commission = CommissionMode.PercentageOfVolume, 0.01
    engine._contract_.MinCommission, engine._contract_.MinCommissionAsset = 4.0, "USD"
    engine._account_asset_, engine._base_asset_, engine._quote_asset_ = "EUR", "US 500", "USD"
    tick = SimpleNamespace(Ask=_Price_(7670.8), Bid=_Price_(7670.6), BidBaseConversion=None, BidQuoteConversion=_Price_(1.0 / 1.1363), Timestamp=SimpleNamespace(DateTime=datetime(2026, 9, 28)))
    assert engine._fee_(1.0, tick) == pytest.approx(-3.52)
    assert engine._fee_(20.0, tick) == pytest.approx(quantize(-0.0001 * 20.0 * 7670.7 / 1.1363))

def test_commission_minimum_through_its_own_conversion():
    """The minimum commission converts through the rates of its own asset's source."""
    engine = _engine_()
    engine._contract_.CommissionMode, engine._contract_.Commission = CommissionMode.PercentageOfVolume, 0.01
    engine._contract_.MinCommission, engine._contract_.MinCommissionAsset = 4.0, "USD"
    engine._account_asset_, engine._base_asset_, engine._quote_asset_ = "CHF", "GERMANY 40", "EUR"
    engine._dataset_ = _dataset_(Conversions=(None, None, _source_([0.80, 0.80, 0.80], [0.79, 0.79, 0.79])))
    tick = SimpleNamespace(Timestamp=SimpleNamespace(DateTime=epoch_to_datetime(150)))
    assert engine._minimum_(tick, 1.0, 0.95) == pytest.approx(4.0 * 0.79)

def test_overnights_zero_when_not_held():
    """A position opened and closed at the same moment is charged no night."""
    engine = _engine_()
    assert _nights_(engine, datetime(2023, 6, 1, 12), datetime(2023, 6, 1, 12)) == 0

def test_overnights_positive_for_multiday():
    """A multi-day position is charged nights."""
    engine = _engine_()
    assert _nights_(engine, datetime(2023, 6, 5, 12), datetime(2023, 6, 9, 12)) > 0

def test_overnights_roll_at_the_contract_swap_time_in_utc_all_year():
    """Nights roll at the contract's swap time in UTC all year, with the triple day charged as three."""
    engine = _engine_()
    assert _nights_(engine, datetime(2015, 4, 1, 21, 0, 0, 303000), datetime(2015, 4, 2, 13, 49)) == 0
    assert _nights_(engine, datetime(2015, 4, 1, 20, 58, 59), datetime(2015, 4, 1, 20, 59, 1)) == 3
    assert _nights_(engine, datetime(2023, 1, 10, 20, 30), datetime(2023, 1, 10, 21, 30)) == 1
    assert _nights_(engine, datetime(2023, 1, 10, 21, 30), datetime(2023, 1, 10, 22, 30)) == 0
    assert _nights_(engine, datetime(2023, 6, 9, 12), datetime(2023, 6, 12, 12)) == 1

def test_no_swap_time_means_no_roll():
    """A contract without a swap time charges no nights."""
    engine = _engine_()
    engine._contract_.SwapTime = None
    engine._rolls_ = engine._schedule_()
    assert _nights_(engine, datetime(2023, 6, 5, 12), datetime(2023, 6, 9, 12)) == 0

def test_skipped_periods_spare_a_position_its_first_charges():
    """A contract's skipped swap periods spare a position its first charges."""
    engine = _engine_()
    engine._contract_.SwapSkip = 1
    engine._rolls_ = engine._schedule_()
    engine._positions_, engine._roll_index_, engine._tick_ = {}, 0, None
    engine._roll_rates_ = np.ones(engine._rolls_[0].size)
    charged = []
    engine.book = SimpleNamespace(charge=lambda position, swap: charged.append(swap))
    position = SimpleNamespace(UID=1, EntryTimestamp=SimpleNamespace(DateTime=datetime(2015, 1, 5, 12)), Direction=Direction.Buy, Volume=10000.0)
    engine._positions_[1] = position
    engine._accrue_(datetime_to_epoch(datetime(2015, 1, 7, 12)))
    assert len(charged) == 1

def test_swap_amount_is_charged_per_day_in_the_account_currency():
    """An amount swap is charged per day, per side, in the account currency."""
    engine = _engine_(swap=(SwapType.Amount, -2.0, -3.0))
    assert engine._swap_amount_(True, 10000.0, 1.1, 2, 0.5) == pytest.approx(-4.0)
    assert engine._swap_amount_(False, 10000.0, 1.1, 3, 0.5) == pytest.approx(-9.0)

def test_swap_zero_intraday():
    """A position held within one day is charged no swap."""
    assert _nights_(_engine_(), datetime(2023, 6, 5, 12), datetime(2023, 6, 5, 18)) == 0

def test_swap_accurate_pips_are_converted_from_the_quote():
    """An accurate swap in pips is converted from the quote currency."""
    engine = _engine_()
    assert engine._swap_amount_(True, 10000.0, 1.1, 1, 1.0 / 1.1) == pytest.approx(10000.0 * -2.445 * 0.0001 / 1.1)
    assert engine._swap_amount_(False, 10000.0, 1.1, 3, 1.0 / 1.1) == pytest.approx(3 * 10000.0 * -0.105 * 0.0001 / 1.1)

def test_swap_points_and_percentage_follow_their_own_terms():
    """Points and percentage swaps follow their own formulas."""
    assert _engine_(swap=(SwapType.Points, -5.0, 2.0))._swap_amount_(True, 10000.0, 1.1, 2, 1.0) == pytest.approx(10000.0 * -5.0 * 0.00001 * 2)
    assert _engine_(swap=(SwapType.Percentage, -3.65, 1.0))._swap_amount_(True, 10000.0, 1.1, 1, 1.0) == pytest.approx(10000.0 * 1.1 * -0.0365 / 365.0)

def test_the_roll_schedule_comes_from_the_contract():
    """The roll schedule follows the contract's weekend and extra-day settings."""
    engine = _engine_()
    engine._contract_.SwapWeekends = True
    engine._rolls_ = engine._schedule_()
    assert _nights_(engine, datetime(2023, 6, 9, 12), datetime(2023, 6, 12, 12)) == 3
    engine._contract_.SwapWeekends, engine._contract_.SwapExtraDay = False, Weekday.Friday
    engine._rolls_ = engine._schedule_()
    assert _nights_(engine, datetime(2023, 6, 9, 12), datetime(2023, 6, 12, 12)) == 3 and _nights_(engine, datetime(2023, 6, 6, 12), datetime(2023, 6, 8, 12)) == 2

def test_stop_level_buy():
    """A buy position stops at its stop loss and takes profit at its take profit, and otherwise reports no level."""
    engine = _engine_()
    buy = _Position_(Direction.Buy, stop_loss=1.0950, take_profit=1.1050)
    assert engine._stop_level_(buy, 1.0951, 1.0949) == (1.0950, UpdateID.StopLossBuyPosition)
    assert engine._stop_level_(buy, 1.1051, 1.1051) == (1.1050, UpdateID.TakeProfitBuyPosition)
    assert engine._stop_level_(buy, 1.1000, 1.1000) == (None, None)

def test_stop_level_sell():
    """A sell position stops at its stop loss and takes profit at its take profit, and otherwise reports no level."""
    engine = _engine_()
    sell = _Position_(Direction.Sell, stop_loss=1.1050, take_profit=1.0950)
    assert engine._stop_level_(sell, 1.1051, 1.1049) == (1.1050, UpdateID.StopLossSellPosition)
    assert engine._stop_level_(sell, 1.0949, 1.0949) == (1.0950, UpdateID.TakeProfitSellPosition)
    assert engine._stop_level_(sell, 1.1000, 1.1000) == (None, None)

def test_levels_are_rounded_to_the_point_as_the_live_server_stores_them():
    """Stop and target prices are rounded to the point, as the live server stores them."""
    engine = _engine_()
    assert engine._round_(1.12136 - engine._span_pips_(1.7724283098326823)) == 1.12118
    assert engine._round_(1.12126 + engine._span_pips_(2.9961218523695963)) == 1.12156
    assert [engine._round_(price) for price in (1.12136, 1.1216221937282844, 1.1215974515231546, 1.1209256811974833)] == [1.12136, 1.12162, 1.1216, 1.12093]
    assert engine._stop_level_(_Position_(Direction.Buy, stop_loss=engine._round_(1.05157 - engine._span_pips_(1.4))), 1.05151, 1.05143) == (1.05143, UpdateID.StopLossBuyPosition)

def test_a_tick_bar_keeps_the_ask_extremes_where_the_spread_widens():
    """A tick bar keeps the ticks that hold the ask extremes, including where the spread widens."""
    bids = np.array([1.1000, 1.1002, 1.1001, 1.0999, 1.1000, 1.1003, 1.1001, 1.1002, 1.1000, 1.1001])
    asks = bids + np.array([0.2, 0.2, 1.5, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2]) / 1000
    tape = TapeAPI(Security=1, Stamps=np.arange(10, dtype=np.int64) * 1000, Asks=asks, Bids=bids, Volumes=np.ones(10))
    points = BacktestingAPI._points_(tape, tape.bars(TimeframeAPI(UID="T5")))
    assert (points.Stamps // 1000).tolist() == [0, 1, 2, 3, 4, 5, 8, 9]

class _ConvTick_:
    """Stub tick with ask, bid and optional conversion rates."""

    def __init__(self, ask, bid, abc=None, bbc=None, aqc=None, bqc=None):
        """Build the tick.

        Args:
            ask: Ask price.
            bid: Bid price.
            abc: Ask base conversion, or `None`.
            bbc: Bid base conversion, or `None`.
            aqc: Ask quote conversion, or `None`.
            bqc: Bid quote conversion, or `None`.
        """
        self.Ask = _Price_(ask)
        self.Bid = _Price_(bid)
        self.AskBaseConversion = _Price_(abc) if abc is not None else None
        self.BidBaseConversion = _Price_(bbc) if bbc is not None else None
        self.AskQuoteConversion = _Price_(aqc) if aqc is not None else None
        self.BidQuoteConversion = _Price_(bqc) if bqc is not None else None

def test_conversions_uses_stored_bid_fields():
    """Conversions read the bid fields stored on the tick."""
    engine = _engine_()
    tick = _ConvTick_(1.06929, 1.06927, abc=1.0, bbc=1.0, aqc=0.93522, bqc=0.93520)
    base, quote = engine._conversions_(tick)
    assert base == pytest.approx(1.0)
    assert quote == pytest.approx(0.93520)

def test_conversions_fallback_is_bid_side():
    """Without stored conversions the engine falls back to the tick's bid side."""
    engine = _engine_()
    base, quote = engine._conversions_(_ConvTick_(1.10005, 1.10000))
    assert base == pytest.approx(1.0)
    assert quote == pytest.approx(1.0 / 1.10005)

def _source_(asks: list, bids: list) -> tuple:
    """Build a conversion source of three ticks.

    Args:
        asks: Ask prices.
        bids: Bid prices.

    Returns:
        The tape and a flag that it is not inverted.
    """
    stamps = np.array([100, 200, 300], dtype=np.int64)
    return TapeAPI(Security=2, Stamps=stamps, Asks=np.array(asks), Bids=np.array(bids), Volumes=np.ones(3)), False

def _conversion_engine_(base=([0.80, 0.81, 0.82], [0.79, 0.80, 0.81]), quote=([0.90, 0.91, 0.92], [0.89, 0.90, 0.91])):
    """Build an engine that needs conversion, with base and quote sources.

    Args:
        base: Asks and bids of the base source.
        quote: Asks and bids of the quote source.

    Returns:
        The engine.
    """
    engine = _engine_()
    engine._needs_conversion_ = True
    engine._dataset_ = _dataset_(Conversions=(_source_(*base), _source_(*quote)))
    return engine

def test_conversion_at_without_a_source_is_one():
    """Without conversion sources every rate is one."""
    engine = _engine_()
    engine._dataset_ = _dataset_()
    assert engine._conversion_at_(150) == (1.0, 1.0, 1.0, 1.0)

def test_conversion_at_inverts_an_inverse_source():
    """An inverse source is inverted into the rate."""
    engine = _engine_()
    engine._dataset_ = _dataset_(Conversions=(None, (_source_([1.25, 1.25, 1.25], [1.0, 1.0, 1.0])[0], True)))
    assert engine._conversion_at_(200) == pytest.approx((1.0, 1.0, 1.0, 0.8))

def test_conversion_at_indexes_latest_at_or_before():
    """A conversion reads the latest tick at or before the stamp."""
    engine = _conversion_engine_()
    assert engine._conversion_at_(200) == pytest.approx((0.81, 0.80, 0.91, 0.90))
    assert engine._conversion_at_(250) == pytest.approx((0.81, 0.80, 0.91, 0.90))
    assert engine._conversion_at_(300) == pytest.approx((0.82, 0.81, 0.92, 0.91))

def test_conversion_at_before_first_tick_is_none():
    """A stamp before the first tick has no rate."""
    engine = _conversion_engine_()
    assert engine._conversion_at_(50) == (None, None, None, None)

def test_a_conversion_kept_only_at_the_walked_stamps_reads_the_same_rates():
    """A conversion reduced to the walked stamps reads the same rates as the full one."""
    source = TapeAPI(Security=2, Stamps=np.array([100, 150, 300], dtype=np.int64), Asks=np.array([0.80, 0.81, 0.82]), Bids=np.array([0.79, 0.80, 0.81]), Volumes=np.ones(3))
    stamps = np.array([90, 120, 150, 299, 300], dtype=np.int64)
    reduced = BacktestingAPI._reduce_((source, True), stamps)
    for stamp in stamps.tolist():
        full, kept = TapeAPI.rates(np.array([stamp]), (source, True)), TapeAPI.rates(np.array([stamp]), reduced)
        assert np.array_equal(full[0], kept[0], equal_nan=True) and np.array_equal(full[1], kept[1], equal_nan=True)
    assert BacktestingAPI._reduce_(None, stamps) is None

def test_conversion_at_nan_falls_back_to_none():
    """A NaN ask or bid reads as `None`, while the other side still reads."""
    engine = _conversion_engine_(base=([np.nan, 0.81, 0.82], [0.79, 0.80, 0.81]), quote=([np.nan, 0.91, 0.92], [0.89, 0.90, 0.91]))
    assert engine._conversion_at_(100) == (None, 0.79, None, 0.89)

def test_tick_conversions_account_is_base_uses_raw():
    """When the account asset is the base, the conversions come from the tick's own prices."""
    engine = _engine_()
    engine._needs_conversion_ = False
    assert engine._tick_conversions_(0, 1.10005, 1.10000) == pytest.approx((1.0, 1.0, 1.0 / 1.10000, 1.0 / 1.10005))

def test_tick_conversions_account_is_quote_uses_raw():
    """When the account asset is the quote, the conversions come from the tick's own prices."""
    engine = _engine_()
    engine._account_asset_, engine._base_asset_, engine._quote_asset_ = "USD", "GBP", "USD"
    engine._needs_conversion_ = False
    assert engine._tick_conversions_(0, 1.30010, 1.30000) == pytest.approx((1.30010, 1.30000, 1.0, 1.0))

def test_commission_accurate_is_rounded_half_up_per_deal():
    """An accurate commission is rounded half up per deal."""
    engine = _engine_()
    raw = engine._commission_(7000.0, 1.1, 1.0, 1.0 / 1.1)
    assert raw == pytest.approx(7000.0 * (-45.0 / 1_000_000) * 1.0)
    assert quantize(raw) == pytest.approx(-0.32)

def test_a_partial_close_takes_the_rounded_share_of_its_lot_fee():
    """Partial closes take rounded shares of a lot's fee that add up to the whole fee."""
    engine = _engine_()
    engine._lots_ = {7: [[datetime(2026, 9, 29), 1.13693, 10000.0, -0.45, 0.0]]}
    position = SimpleNamespace(UID=7)
    first = engine._consume_(position, 5000.0)
    second = engine._consume_(position, 5000.0)
    assert (first[2], second[2]) == (pytest.approx(-0.23), pytest.approx(-0.22)) and not engine._lots_[7]

def _walk_engine_():
    """Build an engine with no positions and no armed price levels.

    Returns:
        The engine.
    """
    engine = _engine_()
    engine._positions_ = {}
    engine._ask_above_ = engine._ask_below_ = engine._bid_above_ = engine._bid_below_ = None
    engine._equity_below_ = {}
    return engine

def test_effective_bounds_accurate_is_raw_ask():
    """With an accurate spread the effective bounds are the raw ask and bid."""
    engine = _walk_engine_()
    ask, bid = np.array([1.10002, 1.10502]), np.array([1.10000, 1.10500])
    eb, ask_low, ask_high = engine._effective_bounds_(ask, bid)
    assert eb.tolist() == bid.tolist()
    assert ask_low.tolist() == ask.tolist() and ask_high.tolist() == ask.tolist()

def test_nothing_is_reachable_when_nothing_is_armed():
    """No tick is reachable when no position or level is armed."""
    engine = _walk_engine_()
    bid = np.array([1.10000, 1.10500, 1.09500])
    eb, ask_low, ask_high = engine._effective_bounds_(bid + 0.00002, bid)
    assert not np.any(engine._reachable_(eb, eb, ask_low, ask_high))

def test_only_the_ticks_that_reach_a_buy_stop_are_walked():
    """Only the ticks that reach a buy position's stop are reachable."""
    engine = _walk_engine_()
    engine._positions_ = {1: _Position_(Direction.Buy, stop_loss=1.10000)}
    bid = np.array([1.10100, 1.10000, 1.10050])
    eb, ask_low, ask_high = engine._effective_bounds_(bid + 0.00002, bid)
    assert engine._reachable_(eb, eb, ask_low, ask_high).tolist() == [False, True, False]

def _bar_(asks: np.ndarray, bids: np.ndarray) -> SimpleNamespace:
    """Build a stub bar marked by the extremes of the given prices.

    Args:
        asks: Ask prices of the bar's ticks.
        bids: Bid prices of the bar's ticks.

    Returns:
        The bar.
    """
    return SimpleNamespace(marks=lambda: SimpleNamespace(LowAsk=float(asks.min()), LowBid=float(bids.min()), HighAsk=float(asks.max()), HighBid=float(bids.max())))

@pytest.mark.parametrize("spread", [(SpreadType.Accurate, None), (SpreadType.Points, 7.0), (SpreadType.Percentage, 0.01), (SpreadType.Random, 5.0)])
def test_the_auto_gate_skips_a_bar_only_when_no_tick_of_it_would_be_walked(spread):
    """On random bars and levels the gate walks a bar exactly when one of its ticks is reachable, for every spread type.

    Args:
        spread: Spread type and value.
    """
    generator = np.random.default_rng(7)
    engine = _walk_engine_()
    engine._spread_type_, engine._spread_value_ = spread
    for _ in range(400):
        bids = np.round(1.1 + np.cumsum(generator.normal(0, 0.0002, 50)), 5)
        asks = np.round(bids + generator.integers(0, 30, 50) / 100000, 5)
        level = float(np.round(1.1 + generator.normal(0, 0.003), 5))
        engine._positions_, engine._ask_above_, engine._bid_below_ = {}, None, None
        match int(generator.integers(0, 4)):
            case 0: engine._positions_ = {1: _Position_(Direction.Buy, stop_loss=level, take_profit=level + 0.004)}
            case 1: engine._positions_ = {1: _Position_(Direction.Sell, stop_loss=level, take_profit=level - 0.004)}
            case 2: engine._ask_above_ = level
            case _: engine._bid_below_ = level
        bid, ask_low, ask_high = engine._effective_bounds_(asks, bids)
        assert engine._gate_(_bar_(asks, bids)) == bool(np.any(engine._reachable_(bid, bid, ask_low, ask_high)))

def test_a_finer_bar_is_walked_open_then_its_extremes_in_time_then_close():
    """A finer bar is walked from its open through its extremes in time order to its close."""
    tape = TapeAPI(Security=1, Stamps=np.arange(10, dtype=np.int64) * 1000, Asks=np.arange(10) / 10 + 1.0, Bids=np.arange(10) / 10 + 0.9, Volumes=np.ones(10))
    bars = pl.DataFrame({"Open": [0, 5], "HighAsk": [3, 9], "HighBid": [1, 9], "LowAsk": [2, 6], "LowBid": [2, 7], "Close": [4, 9]})
    points = BacktestingAPI._points_(tape, bars)
    assert (points.Stamps // 1000).tolist() == [0, 1, 2, 3, 4, 5, 6, 7, 9]
    assert points.Asks.tolist() == tape.Asks[[0, 1, 2, 3, 4, 5, 6, 7, 9]].tolist()

def test_a_run_with_nothing_open_builds_no_tick_until_one_is_read(monkeypatch):
    """Walking bars with nothing open builds no tick; the tick that prices an action is the next bar's open, and the last bar's close at the end.

    Args:
        monkeypatch: Pytest fixture that counts the ticks built.
    """
    built, build = [], TickAPI.__post_init__
    monkeypatch.setattr(TickAPI, "__post_init__", lambda self, *args: built.append(1) or build(self, *args))
    engine, bars = _walk_engine_(), _table_(30)
    engine._dataset_, engine._timeframe_ = _dataset_(ExecutionBars=bars), TimeframeAPI(UID="M1")
    engine.book = BookAPI()
    engine._timeframes_, engine._markets_, engine._auto_, engine._resolution_, engine._tag_ = {"Market": engine._timeframe_}, (), False, engine._timeframe_, None
    engine._roll_index_, engine._segmented_, engine._uid_queue_, engine._arg_queue_ = engine._rolls_[0].size, False, deque(), deque()
    walk, seen = engine._traverse_(ProgressAPI(30, label="Test", unit="bars"), False), []
    for index, _ in enumerate(walk):
        if index in (3, 29): seen.append((len(built), engine._tick_.Bid.Price, engine._tick_ is engine._tick_, len(built)))
    assert index == 29 and seen == [(0, bars[4].marks().Bid, True, 1), (1, bars[29].marks().Bid, True, 2)]

def test_a_run_builds_only_the_columns_its_strategy_reads(monkeypatch):
    """A run whose strategy reads closes and an average builds the close of its bars and no other column.

    Args:
        monkeypatch: Pytest fixture that records the columns built.
    """
    built, column = [], BarsAPI.column
    monkeypatch.setattr(BarsAPI, "column", lambda self, name: built.append(name) or column(self, name))
    stamps = datetime_to_epoch(datetime(2024, 3, 5)) + 5000 * np.arange(3000, dtype=np.int64)
    bids = 1.1 + np.random.default_rng(3).integers(-5, 6, 3000).cumsum() / 100_000
    tape, timeframe = TapeAPI(Security=1, Stamps=stamps, Asks=bids + 0.0001, Bids=bids, Volumes=np.ones(3000)), TimeframeAPI(UID="M1")
    indexes = tape.bars(timeframe)
    bars = BarsAPI.cut(tape, indexes[50:], SecurityAPI(UID=1), timeframe, None, None)
    engine = _engine_()
    engine.markets, engine.indicators = {"Market": MarketAPI()}, {"Market": IndicatorAPI(technical={"Average": ["SMA", 10]})}
    engine._reveal_("Market", tape.materialize(indexes[:50], timeframe, None, None), bars, {})
    built.clear()
    market, average, closes = engine.markets["Market"], engine.indicators["Market"].Technical.Average.Result, tape.Bids[indexes["Close"].to_numpy()]
    for index, bar in enumerate(bars):
        market.update_data(bar)
        assert market.ClosePoints.BidTick.Bid.last() == bar.marks().Bid and average.last() == pytest.approx(closes[index + 41:index + 51].mean())
    assert set(built) <= {"ClosePoint.BidTick.Bid"} and index == len(bars) - 1 > 150

def test_auto_walks_nothing_in_a_bar_the_gate_closes(monkeypatch):
    """In auto resolution a bar the gate closes is skipped and counted.

    Args:
        monkeypatch: Pytest fixture that closes the gate.
    """
    engine = _walk_engine_()
    engine._auto_, engine._resolution_, engine._descended_, engine._skipped_ = True, None, 0, 0
    monkeypatch.setattr(engine, "_gate_", lambda bar: False)
    assert list(engine._intrabar_source_(None)) == [] and engine._skipped_ == 1

class _LogStub_:
    """Logger that discards every message."""

    def info(self, fn):
        """Discard an info message.

        Args:
            fn: Lazy message.
        """
        pass

    def debug(self, fn):
        """Discard a debug message.

        Args:
            fn: Lazy message.
        """
        pass

def _preload_stub_(window: int = 20):
    """Build an engine with only the state that preloading reads.

    Args:
        window: Warmup window in bars.

    Returns:
        The engine.
    """
    engine = object.__new__(BacktestingAPI)
    engine._injected_ = None
    engine._windows_ = {"D1": window}
    engine._security_ = type("S", (), {"UID": 1, "Contract": None})()
    engine._timeframe_ = type("T", (), {"UID": "D1"})()
    engine._timeframes_, engine._mandate_timeframes_, engine._mandate_, engine._markets_, engine._foreign_ = {}, (engine._timeframe_,), 0, (), []
    engine._start_ = datetime(2023, 1, 1)
    engine._stop_ = datetime(2024, 1, 1)
    engine._resolution_, engine._auto_ = type("R", (), {"UID": "T1"})(), True
    engine._account_asset_, engine._bridge_ = "EUR", MISSING
    engine._log_ = _LogStub_()
    return engine

def _loaded_(bars: BarsAPI) -> tuple:
    """Build the result of a tape load.

    Args:
        bars: The bar before the walk and the execution bars.

    Returns:
        The tuple that `_load_tape_` returns.
    """
    later = bars.slice(1)
    return _clock_(len(later)), {"D1": bars.slice(0, 1)}, {"D1": later}, later, TapeAPI.empty(1), (None, None), None, {}

def test_preload_cache_reuses_across_instances(monkeypatch):
    """Engines with the same range and window share one preloaded dataset, and a different range loads again.

    Args:
        monkeypatch: Pytest fixture that stubs the loaders.
    """
    BacktestingAPI._PRELOAD_CACHE_.clear()
    BacktestingAPI._TAPE_CACHE_.clear()
    bars = _table_(3)
    monkeypatch.setattr(BacktestingAPI, "_load_warmup_", lambda self, timeframe, known, histories: None)
    calls = []
    monkeypatch.setattr(BacktestingAPI, "_load_tape_", lambda self: (calls.append(1), _loaded_(bars))[1])
    first, second = _preload_stub_(), _preload_stub_()
    first._preload_()
    second._preload_()
    assert len(calls) == 1
    assert first._dataset_ is second._dataset_
    assert len(first._dataset_.ExecutionBars) == 2 and first._dataset_.ExecutionBars[0].marks().Bid == bars[1].marks().Bid
    third = _preload_stub_()
    third._start_ = datetime(2022, 1, 1)
    third._preload_()
    assert len(calls) == 2
    BacktestingAPI._PRELOAD_CACHE_.clear()

def test_preload_rebuilds_per_window_but_loads_the_tape_once(monkeypatch):
    """A different warmup window rebuilds the dataset but reuses the loaded tape.

    Args:
        monkeypatch: Pytest fixture that stubs the loaders.
    """
    BacktestingAPI._PRELOAD_CACHE_.clear()
    BacktestingAPI._TAPE_CACHE_.clear()
    bars = _table_(3)
    windows = []
    monkeypatch.setattr(BacktestingAPI, "_load_warmup_", lambda self, timeframe, known, histories: windows.append(self._windows_["D1"]))
    tapes = []
    monkeypatch.setattr(BacktestingAPI, "_load_tape_", lambda self: (tapes.append(1), _loaded_(bars))[1])
    narrow, wide = _preload_stub_(20), _preload_stub_(30)
    narrow._preload_()
    wide._preload_()
    assert windows == [20, 30]
    assert narrow._dataset_ is not wide._dataset_
    assert len(tapes) == 1
    assert narrow._dataset_.Ticks is wide._dataset_.Ticks and np.shares_memory(narrow._dataset_.ExecutionBars.Bids, wide._dataset_.ExecutionBars.Bids)
    BacktestingAPI._PRELOAD_CACHE_.clear()
    BacktestingAPI._TAPE_CACHE_.clear()

def test_preload_injects_dataset_without_loading(monkeypatch):
    """An injected dataset is used without any load.

    Args:
        monkeypatch: Pytest fixture that stubs the loaders.
    """
    BacktestingAPI._PRELOAD_CACHE_.clear()
    calls = []
    monkeypatch.setattr(BacktestingAPI, "_load_warmup_", lambda self, timeframe, known, histories: calls.append("bars"))
    monkeypatch.setattr(BacktestingAPI, "_load_tape_", lambda self: calls.append("tape"))
    ticks = TapeAPI.empty(1)
    bars = _table_(3)
    dataset = _dataset_(ExecutionBars=bars, Ticks=ticks)
    engine = _preload_stub_()
    engine._injected_ = dataset
    engine._preload_()
    assert calls == []
    assert engine._dataset_ is dataset
    assert engine._dataset_.ExecutionBars is bars
    assert engine._dataset_.Ticks is ticks

def test_a_run_that_fans_out_publishes_its_tapes_once_and_reads_them_itself(monkeypatch):
    """A run that fans out publishes its tapes once and reads them from the shelf itself.

    Args:
        monkeypatch: Pytest fixture that stubs the share.
    """
    shares = []
    class _Share_:
        """Stub share that serves one tape."""

        def tapes(self) -> dict:
            """Serve the shared tapes.

            Returns:
                The tapes by security.
            """
            return {1: "Shared"}
    def share(self, start, stop):
        """Record the shared range.

        Args:
            self: Engine.
            start: Start of the range.
            stop: End of the range.

        Returns:
            The stub share.
        """
        shares.append((start, stop))
        return _Share_()
    monkeypatch.setattr(BacktestingAPI, "_share_", share)
    engine = _preload_stub_()
    engine._shared_, engine._shelf_, engine._range_start_, engine._range_stop_ = None, {2: "Conversion"}, engine._start_, engine._stop_
    assert engine._shelve_() is engine._shelve_()
    assert shares == [(engine._start_, engine._stop_)] and engine._shelf_ == {2: "Conversion", 1: "Shared"}
    assert not BacktestingAPI._spawns_(engine)

def test_every_offline_system_publishes_its_run_files_through_the_system():
    """Backtesting, optimization and learning all use the base system's publishing."""
    assert BacktestingAPI._publish_ is SystemAPI._publish_ and OptimizationAPI._publish_ is SystemAPI._publish_ and LearningAPI._publish_ is SystemAPI._publish_

def test_no_offline_system_shadows_a_private_method_of_its_engine():
    """No optimization or learning method shadows a private method of the engine or the system, except the documented overrides."""
    engine = {name for name in vars(BacktestingAPI) if name.startswith("_") and name.endswith("_") and not name.startswith("__") and callable(vars(BacktestingAPI)[name])}
    system = {name for name in vars(SystemAPI) if name.startswith("_") and name.endswith("_") and not name.startswith("__") and callable(vars(SystemAPI)[name])}
    for child in (OptimizationAPI, LearningAPI):
        shadowed = {name for name in vars(child) if name in engine | system and name not in {"_connect_", "_disconnect_", "_spawns_", "_worker_", "_workspace_", "_analysis_", "_fitness_", "_replay_", "_report_"}}
        assert not shadowed, (child.__name__, sorted(shadowed))

class _Known_:
    """Stub table of the bars known when a walk starts."""

    def __init__(self, stamps: list) -> None:
        """Hold the bars, each closing at its own open.

        Args:
            stamps: Their opens.
        """
        self.Labels = np.array(stamps, dtype=np.int64)

    def __len__(self) -> int:
        """Count the bars."""
        return self.Labels.size

    def frame(self) -> pl.DataFrame:
        """Build the frame of the bars."""
        return pl.DataFrame({"Timestamp": self.Labels, "Close": self.Labels.astype(float)})

def test_a_published_history_serves_every_window_without_a_read(monkeypatch):
    """A published history serves any warmup window without a database read.

    Args:
        monkeypatch: Pytest fixture that forbids the read.
    """
    history = pl.DataFrame({"Timestamp": [1, 2, 3, 4, 5], "Close": [1.0, 2.0, 3.0, 4.0, 5.0]})
    monkeypatch.setattr(TapeAPI, "before", classmethod(lambda cls, *args, **kwargs: pytest.fail("Read the database")))
    engine, histories = _preload_stub_(3), {}
    engine._history_ = {("D1", engine._start_): (history, 5)}
    assert engine._load_warmup_(engine._timeframe_, _Known_([6]), histories)["Close"].to_list() == [4.0, 5.0, 6.0]
    engine._windows_ = {"D1": 5}
    assert engine._load_warmup_(engine._timeframe_, _Known_([6]), histories)["Close"].to_list() == [2.0, 3.0, 4.0, 5.0, 6.0]
    assert histories["D1"][0] is history

def test_a_start_without_a_published_history_reads_its_own(monkeypatch):
    """A start without a published history reads its own warmup from the database.

    Args:
        monkeypatch: Pytest fixture that stubs the read.
    """
    history = pl.DataFrame({"Timestamp": [4, 5], "Close": [4.0, 5.0]})
    reads = []
    def before(cls, db, security, timeframe, stop, count, **kwargs):
        """Record the read and return a stub history.

        Args:
            cls: Tape class.
            db: Database.
            security: Security.
            timeframe: Timeframe.
            stop: End of the read.
            count: Number of bars.
            **kwargs: Remaining arguments.

        Returns:
            A stub that materializes the history and `None`.
        """
        reads.append((stop, count))
        return SimpleNamespace(materialize=lambda bars, timeframe: history), None
    monkeypatch.setattr(TapeAPI, "before", classmethod(before))
    engine = _preload_stub_(3)
    engine._history_, engine._db_, engine._readers_, engine._shelf_ = {("D1", datetime(2020, 1, 1)): (history, 5)}, None, 1, {}
    assert engine._load_warmup_(engine._timeframe_, _Known_([6]), {})["Close"].to_list() == [4.0, 5.0, 6.0]
    assert reads == [(engine._start_, 2)]

def test_the_bars_that_open_after_the_start_join_the_warmup_beyond_its_window():
    """The warmup keeps its window of bars that open before the start, and the ones known later follow them."""
    engine, late = _preload_stub_(2), datetime_to_epoch(datetime(2023, 1, 2))
    engine._history_ = {("D1", engine._start_): (pl.DataFrame({"Timestamp": [4, 5], "Close": [4.0, 5.0]}), 2)}
    assert engine._load_warmup_(engine._timeframe_, _Known_([6, late]), {})["Timestamp"].to_list() == [5, 6, late]

def test_extract_inject_round_trips_state():
    """A dataset extracted from one engine and injected into another is used as is."""
    ticks = TapeAPI.empty(1)
    bars = _table_(3)
    source = _preload_stub_()
    source._dataset_ = _dataset_(ExecutionBars=bars, Ticks=ticks)
    target = _preload_stub_()
    target.inject(source.extract())
    target._preload_()
    assert target._dataset_ is source._dataset_
    assert target._dataset_.ExecutionBars is bars
    assert target._dataset_.Ticks is ticks

def test_auto_fee_types_resolve_to_accurate():
    """Accurate fee types are kept and the resolution is left unset."""
    engine = BacktestingAPI(
        strategy=type("Strategy", (), {}),
        security=object(),
        timeframe=object(),
        resolution=MISSING,
        parameters=object(),
        start="2023-01-01",
        stop="2024-01-01",
        account=("EUR", 10000.0, 30.0),
        spread=(SpreadType.Accurate, MISSING),
        commission=(CommissionType.Accurate, MISSING),
        swap=(SwapType.Accurate, MISSING, MISSING),
        report=False,
        export=False
    )
    assert engine._spread_type_ == SpreadType.Accurate
    assert engine._commission_type_ == CommissionType.Accurate
    assert engine._swap_type_ == SwapType.Accurate
    assert engine._resolution_arg_ is MISSING

def test_an_account_type_is_left_to_the_strategy_unless_its_settings_name_one():
    """The account type stays unset unless the account settings name one, and the digits are taken from the settings when given."""
    from Library.Book.Account import AccountType
    def engine(account):
        """Build an engine for the given account settings.

        Args:
            account: Account settings tuple.

        Returns:
            The engine.
        """
        return BacktestingAPI(strategy=type("Strategy", (), {}), security=object(), timeframe=object(), resolution=MISSING, parameters=object(), start="2023-01-01", stop="2024-01-01", account=account, spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False)
    assert engine(("EUR", 10000.0, 30.0))._account_type_ is MISSING and engine(("EUR", 10000.0, 30.0, None, None))._account_type_ is MISSING
    netted = engine(("EUR", 10000.0, 30.0, None, "Netted"))
    assert netted._account_type_ is AccountType.Netted and netted._bridge_ is MISSING and netted._account_digits_ is MISSING
    assert engine(("JPY", 1500000.0, 30.0, None, "Hedged", 0))._account_digits_ == 0
    assert engine(("EUR", 10000.0, 30.0, None, "Hedged", None))._account_digits_ is MISSING

def test_money_is_rounded_to_the_account_currencys_digits():
    """Money is rounded to the digits of the account currency."""
    engine = _engine_()
    tick = _ConvTick_(1.06896, 1.06886, abc=140.023, bbc=140.003)
    engine._account_digits_ = 0
    assert engine._fee_(26000.0, tick) == -164.0
    engine._account_digits_ = 2
    assert engine._fee_(26000.0, tick) == -163.8

def _artifact_stub_(report=False, export=False, plot=False) -> BacktestingAPI:
    """Build an engine with only the deliverable flags and a logger.

    Args:
        report: Whether the report is on.
        export: Whether the export is on.
        plot: Whether the plots are on.

    Returns:
        The engine.
    """
    engine = object.__new__(BacktestingAPI)
    engine._reporting_, engine._exporting_, engine._plotting_ = report, export, plot
    engine._log_ = LoggingAPI()
    return engine

def test_deliverables_scopes_the_flags_and_restores_them():
    """`deliverables` sets the flags inside its block and restores them afterwards."""
    engine = _artifact_stub_()
    with engine.deliverables(True, True, False):
        assert (engine._reporting_, engine._exporting_, engine._plotting_) == (True, True, False)
    assert (engine._reporting_, engine._exporting_, engine._plotting_) == (False, False, False)

def test_deliverables_restores_even_when_the_block_raises():
    """`deliverables` restores the flags when its block raises."""
    engine = _artifact_stub_()
    with pytest.raises(RuntimeError):
        with engine.deliverables(True, True, True): raise RuntimeError("boom")
    assert (engine._reporting_, engine._exporting_, engine._plotting_) == (False, False, False)

def test_quieted_lowers_both_sinks_when_nothing_is_delivered():
    """`quieted` lowers both log sinks to warning when nothing is delivered, and restores them afterwards."""
    engine = _artifact_stub_()
    console, file = engine._log_.console.Level, engine._log_.file.Level
    with engine.quieted():
        assert engine._log_.console.Level == VerboseLevel.Warning
        assert engine._log_.file.Level == VerboseLevel.Warning
    assert (engine._log_.console.Level, engine._log_.file.Level) == (console, file)

def test_quieted_stays_transparent_while_delivering():
    """`quieted` leaves the log levels unchanged while a deliverable is on."""
    engine = _artifact_stub_(report=True)
    console, file = engine._log_.console.Level, engine._log_.file.Level
    with engine.quieted():
        assert (engine._log_.console.Level, engine._log_.file.Level) == (console, file)

def test_a_worker_payload_carries_the_contract_and_the_whole_account_and_the_worker_pins_it(monkeypatch):
    """A worker payload carries the contract and the whole account, and the worker pins the contract to the security it resolves.

    Args:
        monkeypatch: Pytest fixture that stubs the database and universe lookups.
    """
    from types import SimpleNamespace
    from Library.Universe.Contract import ContractAPI
    from Library.Book.Account import AccountType, MarginMode, StopOutMode
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    import Library.System.Backtesting as module
    parent = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-9.0)).Contract
    engine = SimpleNamespace(_strategy_="Trend", _security_=SimpleNamespace(_provider_=parent._owner_.Provider, _ticker_=parent._owner_.Ticker, Contract=parent), _timeframe_=SimpleNamespace(UID="H1"),
                             _account_asset_="EUR", _bridge_=MISSING, _account_type_=AccountType.Hedged, _account_digits_=2, _account_balance_=10000.0, _account_leverage_=30.0, _account_stop_out_=30.0, _account_margin_=MarginMode.Sum, _stop_out_mode_=StopOutMode.Loss, _margin_calls_=(100.0, 60.0), _spread_type_=SpreadType.Accurate, _spread_value_=None, _spread_seed_=None,
                             _commission_type_=CommissionType.Accurate, _commission_value_=None, _swap_type_=SwapType.Accurate, _swap_long_=None, _swap_short_=None, _risk_free_=0.02)
    payload = BacktestingAPI._dispatch_(engine, SimpleNamespace(data={}), datetime(2023, 1, 1), datetime(2024, 1, 1))
    assert payload["contract"] == parent.snapshot() and payload["risk_free"] == 0.02 and payload["account"][5:] == (2, 30.0, "Sum", "Loss", (100.0, 60.0))
    stored = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-2.445)).Contract
    class _Database_:
        """Stub database context that connects to nothing."""

        def __init__(self, **kwargs):
            """Accept and ignore the connection arguments.

            Args:
                **kwargs: Connection arguments.
            """
            pass
        def __enter__(self):
            """Enter the context.

            Returns:
                The stub.
            """
            return self
        def __exit__(self, *exc):
            """Leave the context without suppressing errors.

            Args:
                *exc: Exception information.

            Returns:
                `False`.
            """
            return False
    monkeypatch.setattr(module, "PostgresDatabaseAPI", _Database_)
    monkeypatch.setattr(module, "SecurityAPI", lambda **kwargs: SimpleNamespace(Contract=stored))
    monkeypatch.setattr(module, "TimeframeAPI", lambda **kwargs: SimpleNamespace(UID=kwargs["UID"]))
    security, timeframe = BacktestingAPI._resolve_(payload)
    assert security.Contract.SwapLong == -9.0 and timeframe.UID == "H1"