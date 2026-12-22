"""Tests for `Library.System.Limit` and the limited action path of both engines: the limits on new exposure, offline and live, and the live refusals of a pause and of an unsaved snapshot.

The backtests need the `Quant` tape and skip when it is unavailable.
"""
import json
from argparse import ArgumentParser, Namespace
from datetime import datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest

from Library.Book.Book import BookAPI
from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System import BacktestingAPI
from Library.System.Limit import LimitAPI, StandingAPI, WeightAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Library.Protocol.Action import (
    CloseBuyLimitOrderActionAPI,
    CloseBuyPositionActionAPI,
    DecreaseBuyPositionVolumeActionAPI,
    IncreaseBuyPositionVolumeActionAPI,
    ModifyBuyLimitOrderVolumeActionAPI,
    ModifyBuyPositionStopLossActionAPI,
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

def _refuse_(limit: LimitAPI, action, positions: int, balance: float, equity: float, now: datetime, **weight) -> str:
    """Bring the limits to a moment of the account and ask about an action, as one cycle does.

    Args:
        limit: The limits.
        action: The action.
        positions: The open positions and waiting orders.
        balance: The account's balance.
        equity: The account's equity.
        now: The moment.
        **weight: The fields of the action's weight, when a limit needs one.

    Returns:
        The reason of the refusal, or `None`.
    """
    limit.track(balance, now)
    limit.breach(equity)
    return limit.refuse(action, StandingAPI(Positions=positions, Equity=equity), WeightAPI(**weight) if weight else None)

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
    assert _refuse_(limit, _open_(30000.0), 0, 10000.0, 10000.0, moment).startswith("Volume")
    assert _refuse_(limit, _open_(), 2, 10000.0, 10000.0, moment).startswith("Positions")
    assert _refuse_(limit, _open_(), 1, 10000.0, 10000.0, moment) is None

def test_the_daily_loss_counts_from_the_days_opening_balance_in_the_brokers_zone():
    """The daily loss is measured from the day's opening balance, with the day rolling over at midnight in the broker's zone."""
    limit = LimitAPI({"DailyLoss": 5.0, "Zone": "Europe/Prague"})
    assert _refuse_(limit, _open_(), 0, 10000.0, 9600.0, datetime(2026, 10, 21, 12)) is None
    assert _refuse_(limit, _open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 21)).startswith("Daily Loss")
    assert _refuse_(limit, _open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 22, 30)) is None

def test_the_total_loss_counts_from_the_start_and_survives_a_restart():
    """The total loss is measured from the first balance seen and is restored through its memory."""
    limit = LimitAPI({"TotalLoss": 10.0})
    assert _refuse_(limit, _open_(), 0, 10000.0, 10000.0, datetime(2026, 10, 21, 12)) is None
    restored = LimitAPI({"TotalLoss": 10.0})
    restored.recall(limit.memory())
    assert _refuse_(restored, _open_(), 0, 8950.0, 8950.0, datetime(2026, 10, 25, 12)).startswith("Total Loss")

def test_a_loss_taken_before_the_days_first_order_counts_as_the_days():
    """The day opens with the last balance of the day before, so a position closed at a loss overnight counts, and a restart remembers it."""
    limit = LimitAPI({"DailyLoss": 3.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    restored = LimitAPI({"DailyLoss": 3.0})
    restored.recall(limit.memory())
    for each in (limit, restored):
        each.track(9600.0, datetime(2026, 10, 22, 1))
        assert _refuse_(each, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 10)).startswith("Daily Loss")
        assert _refuse_(each, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 23, 10)) is None

def test_a_snapshot_saved_before_the_last_balance_was_kept_is_still_read():
    """A memory without the last balance restores the day, and the next day opens with the balance then seen."""
    limit = LimitAPI({"DailyLoss": 3.0})
    limit.recall({"Day": "2026-10-21", "Opening": 10000.0, "Start": 10000.0})
    assert _refuse_(limit, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 21, 12)).startswith("Daily Loss")
    assert _refuse_(limit, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 12)) is None

@pytest.mark.parametrize("limits,under,over,reason", [
    ({"Exposure": 200.0}, {"Assets": ("EUR", "USD"), "Exposure": 5000.0}, {"Assets": ("EUR", "USD"), "Exposure": 5001.0}, "Exposure USD 200.01% above 200%"),
    ({"Margin": 40.0}, {"Margin": 1000.0}, {"Margin": 1001.0}, "Margin 40.01% above 40%"),
    ({"Spread": 1.5}, {"Spread": 1.5}, {"Spread": 1.6}, "Spread 1.6 above 1.5"),
    ({"Age": 60.0}, {"Age": 60.0}, {"Age": 61.0}, "Quote Age 61s above 60s")], ids=["exposure", "margin", "spread", "age"])
def test_a_limit_lets_through_up_to_its_number_and_refuses_beyond(limits, under, over, reason):
    """Each limit counts what the account holds plus what the order adds, and its own number is still allowed."""
    limit, standing = LimitAPI(limits), StandingAPI(Equity=10000.0, Margin=3000.0, Exposure={"EUR": 4000.0, "USD": 15000.0})
    assert limit.Weighing and limit.refuse(_open_(), standing, WeightAPI(**under)) is None and limit.refuse(_open_(), standing, WeightAPI(**over)) == reason

def test_longs_and_shorts_of_a_currency_add_up_and_orders_let_through_count_at_once():
    """10,000 bought and 10,000 sold are 20,000 of exposure, and an order let through takes its room before the next one is asked about."""
    limit, standing = LimitAPI({"Exposure": 150.0, "Margin": 50.0}), StandingAPI(Equity=10000.0)
    weight = WeightAPI(Assets=("EUR", "USD"), Exposure=10000.0, Margin=300.0)
    assert limit.refuse(_open_(), standing, weight) is None
    standing.grow(weight, True)
    assert (standing.Positions, standing.Margin, standing.Exposure) == (1, 300.0, {"EUR": 10000.0, "USD": 10000.0})
    assert limit.refuse(_open_(), standing, weight) == "Exposure EUR 200% above 150%"

def test_what_cannot_be_weighed_is_refused():
    """Without a quote or without equity nothing can be measured against the limits, so nothing opens."""
    limit = LimitAPI({"Exposure": 200.0})
    assert limit.refuse(_open_(), StandingAPI(Equity=10000.0), None) == "Quote Missing"
    assert limit.refuse(_open_(), StandingAPI(Equity=0.0), WeightAPI(Assets=("EUR", "USD"), Exposure=1.0)).startswith("Exposure EUR")
    assert limit.refuse(_open_(), StandingAPI(Equity=10000.0), WeightAPI(Assets=("EUR", "USD"), Exposure=float("nan"))).startswith("Exposure EUR")

def test_requests_count_over_the_last_minute():
    """The number of requests is counted over any 60 seconds, not over the minute of the clock."""
    limit, start = LimitAPI({"Requests": 2}), datetime(2026, 10, 21, 12, 0, 50)
    for seconds in (0, 20): limit.count(start + timedelta(seconds=seconds))
    assert limit.full(start + timedelta(seconds=59)) == "Requests 2 at 2 a minute" and limit.full(start + timedelta(seconds=60)) is None
    assert LimitAPI({"Positions": 1}).full(start) is None

def test_a_loss_limit_tells_the_equity_it_acts_at_and_when_its_day_ends():
    """The highest loss limit not yet reached is the one to watch, and the day ends at the midnight of its zone."""
    limit = LimitAPI({"DailyLoss": 5.0, "TotalLoss": 10.0, "Zone": "Europe/Prague"})
    assert limit.level() is None
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    assert limit.level() == pytest.approx(9500.0) and limit.roll() == datetime(2026, 10, 21, 22)
    assert limit.breach(9500.01) is None and limit.breach(9500.0) == "Daily Loss 5%" and not limit.Closing
    assert limit.level() == pytest.approx(9000.0) and limit.breach(9400.0) is None
    limit.track(9800.0, datetime(2026, 10, 21, 21))
    limit.track(9800.0, datetime(2026, 10, 21, 22))
    assert limit.roll() == datetime(2026, 10, 22, 22) and limit.level() == pytest.approx(9310.0)
    assert LimitAPI({"Volume": 1.0}).level() is None and LimitAPI({"TotalLoss": 1.0}).roll() is None

def test_a_recovered_equity_does_not_lift_a_breach():
    """Once reached, a daily loss refuses until the next day and a total loss for good, whatever the equity does since."""
    limit = LimitAPI({"DailyLoss": 5.0})
    assert _refuse_(limit, _open_(), 0, 10000.0, 9500.0, datetime(2026, 10, 21, 12)) == "Daily Loss 5% reached"
    assert _refuse_(limit, _open_(), 0, 10000.0, 10200.0, datetime(2026, 10, 21, 13)) == "Daily Loss 5% reached"
    assert _refuse_(limit, _open_(), 0, 10000.0, 10200.0, datetime(2026, 10, 22, 0)) is None
    limit = LimitAPI({"TotalLoss": 10.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    assert _refuse_(limit, _open_(), 0, 10000.0, 9000.0, datetime(2026, 10, 21, 13)) == "Total Loss 10% reached"
    assert _refuse_(limit, _open_(), 0, 10000.0, 12000.0, datetime(2026, 10, 28, 13)) == "Total Loss 10% reached"

def test_a_loss_limit_that_closes_keeps_asking_until_nothing_is_held():
    """A limit written with `Close` asks to close from the moment it is reached, and any equity is then at or below its level."""
    limit = LimitAPI({"TotalLoss": [10.0, "Close"]})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    assert not limit.Closing and limit.level() == pytest.approx(9000.0)
    assert limit.breach(8990.0) == "Total Loss 10%" and limit.Closing and limit.level() == float("inf")
    limit = LimitAPI({"DailyLoss": [5.0, "Close"]})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    assert limit.breach(9400.0) == "Daily Loss 5%" and limit.Closing
    limit.track(9400.0, datetime(2026, 10, 21, 13))
    limit.track(9400.0, datetime(2026, 10, 22, 0))
    assert not limit.Closing and limit.level() == pytest.approx(9400.0 * 0.95)

def test_a_total_loss_stays_through_a_restart_until_a_person_lifts_it():
    """A restart keeps a reached total loss; a new limit or a new starting balance lifts it, and the balance it counts from stays otherwise."""
    limit = LimitAPI({"TotalLoss": 10.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    limit.breach(8900.0)
    memory = json.loads(json.dumps(limit.memory()))
    answers = {}
    for name, limits in (("Same", {"TotalLoss": 10.0}), ("Raised", {"TotalLoss": 20.0}), ("Lowered", {"TotalLoss": 5.0}), ("Started", {"TotalLoss": 10.0, "StartBalance": 8900.0})):
        restored = LimitAPI(limits)
        restored.recall(memory)
        answers[name] = _refuse_(restored, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 25, 12)), restored.memory()["Start"]
    assert answers == {"Same": ("Total Loss 10% reached", 10000.0), "Raised": (None, 10000.0), "Lowered": (None, 10000.0), "Started": (None, 8900.0)}

def test_a_reached_daily_loss_stays_through_a_restart_on_the_same_day():
    """A restart on the day the daily loss was reached keeps it, and the next day lifts it."""
    limit = LimitAPI({"DailyLoss": 5.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    limit.breach(9400.0)
    restored = LimitAPI({"DailyLoss": 5.0})
    restored.recall(limit.memory())
    assert _refuse_(restored, _open_(), 0, 10000.0, 10000.0, datetime(2026, 10, 21, 15)) == "Daily Loss 5% reached"
    assert _refuse_(restored, _open_(), 0, 10000.0, 10000.0, datetime(2026, 10, 22, 15)) is None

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
    engine._watch_, engine._log_ = partial(RealtimeAPI._watch_, engine), Mock()
    engine._standing_, engine._weight_ = partial(RealtimeAPI._standing_, engine), partial(RealtimeAPI._weight_, engine)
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

def test_an_exit_goes_when_the_requests_are_spent():
    """Once the minute's requests are spent an opening and a change are refused, while a close, a reduction and a cancellation still go."""
    engine = _engine_(paused=False, limits={"Requests": 2}, books=(_book_({7: 10000.0}, {9: 10000.0}),))
    first = [_open_(), ModifyBuyPositionStopLossActionAPI(PositionID=7, StopLoss=1.05)]
    assert RealtimeAPI._limited_(engine, first) == first and engine.Answered == []
    exits = [CloseBuyPositionActionAPI(PositionID=7), DecreaseBuyPositionVolumeActionAPI(PositionID=7, Volume=5000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=9, Volume=5000.0), CloseBuyLimitOrderActionAPI(OrderID=9)]
    changes = [_open_(), ModifyBuyPositionStopLossActionAPI(PositionID=7, StopLoss=1.06), ModifyBuyLimitOrderVolumeActionAPI(OrderID=9, Volume=20000.0)]
    assert RealtimeAPI._limited_(engine, changes + exits) == exits
    assert [reason for _, reason in engine.Answered] == ["Requests 2 at 2 a minute"] * 3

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
    system = BacktestingAPI(strategy=Listener, security=securities if len(securities) > 1 else securities[0], timeframe=market["H1"], start=start, stop=stop,
                            **{"resolution": MISSING, "parameters": Parameter(parameters, "Limit.yml"), "account": ("USD", 10000.0, 30.0, None, "Hedged"), "spread": (SpreadType.Accurate, MISSING), "commission": (CommissionType.Accurate, MISSING), "swap": (SwapType.Accurate, MISSING, MISSING), "report": False, "export": False, **kwargs})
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

def test_a_loss_limit_says_whether_it_closes_in_the_file_and_in_its_flag():
    """`Close` after the percentage asks to close what is held; `Stop` or nothing only stops new exposure, and another word is refused by name."""
    parser = ArgumentParser()
    LimitAPI.declare(parser)
    settings = parser.parse_args(["--total-loss", "10", "Close", "--daily-loss", "3"])
    assert LimitAPI.collect(settings) == {"DailyLoss": 3.0, "TotalLoss": [10.0, "Close"]}
    assert LimitAPI.collect(parser.parse_args(LimitAPI.flags(settings))) == LimitAPI.collect(settings)
    assert LimitAPI.collect(None, Parameter({"TotalLoss": [10.0, "Close"], "DailyLoss": [3.0, "Stop"]}, "Limit.yml")) == {"DailyLoss": 3.0, "TotalLoss": [10.0, "Close"]}
    with pytest.raises(ValueError, match="TotalLoss.*Shut"): LimitAPI.collect(None, Parameter({"TotalLoss": [10.0, "Shut"]}, "Limit.yml"))

def test_closing_is_refused_live_by_name():
    """A live run refuses at its start a limit that must close, since a late close would not respect it."""
    engine = SimpleNamespace(_limits_={"Positions": 2, "TotalLoss": [10.0, "Close"]})
    with pytest.raises(ValueError, match="TotalLoss"): RealtimeAPI._check_limits_(engine)
    engine._limits_ = {"TotalLoss": 10.0, "DailyLoss": 3.0}
    RealtimeAPI._check_limits_(engine)

def _costless_() -> dict:
    """Return the engine arguments that charge nothing, so the equity follows the prices alone."""
    return {"commission": (CommissionType.Points, 0.0), "swap": (SwapType.Points, 0.0, 0.0)}

def _traded_(system) -> list:
    """Return the closed trades of every security of a run."""
    return [trade for mandate in system.mandates for trade in (*mandate.Book.BuyTrades, *mandate.Book.SellTrades)]

def _reached_(market: dict, trades: list, level: float, stop: datetime) -> datetime:
    """Work out from the raw prices alone when the equity of some closed buys first stood at or below a level.

    Args:
        market: The securities.
        trades: The trades, one per security, opened before the level was reached.
        level: The equity to reach.
        stop: The end of the search.

    Returns:
        The time of that tick.
    """
    start = max(trade.EntryTimestamp.DateTime for trade in trades)
    with PostgresDatabaseAPI(database="Quant") as db: tapes = [TapeAPI.read(db, trade.Security.UID, start - timedelta(hours=1), stop) for trade in trades]
    stamps = np.unique(np.concatenate([tape.Stamps for tape in tapes]))
    stamps = stamps[stamps > datetime_to_epoch(start)]
    equity = 10000.0 + sum((tape.Bids[np.searchsorted(tape.Stamps, stamps, side="right") - 1] - trade.EntryPrice.Price) * trade.Volume for tape, trade in zip(tapes, trades))
    return epoch_to_datetime(int(stamps[np.flatnonzero(equity <= level + 1e-6)[0]]))

@pytest.mark.parametrize("resolution", ["Auto", "T1"])
@pytest.mark.parametrize("tickers,volume", [(("EURUSD",), 200000), (("EURUSD", "GBPUSD"), 100000)], ids=["one", "two"])
def test_a_loss_limit_fires_at_the_same_tick_whatever_the_resolution(market, tickers, volume, resolution):
    """The run closes everything at the first tick of any of its securities where the equity stands at or below the level, as worked out from the raw prices."""
    system, _ = _backtest_(market, f"2 Buy {volume}", tickers=tickers, section={"TotalLoss": [10.0, "Close"]}, resolution=resolution, **_costless_())
    trades = _traded_(system)
    assert len(trades) == len(tickers) and not system.portfolio.Book.BuyPositions
    assert {trade.ExitTimestamp.DateTime for trade in trades} == {_reached_(market, trades, 9000.0, datetime(2023, 1, 6))}

def test_a_breach_closes_every_product_and_cancels_every_waiting_order(market):
    """At that tick every position closes, every waiting order is cancelled and what is asked afterwards is refused, on both securities."""
    system, refused = _backtest_(market, "2 Buy 100000", "2 BuyLimit 10000 300", "40 Buy 10000", tickers=("EURUSD", "GBPUSD"), section={"TotalLoss": [10.0, "Close"]}, **_costless_())
    book = system.portfolio.Book
    trades = _traded_(system)
    assert len(trades) == 2 and not (book.BuyPositions or book.BuyOrders)
    assert refused == [("OpenBuyPosition", "Total Loss 10% reached")] * 2
    assert len({trade.ExitTimestamp.DateTime for trade in trades}) == 1

def test_a_gap_beyond_the_level_closes_at_the_first_price_after_it(market):
    """When the weekend jumps over the level the position closes at the first price after it, beyond the level."""
    system, _ = _backtest_(market, "20 Sell 200000", section={"TotalLoss": [5.0, "Close"]}, start="2023-03-10", stop="2023-03-14", **_costless_())
    trade, = _traded_(system)
    assert trade.ExitTimestamp.DateTime == datetime(2023, 3, 12, 21, 5, 0, 4000) and trade.NetPnL.PnL < -500.0

def test_a_stop_only_loss_refuses_after_the_dip_and_keeps_the_position(market):
    """A dip inside a bar reaches the limit at its tick; the position stays and new ones are refused, though the bars close above the level."""
    steps = ("2 Buy 100000", "19 Buy 10000")
    system, refused = _backtest_(market, *steps, section={"TotalLoss": [3.0]}, start="2023-01-06", stop="2023-01-07", **_costless_())
    assert refused == [("OpenBuyPosition", "Total Loss 3% reached")] and len(system.book.BuyPositions) == 1 and system.portfolio.Book.Equity > 10500.0
    system, refused = _backtest_(market, *steps, section={"TotalLoss": [30.0]}, start="2023-01-06", stop="2023-01-07", **_costless_())
    assert refused == [] and len(system.book.BuyPositions) == 2

def test_the_daily_limit_lifts_at_the_next_day_over_a_weekend_too(market):
    """A daily loss reached on Friday refuses for the rest of Friday, and the first bars of Sunday may open again."""
    system, refused = _backtest_(market, "2 Buy 100000", "19 Buy 10000", "24 Buy 10000", section={"DailyLoss": [3.0]}, start="2023-01-06", stop="2023-01-10", **_costless_())
    assert refused == [("OpenBuyPosition", "Daily Loss 3% reached")] and sorted(position.Volume for position in system.book.BuyPositions) == [10000.0, 100000.0]

def test_a_day_that_begins_inside_a_bar_moves_the_level_at_its_first_tick(market):
    """In a zone whose midnight falls inside a bar, the balance won the day before raises the level at the first tick of the new day, which closes the position there."""
    with PostgresDatabaseAPI(database="Quant") as db: tape = TapeAPI.read(db, market["EURUSD"].UID, datetime(2023, 1, 3, 18, 30), datetime(2023, 1, 3, 19))
    for resolution in ("Auto", "T1"):
        system, _ = _backtest_(market, "2 Sell 50000", "10 Close P1", "11 Sell 100000", section={"DailyLoss": [1.0, "Close"], "Zone": "Asia/Kolkata"}, resolution=resolution, **_costless_())
        won, lost = sorted(_traded_(system), key=lambda trade: trade.ExitTimestamp.DateTime)
        opening, equity = 10000.0 + won.NetPnL.PnL, 10000.0 + won.NetPnL.PnL + lost.NetPnL.PnL
        assert 9900.0 < equity <= opening * 0.99 and lost.ExitTimestamp.DateTime == epoch_to_datetime(int(tape.Stamps[0]))

@pytest.mark.parametrize("steps,tickers,section,count,reason", [
    (("2 Buy 10000", "2 Sell 10000"), ("EURUSD",), {"Exposure": [220.0]}, 2, None),
    (("2 Buy 10000", "2 Sell 10000"), ("EURUSD",), {"Exposure": [200.0]}, 1, "Exposure EUR 21"),
    (("2 Buy 10000",), ("EURUSD", "GBPUSD"), {"Exposure": [200.0]}, 1, "Exposure USD 22"),
    (("2 Buy 10000", "3 BuyLimit 10000 900", "4 Buy 10000"), ("EURUSD",), {"Exposure": [300.0]}, 1, "Exposure EUR 32"),
    (("2 Buy 10000", "2 Buy 10000"), ("EURUSD",), {"Margin": [5.0]}, 1, "Margin 7"),
    (("2 Buy 10000", "2 Buy 10000"), ("EURUSD",), {"Margin": [8.0]}, 2, None),
    (("2 Buy 10000", "2 Buy 10000", "2 Buy 10000"), ("EURUSD",), {"Requests": [2]}, 2, "Requests 2 at 2 a minute")],
    ids=["exposure-allowed", "exposure", "exposure-of-two", "exposure-waiting", "margin", "margin-allowed", "requests"])
def test_orders_sent_together_count_together(market, steps, tickers, section, count, reason):
    """The orders of one cycle, those of every security and the waiting ones are added up before each is let through."""
    system, refused = _backtest_(market, *steps, tickers=tickers, section=section, **_costless_())
    assert len(system.portfolio.Book.BuyPositions) + len(system.portfolio.Book.SellPositions) == count
    assert refused == [] if reason is None else len(refused) == 1 and refused[0][1].startswith(reason)

def test_the_quote_is_the_last_one_the_run_has_seen(market):
    """The spread and the age are those of the tick that closed the last bar: after a weekend that quote is two days old."""
    system, refused = _backtest_(market, "10 Buy 10000", "21 Buy 10000", section={"Age": [3600.0]}, start="2023-01-06", stop="2023-01-10", **_costless_())
    assert len(system.book.BuyPositions) == 1 and len(refused) == 1 and refused[0][1].startswith("Quote Age 1")
    with PostgresDatabaseAPI(database="Quant") as db: tape = TapeAPI.read(db, market["EURUSD"].UID, datetime(2023, 1, 3, 2), datetime(2023, 1, 3, 3))
    spread = (float(tape.Asks[-1]) - float(tape.Bids[-1])) / 0.0001
    for limit, count in ((spread + 0.01, 1), (spread - 0.01, 0)):
        system, refused = _backtest_(market, "2 Buy 10000", section={"Spread": [limit]}, **_costless_())
        assert len(system.book.BuyPositions) == count and len(refused) == 1 - count