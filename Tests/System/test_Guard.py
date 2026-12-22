"""Tests for `Library.System.Guard` and the guarded action path of `RealtimeAPI`: risk limits on new exposure and the pause and unsaved-snapshot refusals."""
from datetime import datetime
from types import SimpleNamespace

from Library.Book.Position import PositionType
from Library.System.Guard import GuardAPI
from Library.System.Realtime import RealtimeAPI
from Library.Protocol.Action import CloseBuyPositionActionAPI, IncreaseBuyPositionVolumeActionAPI, OpenBuyLimitOrderActionAPI, OpenBuyPositionActionAPI

def _open_(volume: float = 10000.0) -> OpenBuyPositionActionAPI:
    """Build an open-buy action of the given volume.

    Args:
        volume: Volume of the position to open.

    Returns:
        The open-buy action.
    """
    return OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=volume, StopLoss=20.0, TakeProfit=None)

def test_only_actions_that_add_risk_are_checked():
    """Closing is never refused, while an action that raises the volume is checked against the limits."""
    guard = GuardAPI({"Volume": 1.0, "DailyLoss": 0.1})
    assert guard.refuse(CloseBuyPositionActionAPI(PositionID=1), 9, 100.0, 1.0, datetime(2026, 10, 21, 12)) is None
    assert guard.refuse(IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=5.0), 0, 100.0, 100.0, datetime(2026, 10, 21, 12)) is not None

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

def _engine_(paused: bool, unsaved: bool = False, limits: dict = None) -> SimpleNamespace:
    """Build a minimal stand-in for a realtime engine that records the answers given to refused actions.

    Args:
        paused: Whether the deployment is paused.
        unsaved: Whether the latest snapshot is unsaved.
        limits: Limits for the guard.

    Returns:
        The stand-in engine; its `Answered` list holds `(action name, reason)` pairs.
    """
    answered = []
    book = SimpleNamespace(BuyPositions=[], SellPositions=[], Equity=10000.0)
    engine = SimpleNamespace(_paused_=paused, _unsaved_=unsaved, _several_=False, book=book, ledger=None, account=SimpleNamespace(Balance=10000.0), _guard_=GuardAPI(limits or {}), Answered=answered)
    engine._refresh_ = lambda: None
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