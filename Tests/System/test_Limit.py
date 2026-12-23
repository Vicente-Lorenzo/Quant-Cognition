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

from Library.Book.Account import AccountType
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System import BacktestingAPI
from Library.System.Limit import LimitAPI, StandingAPI, AdditionAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemAPI
from Library.System.View import ViewAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Library.Protocol.Update import UpdateID
from Library.Protocol.Action import (
    AskBelowTargetActionAPI,
    CloseBuyLimitOrderActionAPI,
    CloseBuyPositionActionAPI,
    CloseSellPositionActionAPI,
    DecreaseBuyPositionVolumeActionAPI,
    IncreaseBuyPositionVolumeActionAPI,
    ModifyBuyLimitOrderVolumeActionAPI,
    ModifyBuyPositionStopLossActionAPI,
    ModifyBuyPositionVolumeActionAPI,
    OpenBuyLimitOrderActionAPI,
    OpenBuyPositionActionAPI,
    OpenSellPositionActionAPI,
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

def _bare_(side: str, volume: float, **kwargs) -> OpenBuyPositionActionAPI | OpenSellPositionActionAPI:
    """Build an opening without levels.

    Args:
        side: `Buy` or `Sell`.
        volume: Its volume.
        **kwargs: Further fields of the action.
    """
    return {"Buy": OpenBuyPositionActionAPI, "Sell": OpenSellPositionActionAPI}[side](PositionType=PositionType.Normal, Volume=volume, StopLoss=None, TakeProfit=None, **kwargs)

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

def _refuse_(limit: LimitAPI, action, positions: int, balance: float, equity: float, now: datetime, **addition) -> str:
    """Bring the limits to a moment of the account and ask about an action, as one cycle does.

    Args:
        limit: The limits.
        action: The action.
        positions: The open positions and waiting orders.
        balance: The account's balance.
        equity: The account's equity.
        now: The moment.
        **addition: The fields of the action's addition, when a limit needs one.

    Returns:
        The reason of the refusal, or `None`.
    """
    limit.track(balance, now)
    limit.breach(equity)
    return limit.refuse(action, StandingAPI(Positions=positions, Equity=equity), True, AdditionAPI(**addition) if addition else None)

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
    assert limit.Measuring and limit.refuse(_open_(), standing, True, AdditionAPI(**under)) is None and limit.refuse(_open_(), standing, True, AdditionAPI(**over)) == reason

def test_longs_and_shorts_of_a_currency_add_up_and_orders_let_through_count_at_once():
    """10,000 bought and 10,000 sold are 20,000 of exposure, and an order let through takes its room before the next one is asked about."""
    limit, standing = LimitAPI({"Exposure": 150.0, "Margin": 50.0}), StandingAPI(Equity=10000.0)
    addition = AdditionAPI(Assets=("EUR", "USD"), Exposure=10000.0, Margin=300.0)
    assert limit.refuse(_open_(), standing, True, addition) is None
    standing.grow(addition, True)
    assert (standing.Positions, standing.Margin, standing.Exposure) == (1, 300.0, {"EUR": 10000.0, "USD": 10000.0})
    assert limit.refuse(_open_(), standing, True, addition) == "Exposure EUR 200% above 150%"

def test_what_cannot_be_measured_is_refused():
    """Without a quote or without equity nothing can be measured against the limits, so nothing opens."""
    limit = LimitAPI({"Exposure": 200.0})
    assert limit.refuse(_open_(), StandingAPI(Equity=10000.0), True, None) == "Quote Missing"
    assert limit.refuse(_open_(), StandingAPI(Equity=0.0), True, AdditionAPI(Assets=("EUR", "USD"), Exposure=1.0)).startswith("Exposure EUR")
    assert limit.refuse(_open_(), StandingAPI(Equity=10000.0), True, AdditionAPI(Assets=("EUR", "USD"), Exposure=float("nan"))).startswith("Exposure EUR")

def test_requests_count_over_the_last_minute():
    """The number of requests is counted over any 60 seconds, not over the minute of the clock."""
    limit, start = LimitAPI({"Requests": 2}), datetime(2026, 10, 21, 12, 0, 50)
    for seconds in (0, 20): limit.count(start + timedelta(seconds=seconds))
    assert limit.full(start + timedelta(seconds=59)) == "Requests 2 at 2 a minute" and limit.full(start + timedelta(seconds=60)) is None
    assert LimitAPI({"Positions": 1}).full(start) is None

def test_the_requests_of_the_last_minute_outlive_a_restart():
    """A run that keeps falling and coming back sends no more in a minute than one that stays up; a state saved before they were kept has none."""
    limit, restarted, start = LimitAPI({"Requests": 2}), LimitAPI({"Requests": 2}), datetime(2026, 10, 21, 12, 0, 50)
    for seconds in (0, 20): limit.count(start + timedelta(seconds=seconds))
    memory = json.loads(json.dumps(limit.memory()))
    restarted.recall(memory)
    assert restarted.full(start + timedelta(seconds=59)) == "Requests 2 at 2 a minute" and restarted.full(start + timedelta(seconds=60)) is None
    del memory["Sent"]
    restarted.recall(memory)
    assert restarted.full(start + timedelta(seconds=59)) is None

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

def test_leaving_the_starting_balance_out_does_not_lift_a_reached_total_loss():
    """A deployment that gave a starting balance and restarts without one stays stopped, and still counts from the balance it had."""
    limit = LimitAPI({"TotalLoss": 10.0, "StartBalance": 10000.0})
    limit.track(10000.0, datetime(2026, 10, 21, 12))
    limit.breach(8900.0)
    restored = LimitAPI({"TotalLoss": 10.0})
    restored.recall(json.loads(json.dumps(limit.memory())))
    assert _refuse_(restored, _open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 25, 12)) == "Total Loss 10% reached" and restored.memory()["Start"] == 10000.0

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
    answered, account = [], SimpleNamespace(Balance=10000.0, AccountType=AccountType.Hedged)
    books = books or (_book_(),)
    total = BookAPI() if len(books) > 1 else books[0]
    for index, book in enumerate(books):
        book._account_ = account
        if len(books) > 1: total.join(str(index), book)
    total._account_ = account
    engine = SimpleNamespace(_paused_=paused, _unsaved_=unsaved, _several_=len(books) > 1, book=books[0], portfolio=SimpleNamespace(Book=total), account=account, _limit_=LimitAPI(limits or {}), Answered=answered,
                             _task_={}, _underway_=[], _refused_=[], _answered_=(), _denied_=(), _event_=None, _detached_=False, _pending_=[], _replaying_=False, _recovering_=False, _engine_=SimpleNamespace(System=SimpleNamespace(At=SimpleNamespace(Name="Execution"))))
    engine.mandates, engine._mandate_, engine._limiting_, engine._tracking_ = [SimpleNamespace(Book=book, Name=str(index), Ticker=str(index), Index=index, Security=None, Tick=None, Markets={}, Reads={}, Limit=LimitAPI({})) for index, book in enumerate(books)], 0, bool(limits), False
    engine._acting_ = lambda: True
    engine._trading_ = RealtimeAPI._trading_
    engine._mandate_at_, engine._book_of_, engine._raising_ = (partial(method, engine) for method in (RealtimeAPI._mandate_at_, RealtimeAPI._book_of_, RealtimeAPI._raising_))
    engine._watch_, engine._follow_, engine._overrun_, engine._log_ = partial(RealtimeAPI._watch_, engine), partial(RealtimeAPI._follow_, engine), partial(RealtimeAPI._overrun_, engine), Mock()
    engine._worth_, engine._offset_, engine._await_ = partial(SystemAPI._worth_, engine), partial(RealtimeAPI._offset_, engine), partial(RealtimeAPI._await_, engine)
    engine._outlook_, engine._parts_ = partial(RealtimeAPI._outlook_, engine), partial(RealtimeAPI._parts_, engine)
    engine._standing_, engine._addition_, engine._subtraction_, engine._taken_ = partial(RealtimeAPI._standing_, engine), partial(RealtimeAPI._addition_, engine), partial(RealtimeAPI._subtraction_, engine), partial(RealtimeAPI._taken_, engine)
    engine._now_, engine._blocked_, engine._enforce_, engine._kind_ = partial(RealtimeAPI._now_, engine), partial(RealtimeAPI._blocked_, engine), partial(RealtimeAPI._enforce_, engine), RealtimeAPI._kind_
    engine._refuse_order_ = partial(RealtimeAPI._refuse_order_, engine)
    engine._decisions_, engine._clock_ = None, None
    engine._warn_ = lambda action, reason: answered.append((action.ActionID.name, reason))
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

def test_an_order_without_a_conversion_rate_is_refused_and_never_stops_the_run():
    """A quote that came without the rate to the account's currency cannot be measured, so the order is refused by the limit it would be measured with."""
    engine = _engine_(False, limits={"Exposure": 200.0})
    tick = SimpleNamespace(Timestamp=SimpleNamespace(DateTime=datetime.now()), BidBaseConversion=None)
    engine.account.MarginUsed, engine.account.Leverage, engine.mandates[0].Tick, engine.mandates[0].Markets = 0.0, 30.0, tick, {}
    engine.mandates[0].Security = SimpleNamespace(Ticker=SimpleNamespace(BaseAsset="EUR", QuoteAsset="USD"), Contract=SimpleNamespace(PipSize=0.0001, margin=lambda volume, rate, leverage, held=0.0: volume * rate / leverage))
    engine._spread_of_, engine._view_ = lambda mandate, quote: 0.0001, ViewAPI(engine.mandates, engine.portfolio.Book)
    assert RealtimeAPI._limited_(engine, [_open_()]) == [] and [name for name, _ in engine.Answered] == ["OpenBuyPosition"] and engine.Answered[0][1].startswith("Exposure EUR")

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
    """When the snapshot of a cycle cannot be saved, a raised volume is refused and a lowered one still leaves, once the refusal has been told."""
    engine, sent = object.__new__(RealtimeAPI), []
    book = _book_(positions={1: 8000.0})
    lowered, raised = ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0)
    engine._replaying_, engine._recovering_, engine._announced_, engine._task_, engine._detached_, engine._uids_, engine._outgoing_ = False, False, True, {}, False, [], []
    engine._engine_ = SimpleNamespace(System=SimpleNamespace(At=SimpleNamespace(Name="Execution")))
    engine._several_, engine.mandates, engine._decisions_ = False, [SimpleNamespace(Book=book, Name="0", Ticker="0", Index=0)], None
    engine._limited_, engine._save_, engine._answer_ = lambda actions: actions, lambda actions: False, lambda action, reason: sent.append(reason)
    with patch.object(SystemAPI, "_process_actions_", lambda self, actions, terminated: sent.append(actions)):
        engine._process_actions_([lowered, raised])
        assert sent == ["Snapshot Unsaved"]
        engine._process_actions_([])
    assert sent == ["Snapshot Unsaved", [lowered]]

@pytest.fixture(scope="module")
def market() -> dict:
    """Load the securities the backtests trade and the hourly timeframe.

    Returns:
        Each security by its ticker and each timeframe by its UID.

    Raises:
        Skipped: When the database or a tape is unavailable.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db:
            found = {ticker: SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD", "USDJPY")}
            if any(TapeAPI.first(db, security.UID) is None for security in found.values()): pytest.skip("No tape")
            return {**found, **{uid: TimeframeAPI(UID=uid, db=db, autoload=True) for uid in ("H1", "D1")}}
    except Exception as error: pytest.skip(f"Quant database unavailable · {error}")

def _backtest_(market: dict, *steps: str, tickers: tuple = ("EURUSD",), section: dict = None, start: str = "2023-01-03", stop: str = "2023-01-06", answers: dict = None, mode: str = "Native", **kwargs) -> tuple:
    """Run a script offline and keep what it was refused.

    Args:
        market: The securities and the timeframe.
        *steps: The script.
        tickers: The securities traded.
        section: The `LimitManagement` section of the parameters.
        start: The first day.
        stop: The last day.
        answers: What the strategy answers an event with: a function of the update that returns actions, by event.
        mode: The position mode.
        **kwargs: Further arguments of the engine.

    Returns:
        The finished engine and the `(action name, reason)` of each refusal, in order; the engine's `Refusers` lists the strategies refused.
    """
    refused, refusers = [], []

    class Listener(ScriptStrategyAPI):
        """Script that keeps its refusals and answers what it is told."""

        def _reply_(self, event: UpdateID, update) -> list:
            """Answer an event.

            Args:
                event: The event.
                update: Its update.
            """
            return (answers or {}).get(event, lambda update: [])(update)

        def run(self, update) -> list:
            """Answer a closed bar, then run the script on it.

            Args:
                update: The closed bar.
            """
            return [*self._reply_(UpdateID.BarClosed, update), *(super().run(update) or [])]

        def _remember_position_(self, update) -> list:
            """Remember an opened position and answer it.

            Args:
                update: The opened position.
            """
            super()._remember_position_(update)
            return self._reply_(UpdateID[f"Opened{update.Position.Direction.name}Position"], update)

        def signal_management(self):
            """Build the script's machine and wire the answers to the events it does not hear itself."""
            machine = super().signal_management()
            for event in answers or {}:
                if event not in (UpdateID.BarClosed, UpdateID.OpenedBuyPosition, UpdateID.OpenedSellPosition): machine._states_["Running"].on(event=event, action=partial(self._reply_, event))
            return machine

        def _log_denied_(self, update) -> None:
            """Keep a refusal.

            Args:
                update: The denial.
            """
            refused.append((update.ActionID.name, update.Reason))
            refusers.append(self)

    securities = [market[ticker] for ticker in tickers]
    parameters = {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": [mode]}, **({"LimitManagement": section} if section else {})}
    system = BacktestingAPI(strategy=Listener, security=securities if len(securities) > 1 else securities[0], start=start, stop=stop,
                            **{"timeframe": market["H1"], "resolution": MISSING, "parameters": Parameter(parameters, "Limit.yml"), "account": ("USD", 10000.0, 30.0, None, "Hedged"), "spread": (SpreadType.Accurate, MISSING), "commission": (CommissionType.Accurate, MISSING), "swap": (SwapType.Accurate, MISSING, MISSING), "report": False, "export": False, **kwargs})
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

@pytest.mark.parametrize("key, value", [("Volume", -5), ("Volume", "many"), ("Volume", True), ("Positions", -1), ("Positions", 0.9), ("Requests", float("nan")), ("Margin", float("inf")), ("StartBalance", -1.0),
                                        ("DailyLoss", float("nan")), ("DailyLoss", -2.0), ("DailyLoss", 0.0), ("TotalLoss", 250), ("TotalLoss", ["much", "Close"]), ("Zone", "Europe/Atlantis")])
def test_a_limit_that_could_not_be_kept_is_refused_by_name(key, value):
    """A number no limit can be, a share of a position, a loss beyond the whole balance and an unknown time zone stop the run instead of leaving it without that limit."""
    with pytest.raises(ValueError, match=f"Limit {key}: Refused"): LimitAPI.collect(None, Parameter({key: value}, "Limit.yml"))

def test_a_limit_of_nothing_is_a_limit():
    """Zero positions let nothing open, and a loss of the whole balance is the widest one there is."""
    assert LimitAPI.collect(None, Parameter({"Positions": 0, "TotalLoss": 100}, "Limit.yml")) == {"Positions": 0, "TotalLoss": 100.0}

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

def _costless_() -> dict:
    """Return the engine arguments that charge nothing, so the equity follows the prices alone."""
    return {"commission": (CommissionType.Points, 0.0), "swap": (SwapType.Points, 0.0, 0.0)}

def _traded_(system) -> list:
    """Return the closed trades of every security of a run."""
    return [trade for mandate in system.mandates for trade in (*mandate.Book.BuyTrades, *mandate.Book.SellTrades)]

def _reached_(market: dict, trades: list, level: float, stop: datetime) -> datetime:
    """Work out from the raw prices alone when the equity of some closed positions first stood at or below a level.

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
    equity = 10000.0
    for tape, trade in zip(tapes, trades):
        places = np.searchsorted(tape.Stamps, stamps, side="right") - 1
        bids, asks = tape.Bids[places], tape.Asks[places]
        moved = bids - trade.EntryPrice.Price if trade.IsLong else trade.EntryPrice.Price - asks
        equity = equity + moved * trade.Volume / (asks if trade.Security.Ticker.UID.startswith("USD") else 1.0)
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

@pytest.mark.parametrize("steps, limit, kind, refused, volumes", [
    (("6 Buy 10000",), 0.35, "Hedged", [("OpenBuyPosition", "Spread 0.5 above 0.35")], []),
    (("12 Buy 10000",), 0.3, "Hedged", [("OpenBuyPosition", "Spread 0.4 above 0.3")], []),
    (("6 Buy 10000", "12 Buy 20000"), 0.55, "Hedged", [], [10000.0, 20000.0]),
    (("2 Buy 10000", "6 BuyLimit 10000 5"), 0.35, "Hedged", [("OpenBuyLimitOrder", "Spread 0.5 above 0.35")], [10000.0]),
    (("2 Buy 10000", "6 Increase P1 20000", "6 Decrease P1 5000"), 0.35, "Hedged", [("IncreaseBuyPositionVolume", "Spread 0.5 above 0.35")], [5000.0]),
    (("2 Buy 10000", "6 Sell 10000"), 0.35, "Netted", [], []),
    (("2 Buy 10000", "6 Sell 20000"), 0.35, "Netted", [("OpenSellPosition", "Spread 0.5 above 0.35")], [10000.0])],
    ids=["leaving", "decided", "both", "waiting", "volume", "netted-exit", "netted-turn"])
def test_an_order_is_judged_again_on_the_quote_it_leaves_on(market, steps, limit, kind, refused, volumes):
    """The hour from six ends at a spread of 0.2 and the next opens at 0.5, the one from twelve the other way round: an order that raises exposure needs both within the limit, and an exit neither."""
    system, told = _backtest_(market, *steps, section={"Spread": [limit]}, account=("USD", 10000.0, 100.0, None, kind), **_costless_())
    assert told == refused and [position.Volume for position in (*system.book.BuyPositions, *system.book.SellPositions)] == volumes and not system.book.BuyOrders

def test_an_order_refused_as_it_leaves_and_sent_again_is_not_answered_twice(market):
    """The same order in answer to its refusal would be refused and answered without end; another one is judged as any."""
    asked = []

    def answer(update) -> list:
        """Send the refused order again, then a smaller one."""
        asked.append(update.Reason)
        assert len(asked) < 9, "Refused without end"
        return [_bare_("Buy", 10000.0 if len(asked) == 1 else 5000.0)]

    system, told = _backtest_(market, "6 Buy 10000", section={"Spread": [0.35]}, answers={UpdateID.Denied: answer}, **_costless_())
    assert told == [("OpenBuyPosition", "Spread 0.5 above 0.35")] and len(asked) == 1 and not system.book.BuyPositions

def test_the_quote_of_a_quiet_product_ages(market):
    """An order for a product that is not the one ticking leaves on its last quote, as old as the time since its tick, at the spread that quote had."""
    engine, now = object.__new__(BacktestingAPI), datetime(2023, 1, 3, 10)
    engine._tick_, engine._raw_, engine._walked_ = TickAPI(Security=market["EURUSD"], Timestamp=now, Ask=1.05012, Bid=1.05), None, None
    engine._contract_, engine._delay_, stamp = market["EURUSD"].Contract, 0, datetime_to_epoch(now)
    engine._span_ = lambda bar: (np.array([stamp - 9000, stamp - 2500, stamp + 40]), None, None)
    assert engine._leaving_() == (pytest.approx(1.2), 2.5)
    engine._span_ = lambda bar: (np.array([stamp - 2500, stamp]), None, None)
    assert engine._leaving_()[1] == 0.0

def test_a_loss_limit_adds_up_the_securities_at_one_instant(market):
    """A buy and a sell on two related securities lose together late; no hour closes the run earlier because one of them was priced before the other."""
    sides = {"EURUSD": "Sell", "GBPUSD": "Buy"}
    first = lambda update: [_bare_(sides.pop(update.Security.Ticker.UID), 100000.0)] if update.Security.Ticker.UID in sides else []
    system, _ = _backtest_(market, tickers=("EURUSD", "GBPUSD"), section={"TotalLoss": [1.5, "Close"]}, start="2023-01-14", stop="2023-01-17", answers={UpdateID.BarClosed: first}, **_costless_())
    trades = _traded_(system)
    assert len(trades) == 2 and {trade.ExitTimestamp.DateTime for trade in trades} == {_reached_(market, trades, 9850.0, datetime(2023, 1, 18))}

@pytest.mark.parametrize("resolution", ["Auto", "T1"])
@pytest.mark.parametrize("start", ["2023-01-05", "2023-01-12", "2023-01-18"])
def test_a_loss_limit_misses_no_tick_when_the_second_security_trades_first(market, start, resolution):
    """On these days GBPUSD trades before EURUSD at the first bar's close; the loss of both together still ends the run at its own tick."""
    day = datetime.fromisoformat(start)
    system, _ = _backtest_(market, "1 Buy 110000", tickers=("EURUSD", "GBPUSD"), section={"TotalLoss": [1.0, "Close"]}, resolution=resolution, start=start, stop=str((day + timedelta(days=1)).date()), **_costless_())
    trades = _traded_(system)
    assert min(trades, key=lambda trade: trade.EntryTimestamp.DateTime).Security.UID == market["GBPUSD"].UID
    assert len(trades) == 2 and {trade.ExitTimestamp.DateTime for trade in trades} == {_reached_(market, trades, 9900.0, day + timedelta(days=2))}

def test_a_loss_limit_is_judged_at_the_spread_the_run_charges(market):
    """With a fixed spread the tape's own, wider one at the end of an hour closes nothing: the equity the limit reads is the one the run would close at."""
    spread, volume = 5.0 * market["EURUSD"].Contract.PointSize, 200000.0
    steps, kwargs = ("20 Sell 200000",), {"start": "2023-03-15", "stop": "2023-03-16", "spread": (SpreadType.Points, 5.0), **_costless_()}
    position, = _backtest_(market, *steps, **kwargs)[0].book.SellPositions
    entry, opened = position.EntryPrice.Price, position.EntryTimestamp.DateTime
    with PostgresDatabaseAPI(database="Quant") as db: tape = TapeAPI.read(db, market["EURUSD"].UID, opened, datetime(2023, 3, 17))
    late = tape.Stamps > datetime_to_epoch(opened)
    stamps, equity, raw = tape.Stamps[late], 10000.0 + (entry - tape.Bids[late] - spread) * volume, 10000.0 + (entry - tape.Asks[late]) * volume
    ends = np.flatnonzero(np.diff(stamps // 3600000))
    end = next(int(place) for place in ends if raw[place] < equity[:place + 2].min() - 2.0)
    level = (float(raw[end]) + float(equity[:end + 2].min())) / 2.0
    system, _ = _backtest_(market, *steps, section={"TotalLoss": [(1.0 - level / 10000.0) * 100.0, "Close"]}, **kwargs)
    trade, = _traded_(system)
    assert trade.ExitTimestamp.DateTime == epoch_to_datetime(int(stamps[np.flatnonzero(equity <= level + 1e-6)[0]]))

@pytest.mark.parametrize("other", ["idle", "acts", "holds"])
def test_a_day_another_security_begins_moves_the_level_of_all(market, other):
    """The balance won on Monday raises the level at Tuesday's first tick, whichever security has it: one that does nothing, makes the run act there or holds too. No earlier price counts against the new level."""
    midnight, bars = datetime(2023, 1, 16, 18, 30), {}
    def closed(update) -> list:
        """Win with a sell, then buy and hold; the other security waits for the first tick of the new day."""
        ticker = update.Security.Ticker.UID
        bars[ticker] = bars.get(ticker, 0) + 1
        if ticker == "GBPUSD": return {("acts", 17): [AskBelowTargetActionAPI(Ask=9.0)], ("holds", 17): [_bare_("Buy", 1000.0)]}.get((other, bars[ticker]), [])
        if bars[ticker] == 2: return [_bare_("Sell", 100000.0)]
        if bars[ticker] == 10: return [CloseSellPositionActionAPI(PositionID=update.Book.SellPositions[0].UID)]
        return [_bare_("Buy", 100000.0)] if bars[ticker] == 11 else []
    def reached(update) -> list:
        """Wait on until the new day has begun."""
        return [AskBelowTargetActionAPI(Ask=9.0 if update.Tick.Timestamp.DateTime < midnight else None)]
    system, _ = _backtest_(market, tickers=("GBPUSD", "EURUSD"), section={"DailyLoss": [1.457, "Close"], "Zone": "Asia/Kolkata"}, start="2023-01-16", stop="2023-01-16", answers={UpdateID.BarClosed: closed, UpdateID.AskBelowTarget: reached}, **_costless_())
    assert abs(max(trade.ExitTimestamp.DateTime for trade in _traded_(system)) - datetime(2023, 1, 16, 18, 53, 22, 976000)) < (timedelta(minutes=2) if other == "holds" else timedelta(milliseconds=1))

@pytest.mark.parametrize("resolution", ["Auto", "T1"])
def test_a_loss_in_another_currency_than_the_accounts_is_never_skipped(market, resolution):
    """The rate that turns yen into dollars moves with the price itself, so a level reached days into one long bar is still met at its tick."""
    system, _ = _backtest_(market, "1 Buy 200000", tickers=("USDJPY",), section={"TotalLoss": [12.64, "Close"]}, start="2023-08-15", stop="2023-08-18", timeframe=market["D1"], resolution=resolution, account=("USD", 10000.0, 100.0, None, "Hedged"), **_costless_())
    trade, = _traded_(system)
    assert trade.ExitTimestamp.DateTime == _reached_(market, [trade], 8736.0, datetime(2023, 8, 19))

def test_an_increase_below_the_held_volume_frees_no_room(market):
    """An increase to less than what is held changes nothing, so it leaves no room for an order that would pass the limit."""
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000", "4 Increase P1 1000", "4 Buy 5000", section={"Exposure": [220.0]}, **_costless_())
    assert [position.Volume for position in system.book.BuyPositions] == [10000.0, 10000.0] and [reason[:13] for _, reason in refused] == ["Exposure EUR "]

@pytest.mark.parametrize("section", [{"Positions": [2]}, {"Exposure": [220.0]}, {"Margin": [7.5]}], ids=["positions", "exposure", "margin"])
def test_an_order_let_through_counts_until_it_is_answered(market, section):
    """Of two buys sent together the first is told as opened while the second is still on its way; a third sent in answer finds no room."""
    told = []
    opened = lambda update: told.append(update) or ([_bare_("Buy", 10000.0)] if len(told) == 1 else [])
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000", section=section, answers={UpdateID.OpenedBuyPosition: opened}, **_costless_())
    assert len(told) == len(system.book.BuyPositions) == 2 and len(refused) == 1

def test_an_order_that_fills_keeps_its_place(market):
    """A waiting order is told as filled before its position is told as opened; an order sent in between finds the place taken."""
    system, refused = _backtest_(market, "2 BuyLimit 10000 1", section={"Positions": [1]}, answers={UpdateID.FilledBuyLimitOrder: lambda update: [_bare_("Buy", 10000.0)]}, **_costless_())
    assert len(system.book.BuyPositions) == 1 and refused == [("OpenBuyPosition", "Positions 1 at 1")]

def test_a_refused_order_gives_its_place_back(market):
    """An order the broker refuses holds nothing from then on, and one that never was answered holds nothing after the next bar."""
    system, refused = _backtest_(market, "2 Buy 900000", "3 Buy 10000", section={"Positions": [1]}, **_costless_())
    assert refused == [("OpenBuyPosition", "NoMoney")] and len(system.book.BuyPositions) == 1

def test_a_net_order_counts_every_request_it_sends(market):
    """A `Net` buy against two sells sends two closes, which with the opening after it are three requests of the minute."""
    netting = lambda update: [_bare_("Buy", 3000.0, Net=True), _bare_("Buy", 1000.0), _bare_("Buy", 1000.0)] if len(update.Book.SellPositions) == 2 else []
    system, refused = _backtest_(market, "2 Sell 1000", "3 Sell 2000", section={"Requests": [3]}, mode="Hybrid", answers={UpdateID.BarClosed: netting}, **_costless_())
    assert not system.book.SellPositions and len(system.book.BuyPositions) == 1 and refused == [("OpenBuyPosition", "Requests 3 at 3 a minute")]

@pytest.mark.parametrize("section", [{"Positions": [1]}, {"Exposure": [250.0]}, {"TotalLoss": [0.01]}], ids=["positions", "exposure", "loss"])
@pytest.mark.parametrize("volume,left", [(5000.0, [15000.0]), (20000.0, [])], ids=["reduced", "flat"])
@pytest.mark.parametrize("netted", [True, False], ids=["netted", "net"])
def test_an_order_that_only_takes_away_always_goes(market, section, volume, left, netted):
    """An opposite order on a netted account, and a `Net` one on a hedged account, reduce or close what is held whatever limit is reached."""
    bars = []
    closed = lambda update: bars.append(update) or {2: [_bare_("Buy", 20000.0)], 4: [_bare_("Sell", volume, Net=not netted)]}.get(len(bars), [])
    kwargs = {"account": ("USD", 10000.0, 30.0, None, "Netted")} if netted else {"mode": "Hybrid"}
    system, refused = _backtest_(market, section=section, answers={UpdateID.BarClosed: closed}, **kwargs, **_costless_())
    assert refused == [] and [position.Volume for position in system.book.BuyPositions] == left and not system.book.SellPositions

def test_an_order_that_turns_a_netted_position_around_opens(market):
    """An opposite order larger than the position ends on the other side, so a reached loss refuses it, while the place it takes is the one it leaves."""
    bars = []
    closed = lambda update: bars.append(update) or {2: [_bare_("Buy", 10000.0)], 4: [_bare_("Sell", 15000.0)]}.get(len(bars), [])
    for section, held, reasons in (({"TotalLoss": [0.01]}, [("Buy", 10000.0)], ["Total Loss 0.01% reached"]), ({"Positions": [1], "Exposure": [110.0]}, [("Sell", 5000.0)], [])):
        bars.clear()
        system, refused = _backtest_(market, section=section, answers={UpdateID.BarClosed: closed}, account=("USD", 10000.0, 30.0, None, "Netted"), **_costless_())
        assert [(position.Direction.name, position.Volume) for position in (*system.book.BuyPositions, *system.book.SellPositions)] == held and [reason for _, reason in refused] == reasons

def test_an_order_refused_here_frees_no_place_and_an_endless_answer_ends(market):
    """The refusal of a third order leaves the two on their way counted, so another order sent in answer is refused too; the same one sent again is not told a second time, so the run goes on."""
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000", "2 Buy 10000", section={"Positions": [2]}, answers={UpdateID.Denied: lambda update: [_bare_("Buy", 5000.0)]}, **_costless_())
    assert len(system.book.BuyPositions) == 2 and refused == [("OpenBuyPosition", "Positions 2 at 2")] * 2

def test_every_order_of_a_cycle_is_told_its_refusal_even_when_two_are_the_same(market):
    """Two equal orders sent together are refused one by one, and so are the equal answers to each."""
    system, refused = _backtest_(market, "2 Buy 10000", "2 Buy 10000", "2 Buy 10000", section={"Positions": [1]}, answers={UpdateID.Denied: lambda update: [_bare_("Sell", 5000.0)]}, **_costless_())
    assert [name for name, _ in refused] == ["OpenBuyPosition"] * 2 + ["OpenSellPosition"] * 2 and not system.book.SellPositions