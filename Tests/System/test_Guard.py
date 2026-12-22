"""Tests for `Library.System.Guard` and the guarded action path of `RealtimeAPI`: risk limits on new exposure and the pause and unsaved-snapshot refusals."""
from datetime import datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

from Library.Book.Book import BookAPI
from Library.Book.Position import PositionType
from Library.System.Guard import GuardAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemAPI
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
    assert all(GuardAPI.adds(action, book) for action in adding)
    assert not any(GuardAPI.adds(action, book) for action in keeping)

def test_volume_and_position_limits():
    """An open beyond the volume limit or the position count is refused, and one within both is allowed."""
    guard = GuardAPI({"Volume": 20000.0, "Positions": 2})
    moment = datetime(2026, 10, 21, 12)
    assert guard.refuse(_open_(30000.0), 0, 10000.0, 10000.0, moment).startswith("Volume")
    assert guard.refuse(_open_(), 2, 10000.0, 10000.0, moment).startswith("Positions")
    assert guard.refuse(_open_(), 1, 10000.0, 10000.0, moment) is None

def test_the_daily_loss_counts_from_the_days_opening_balance_in_the_brokers_zone():
    """The daily loss is measured from the day's opening balance, with the day rolling over at midnight in the broker's zone."""
    guard = GuardAPI({"DailyLoss": 5.0, "Zone": "Europe/Prague"})
    assert guard.refuse(_open_(), 0, 10000.0, 9600.0, datetime(2026, 10, 21, 12)) is None
    assert guard.refuse(_open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 21)).startswith("Daily Loss")
    assert guard.refuse(_open_(), 0, 9400.0, 9450.0, datetime(2026, 10, 21, 22, 30)) is None

def test_the_total_loss_counts_from_the_start_and_survives_a_restart():
    """The total loss is measured from the first balance seen and is restored through the guard's memory."""
    guard = GuardAPI({"TotalLoss": 10.0})
    assert guard.refuse(_open_(), 0, 10000.0, 10000.0, datetime(2026, 10, 21, 12)) is None
    restored = GuardAPI({"TotalLoss": 10.0})
    restored.recall(guard.memory())
    assert restored.refuse(_open_(), 0, 8950.0, 8950.0, datetime(2026, 10, 25, 12)).startswith("Total Loss")

def test_a_loss_taken_before_the_days_first_order_counts_as_the_days():
    """The day opens with the last balance of the day before, so a position closed at a loss overnight counts, and a restart remembers it."""
    guard = GuardAPI({"DailyLoss": 3.0})
    guard.track(10000.0, datetime(2026, 10, 21, 12))
    restored = GuardAPI({"DailyLoss": 3.0})
    restored.recall(guard.memory())
    for each in (guard, restored):
        each.track(9600.0, datetime(2026, 10, 22, 1))
        assert each.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 10)).startswith("Daily Loss")
        assert each.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 23, 10)) is None

def test_a_snapshot_saved_before_the_last_balance_was_kept_is_still_read():
    """A memory without the last balance restores the day, and the next day opens with the balance then seen."""
    guard = GuardAPI({"DailyLoss": 3.0})
    guard.recall({"Day": "2026-10-21", "Opening": 10000.0, "Start": 10000.0})
    assert guard.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 21, 12)).startswith("Daily Loss")
    assert guard.refuse(_open_(), 0, 9600.0, 9600.0, datetime(2026, 10, 22, 12)) is None

def _engine_(paused: bool, unsaved: bool = False, limits: dict = None, books: tuple = ()) -> SimpleNamespace:
    """Build a minimal stand-in for a realtime engine that records the answers given to refused actions.

    Args:
        paused: Whether the deployment is paused.
        unsaved: Whether the latest snapshot is unsaved.
        limits: Limits for the guard.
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
    engine = SimpleNamespace(_paused_=paused, _unsaved_=unsaved, _several_=len(books) > 1, book=books[0], portfolio=SimpleNamespace(Book=total), account=account, _guard_=GuardAPI(limits or {}), Answered=answered)
    engine.mandates = [SimpleNamespace(Book=book, Ticker=str(index)) for index, book in enumerate(books)]
    engine._refresh_ = lambda: None
    engine._trading_ = RealtimeAPI._trading_
    engine._mandate_at_, engine._book_of_, engine._adds_ = (partial(method, engine) for method in (RealtimeAPI._mandate_at_, RealtimeAPI._book_of_, RealtimeAPI._adds_))
    engine._answer_ = lambda action, reason: answered.append((action.ActionID.name, reason))
    return engine

def test_a_paused_deployment_refuses_new_risk_and_still_manages_what_it_holds():
    """A paused deployment answers an open with `Paused` and still lets a close through."""
    engine = _engine_(paused=True)
    kept = RealtimeAPI._guarded_(engine, [_open_(), CloseBuyPositionActionAPI(PositionID=1)])
    assert [action.ActionID.name for action in kept] == ["CloseBuyPosition"]
    assert engine.Answered == [("OpenBuyPosition", "Paused")]

def test_an_unsaved_snapshot_and_the_limits_refuse_new_risk_in_that_order():
    """An unsaved snapshot is refused before the guard limits are consulted."""
    engine = _engine_(paused=False, unsaved=True, limits={"Volume": 1.0})
    assert RealtimeAPI._guarded_(engine, [_open_()]) == [] and engine.Answered == [("OpenBuyPosition", "Snapshot Unsaved")]
    engine = _engine_(paused=False, limits={"Volume": 1.0})
    assert RealtimeAPI._guarded_(engine, [_open_()]) == [] and engine.Answered[0][1].startswith("Volume")

def test_a_cycle_without_actions_still_tells_the_guard_the_balance():
    """The engine reports the balance on every cycle, so a loss booked while nothing is opened reaches the daily limit."""
    engine = _engine_(paused=False, limits={"DailyLoss": 3.0})
    RealtimeAPI._guarded_(engine, [])
    assert engine._guard_.memory()["Opening"] == 10000.0

def test_orders_sent_together_count_against_the_position_limit():
    """Each open let through takes a place, so opens sent together cannot pass the limit together, whatever their kind."""
    engine = _engine_(paused=False, limits={"Positions": 2})
    kept = RealtimeAPI._guarded_(engine, [_open_(), _open_(), _open_(), OpenBuyLimitOrderActionAPI(Volume=10000.0, LimitPrice=1.1, StopLoss=None, TakeProfit=None)])
    assert len(kept) == 2
    assert [reason for _, reason in engine.Answered] == ["Positions 2 at 2", "Positions 2 at 2"]

def test_a_raised_volume_is_checked_against_the_limits():
    """Raising a position or a waiting order past the volume limit is refused, and lowering either passes."""
    engine = _engine_(paused=False, limits={"Volume": 10000.0}, books=(_book_(positions={1: 8000.0}, orders={2: 8000.0}),))
    lowered = [ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=5000.0)]
    raised = [ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=1000000.0), ModifyBuyLimitOrderVolumeActionAPI(OrderID=2, Volume=1000000.0)]
    assert RealtimeAPI._guarded_(engine, lowered + raised) == lowered
    assert [name for name, _ in engine.Answered] == ["ModifyBuyPositionVolume", "ModifyBuyLimitOrderVolume"]

def test_a_paused_deployment_raises_no_volume():
    """A paused deployment refuses to raise a volume and still lowers one."""
    engine = _engine_(paused=True, books=(_book_(positions={1: 8000.0}),))
    lowered, raised = ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=5000.0), ModifyBuyPositionVolumeActionAPI(PositionID=1, Volume=9000.0)
    assert RealtimeAPI._guarded_(engine, [lowered, raised]) == [lowered]
    assert engine.Answered == [("ModifyBuyPositionVolume", "Paused")]

def test_a_waiting_order_takes_a_place():
    """A waiting order counts as a position, since the broker fills it without asking again."""
    engine = _engine_(paused=False, limits={"Positions": 2}, books=(_book_(positions={1: 8000.0}, orders={2: 8000.0}),))
    assert RealtimeAPI._guarded_(engine, [_open_()]) == [] and engine.Answered == [("OpenBuyPosition", "Positions 2 at 2")]

def test_the_positions_of_every_product_count():
    """A run of several products counts what each of them holds."""
    engine = _engine_(paused=False, limits={"Positions": 2}, books=(_book_(positions={1: 8000.0}), _book_(positions={2: 8000.0})))
    opening = _open_()
    opening.Security = "1"
    assert RealtimeAPI._guarded_(engine, [opening]) == [] and engine.Answered == [("OpenBuyPosition", "Positions 2 at 2")]

def test_an_action_about_no_product_passes_in_a_run_of_several():
    """The run's own actions name no product, so no book is looked up for them."""
    engine, shutdown = _engine_(paused=True, books=(_book_(), _book_())), ShutdownActionAPI()
    assert RealtimeAPI._guarded_(engine, [shutdown]) == [shutdown]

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
    engine._guarded_, engine._save_, engine._book_of_, engine._answer_ = lambda actions: actions, lambda actions: False, lambda action: book, lambda action, reason: sent.append(reason)
    with patch.object(SystemAPI, "_process_actions_", lambda self, actions, terminated: sent.append(actions)): engine._process_actions_([lowered, raised])
    assert sent == ["Snapshot Unsaved", [lowered]]