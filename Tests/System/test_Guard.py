"""Tests for `Library.System.Guard` and the guarded action path of `RealtimeAPI`: risk limits on new exposure and the pause and unsaved-snapshot refusals."""
from datetime import datetime
from types import SimpleNamespace

from Library.Book.Position import PositionType
from Library.System.Guard import GuardAPI
from Library.System.Realtime import RealtimeAPI
from Library.Protocol.Action import CloseBuyPositionActionAPI, IncreaseBuyPositionVolumeActionAPI, OpenBuyPositionActionAPI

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