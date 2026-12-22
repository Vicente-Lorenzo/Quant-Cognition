"""Tests of indicators computed over a whole run ahead of it: they must equal the streamed ones to the last bit, at every bar."""
import pytest

from Library.Database.Dataframe import np, pl
from Library.Indicator.Indicator import IndicatorAPI, IndicatorMode
from Library.Indicator.Technical.Technical import TechnicalAPI
from Library.Market.Cursor import CursorAPI
from Library.Market.Market import MarketAPI

def _bars_(size: int) -> pl.DataFrame:
    """Builds the columns the indicators read, from a random walk.

    Args:
        size: The bars.
    """
    random = np.random.default_rng(5)
    closes = 1.1 + random.integers(-90, 91, size).cumsum() / 100_000
    # The closes stand still for a while, where a ratio of moves has nothing to divide by
    closes[size // 2:size // 2 + 30] = closes[size // 2]
    highs, lows = closes + random.integers(0, 60, size) / 100_000, closes - random.integers(0, 60, size) / 100_000
    return pl.DataFrame({"Timeframe": ["M1"] * size, "HighPoint.BidTick.Bid": highs, "LowPoint.BidTick.Bid": lows, "ClosePoint.BidTick.Bid": closes})

def _loaded_(frame: pl.DataFrame, warmup: int, parameters: dict, results: dict) -> tuple[MarketAPI, IndicatorAPI]:
    """Starts a market and its indicators on a whole run.

    Args:
        frame: The bars of the warmup and of the run.
        warmup: How many are the warmup.
        parameters: The technical parameters.
        results: The results shared between runs.
    """
    market, indicators, whole = MarketAPI(), IndicatorAPI(technical=parameters), CursorAPI(frame.get_column, frame.columns, frame.height, frame.height)
    market.init_data(whole.rewound(warmup))
    indicators.load(market, whole, results)
    return market, indicators

def _series_(indicator) -> list:
    """Lists every result series of an indicator and its members.

    Args:
        indicator: The indicator.
    """
    own = [indicator.MACD, indicator.Signal, indicator.Histogram] if hasattr(indicator, "SignalPeriod") else [indicator.Result]
    return own + [series for member in indicator._indicators_ for series in _series_(member)]

def _bits_(values: list) -> list:
    """Gives values as their exact bits, nulls included.

    Args:
        values: The values.
    """
    return [None if value is None else value.hex() for value in values]

@pytest.mark.parametrize("size,warmup", [(150, 0), (150, 5), (2000, 200)])
@pytest.mark.parametrize("acronym", list(IndicatorAPI.catalog()))
def test_an_indicator_computed_ahead_equals_the_streamed_one_to_the_last_bit(acronym, size, warmup):
    """Every indicator of the catalog gives the same values and answers whether it is computed ahead or streamed bar by bar."""
    frame, streamed, grown = _bars_(size), IndicatorAPI(technical={"Probe": [acronym]}), MarketAPI()
    if warmup: grown.init_data(frame.head(warmup))
    streamed.init_data(grown)
    market, loaded = _loaded_(frame, warmup, {"Probe": [acronym]}, {})
    first, second = streamed.Technical.Probe, loaded.Technical.Probe
    for index in range(warmup, size):
        grown.update_data(frame.slice(index, 1))
        streamed.update_data(grown)
        market.advance()
        loaded.update_data(market)
        if size > 150: continue
        for name in ("filter_buy", "filter_sell", "signal_buy", "signal_sell"): assert getattr(first, name)() == getattr(second, name)(), (index, name)
        for one, other in zip(_series_(first), _series_(second)): assert _bits_([one.last(shift) for shift in range(3)]) == _bits_([other.last(shift) for shift in range(3)]), index
    assert len(_series_(first)) == len(_series_(second)) > 0
    for one, other in zip(_series_(first), _series_(second)): assert _bits_(one.tail().to_list()) == _bits_(other.tail().to_list())

@pytest.mark.parametrize("acronym", list(IndicatorAPI.catalog()))
def test_a_run_without_bars_has_no_value(acronym):
    """An indicator loads on a run without a single bar and has no values."""
    _, indicators = _loaded_(_bars_(200).head(0), 0, {"Probe": [acronym]}, {})
    series = _series_(indicators.Technical.Probe)
    assert series and all(one.last() is None for one in series)

def test_an_indicator_without_a_pass_of_its_own_is_streamed_once(monkeypatch):
    """An indicator that only streams runs its stream once a bar, however many candidates use it."""
    calls, average = [], IndicatorAPI.resolve_technical("WMA")
    stream = average.stream
    monkeypatch.setattr(average, "stream", lambda self, data: calls.append(len(data)) or stream(self, data))
    frame, results = _bars_(300), {}
    values = [_bits_(_loaded_(frame, 100, {"Probe": ["WMA", 10]}, results)[1].Technical.Probe.Result.tail().to_list()) for _ in range(2)]
    assert calls == list(range(101, 301)) and values[0] == values[1]

def test_candidates_share_a_result_only_when_every_setting_is_the_same():
    """Two candidates that name an indicator alike but set it differently get their own values."""
    frame, results = _bars_(300), {}
    first, second, third = (_loaded_(frame, 100, {"Probe": ["SMA", window]}, results)[1].Technical.Probe.Result.last() for window in (10, 20, 10))
    assert first == third != second and len(results) == 2

def test_an_indicator_built_by_hand_shares_nothing():
    """An indicator that was not built from parameters has no settings to be told apart by, so its values are its own."""
    frame, results = _bars_(300), {}
    for window in (10, 20):
        market, whole = MarketAPI(), CursorAPI(frame.get_column, frame.columns, 300, 300)
        indicators = IndicatorAPI()
        indicators.Technical = TechnicalAPI(name="Technical", window=0, mode=IndicatorMode.Off, Probe=IndicatorAPI.resolve_technical("SMA")(name="Probe", window=window, mode=IndicatorMode.Off))
        market.init_data(whole.rewound(300))
        indicators.load(market, whole, results)
        assert indicators.Technical.Probe.Result.last() == pytest.approx(frame["ClosePoint.BidTick.Bid"].tail(window).mean())
    assert results == {}