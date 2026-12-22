"""Tests for `Library.System.Limit` and the limited action path of both engines: the limits on new exposure, offline and live, and the live refusals of a pause and of an unsaved snapshot.

The backtests need the `Quant` tape and skip when it is unavailable.
"""
from argparse import ArgumentParser, Namespace
from datetime import datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from Library.Book.Book import BookAPI
from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System import BacktestingAPI
from Library.System.Limit import LimitAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Library.Protocol.Action import (
    CloseBuyPositionActionAPI,
    DecreaseBuyPositionVolumeActionAPI,
    IncreaseBuyPositionVolumeActionAPI,
    ModifyBuyLimitOrderVolumeActionAPI,
    ModifyBuyPositionVolumeActionAPI,
    OpenBuyLimitOrderActionAPI,
    OpenBuyPositionActionAPI,
    ShutdownActionAPI
)

def _open_(volume: float = 10000.0) -> OpenBuyPositionActionAPI:
    """Build an open-buy action of the given volume.

    Args:
        volume: Volume of the position to open.

    Returns:
        The open-buy action.
    """
    return OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=volume, StopLoss=20.0, TakeProfit=None)

def _book_(positions: dict = None, orders: dict = None) -> BookAPI:
    """Build a book holding long positions and waiting buy orders.

    Args:
        positions: The volume of each position, by identifier.
        orders: The volume of each waiting order, by identifier.

    Returns:
        The book.
    """
    book = BookAPI()
    book._positions_ = {uid: SimpleNamespace(UID=uid, Volume=volume, IsLong=True, IsShort=False, NetPnL=0.0) for uid, volume in (positions or {}).items()}
    book._orders_ = {uid: SimpleNamespace(UID=uid, Volume=volume, IsBuy=True, IsSell=False) for uid, volume in (orders or {}).items()}
    return book

def test_an_action_adds_exposure_when_it_opens_or_raises_a_volume():
    """Opening and raising the volume of a position or a waiting order add exposure; closing and lowering do not."""
    book = _book_(positions={1: 8000.0}, orders={2: 8000.0})
    adding = [_open_(), IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=9000.0)]
    keeping = [CloseBuyPositionActionAPI(PositionID=1), DecreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=7000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=8000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=7000.0)]
    assert all(LimitAPI.adds(action, book) for action in adding)
    assert not any(LimitAPI.adds(action, book) for action in keeping)

def test_volume_and_position_limits():
    """An open beyond the volume limit or the position count is refused, and one within both is allowed."""
    limit = LimitAPI({"Volume": 20000.0, "Positions": 2})
    moment = datetime(2026, 10, 21, 12)
    assert limit.refuse(_open_(30000.0), 0, 10000.0, 10000.0, moment).startswith("Volume")
    assert limit.refuse(_open_(), 2, 10000.0, 10000.0, moment).startswith("Positions")
    assert limit.refuse(_open_(), 1, 10000.0, 10000.0, moment) is None

def test_the_daily_loss_counts_from_the_days_opening_balance_in_the_brokers_zone():
    """The daily loss is measured from the day's opening balance, with the day rolling over at midnight in the broker's zone."""
    limit = LimitAPI({"DailyLoss": 5.0, "Zone": "Europe/Prague"})
    assert limit.refuse(_open_(), 0, 10000.0, 9600.0, datetime(2026, 10, 21, 12)) is None
    assert limit.refuse(_open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 21)).startswith("Daily Loss")
    assert limit.refuse(_open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 22, 30)) is None

def test_the_total_loss_counts_from_the_start_and_survives_a_restart():
    """The total loss is measured from the first balance seen and is restored through its memory."""
    limit = LimitAPI({"TotalLoss": 10.0})
    assert limit.refuse(_open_(), 0, 10000.0, 10000.0, datetime(2026, 10, 21, 12)) is None
    restored = LimitAPI({"TotalLoss": 10.0})
    restored.recall(limit.memory())
    assert restored.refuse(_open_(), 0, 8950.0, 8950.0, datetime(2026, 10, 25, 12)).startswith("Total Loss")

def test_a_loss_taken_before_the_days_first_order_counts_as_the_days():
    """The day opens with the last balance of the day before, so a position closed at a loss overnight counts, and a restart remembers it."""
    limit = LimitAPI({"DailyLoss": 3.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    restored = LimitAPI({"DailyLoss": 3.0})
    restored.recall(limit.memory())
    for each in (limit, restored):
        each.track(9600.0, datetime(2026, 10, 22, 1))
        assert each.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 10)).startswith("Daily Loss")
        assert each.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 23, 10)) is None

def test_a_snapshot_saved_before_the_last_balance_was_kept_is_still_read():
    """A memory without the last balance restores the day, and the next day opens with the balance then seen."""
    limit = LimitAPI({"DailyLoss": 3.0})
    limit.recall({"Day": "2026-10-21", "Opening": 10000.0, "Start": 10000.0})
    assert limit.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 21, 12)).startswith("Daily Loss")
    assert limit.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 12)) is None

def _engine_(paused: bool, unsaved: bool = False, limits: dict = None, books: tuple = ()) -> SimpleNamespace:
    """Build a minimal stand-in for a realtime engine that records the answers given to refused actions.

    Args:
        paused: Whether the deployment is paused.
        unsaved: Whether the latest snapshot is unsaved.
        limits: The deployment's limits.
        books: The book of each product, one empty book by default.

    Returns:
        The stand-in engine; its `Answered` list holds `(action name, reason)` pairs.
    """
    answered, account = [], SimpleNamespace(Balance=10000.0)
    books = books or (_book_(),)
    total = BookAPI() if len(books) > 1 else books[0]
    for index, book in enumerate(books):
        book._account_ = account
        if len(books) > 1: total.join(str(index), book)
    total._account_ = account
    engine = SimpleNamespace(_paused_=paused, _unsaved_=unsaved, _several_=len(books) > 1, book=books[0], portfolio=SimpleNamespace(Book=total), account=account, _limit_=LimitAPI(limits or {}), Answered=answered,
                             _task_={}, _pending_=[], _replaying_=False, _recovering_=False, _engine_=SimpleNamespace(System=SimpleNamespace(At=SimpleNamespace(Name="Execution"))))
    engine.mandates = [SimpleNamespace(Book=book, Ticker=str(index)) for index, book in enumerate(books)]
    engine._refresh_ = lambda: None
    engine._trading_ = RealtimeAPI._trading_
    engine._mandate_at_, engine._book_of_, engine._adds_ = (partial(method, engine) for method in (RealtimeAPI._mandate_at_, RealtimeAPI._book_of_, RealtimeAPI._adds_))
    engine._now_, engine._blocked_, engine._enforce_, engine._kind_ = partial(RealtimeAPI._now_, engine), partial(RealtimeAPI._blocked_, engine), partial(RealtimeAPI._enforce_, engine), RealtimeAPI._kind_
    engine._answer_ = lambda action, reason: answered.append((action.ActionID.name, reason))
    return engine

def test_a_paused_deployment_refuses_new_risk_and_still_manages_what_it_holds():
    """A paused deployment answers an open with `Paused` and still lets a close through."""
    engine = _engine_(paused=True)
    kept = RealtimeAPI._limited_(engine, [_open_(), CloseBuyPositionActionAPI(PositionID=1)])
    assert [action.ActionID.name for action in kept] == ["CloseBuyPosition"]
    assert engine.Answered == [("OpenBuyPosition", "Paused")]

def test_an_unsaved_snapshot_and_the_limits_refuse_new_risk_in_that_order():
    """An unsaved snapshot is refused before the limits are consulted."""
    engine = _engine_(paused=False, unsaved=True, limits={"Volume": 1.0})
    assert RealtimeAPI._limited_(engine, [_open_()]) == [] and engine.Answered == [("OpenBuyPosition", "Snapshot Unsaved")]
    engine = _engine_(paused=False, limits={"Volume": 1.0})
    assert RealtimeAPI._limited_(engine, [_open_()]) == [] and engine.Answered[0][1].startswith("Volume")

def test_a_cycle_without_actions_still_tells_the_limit_the_balance():
    """The engine reports the balance on every cycle, so a loss booked while nothing is opened reaches the daily limit."""
    engine = _engine_(paused=False, limits={"DailyLoss": 3.0})
    RealtimeAPI._limited_(engine, [])
    assert engine._limit_.memory()["Opening"] == 10000.0

def test_orders_sent_together_count_against_the_position_limit():
    """Each open let through takes a place, so opens sent together cannot pass the limit together, whatever their kind."""
    engine = _engine_(paused=False, limits={"Positions": 2})
    kept = RealtimeAPI._limited_(engine, [_open_(), _open_(), _open_(), OpenBuyLimitOrderActionAPI(Volume=10000.0, LimitPrice=1.1, StopLoss=None, TakeProfit=None)])
    assert len(kept) == 2
    assert [reason for _, reason in engine.Answered] == ["Positions 2 at 2", "Positions 2 at 2"]

def test_a_raised_volume_is_checked_against_the_limits():
    """Raising a position or a waiting order past the volume limit is refused, and lowering either passes."""
    engine = _engine_(paused=False, limits={"Volume": 10000.0}, books=(_book_(positions={1: 8000.0}, orders={2: 8000.0}),))
    lowered = [ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=5000.0)]
    raised = [ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=1000000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=1000000.0)]
    assert RealtimeAPI._limited_(engine, lowered + raised) == lowered
    assert [name for name, _ in engine.Answered] == ["ModifyBuyPositionVolume", "ModifyBuyLimitOrderVolume"]

def test_a_paused_deployment_raises_no_volume():
    """A paused deployment refuses to raise a volume and still lowers one."""
    engine = _engine_(paused=True, books=(_book_(positions={1: 8000.0}),))
    lowered, raised = ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0)
    assert RealtimeAPI._limited_(engine, [lowered, raised]) == [lowered]
    assert engine.Answered == [("ModifyBuyPositionVolume", "Paused")]

def test_a_waiting_order_takes_a_place():
    """A waiting order counts as a position, since the broker fills it without asking again."""
    engine = _engine_(paused=False, limits={"Positions": 2}, books=(_book_(positions={1: 8000.0}, orders={2: 8000.0}),))
    assert RealtimeAPI._limited_(engine, [_open_()]) == [] and engine.Answered == [("OpenBuyPosition", "Positions 2 at 2")]

def test_the_positions_of_every_product_count():
    """A run of several products counts what each of them holds."""
    engine = _engine_(paused=False, limits={"Positions": 2}, books=(_book_(positions={1: 8000.0}), _book_(positions={2: 8000.0})))
    opening = _open_()
    opening.Security = "1"
    assert RealtimeAPI._limited_(engine, [opening]) == [] and engine.Answered == [("OpenBuyPosition", "Positions 2 at 2")]

def test_an_action_about_no_product_passes_in_a_run_of_several():
    """The run's own actions name no product, so no book is looked up for them."""
    engine, shutdown = _engine_(paused=True, books=(_book_(), _book_())), ShutdownActionAPI()
    assert RealtimeAPI._limited_(engine, [shutdown]) == [shutdown]

def test_a_volume_raised_while_down_waits_for_the_catch_up_policy():
    """After a downtime `Wait` sends a lowered volume and not a raised one, which only `Act` sends."""
    lowered, raised = ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=5000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0)
    for policy, expected in (("Wait", [lowered]), ("Act", [lowered, raised])):
        engine = _engine_(paused=False, books=(_book_(positions={1: 8000.0}, orders={2: 8000.0}),))
        engine._settings_, engine._intercepted_, engine._kind_, engine._retarget_ = SimpleNamespace(catch_up=policy), [lowered, raised], RealtimeAPI._kind_, lambda: []
        assert RealtimeAPI._resume_(engine) == expected

def test_an_unsaved_snapshot_holds_back_a_raised_volume():
    """When the snapshot of a cycle cannot be saved, a raised volume is refused and a lowered one still leaves."""
    engine, sent = object.__new__(RealtimeAPI), []
    book = _book_(positions={1: 8000.0})
    lowered, raised = ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0)
    engine._replaying_, engine._recovering_, engine._announced_, engine._task_, engine._pending_ = False, False, True, {}, []
    engine._engine_ = SimpleNamespace(System=SimpleNamespace(At=SimpleNamespace(Name="Execution")))
    engine._limited_, engine._save_, engine._book_of_, engine._answer_ = lambda actions: actions, lambda actions: False, lambda action: book, lambda action, reason: sent.append(reason)
    with patch.object(SystemAPI, "_process_actions_", lambda self, actions, terminated: sent.append(actions)): engine._process_actions_([lowered, raised])
    assert sent == ["Snapshot Unsaved", [lowered]]

@pytest.fixture(scope="module")
def market() -> dict:
    """Load the securities the backtests trade and the hourly timeframe.

    Returns:
        Each security by its ticker, and the timeframe under `H1`.

    Raises:
        Skipped: When the database or a tape is unavailable.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            found = {ticker: SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD")}
            if any(TapeAPI.first(db, security.UID) is None for security in found.values()): pytest.skip("No tape")
            return {**found, "H1": TimeframeAPI(UID="H1", db=db, autoload=True)}
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")

def _backtest_(market: dict, *steps: str, tickers: tuple = ("EURUSD",), section: dict = None, start: str = "2023-01-03", stop: str = "2023-01-06", **kwargs) -> tuple:
    """Run a script offline and keep what it was refused.

    Args:
        market: The securities and the timeframe.
        *steps: The script.
        tickers: The securities traded.
        section: The `LimitManagement` section of the parameters.
        start: The first day.
        stop: The last day.
        **kwargs: Further arguments of the engine.

    Returns:
        The finished engine and the `(action name, reason)` of each refusal, in order; the engine's `Refusers` lists the strategies refused.
    """
    refused, refusers = [], []

    class Listener(ScriptStrategyAPI):
        """Script that keeps its refusals."""

        def _log_denied_(self, update) -> None:
            """Keep a refusal.

            Args:
                update: The denial.
            """
            refused.append((update.ActionID.name, update.Reason))
            refusers.append(self)

    securities = [market[ticker] for ticker in tickers]
    parameters = {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"]}, **({"LimitManagement": section} if section else {})}
    system = BacktestingAPI(strategy=Listener, security=securities if len(securities) > 1 else securities[0], timeframe=market["H1"], resolution=MISSING, start=start, stop=stop,
                            **{"parameters": Parameter(parameters, "Limit.yml"), "account": ("USD", 10000.0, 30.0, None, "Hedged"), "spread": (SpreadType.Accurate, MISSING), "commission": (CommissionType.Accurate, MISSING), "swap": (SwapType.Accurate, MISSING, MISSING), "report": False, "export": False, **kwargs})
    with system: system.run()
    system.Refusers = refusers
    return system, refused

@pytest.mark.parametrize("given", [{"section": {"Positions": [1]}}, {"limits": {"Positions": 1}}], ids=["file", "flag"])
def test_a_backtest_refuses_what_a_deployment_refuses(market, given):
    """Two opens on one bar under a limit of one position give one position and one refusal with the live reason, whether the file or a flag sets the limit."""
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000", **given)
    assert len(system.book.BuyPositions) == 1 and refused == [("OpenBuyPosition", "Positions 1 at 1")]

def test_a_backtest_without_limits_refuses_nothing(market):
    """The same script without a limit opens both positions."""
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000")
    assert len(system.book.BuyPositions) == 2 and refused == []

def test_the_limits_count_every_product_of_a_backtest(market):
    """In a run of two securities the position the first one opens takes the place of the other's, and the refusal goes back to the one that asked."""
    system, refused = _backtest_(market, "2 Buy 10000", tickers=("EURUSD", "GBPUSD"), section={"Positions": [1]})
    without = [mandate.Strategy for mandate in system.mandates if not mandate.Book.BuyPositions]
    assert len(without) == 1 and system.Refusers == without and refused == [("OpenBuyPosition", "Positions 1 at 1")]

def test_a_flag_wins_over_the_file():
    """The flags of the command line replace the values of the file's section, key by key."""
    parser = ArgumentParser()
    LimitAPI.declare(parser)
    section = Parameter({"Volume": [1000], "Positions": 3}, "Limit.yml")
    assert LimitAPI.collect(parser.parse_args(["--max-volume", "2000"]), section) == {"Volume": 2000.0, "Positions": 3}
    assert LimitAPI.collect(parser.parse_args([])) == {} and LimitAPI.collect(None, section) == {"Volume": 1000.0, "Positions": 3}

def test_a_limit_the_file_misspells_is_refused_by_name():
    """A key that is no limit stops the run, since a limit silently left out would be a limit not respected."""
    with pytest.raises(ValueError, match="MaxPositions"): LimitAPI.collect(None, Parameter({"MaxPositions": [1]}, "Limit.yml"))

def test_securities_that_give_different_limits_are_refused(market):
    """The limits hold for the account, so the files of a run's securities must agree on them."""
    files = [Parameter({"SignalManagement": {"Script": []}, "PortfolioManagement": {"PositionMode": ["Native"]}, "LimitManagement": {"Positions": [each]}}, "Limit.yml") for each in (1, 2)]
    with pytest.raises(ValueError, match="different limits"): _backtest_(market, tickers=("EURUSD", "GBPUSD"), parameters=files)

def test_the_flags_of_a_deployment_can_be_given_to_another_command():
    """The limits a deployment was given turn back into the same flags, which its twin is run with."""
    parser = ArgumentParser()
    LimitAPI.declare(parser)
    settings = parser.parse_args(["--max-positions", "2", "--daily-loss", "2.5", "--zone", "Europe/Prague"])
    assert LimitAPI.collect(parser.parse_args(LimitAPI.flags(settings))) == LimitAPI.collect(settings) == {"Positions": 2, "DailyLoss": 2.5, "Zone": "Europe/Prague"}
    assert LimitAPI.flags(Namespace()) == []