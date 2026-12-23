"""Tests for the products a mandate only reads: a market that names another security feeds bars and indicators, and nothing of it is ever traded."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np
from Library.Book.Position import PositionType
from Library.Engine import MachineAPI
from Library.Market.Bar import BarAPI
from Library.Market.Tape import TapeAPI
from Library.Protocol.Action import CloseBuyPositionActionAPI, OpenBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Learning import LearningAPI
from Library.System.Realtime import RealtimeAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

STEPS = "2 Buy 30000 Stop 40", "9 SellStop 10000 8 Stop 20 Target 30", "20 Sell 40000", "33 BuyLimit 20000 5 Stop 20", "50 Close P1", "55 Buy 30000 Stop 10", "70 Sell 10000 Target 12"

@pytest.fixture(scope="module")
def quant() -> dict:
    """Load three securities by ticker, or skip without the `Quant` tape."""
    try:
        with PostgresDatabaseAPI(database="Quant") as db: return {ticker: SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD", "USDJPY")}
    except Exception as error: pytest.skip(f"The Quant tape is unavailable · {error}")

class HearingStrategyAPI(ScriptStrategyAPI):
    """A script that follows its steps on the bars of `Main` and notes what it can read of every market at each bar it is told of."""

    Told: list = []

    def _note_(self, update) -> None:
        """Note the market whose bar closed and the last bar of each market at that moment.

        Args:
            update: The closed bar's update.
        """
        name = update.Market.Name
        self.Told.append((name, update.Bar.Timestamp.DateTime, {each: getattr(update.Market, each).Bar for each in self.Markets}))

    def _follow_(self, update):
        """Note the bar and run the script's step for it.

        Args:
            update: The closed bar's update.
        """
        self._note_(update)
        return self.run(update)

    def signal_management(self) -> MachineAPI:
        """Build a machine that steps on `Main` and hears `Filter` too when the strategy listens to it."""
        engine = self.machine("Signal Management")
        started, running, ended = engine.state(name="Initialization"), engine.state(name="Running"), engine.state(name="Termination", end=True)
        started.on(event=UpdateID.Execution, to=running, reason="Initialized")
        started.on(event=UpdateID.Shutdown, to=ended, reason="Abruptly Terminated")
        running.on(market="Main", event=UpdateID.BarClosed, action=self._follow_)
        if self.SignalManagement.first("Listens", False): running.on(market="Filter", event=UpdateID.BarClosed, action=self._note_)
        for event in (UpdateID.OpenedBuyPosition, UpdateID.OpenedSellPosition): running.on(event=event, action=self._remember_position_)
        running.on(event=UpdateID.Shutdown, to=ended, reason="Safely Terminated")
        return engine

def _build_(quant: dict, mandates: dict, strategy=HearingStrategyAPI, listens: bool = False, resolution=MISSING, technical: dict = MISSING) -> BacktestingAPI:
    """Build mandates that follow a script over the first week of 2023 on an account in dollars.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, timeframe, markets)` of each mandate, by its name.
        strategy: The strategy.
        listens: Whether the machine waits for the bars of `Filter`.
        resolution: What the run is walked on.
        technical: The indicators by market, if any.

    Returns:
        The engine; what each strategy is told will be in its `Told`.
    """
    sections = {"SignalManagement": {"Script": list(STEPS), "Listens": [listens]}, "PortfolioManagement": {"PositionMode": ["Native"]}, **({"TechnicalManagement": technical} if technical else {})}
    parameters = [Parameter({**sections, "MarketManagement": dict(markets)}, "Mandate.yml") for _, _, markets in mandates.values()]
    pick = lambda values: values[0] if len(mandates) == 1 else values
    return BacktestingAPI(strategy=strategy, security=pick([quant[ticker] for ticker, _, _ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, _ in mandates.values()]), resolution=resolution,
                          start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, "Hedged"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                          swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=pick(parameters))

def _run_(quant: dict, mandates: dict, **options) -> BacktestingAPI:
    """Build the mandates of `_build_`, run them and return the finished engine."""
    system = _build_(quant, mandates, **options)
    with system: system.run()
    return system

def _facts_(system: BacktestingAPI) -> list:
    """Return, for each mandate, its trades, what it still holds and the points of its curve."""
    return [([(trade.Direction, trade.Volume, trade.EntryTimestamp.DateTime, trade.ExitTimestamp.DateTime, trade.EntryPrice.Price, trade.ExitPrice.Price, trade.NetPnL.PnL) for trade in mandate.Book.closed()],
             [(position.Direction, position.Volume, position.EntryTimestamp.DateTime) for position in (*mandate.Book.BuyPositions, *mandate.Book.SellPositions)], list(mandate.Book.EquityCurve.Track)) for mandate in system.mandates]

def _closings_(security: SecurityAPI, timeframe: str) -> list:
    """Work out from the ticks alone when each bar of a week became known: at the first tick after its end.

    Args:
        security: The security.
        timeframe: A timeframe of hours or minutes.

    Returns:
        The `(moment, open)` of every bar, in order.
    """
    with PostgresDatabaseAPI(database="Quant") as db: stamps = TapeAPI.read(db, security.UID, datetime(2022, 12, 30), datetime(2023, 1, 7), 1, MISSING).Stamps
    # In winter the day of the broker starts at 22:00, from which every bar of hours is counted
    size, shift = TimeframeAPI(UID=timeframe).Minutes * 60_000, 2 * 3_600_000
    opens = (stamps + shift) // size * size - shift
    first = np.flatnonzero(np.append(True, opens[1:] != opens[:-1]))
    return [(int(stamps[later]), int(opens[start])) for start, later in zip(first[:-1], first[1:])]

@pytest.mark.parametrize("listens", [False, True], ids=["silent", "listening"])
@pytest.mark.parametrize("own, read, timeframe", [("H1", "USDJPY", "H4"), ("H4", "GBPUSD", "M30")])
def test_a_read_bar_is_known_only_once_it_has_closed(quant, listens, own, read, timeframe):
    """At each bar of its own, a mandate sees the last bar of the product it reads that had closed by that very tick, never the one still being made; when it listens, it is told of each once."""
    HearingStrategyAPI.Told = []
    _run_(quant, {"Only": ("EURUSD", own, {"Main": own, "Filter": [read, timeframe]})}, listens=listens)
    told, known = HearingStrategyAPI.Told, _closings_(quant[read], timeframe)
    moments = {opened: moment for moment, opened in _closings_(quant["EURUSD"], own)}
    mine = [(moments[datetime_to_epoch(stamp)], bars["Filter"]) for name, stamp, bars in told if name == "Main"]
    assert len(mine) > 20
    for moment, bar in mine:
        opened = max(opened for closed, opened in known if closed <= moment)
        assert bar.Security.Ticker.UID == read and datetime_to_epoch(bar.Timestamp.DateTime) == opened
    heard = [datetime_to_epoch(stamp) for name, stamp, _ in told if name == "Filter"]
    # The mandate begins once the first bar of its own that opens in the run is complete
    begun, end = min(moment for opened, moment in moments.items() if opened >= datetime_to_epoch(datetime(2023, 1, 2))), datetime_to_epoch(datetime(2023, 1, 7))
    assert heard == ([opened for moment, opened in known if begun < moment < end] if listens else [])

@pytest.mark.parametrize("listens", [False, True], ids=["silent", "listening"])
def test_a_read_product_adds_no_position_and_no_cost(quant, listens):
    """A mandate that reads another product trades, holds and earns to the cent what it does without reading it, alone and beside a mandate that trades that product."""
    plain, reading = {"Main": "H1"}, {"Main": "H1", "Filter": ["USDJPY", "M30"]}
    alone = _run_(quant, {"First": ("EURUSD", "H1", plain)})
    assert len(_facts_(alone)[0][0]) >= 4
    assert _facts_(_run_(quant, {"First": ("EURUSD", "H1", reading)}, listens=listens)) == _facts_(alone)
    beside = lambda markets: {"First": ("EURUSD", "H1", markets), "Second": ("USDJPY", "H1", {"Main": "H1", "Filter": ["EURUSD", "H4"]} if markets is reading else plain)}
    apart, together = _run_(quant, beside(plain)), _run_(quant, beside(reading), listens=listens)
    assert _facts_(together) == _facts_(apart) and together.account.MarginUsed == apart.account.MarginUsed

class FilteredStrategyAPI(HearingStrategyAPI):
    """A script whose steps count only while the last bar of `Filter` rose."""

    def run(self, update):
        """Run the step of the bar only when the last bar of `Filter` closed above its open.

        Args:
            update: The closed bar's update.
        """
        seen, orders = update.Market.Filter.Bar, super().run(update)
        return orders if seen is not None and seen.ClosePoint.Bid.Price > seen.OpenPoint.Bid.Price else None

def test_a_filter_on_another_product_decides(quant):
    """A strategy that lets the product it reads decide places only the orders of the bars at which that product had risen."""
    markets = {"Main": "H1", "Filter": ["USDJPY", "H1"]}
    HearingStrategyAPI.Told = []
    free = _facts_(_run_(quant, {"Only": ("EURUSD", "H1", markets)}))
    rose = {stamp + timedelta(hours=1): bars["Filter"].ClosePoint.Bid.Price > bars["Filter"].OpenPoint.Bid.Price for name, stamp, bars in HearingStrategyAPI.Told}
    chosen = _facts_(_run_(quant, {"Only": ("EURUSD", "H1", markets)}, strategy=FilteredStrategyAPI))
    entries = lambda facts: {entry for entry in (*(trade[2] for trade in facts[0][0]), *(held[2] for held in facts[0][1]))}
    hour = lambda moment: moment.replace(minute=0, second=0, microsecond=0)
    market = {moment for moment in entries(free) if (moment - hour(moment)).total_seconds() < 60.0}
    assert {moment for moment in market if rose[hour(moment)]} == entries(chosen) & market != market

class FollowingStrategyAPI(HearingStrategyAPI):
    """Buys at every bar of `Filter` that rose and closes what it holds at every one that fell, and notes the opening of each."""

    Opened: list = []

    def _follow_(self, update):
        """Do nothing on its own bars.

        Args:
            update: The closed bar's update.
        """
        return None

    def _note_(self, update) -> list:
        """Follow the bar of the read product.

        Args:
            update: The closed bar's update.
        """
        bar = update.Bar
        if bar.ClosePoint.Bid.Price > bar.OpenPoint.Bid.Price: return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=10_000.0, StopLoss=None, TakeProfit=None)]
        return [CloseBuyPositionActionAPI(PositionID=position.UID) for position in update.Book.BuyPositions]

    def signal_management(self) -> MachineAPI:
        """Extend the machine with the openings of `Filter`."""
        engine = super().signal_management()
        engine.state(name="Running").on(market="Filter", event=UpdateID.BarOpened, action=lambda update: self.Opened.append((update.Bar.Timestamp.DateTime, update.Bar.ClosePoint.Bid.Price)))
        return engine

@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside"])
def test_an_order_that_follows_a_read_bar_fills_at_the_last_quote_before_it(quant, beside):
    """An order sent on a bar of the read product is executed at that bar's own instant, at the last quote its product had before it."""
    FollowingStrategyAPI.Opened = []
    mandates = {"Only": ("EURUSD", "H4", {"Main": "H4", "Filter": ["USDJPY", "H1"]})}
    if beside: mandates["Other"] = ("USDJPY", "H1", {"Main": "H1", "Filter": "M30"})
    system = _run_(quant, mandates, strategy=FollowingStrategyAPI, listens=True)
    with PostgresDatabaseAPI(database="Quant") as db: tape = TapeAPI.read(db, quant["EURUSD"].UID, datetime(2023, 1, 1), datetime(2023, 1, 7), 1, MISSING)
    known, trades = {moment for moment, _ in _closings_(quant["USDJPY"], "H1")}, system.mandates[0].Book.closed()
    assert len(trades) > 20
    for trade in trades:
        for stamp, price, side in ((trade.EntryTimestamp.DateTime, trade.EntryPrice.Price, tape.Asks), (trade.ExitTimestamp.DateTime, trade.ExitPrice.Price, tape.Bids)):
            moment = datetime_to_epoch(stamp)
            assert moment in known and price == side[int(np.searchsorted(tape.Stamps, moment, side="left")) - 1]
    with PostgresDatabaseAPI(database="Quant") as db: read = TapeAPI.read(db, quant["USDJPY"].UID, datetime(2023, 1, 1), datetime(2023, 1, 7), 1, MISSING)
    # The other mandate follows the bars of its own product, so what it notes is left out
    told = [] if beside else FollowingStrategyAPI.Opened
    assert beside or len(told) > 80 and all(price == read.Bids[int(np.searchsorted(read.Stamps, datetime_to_epoch(stamp), side="left"))] for stamp, price in told)

def test_reading_changes_nothing_however_the_run_is_walked(quant):
    """A run walked on minutes, or on its bars alone, trades and earns the same whether it reads another product or not."""
    for resolution in ("M1", "H1"):
        plain, reading = (_facts_(_run_(quant, {"Only": ("EURUSD", "H1", markets)}, listens=True, resolution=resolution)) for markets in ({"Main": "H1", "Filter": "H4"}, {"Main": "H1", "Filter": ["USDJPY", "M30"]}))
        assert reading == plain and len(plain[0][0]) >= 3

class AveragingStrategyAPI(HearingStrategyAPI):
    """Notes the last value of the average on `Filter` beside the time of that market's last bar."""

    Seen: dict = {}

    def _note_(self, update) -> None:
        """Note the average.

        Args:
            update: The closed bar's update.
        """
        self.Seen[update.Market.Filter.Bar.Timestamp.DateTime] = update.Technical.Filter.Slow.Result.last()

def test_an_indicator_on_a_read_product_uses_its_bars_and_its_warmup(quant):
    """An average on a read market is that of the product's own closes, those before the run's start included."""
    AveragingStrategyAPI.Seen = {}
    _run_(quant, {"Only": ("EURUSD", "H1", {"Main": "H1", "Filter": ["USDJPY", "H4"]})}, strategy=AveragingStrategyAPI, technical={"Filter": {"Slow": ["SMA", 10]}})
    timeframe = TimeframeAPI(UID="H4")
    with PostgresDatabaseAPI(database="Quant") as db:
        tape = TapeAPI.read(db, quant["USDJPY"].UID, datetime(2022, 12, 1), datetime(2023, 1, 7), 1, MISSING)
        frame = tape.materialize(tape.bars(timeframe, workers=1, pip=0.01), timeframe)
    stamps, closes = frame["Timestamp"].to_list(), frame[str(BarAPI.OID.ClosePoint.BidTick.Bid)].to_list()
    places = {stamp: place for place, stamp in enumerate(stamps)}
    assert len(AveragingStrategyAPI.Seen) > 15
    for stamp, average in AveragingStrategyAPI.Seen.items():
        place = places[stamp]
        assert average == pytest.approx(sum(closes[place - 9:place + 1]) / 10, abs=1e-9)

def test_workers_share_the_tapes_of_the_read_products(quant):
    """The tapes that a run publishes for its workers include those its markets only read, over the whole run."""
    system = _build_(quant, {"Only": ("EURUSD", "H1", {"Main": "H1", "Filter": ["USDJPY", "H4"], "Third": ["GBPUSD", "D1"]})})
    system._declare_()
    share = system._share_(datetime(2023, 1, 2), datetime(2023, 1, 7))
    try:
        tapes = share.tapes()
        assert set(tapes) == {security.UID for security in quant.values()}
        # The bar in progress at the start needs its first tick
        begin, stop = datetime_to_epoch(datetime(2023, 1, 2)), datetime_to_epoch(datetime(2023, 1, 6))
        assert all(int(tapes[quant[ticker].UID].Stamps[0]) < begin for ticker in ("USDJPY", "GBPUSD")) and all(int(tape.Stamps[-1]) > stop for tape in tapes.values())
    finally: share.close()

def test_mirrored_training_data_turns_each_product_around_its_own_prices(quant):
    """The mirrored dataset inverts every market of a read product around the first close of its finest one, and leaves its times and its owner as they were."""
    system = _run_(quant, {"Only": ("EURUSD", "H1", {"Main": "H1", "Filter": ["USDJPY", "H4"], "Fast": ["USDJPY", "M30"]})})
    dataset, column, other = system.extract(), str(BarAPI.OID.ClosePoint.BidTick.Bid), str(BarAPI.OID.ClosePoint.AskTick.Ask)
    system._mirror_frame_ = LearningAPI._mirror_frame_
    mirrored = LearningAPI._mirror_dataset_(system, dataset)
    assert set(mirrored.MarketBars) == {"H1", "USDJPY H4", "USDJPY M30"}
    anchor = dataset.WarmupBars["USDJPY M30"][column][0] ** 2
    for name in ("USDJPY H4", "USDJPY M30"):
        table, turned = dataset.MarketBars[name], mirrored.MarketBars[name]
        assert turned.Security.Ticker.UID == "USDJPY" and turned.Stamps[1].tolist() == table.Stamps[1].tolist() and turned.Stamps[8].tolist() == table.Stamps[8].tolist()
        assert turned.frame()[column].to_list() == pytest.approx([anchor / ask for ask in table.frame()[other].to_list()], rel=1e-12)
    anchor = dataset.WarmupBars["H1"][column][0] ** 2
    assert mirrored.MarketBars["H1"].frame()[column].to_list() == pytest.approx([anchor / ask for ask in dataset.MarketBars["H1"].frame()[other].to_list()], rel=1e-12)

class StrayingStrategyAPI(HearingStrategyAPI):
    """A script that asks to buy the product it only reads."""

    def run(self, update):
        """Ask for the read product at the first bar.

        Args:
            update: The closed bar's update.
        """
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=10_000.0, StopLoss=None, TakeProfit=None, Security="USDJPY")]

def test_two_mandates_that_name_the_same_products_the_other_way_round_hear_their_own(quant):
    """Mandates that read the same two products under swapped names, and wait for one of the names, are each told of the product that name is to them."""
    swapped = {"First": ("EURUSD", "H1", {"Main": "H1", "Slow": ["GBPUSD", "H4"], "Filter": ["USDJPY", "H4"]}), "Second": ("EURUSD", "H1", {"Main": "H1", "Filter": ["GBPUSD", "H4"], "Slow": ["USDJPY", "H4"]})}
    heard = []
    for mandates in (swapped, *({name: each} for name, each in swapped.items())):
        HearingStrategyAPI.Told = []
        _run_(quant, mandates, listens=True)
        heard.append(sum(1 for name, *_ in HearingStrategyAPI.Told if name == "Filter"))
    assert heard[0] == heard[1] + heard[2] and min(heard) > 20

def test_an_opening_on_a_read_product_is_refused_by_name(quant):
    """An order for a product the mandate only reads is refused by name, alone and beside a mandate that trades that product."""
    markets = {"Main": "H1", "Filter": ["USDJPY", "H4"]}
    with pytest.raises(ValueError, match="Action Routing: Refused · USDJPY is only read$"): _run_(quant, {"First": ("EURUSD", "H1", markets)}, strategy=StrayingStrategyAPI)
    with pytest.raises(ValueError, match="Action Routing: Refused · USDJPY is only read by First$"):
        _run_(quant, {"First": ("EURUSD", "H1", markets), "Second": ("USDJPY", "H1", {"Main": "H1", "Filter": "H4"})}, strategy=StrayingStrategyAPI)

def test_a_product_the_provider_does_not_have_is_refused_by_name(quant):
    """A market on an unknown product stops the run before anything is loaded, naming the market and the product."""
    with pytest.raises(ValueError, match="Market Filter: Refused · NOTHING is not a product of Spotware"): _run_(quant, {"Only": ("EURUSD", "H1", {"Main": "H1", "Filter": ["NOTHING", "H4"]})})

def test_a_live_run_refuses_a_read_product():
    """A live run whose strategy reads a product it does not trade is refused by name, as the cBot sends no bars of it."""
    security = SimpleNamespace(Ticker=SimpleNamespace(UID="EURUSD"))
    system = object.__new__(RealtimeAPI)
    system._securities_, system._mandate_timeframes_, system._several_, system._timeframe_ = (security,), (TimeframeAPI(UID="H1"),), False, TimeframeAPI(UID="H1")
    system._parameters_ = Parameter({"MarketManagement": {"Main": "H1", "Filter": ["USDJPY", "H4"]}}, "Mandate.yml")
    with pytest.raises(ValueError, match="Market Filter: Refused · USDJPY is only read, which runs offline only for now"): system._declare_()