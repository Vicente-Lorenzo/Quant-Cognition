"""Tests of `MarketAPI`: pulling ticks and bars from the database, the series views, the price side and the cursor of a run known in full."""
import pytest

from datetime import datetime, timedelta

from Library.Database.Dataframe import np, pl
from Library.Market.Bar import BarAPI
from Library.Market.Cursor import CursorAPI
from Library.Market.Market import MarketAPI
from Library.Market.Point import PointAPI
from Library.Market.Price import PriceMode
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch

def test_pull_ticks_reads_the_stored_window(stored):
    """`pull_ticks` returns the ticks of the window with `Timestamp`, `Ask`, `Bid` and `Volume` columns."""
    db, security, add = stored
    base = datetime(2023, 1, 2, 10)
    for second in range(100): add(base + timedelta(seconds=second), 1.1000 + second / 10000, 1.0999 + second / 10000)
    pulled = MarketAPI.pull_ticks(db, security, base, base + timedelta(seconds=49))
    assert pulled.height == 50 and pulled.columns == ["Timestamp", "Ask", "Bid", "Volume"]
    assert pulled["Ask"].max() == pytest.approx(1.1049) and pulled["Timestamp"][0] == base

def test_pull_bars_derives_every_bar_of_a_range(stored):
    """`pull_bars` derives every bar of a range from the stored ticks."""
    db, security, add = stored
    base = datetime(2023, 1, 2, 10)
    for minute in range(180): add(base + timedelta(minutes=minute, seconds=5), 1.1000 + minute / 100000, 1.0998 + minute / 100000)
    bars = MarketAPI.pull_bars(db, security, "H1", start=base, stop=base + timedelta(hours=2))
    assert bars["Timestamp"].to_list() == [base, base + timedelta(hours=1), base + timedelta(hours=2)]
    assert bars["ClosePoint.BidTick.Bid"].to_list() == pytest.approx([1.10039, 1.10099, 1.10159])
    assert bars["Volume"].to_list() == [120.0, 120.0, 120.0]

def test_pull_bars_with_a_limit_returns_the_last_complete_bars_before_the_stop(stored):
    """`pull_bars` with a limit returns the last bars before the bar containing the stop."""
    db, security, add = stored
    base = datetime(2023, 1, 2, 10)
    for minute in range(300): add(base + timedelta(minutes=minute, seconds=5), 1.1000, 1.0998)
    bars = MarketAPI.pull_bars(db, security, "H1", stop=base + timedelta(hours=4), limit=2)
    assert bars["Timestamp"].to_list() == [base + timedelta(hours=2), base + timedelta(hours=3)]

def test_pull_bars_of_an_empty_window_is_empty(stored):
    """`pull_bars` of a window without ticks is an empty frame."""
    db, security, _ = stored
    assert MarketAPI.pull_bars(db, security, "H1", start=datetime(2023, 1, 2), stop=datetime(2023, 1, 3)).is_empty()
    assert MarketAPI.pull_bars(db, security, "H1", stop=datetime(2023, 1, 3), limit=5).is_empty()

def test_series_tick_initialization():
    """A tick frame is readable through the tick series, and the offset moves the row read."""
    market = MarketAPI()
    data = pl.DataFrame({
        "Timestamp": [datetime(2020, 1, 1), datetime(2020, 1, 2)],
        "Security": [1, 1],
        "Ask": [1.1, 1.2],
        "Bid": [1.0, 1.1],
        "Volume": [100.0, 200.0]
    })
    market.init_data(data)
    assert market.Ticks.Bid.last() == 1.1
    assert market.Ticks.Ask.last() == 1.2
    tick = market.Ticks.last(dataframe=False)
    assert isinstance(tick, TickAPI)
    assert tick.Bid.Price == 1.1
    assert tick.Ask.Price == 1.2
    market.update_offset(2)
    assert market.Ticks.Bid.last() == 1.0

def test_series_bar_initialization():
    """A bar frame is readable through the point series and compares across them."""
    market = MarketAPI()
    data = pl.DataFrame({
        "Timestamp": [datetime(2020, 1, 1)],
        "Security": [1],
        "Timeframe": ["M1"],
        "ClosePoint.AskTick.Ask": [1.2],
        "ClosePoint.BidTick.Bid": [1.1],
        "OpenPoint.AskTick.Ask": [1.1],
        "OpenPoint.BidTick.Bid": [1.0],
        "Volume": [1000.0]
    })
    market.init_data(data)
    assert market.ClosePoints.Bid.last() == 1.1
    assert market.OpenPoints.Ask.last() == 1.1
    assert market.ClosePoints.Bid.over(market.OpenPoints.Bid) == True

def test_a_point_series_returns_points():
    """The last row of a point series is a `PointAPI`."""
    market = MarketAPI()
    market.init_data(pl.DataFrame({"Timestamp": [datetime(2020, 1, 1)], "Timeframe": ["M1"], "HighPoint.AskTick.Ask": [1.3], "HighPoint.AskTick.Bid": [1.2], "HighPoint.BidTick.Ask": [1.25], "HighPoint.BidTick.Bid": [1.24]}))
    point = market.HighPoints.last()
    assert isinstance(point, PointAPI) and (point.Ask.Price, point.Bid.Price) == (1.3, 1.24)

def test_series_group_crossover():
    """Crossover over two point series compares leaf by leaf and returns a frame."""
    market = MarketAPI()
    data = pl.DataFrame({
        "Timestamp": [datetime(2020, 1, 1), datetime(2020, 1, 2)],
        "Security": [1, 1],
        "Timeframe": ["M1", "M1"],
        "ClosePoint.AskTick.Ask": [1.0, 1.3],
        "ClosePoint.BidTick.Bid": [0.9, 1.2],
        "OpenPoint.AskTick.Ask": [1.1, 1.1],
        "OpenPoint.BidTick.Bid": [1.0, 1.0],
        "Volume": [1000.0, 1000.0]
    })
    market.init_data(data)
    df_res = market.ClosePoints.crossover(market.OpenPoints, dataframe=True)
    assert df_res["ClosePoint.AskTick.Ask"][0] == True
    assert df_res["ClosePoint.BidTick.Bid"][0] == True

def test_market_update_data():
    """Updating the market with a tick appends it to the frame."""
    market = MarketAPI()
    t1 = TickAPI(Timestamp=datetime(2020, 1, 1), Security=1, Ask=1.1, Bid=1.0, Volume=100.0)
    market.init_data(pl.DataFrame([t1.dict()], strict=False))
    market.update_data(TickAPI(Timestamp=datetime(2020, 1, 2), Security=1, Ask=1.2, Bid=1.1, Volume=200.0))
    assert market.Ticks.Ask.last() == 1.2

def test_head_and_tail_without_a_count_return_every_row():
    """Without a count `head` and `tail` return every row."""
    market = MarketAPI()
    market.init_data(pl.DataFrame({"Timestamp": [datetime(2020, 1, 1), datetime(2020, 1, 2)], "Bid": [1.0, 1.1]}))
    assert market.head().height == 2 and market.tail().height == 2
    assert market.head(1)["Bid"].to_list() == [1.0] and market.tail(1)["Bid"].to_list() == [1.1]
    assert market.Ticks.Bid.tail().to_list() == [1.0, 1.1]

def _points_() -> pl.DataFrame:
    """Builds a two-bar frame with high and close points."""
    return pl.DataFrame({
        "Timestamp": [datetime(2020, 1, 1), datetime(2020, 1, 2)],
        "Timeframe": ["M1", "M1"],
        "HighPoint.AskTick.Ask": [1.30, 1.40], "HighPoint.AskTick.Bid": [1.20, 1.30],
        "HighPoint.BidTick.Ask": [1.27, 1.37], "HighPoint.BidTick.Bid": [1.26, 1.36],
        "HighPoint.MidTick.Ask": [1.29, 1.39], "HighPoint.MidTick.Bid": [1.25, 1.35],
        "ClosePoint.AskTick.Ask": [1.21, 1.31], "ClosePoint.BidTick.Bid": [1.19, 1.29],
        "ClosePoint.MidTick.Ask": [1.21, 1.31], "ClosePoint.MidTick.Bid": [1.19, 1.29]
    })

def test_a_market_prices_at_the_bid_unless_told_otherwise():
    """By default a point series' price is its bid tick's bid."""
    market = MarketAPI()
    market.init_data(_points_())
    assert market.HighPoints.Price.tail().to_list() == [1.26, 1.36] and market.ClosePoints.Price.last() == 1.29

def test_a_market_in_ask_mode_prices_every_point_at_its_ask_tick():
    """In ask mode a point series' price is its ask tick's ask."""
    market = MarketAPI(mode=PriceMode.Ask)
    market.init_data(_points_())
    assert market.HighPoints.Price.tail().to_list() == [1.30, 1.40] and market.ClosePoints.Price.last(1) == 1.21

def test_a_market_in_mid_mode_prices_every_point_at_the_mid_of_its_mid_tick():
    """In mid mode a point series' price is computed from its mid tick and follows the offset."""
    market = MarketAPI(mode=PriceMode.Mid)
    market.init_data(_points_())
    assert market.HighPoints.Price.tail().to_list() == [(1.29 + 1.25) / 2, (1.39 + 1.35) / 2]
    assert market.HighPoints.Price.last() == (1.39 + 1.35) / 2 and market.HighPoints.Price.last(1) == (1.29 + 1.25) / 2 and market.HighPoints.Price.last(2) is None
    assert market.HighPoints.Price.tail(1).to_list() == [(1.39 + 1.35) / 2] and market.HighPoints.Price.dataframe().name == "HighPoint.MidTick.Mid"
    assert market.HighPoints.Price.over(market.ClosePoints.Price) and market.ClosePoints.Price.under(1.35)
    market.update_offset(2)
    assert market.HighPoints.Price.last() == (1.29 + 1.25) / 2
    point = market.HighPoints.last()
    assert (point.Ask.Price, point.Bid.Price, point.Mid.Price) == (1.30, 1.26, (1.29 + 1.25) / 2)

def test_a_tick_series_carries_its_mid():
    """A tick series in mid mode prices at its computed mid."""
    market = MarketAPI(mode=PriceMode.Mid)
    market.init_data(pl.DataFrame({"Timestamp": [datetime(2020, 1, 1), datetime(2020, 1, 2)], "Ask": [1.1, 1.3], "Bid": [1.0, 1.1]}))
    assert market.Ticks.Price is market.Ticks.Mid and market.Ticks.Mid.last() == (1.3 + 1.1) / 2 and market.Ticks.Mid.tail().to_list() == [(1.1 + 1.0) / 2, (1.3 + 1.1) / 2]

def _bars_(seed: int = 3) -> pl.DataFrame:
    """Builds seventy bars of five ticks from a random walk.

    Args:
        seed: The seed of the walk.
    """
    random = np.random.default_rng(seed)
    bids = 1.1 + random.integers(-9, 10, 350).cumsum() / 100_000
    start = datetime_to_epoch(datetime(2024, 3, 5))
    tape = TapeAPI(Security=1, Stamps=start + 1000 * np.arange(350, dtype=np.int64), Asks=bids + random.integers(1, 9, 350) / 100_000, Bids=bids, Volumes=np.ones(350), Bounds=(start, start + 86_400_000))
    timeframe = TimeframeAPI(UID="T5")
    return tape.materialize(tape.bars(timeframe), timeframe, None, None)

def _cursor_(frame: pl.DataFrame, count: int, asked: list = None) -> CursorAPI:
    """Puts a cursor over a frame.

    Args:
        frame: The frame.
        count: The rows revealed at first.
        asked: A list that receives the name of every column built.
    """
    def build(name: str) -> pl.Series:
        """Gives a column of the frame, noting its name."""
        if asked is not None: asked.append(name)
        return frame[name]
    return CursorAPI(build, frame.columns, frame.height, count)

def _reads_(market: MarketAPI) -> list:
    """Reads a market in every public way, as values that compare equal.

    Args:
        market: The market.
    """
    ticks = [tick for point in (market.OpenPoints, market.HighPoints, market.ClosePoints) for tick in (point.AskTick, point.MidTick, point.BidTick)]
    leaves = [leaf for tick in ticks for leaf in (tick.Ask, tick.Mid, tick.Bid, tick.Price)] + [market.Volume, market.ClosePoints.Price, market.ClosePoints.BidTick.AskBaseConversion]
    closes, opens, values = market.ClosePoints.Price, market.OpenPoints.Price, [market.dataframe().rows(), market.head(2).rows(), market.tail(2).rows()]
    for leaf in leaves: values.extend((leaf.dataframe().to_list(), leaf.tail().to_list(), leaf.tail(3).to_list()))
    for shift in range(4):
        values.extend(leaf.last(shift) for leaf in leaves)
        values.extend(repr(group.last(shift)) for group in (market.ClosePoints, market.HighPoints.BidTick))
        values.extend(group.last(shift, dataframe=True).rows() for group in (market.ClosePoints, market.HighPoints.BidTick))
        for test in ("over", "under", "crossover", "crossunder"):
            values.extend((getattr(closes, test)(opens, shift), getattr(closes, test)(1.1, shift), getattr(market.ClosePoints, test)(market.OpenPoints, shift)))
            values.append(getattr(market.ClosePoints.BidTick, test)(market.OpenPoints.BidTick, shift, dataframe=True).rows())
    for group in (market.ClosePoints, market.HighPoints.BidTick): values.extend((group.dataframe().rows(), repr(group.tail(2)), group.tail(3, dataframe=True).rows()))
    if market.dataframe().height >= 3: values.append(market.last().rows() + market.last(1).rows())
    return values

@pytest.mark.parametrize("mode", [PriceMode.Bid, PriceMode.Mid])
def test_a_revealed_market_reads_as_one_built_bar_by_bar(mode):
    """At every bar a market under a cursor answers every read as one that grew a bar at a time, at two offsets."""
    frame, grown, revealed = _bars_(), MarketAPI(mode=mode), MarketAPI(mode=mode)
    grown.init_data(frame.head(1))
    revealed.init_data(_cursor_(frame, 1))
    for index in range(1, 61):
        for offset in (1, 2):
            grown.update_offset(offset)
            revealed.update_offset(offset)
            assert _reads_(revealed) == _reads_(grown), (index, offset)
        grown.update_data(frame.slice(index, 1))
        revealed.advance()

def test_the_future_cannot_be_read():
    """No read changes when every row after the cursor is replaced by other values."""
    frame, other = _bars_(), _bars_(seed=9)
    for count in (1, 2, 30, 69):
        markets = [MarketAPI(), MarketAPI()]
        for market, future in zip(markets, (frame, other)): market.init_data(_cursor_(pl.concat([frame.head(count), future.slice(count)]), count))
        assert _reads_(markets[0]) == _reads_(markets[1])

def test_a_column_is_built_once_and_only_when_read():
    """Reading the closes asks for the one column of closes, once, however many bars go by; a tick asks for its own columns."""
    asked, market = [], MarketAPI()
    market.init_data(_cursor_(_bars_(), 1, asked))
    assert asked == []
    for _ in range(40):
        market.advance()
        market.ClosePoints.Price.last()
        market.ClosePoints.Price.tail(5)
        market.ClosePoints.Price.crossover(1.1)
    assert asked == ["ClosePoint.BidTick.Bid"]
    market.HighPoints.BidTick.last()
    assert {name.rpartition(".")[0] for name in asked[1:]} <= {"HighPoint.BidTick", ""} and len(asked) == len(set(asked))

def test_a_bar_given_to_a_market_on_a_cursor_reveals_its_row():
    """A market on a cursor already holds the bar it is given, so it only reveals the next row."""
    frame, market = _bars_(), MarketAPI()
    market.init_data(_cursor_(frame, 10))
    market.update_data(BarAPI.row(frame.to_dicts()[10], None, None))
    assert market.dataframe().equals(frame[:11]) and market.Cursor.height == 11

def test_a_market_that_starts_on_a_bar_without_rates_takes_one_that_has_them():
    """A product that is only read has no rates for the bars missed while the run was down, and has them again once it is back."""
    rows = _bars_().to_dicts()
    rates = [name for name in rows[0] if name.endswith("Conversion")]
    market = MarketAPI()
    market.update_data(BarAPI.row({**rows[0], **dict.fromkeys(rates, None)}, None, None))
    market.update_data(BarAPI.row({**rows[1], **dict.fromkeys(rates, 1.5)}, None, None))
    column = "ClosePoint.BidTick.AskQuoteConversion"
    assert column in rates and market.dataframe()[column].to_list() == [None, 1.5]

def test_a_cursor_stops_at_its_last_row():
    """A cursor refuses to go past the rows it has."""
    market = MarketAPI()
    market.init_data(_cursor_(_bars_(), 69))
    market.advance()
    with pytest.raises(IndexError, match="Cursor Advance: Refused · No Row After 70"): market.advance()
    assert market.dataframe().height == 70