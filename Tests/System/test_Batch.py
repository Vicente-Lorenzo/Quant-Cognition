"""Tests of how a live run hears any market: what it asks the cBot for, how a batch of records becomes updates, and how it starts from the stored ticks."""
import pytest

from datetime import datetime, timedelta
from unittest.mock import MagicMock

from Library.Database.Dataframe import np
from Library.Market.Download import DownloadAPI
from Library.Market.Tape import TapeAPI
from Library.Protocol.Action import ActionID, CompleteActionAPI, Stream
from Library.Protocol.Binary import BinaryAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio.Portfolio import PortfolioAPI
from Library.Strategy.Strategy import StrategyAPI
from Library.System import Realtime
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemType
from Library.Universe.Contract import ContractAPI
from Library.Universe.Provider import ProviderAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Ticker import TickerAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Parameter import Parameter

MOMENT = datetime(2024, 5, 14, 13, 7, 23)
TICKERS = ("EURUSD", "USDJPY", "GBPUSD")

class _Listener_(StrategyAPI):
    """A strategy that hears bars close and open and does nothing."""

    Subscription = Stream.BarClosed | Stream.BarOpened

    def risk_management(self) -> None:
        """Declares no risk machine."""

    def signal_management(self) -> None:
        """Declares no signal machine."""

class _Closer_(_Listener_):
    """A strategy that only hears bars close."""

    Subscription = Stream.BarClosed

class ReaderAPI(PortfolioAPI):
    """A portfolio that hears every bar of its own markets."""

    def portfolio_management(self):
        """Declares a machine that waits for them."""
        machine = self.machine("Portfolio Management")
        machine.state(name="Waiting").on(event=UpdateID.BarClosed, action=lambda update: None)
        return machine

def _security_(ticker: str) -> SecurityAPI:
    """Builds a security as the database holds it."""
    return SecurityAPI(UID=TICKERS.index(ticker) + 1, Ticker=TickerAPI(UID=ticker), Provider=ProviderAPI(UID="Spotware(cTrader)", Name="Spotware"), Contract=ContractAPI(PipSize=0.0001))

@pytest.fixture
def stored(monkeypatch) -> dict[int, TapeAPI]:
    """Four days of random ticks of each product in the place of the database, followed until a minute after the run starts."""
    tapes = {}
    for uid in range(1, len(TICKERS) + 1):
        random, start = np.random.default_rng(uid), datetime(2024, 5, 13)
        stamps = np.sort(random.choice(np.arange(datetime_to_epoch(start), datetime_to_epoch(start + timedelta(days=4))), 40_000, replace=False))
        points = 110_000 + random.integers(-6, 7, stamps.size).cumsum()
        bounds = datetime_to_epoch(start - timedelta(days=60)), datetime_to_epoch(start + timedelta(days=60))
        tapes[uid] = TapeAPI(Security=uid, Stamps=stamps, Asks=(points + random.integers(1, 9, stamps.size)) / 100_000, Bids=points / 100_000, Volumes=np.ones(stamps.size), Bounds=bounds)
    def gather(cls, db, windows, *args, **kwargs) -> dict:
        """Gives the ticks of each window."""
        read = {}
        for uid, (start, stop) in windows.items():
            held = tapes[uid].cut(datetime_to_epoch(start), datetime_to_epoch(stop))
            read[uid] = TapeAPI(Security=uid, Stamps=held.Stamps, Asks=held.Asks, Bids=held.Bids, Volumes=held.Volumes, Bounds=(datetime_to_epoch(start), datetime_to_epoch(stop)))
        return read
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (ReaderAPI,))
    monkeypatch.setattr(TapeAPI, "gather", classmethod(gather))
    monkeypatch.setattr(TapeAPI, "first", staticmethod(lambda db, uid: epoch_to_datetime(int(tapes[uid].Stamps[0])) if uid in tapes else None))
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: MOMENT))
    monkeypatch.setattr(Realtime, "utc_now", lambda: MOMENT)
    monkeypatch.setattr(Realtime, "SecurityAPI", lambda Provider, Ticker, db, autoload: _security_(Ticker))
    return tapes

def _system_(*markets: dict, tickers: tuple = TICKERS[:1], timeframe: str = "H1", strategy: type = _Listener_, system: SystemType = SystemType.Live, portfolio: dict | None = None, technical: dict | None = None) -> RealtimeAPI:
    """Builds a live run over a mocked cBot, one mandate for each table of markets."""
    shared = {**({"TechnicalManagement": technical} if technical else {}), **({"PortfolioManagement": {"Portfolio": ["Reader"], "MarketManagement": portfolio}} if portfolio else {})}
    parameters = [Parameter({"MarketManagement": each, **shared}, "test.yml") for each in markets]
    run = RealtimeAPI(system=system, strategy=strategy, security=[_security_(ticker) for ticker in tickers], timeframe=TimeframeAPI(UID=timeframe), parameters=parameters, iid="12345", database="Quant")
    run._transport_, run._db_ = MagicMock(), None
    run._assemble_()
    return run

def _started_(run: RealtimeAPI) -> RealtimeAPI:
    """Decides how the run starts, connects its markets and loads their history, with which the portfolio's own start."""
    run._survey_()
    super(RealtimeAPI, run)._connect_()
    run._clock_ = MOMENT
    if run._taped_:
        run._load_feeds_()
        run._warm_portfolio_()
    return run

def _wire_(stored: dict, uid: int, stamp: int) -> tuple:
    """Gives the first tick of a product at or after a moment as it travels on the wire."""
    tape = stored[uid]
    place = int(np.searchsorted(tape.Stamps, stamp))
    return int(tape.Stamps[place]), float(tape.Asks[place]), float(tape.Bids[place]), 1.0, 1.0, 0.9, 0.9, float(tape.Volumes[place])

def _tick_(index: int, place: int, tick: tuple) -> bytes:
    """Builds the record of a tick of a market whose bars are built here."""
    return bytes((UpdateID.BarClosed.value, index, place)) + RealtimeAPI._binary_tick_.pack(*tick)

def _bar_(update_id: UpdateID, index: int, place: int, label: datetime, gap: tuple, ticks: list[tuple]) -> bytes:
    """Builds the record of a bar of the platform from its gap tick and its other eight."""
    packed = b"".join(RealtimeAPI._binary_tick_.pack(*tick) for tick in (gap, *ticks))
    return bytes((update_id.value, index, place)) + BinaryAPI.INT64.pack(datetime_to_epoch(label)) + packed + BinaryAPI.FLOAT64.pack(12.0)

def _end_(moment: datetime = MOMENT, *held: tuple) -> bytes:
    """Builds the update that ends a batch."""
    records = b"".join(RealtimeAPI._binary_held_.pack(index, 0.0, datetime_to_epoch(moment), ask, bid, 1.0, 1.0, 0.9, 0.9, 1.0) for index, ask, bid in held)
    return bytes((UpdateID.Complete.value, 0)) + BinaryAPI.INT64.pack(datetime_to_epoch(moment)) + records

def _told_(run: RealtimeAPI, *batches: list[bytes]) -> list[tuple]:
    """Feeds batches and gives what the run is told of up to the first `Complete`: the update, its mandate and, for a bar, its market and its open."""
    records, told = [record for batch in batches for record in batch], []
    run._receive_ = MagicMock(side_effect=records)
    while (update_id := run.receive_update_id()) is not UpdateID.Complete:
        index = run._receive_update_mandate_()
        run._enter_(index)
        name, bar = run._receive_update_market_bar_()
        told.append((update_id.name, index, name, bar.Timestamp.DateTime))
    return told

def _sent_(run: RealtimeAPI) -> list[tuple]:
    """Gives the actions answered so far as their name and whether they ask for another batch."""
    records = [call.args[0] for call in run._transport_.send.call_args_list]
    return [(ActionID(record[0]).name, len(record) > 2 and record[2] != 0) for record in records]

@pytest.mark.parametrize("timeframe", ["T1", "T100", "R5", "M7", "M90", "D2", "D3"])
def test_the_ticks_are_asked_for_where_the_platform_has_no_such_bars(timeframe):
    """cTrader has no Renko or M90 and cuts M7, D2 and D3 by another rule, so those are built here from every tick."""
    assert _system_({"Signal": timeframe}, timeframe=timeframe)._roster_() == "|EURUSD|EURUSD T1"

def test_each_mandate_asks_for_its_own_markets_and_the_portfolio_for_its_own(stored):
    """Mandates may hear different markets, a market may be of a product that is only read, and the portfolio's come last, without a symbol of their own."""
    run = _system_({"Signal": "H1", "Daily": "D1"}, {"Fast": "M5", "Yen": ["USDJPY", "R5"]}, tickers=("EURUSD", "GBPUSD"), portfolio={"Risk": ["USDJPY", "H4"]})
    assert run._roster_().split("\n") == ["|EURUSD|EURUSD H1|EURUSD D1", "|GBPUSD|GBPUSD M5|USDJPY T1", "||USDJPY H4"]

@pytest.mark.parametrize("markets, timeframe, streamable", [(({"Signal": "H1", "Daily": "D1"},), "H1", True), (({"Signal": "H1"}, {"Signal": "H1"}), "H1", True),
                                                            (({"Signal": "D1"},), "H1", False), (({"Signal": "M45", "Hour": "H1"},), "M45", False), (({"Fast": "M30", "Slow": "M45"},), "M30", False),
                                                            (({"Signal": "H1", "Ticks": "T10"},), "H1", False), (({"Signal": "R5"},), "R5", False), (({"Signal": "T100"},), "T100", False),
                                                            (({"Signal": "H1"}, {"Signal": "H1", "Daily": "D1"}), "H1", False), (({"Signal": "H1", "Yen": ["USDJPY", "H1"]},), "H1", False)])
def test_which_runs_the_platforms_own_bars_can_start(markets, timeframe, streamable):
    """Only a run whose mandates hear the same markets of their own product, closing with the chart's, can wait for the platform's bars; any other needs the stored ticks."""
    assert _system_(*markets, tickers=TICKERS[::2][:len(markets)], timeframe=timeframe)._streamable_() is streamable

def test_a_live_run_starts_from_the_stored_ticks(stored):
    """A live run with current ticks waits for no bar: its markets hold their history before the first record."""
    run = _started_(_system_({"Signal": "H1", "Daily": "D1"}, technical={"Signal": {"Mean": ["SMA", 20]}, "Daily": {}}))
    assert run._taped_ and run._warmups_[0].Frames["Signal"].height > run._measure_(run.indicators["Signal"]) > 0
    assert run._warmups_[0].Frames["Signal"]["Timestamp"][-1] == datetime(2024, 5, 14, 12)

@pytest.mark.parametrize("moment, together", [(datetime(2024, 5, 14, 13, 7, 23), True), (datetime(2024, 5, 14, 12, 3), False)])
def test_the_history_is_the_one_a_backtest_starts_with(stored, monkeypatch, moment, together):
    """A backtest that starts at the finest market's last bar gives each market its window before that moment and every bar known since, and so does a live run."""
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: moment))
    monkeypatch.setattr(Realtime, "utc_now", lambda: moment)
    run = _system_({"Slow": "H4", "Signal": "H1"}, technical={"Signal": {"Mean": ["SMA", 8]}, "Slow": {"Mean": ["SMA", 5]}})
    run._survey_()
    super(RealtimeAPI, run)._connect_()
    run._clock_ = moment
    run._load_feeds_()
    frames = run._warmups_[0].Frames
    assert frames["Signal"].height == run._measure_(run.indicators["Signal"]) + 1
    # In summer an H4 bar closes at 13 UTC, together with the hour's, and none does at 12
    assert frames["Slow"].height == run._measure_(run.indicators["Slow"]) + together

def test_mandates_of_different_timeframes_start_from_one_moment(stored):
    """A backtest starts all its mandates at one moment, so each market holds its window before the oldest of their last bars and every bar since, the portfolio's own too."""
    run = _started_(_system_({"Signal": "H4"}, {"Fast": "M5"}, tickers=("EURUSD", "GBPUSD"), portfolio={"Risk": ["USDJPY", "H1"]}, technical=None))
    slow, fast = (run._warmups_[index].Frames for index in (0, 1))
    assert slow["Signal"]["Timestamp"][-1] == datetime(2024, 5, 14, 9) and slow["Signal"].height == run._measure_(run.mandates[0].Indicators["Signal"]) + 1
    assert fast["Fast"].height == run._measure_(run.mandates[1].Indicators["Fast"]) + 12 * 4 + 1
    product = run.portfolio.Products["USDJPY"]
    assert product.Markets["Risk"].dataframe().height == run._measure_(product.Indicators["Risk"]) + 4

@pytest.mark.parametrize("system", [SystemType.Live, SystemType.Simulation])
def test_a_run_of_todays_kind_waits_for_bars_without_current_ticks(stored, monkeypatch, system):
    """In cTrader's backtester, and live when the ticks are not followed, the platform's own bars warm the run up as before."""
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: MOMENT - timedelta(minutes=3)))
    run = _started_(_system_({"Signal": "H1"}, system=system))
    assert not run._taped_ and not run._feeds_

@pytest.mark.parametrize("through, reason", [(None, "The stored Ticks of EURUSD are not followed"), (MOMENT - timedelta(minutes=3), "The stored Ticks of EURUSD stop at 2024-05-14 13:04:23")])
def test_a_run_that_needs_the_stored_ticks_says_why_it_cannot_start(stored, monkeypatch, through, reason):
    """Without current ticks a live run on Renko is refused with the reason."""
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: through))
    with pytest.raises(ValueError, match=f"Phase Warmup: Refused · {reason}"): _started_(_system_({"Signal": "R5"}, timeframe="R5"))

def test_the_history_waits_for_the_ticks_still_being_stored(stored, monkeypatch):
    """The last seconds before the start reach the database a little later, and a bar that ends with them must hold them all."""
    behind, waited = [MOMENT - timedelta(seconds=15)], []
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: behind[0]))
    monkeypatch.setattr(TapeAPI, "before", classmethod(lambda cls, *args, before=TapeAPI.before, **kwargs: waited.append(behind[0]) or before(*args, **kwargs)))
    monkeypatch.setattr(Realtime.time, "sleep", lambda seconds: behind.__setitem__(0, behind[0] + timedelta(seconds=10)))
    _started_(_system_({"Signal": "H1"}))
    assert waited and min(waited) >= MOMENT

def test_a_run_whose_ticks_stop_coming_is_refused(stored, monkeypatch):
    """When the ticks up to the start do not come, the cBot is told that the run is refused instead of waiting for it."""
    clock = [0.0]
    monkeypatch.setattr(DownloadAPI, "through", staticmethod(lambda db, uid: MOMENT - timedelta(seconds=15)))
    monkeypatch.setattr(Realtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(Realtime.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    run = _system_({"Signal": "H1"})
    run._survey_()
    super(RealtimeAPI, run)._connect_()
    run._receive_ = MagicMock(side_effect=[bytes((UpdateID.Init.value, 0)), _end_()])
    init = next(route for routes in run.system_management().state(name="Initialization")._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "init")
    assert run.receive_update_id() is UpdateID.Init
    with pytest.raises(RuntimeError, match="Phase Warmup: Failed · The stored Ticks of EURUSD stop at 2024-05-14 13:07:08"): init.perform(MagicMock())
    assert _sent_(run) == [("Shutdown", False)] and 45.0 <= clock[0] <= 90.0

def test_a_product_the_provider_does_not_have_is_refused_by_name(stored, monkeypatch):
    """A market of a product that is only read has to name one of the provider."""
    monkeypatch.setattr(Realtime, "SecurityAPI", lambda **kwargs: SecurityAPI())
    with pytest.raises(ValueError, match="Market Yen: Refused · USDJPY is not a product of Spotware"): _started_(_system_({"Signal": "H1", "Yen": ["USDJPY", "H1"]}))

def test_a_batch_of_nothing_but_ticks_is_answered_at_once(stored):
    """Ticks of a bar still being built tell nobody anything, so the run answers without a cycle and goes on with the next batch."""
    run = _started_(_system_({"Signal": "H1"}, {"Signal": "M90", "Hour": "H1"}, tickers=("EURUSD", "GBPUSD")))
    first = _wire_(stored, 3, datetime_to_epoch(MOMENT))
    run._unpack_([_tick_(1, 0, first)])
    assert run._feeds_[(1, 0)].Joined
    run._receive_ = MagicMock(side_effect=[_tick_(1, 0, _wire_(stored, 3, first[0] + 1)), _end_(), bytes((UpdateID.Shutdown.value, 0))])
    assert run.receive_update_id() is UpdateID.Shutdown and _sent_(run) == [("Complete", False)]

def test_a_built_bar_closes_before_the_next_opens_in_a_cycle_of_its_own(stored):
    """What a mandate's only market orders on a close is carried out before the open is told, so the open waits for a batch the run asks for."""
    run = _started_(_system_({"Signal": "M7"}, timeframe="M7"))
    run._unpack_([_tick_(0, 0, _wire_(stored, 1, datetime_to_epoch(MOMENT)))])
    crossing = _wire_(stored, 1, datetime_to_epoch(datetime(2024, 5, 14, 13, 14)))
    assert [each[0] for each in _told_(run, [_tick_(0, 0, crossing), _end_()])] == ["BarClosed"]
    run.send_action(CompleteActionAPI())
    assert _sent_(run) == [("Complete", True)] and [each[0] for each in _told_(run, [_end_()])] == ["BarOpened"]
    run.send_action(CompleteActionAPI())
    assert _sent_(run)[1:] == [("Complete", False)]

def test_the_opens_kept_back_for_two_mandates_are_told_one_mandate_at_a_time(stored):
    """Batches raised during an exchange follow each other before the one the run asked for, so the opens of both mandates wait, each for a batch of its own."""
    run = _started_(_system_({"Signal": "M7"}, {"Signal": "M7"}, tickers=("EURUSD", "GBPUSD"), timeframe="M7"))
    for index, uid in ((0, 1), (1, 3)): run._unpack_([_tick_(index, 0, _wire_(stored, uid, datetime_to_epoch(MOMENT)))])
    crossing = [_wire_(stored, uid, datetime_to_epoch(datetime(2024, 5, 14, 13, 14))) for uid in (1, 3)]
    told = []
    for batch in ([_tick_(0, 0, crossing[0]), _end_()], [_tick_(1, 0, crossing[1]), _end_()], [_end_()], [_end_()]):
        told += [each[:2] for each in _told_(run, batch)]
        run.send_action(CompleteActionAPI())
    assert told == [("BarClosed", 0), ("BarClosed", 1), ("BarOpened", 0), ("BarOpened", 1)]
    assert _sent_(run) == [("Complete", True), ("Complete", True), ("Complete", True), ("Complete", False)]

def test_several_markets_share_one_cycle_with_the_closes_first(stored):
    """A mandate with several markets hears all of an instant at once: every close, then every open in the order it declared its markets."""
    run = _started_(_system_({"Minute": "M7", "Brick": "T1"}, timeframe="M7"))
    first = _wire_(stored, 1, datetime_to_epoch(MOMENT))
    run._unpack_([_tick_(0, 0, first), _tick_(0, 1, first)])
    crossing = _wire_(stored, 1, datetime_to_epoch(datetime(2024, 5, 14, 13, 18)))
    told = _told_(run, [_tick_(0, 0, crossing), _tick_(0, 1, crossing), _end_()])
    names = [(update, market) for update, _, market, _ in told]
    assert ("BarClosed", "Minute") in names and ("BarOpened", "Minute") in names and not run._later_
    assert [update for update, _ in names] == sorted((update for update, _ in names), key=["BarClosed", "BarOpened"].index)

def test_an_open_is_kept_from_a_strategy_that_does_not_hear_it(stored):
    """The ticks come to build the bars, whatever the strategy subscribes to; it is only told what it hears."""
    run = _started_(_system_({"Signal": "T1"}, timeframe="T1", strategy=_Closer_))
    first = _wire_(stored, 1, datetime_to_epoch(MOMENT))
    run._unpack_([_tick_(0, 0, first)])
    told = _told_(run, [_tick_(0, 0, _wire_(stored, 1, first[0] + 1)), _end_()])
    assert told and {each[0] for each in told} == {"BarClosed"} and not run._later_

@pytest.mark.parametrize("place, whole", [(0, []), (1, ["BarClosed"])])
def test_the_charts_first_bar_is_left_out_when_it_was_seen_from_its_middle(place, whole):
    """In a start on the platform's bars the chart's first one has to be whole; a coarser market's is taken as it is, as its history is spliced to it."""
    run = _system_({"Signal": "H1", "Daily": "D1"}, system=SystemType.Simulation)
    label = datetime(2024, 5, 14)
    tick = (datetime_to_epoch(label) + 5000, 1.1, 1.0999, 1.0, 1.0, 0.9, 0.9, 1.0)
    before = (datetime_to_epoch(label) - 5000, *tick[1:])
    assert [each[0] for each in _told_(run, [_bar_(UpdateID.BarClosed, 0, place, label, tick, [tick] * 8), _end_()])] == whole
    assert [each[0] for each in _told_(run, [_bar_(UpdateID.BarClosed, 0, place, label, before, [tick] * 8), _end_()])] == ["BarClosed"]

def test_a_bar_of_a_read_product_carries_its_security(stored):
    """A market of another product tells bars of that product, not of the one the mandate trades."""
    run = _started_(_system_({"Signal": "H1", "Yen": ["USDJPY", "T1"]}))
    first = _wire_(stored, 2, datetime_to_epoch(MOMENT))
    run._unpack_([_tick_(0, 1, first)])
    run._receive_ = MagicMock(side_effect=[_tick_(0, 1, _wire_(stored, 2, first[0] + 1)), _end_()])
    assert run.receive_update_id() is UpdateID.BarClosed
    name, bar = run._receive_update_market_bar_()
    assert name == "Yen" and bar.Security.UID == 2

class _Opener_(_Listener_):
    """A strategy whose machine waits for the bars of a market to open."""

    def signal_management(self):
        """Declares the machine."""
        machine = self.machine("Signal Management")
        waiting = machine.state(name="Waiting")
        waiting.on(market="Yen", event=UpdateID.BarOpened, action=lambda update: None)
        waiting.on(event=UpdateID.Shutdown, to=machine.state(name="Ended", end=True))
        return machine

@pytest.mark.parametrize("timeframe, refused", [("R5", True), ("M90", False)])
def test_what_a_backtest_cannot_tell_is_refused_live_too(stored, timeframe, refused):
    """A backtest does not tell the opening of a brick of a product that is only read, so a live run that waits for one is refused by the same words."""
    run = _started_(_system_({"Signal": "H1", "Yen": ["USDJPY", timeframe]}, strategy=_Opener_))
    engine = run._dispatcher_(run.system_management())
    if not refused: return run._wire_(engine)
    with pytest.raises(ValueError, match="Market Yen: Refused · The opening of a brick is told only of the security traded"): run._wire_(engine)

def test_the_portfolio_hears_its_own_markets_before_anything_is_reviewed(stored):
    """Its bars never reach a mandate; `_brief_` tells them once, with the books at the quotes that ended the batch."""
    run = _started_(_system_({"Signal": "H1"}, portfolio={"Risk": ["USDJPY", "T1"]}))
    assert run.portfolio.Products["USDJPY"].Security.UID == 2
    first = _wire_(stored, 2, datetime_to_epoch(MOMENT))
    run._unpack_([_tick_(1, 0, first)])
    run._briefing_ = []
    run._receive_ = MagicMock(side_effect=[_tick_(1, 0, _wire_(stored, 2, first[0] + 1)), _end_()])
    assert run.receive_update_id() is UpdateID.Complete and run._briefing_
    engine = MagicMock()
    engine.oversee.side_effect = lambda event, update, name: [(event, name, update.Security.UID)]
    told = run._brief_(engine)
    assert set(told) == {(UpdateID.BarClosed, "Risk", 2)} and run._brief_(engine) == []

def test_the_end_of_a_recovery_asks_for_another_batch(stored):
    """What was wanted while down, and the levels of the loss limits after the trades of that time, do not wait for the market's next event."""
    run = _started_(_system_({"Signal": "H1"}))
    run.send_action(CompleteActionAPI())
    run._restored_, run._reached_, run._horizon_ = True, MOMENT, MOMENT
    run.send_action(CompleteActionAPI())
    assert _sent_(run) == [("Complete", False), ("Complete", True)]
    run._resume_ = lambda: []
    run._receive_ = MagicMock(side_effect=[_end_()])
    assert run.receive_update_id() is UpdateID.Complete
    run.send_action(CompleteActionAPI())
    assert _sent_(run)[-1] == ("Complete", False)

def test_a_refusal_answers_the_batch_that_was_already_read(stored):
    """When the batch's end was already read, the cBot waits for the answer, so the refusal must not wait for another one."""
    run = _system_({"Signal": "H1"})
    run._receive_ = MagicMock(side_effect=[bytes((UpdateID.Account.value, 0)), _end_()])
    assert run.receive_update_id() is UpdateID.Account
    run._refuse_()
    assert _sent_(run) == [("Shutdown", False)] and not run._transport_.receive.called

def test_the_range_of_a_run_follows_its_finest_market(stored):
    """A run on bars the chart does not have still reports the days it covered, from the finest bars it hears."""
    run = _started_(_system_({"Slow": "D1", "Signal": "M90"}))
    update = next(route for routes in run.system_management().state(name="Execution")._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "update")
    for name, day in (("Slow", 9), ("Signal", 10), ("Signal", 11), ("Slow", 12)):
        event = MagicMock()
        event.Market.Name, event.Bar.Timestamp.DateTime = name, datetime(2023, 1, day)
        update.perform(event)
    assert (run._start_timestamp_, run._stop_timestamp_) == (datetime(2023, 1, 10), datetime(2023, 1, 11))

def test_execution_is_asked_for_once_every_security_is_known(stored):
    """A run that starts from the stored ticks waits for no bar, only for the terms of every product it trades."""
    run = _started_(_system_({"Signal": "H1"}, {"Signal": "H1"}, tickers=("EURUSD", "GBPUSD")))
    ready = next(route for routes in run.system_management().state(name="Initialization")._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "ready")
    run._enter_(0)
    assert not ready.perform(MagicMock())
    run._enter_(1)
    assert [action.ActionID for action in ready.perform(MagicMock())] == [ActionID.Execution]
    run._taped_ = False
    assert not ready.perform(MagicMock())