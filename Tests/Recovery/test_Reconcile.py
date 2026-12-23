"""Tests of ReconcileAPI: it turns what the broker did while the system was down into the events the strategy would have received."""
from datetime import datetime

import pytest

from Library.Recovery.Reconcile import ReconcileAPI

LABEL = "d3p10y"
CREATED = datetime(2026, 10, 20, 12, 0, 0)
NOW = datetime(2026, 10, 21, 9, 0, 0)

def _known_(uid: int = 101, direction: str = "Buy", volume: float = 10000.0, stop: float = 1.0950, target: float = None, comment: str = "Normal|ref1") -> dict:
    """Build a snapshot position row, a buy of 10000 units opened at 1.1000 by default."""
    return {"UID": uid, "Type": "Normal", "Direction": direction, "EntryTimestamp": "2026-10-20T10:00:00", "EntryPrice": 1.1000, "Volume": volume, "Quantity": volume / 100000.0, "GrossPnL": 0.0, "SpreadPnL": None, "CommissionPnL": -0.3, "SwapPnL": 0.0, "NetPnL": -0.3, "UsedMargin": 100.0, "StopLossPrice": stop, "TakeProfitPrice": target, "Label": LABEL, "Comment": comment}

def _pending_(uid: int = 77, direction: str = "Buy", kind: str = "Limit") -> dict:
    """Build a snapshot pending order row (limit, stop or stop limit prices follow the kind)."""
    return {"UID": uid, "Direction": direction, "OrderType": kind, "Volume": 10000.0, "LimitPrice": 1.0900 if kind != "Stop" else None, "StopPrice": 1.1100 if kind != "Limit" else None, "StopLossPrice": None, "TakeProfitPrice": None, "ExpirationTimestamp": None, "Label": LABEL}

def _live_(uid: int = 101, volume: float = 10000.0, stop: float = 1.0950, target: float = None, comment: str = "Normal|ref1", label: str = LABEL, entry: datetime = datetime(2026, 10, 20, 10, 0)) -> dict:
    """Build an open position as the broker reports it."""
    return {"PositionID": uid, "Symbol": 1, "Direction": "Buy", "Volume": volume, "EntryTimestamp": entry, "EntryPrice": 1.1000, "StopLossPrice": stop, "TakeProfitPrice": target, "SwapPnL": -0.1, "CommissionPnL": -0.3, "UsedMargin": 100.0, "Label": label, "Comment": comment}

def _deal_(deal: int, order: int, position: int, price: float, moment: datetime, closing: bool = True, volume: float = 10000.0, gross: float = -50.5) -> dict:
    """Build a broker deal, opening or closing a position."""
    return {"DealID": deal, "OrderID": order, "PositionID": position, "Symbol": 1, "Direction": "Sell" if closing else "Buy", "Volume": volume, "Status": "Filled", "ExecutionPrice": price, "ExecutionTimestamp": moment, "CreateTimestamp": moment, "Commission": -0.3, "Closing": closing, "EntryPrice": 1.1000 if closing else None, "ClosedVolume": volume if closing else None, "GrossPnL": gross if closing else None, "SwapPnL": 0.0 if closing else None, "ClosingCommission": -0.3 if closing else None, "Balance": 9949.2 if closing else None}

def _history_(order: int, position: int, kind: str, status: str = "Filled", closing: bool = True, stop_out: bool = False, comment: str = None, label: str = LABEL, direction: str = "Sell", moment: datetime = datetime(2026, 10, 20, 15, 0)) -> dict:
    """Build a broker order history entry."""
    return {"OrderID": order, "PositionID": position, "Symbol": 1, "Direction": direction, "Volume": 10000.0, "OrderType": kind, "OrderStatus": status, "ExecutionPrice": None, "LimitPrice": None, "StopPrice": None, "StopLossPrice": None, "TakeProfitPrice": None, "ClosingOrder": closing, "IsStopOut": stop_out, "LastUpdateTimestamp": moment, "ExpirationTimestamp": None, "Label": label, "Comment": comment}

def _reconcile_(positions: list = (), orders: list = (), live: list = (), pending: list = (), deals: list = (), history: list = (), outbox: list = ()) -> ReconcileAPI:
    """Build a ReconcileAPI over one EURUSD mandate holding the given snapshot positions and orders and the given broker data."""
    state = {"Mandates": [{"Mandate": "EURUSD", "Ticker": "EURUSD", "Machines": ["Execution", "Waiting Signal", "Waiting TSL"], "Memory": {}, "Positions": list(positions), "Orders": list(orders), "Bars": {}}], "Portfolio": None, "Proposed": [], "Boundary": None, "Released": None, "Frontier": [None]}
    return ReconcileAPI(state=state, outbox=list(outbox), positions=list(live), orders=list(pending), deals=list(deals), history=list(history), symbols={1: "EURUSD"}, lots={"EURUSD": 100000.0}, points={"EURUSD": 0.00001}, label=LABEL, moment=NOW)

def _updates_(reconcile: ReconcileAPI) -> list:
    """Return the names of the events reconciled since the snapshot."""
    return [event["Update"] for event in reconcile.events(CREATED)]

def test_a_stop_loss_hit_while_down_arrives_as_the_stop_loss_its_transition_handles():
    """A position closed by its stop loss while down becomes one stop loss event with the trade's net result, exit price and time."""
    reconcile = _reconcile_(positions=[_known_()], deals=[_deal_(501, 9, 101, 1.09495, datetime(2026, 10, 20, 15, 0))], history=[_history_(9, 101, "StopLossTakeProfit")])
    events = reconcile.events(CREATED)
    assert [event["Update"] for event in events] == ["StopLossBuyPosition"]
    assert events[0]["Trade"]["NetPnL"] == -50.8 and events[0]["Trade"]["ExitPrice"] == 1.09495 and events[0]["Time"] == datetime(2026, 10, 20, 15, 0)
    assert not reconcile.Problems

def test_a_take_profit_a_close_by_hand_and_a_stop_out_are_told_apart():
    """A closing deal becomes a take profit, a manual close or a margin call event according to the order that made it."""
    deal = [_deal_(501, 9, 101, 1.1050, datetime(2026, 10, 20, 15, 0), gross=50.0)]
    assert _updates_(_reconcile_(positions=[_known_(target=1.1050)], deals=deal, history=[_history_(9, 101, "StopLossTakeProfit")])) == ["TakeProfitBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_(target=1.1050)], deals=deal, history=[_history_(9, 101, "Market")])) == ["ClosedBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_(target=1.1050)], deals=deal, history=[_history_(9, 101, "Market", stop_out=True)])) == ["MarginCallBuyPosition"]

def test_a_partial_close_leaves_the_rest_open():
    """A partial close becomes a volume decrease event carrying the remaining and the closed volume."""
    events = _reconcile_(positions=[_known_()], live=[_live_(volume=4000.0)], deals=[_deal_(501, 9, 101, 1.1020, datetime(2026, 10, 20, 15, 0), volume=6000.0)], history=[_history_(9, 101, "Market")]).events(CREATED)
    assert [event["Update"] for event in events] == ["DecreasedBuyPositionVolume"]
    assert events[0]["Position"]["Volume"] == 4000.0 and events[0]["Trade"]["Volume"] == 6000.0

def test_deals_already_in_the_snapshot_are_not_applied_twice():
    """A deal that happened before the snapshot produces no event and no problem."""
    earlier = _deal_(400, 8, 101, 1.1010, datetime(2026, 10, 19, 15, 0), volume=5000.0)
    reconcile = _reconcile_(positions=[_known_()], live=[_live_()], deals=[earlier], history=[_history_(8, 101, "Market")])
    assert _updates_(reconcile) == [] and not reconcile.Problems

def test_a_stop_the_server_moved_is_a_modification():
    """A stop loss that differs on the server becomes a stop loss modification event."""
    events = _reconcile_(positions=[_known_()], live=[_live_(stop=1.0990)]).events(CREATED)
    assert [event["Update"] for event in events] == ["ModifiedBuyPositionStopLoss"]
    assert events[0]["Position"]["StopLossPrice"] == 1.0990

def test_a_pending_order_filled_while_down_fills_then_opens():
    """A pending order filled while down becomes a fill event followed by an open event for the new position."""
    fill = _deal_(600, 77, 102, 1.0900, datetime(2026, 10, 20, 16, 0), closing=False)
    events = _reconcile_(orders=[_pending_()], live=[_live_(uid=102, stop=None, comment=None, entry=datetime(2026, 10, 20, 16, 0))], deals=[fill], history=[_history_(77, 102, "Limit", closing=False, direction="Buy")]).events(CREATED)
    assert [event["Update"] for event in events] == ["FilledBuyLimitOrder", "OpenedBuyPosition"]
    assert events[1]["Position"]["UID"] == 102

def test_a_pending_order_expired_or_cancelled_while_down():
    """A pending order that expired becomes an expiry event and one that was canceled becomes a closed order event."""
    assert _updates_(_reconcile_(orders=[_pending_(78, kind="Stop")], history=[_history_(78, None, "Stop", status="Expired", closing=False)])) == ["ExpiredBuyStopOrder"]
    assert _updates_(_reconcile_(orders=[_pending_(79)], history=[_history_(79, None, "Limit", status="Cancelled", closing=False)])) == ["ClosedBuyLimitOrder"]

def test_an_open_sent_just_before_the_crash_is_found_by_its_reference():
    """An open request left in the outbox is matched to its position by the reference in its comment, and is denied when none exists."""
    outbox = [{"ActionID": "OpenBuyPosition", "Security": None, "PositionType": "Normal", "Volume": 10000.0, "StopLoss": 50.0, "TakeProfit": None, "Net": False, "Trailing": False, "Reference": "abc"}]
    found = _reconcile_(live=[_live_(uid=103, comment="Normal|abc")], deals=[_deal_(800, 90, 103, 1.1000, datetime(2026, 10, 20, 12, 0, 1), closing=False)], outbox=outbox)
    assert _updates_(found) == ["OpenedBuyPosition"]
    assert _updates_(_reconcile_(outbox=outbox)) == ["Denied"]

def test_a_position_opened_and_closed_while_down_is_replayed_whole():
    """A position opened and closed while down produces an open event and a close event."""
    deals = [_deal_(700, 79, 104, 1.1000, datetime(2026, 10, 20, 13, 0), closing=False), _deal_(701, 80, 104, 1.0950, datetime(2026, 10, 20, 14, 0))]
    history = [_history_(79, 104, "Market", closing=False, comment="Normal|xyz", direction="Buy"), _history_(80, 104, "StopLossTakeProfit")]
    assert _updates_(_reconcile_(deals=deals, history=history)) == ["OpenedBuyPosition", "StopLossBuyPosition"]

def test_a_position_opened_and_closed_before_the_snapshot_is_not_replayed_again():
    """A position opened and closed before the snapshot produces no event."""
    deals = [_deal_(700, 79, 104, 1.1000, datetime(2026, 10, 20, 11, 0), closing=False), _deal_(701, 80, 104, 1.0950, datetime(2026, 10, 20, 11, 30))]
    history = [_history_(79, 104, "Market", closing=False, comment="Normal|xyz", direction="Buy"), _history_(80, 104, "Market")]
    assert _updates_(_reconcile_(deals=deals, history=history)) == []

def test_a_position_gone_without_a_deal_is_a_problem_not_a_guess():
    """A snapshot position missing from the broker with no deal is reported as a problem and not as an event."""
    reconcile = _reconcile_(positions=[_known_()])
    reconcile.events(CREATED)
    assert reconcile.Problems

def test_other_labels_are_not_ours():
    """A broker position with another label is ignored."""
    assert _updates_(_reconcile_(live=[_live_(uid=105, label="someone")])) == []

def test_an_open_the_outbox_was_sending_is_found_even_when_the_broker_clock_runs_behind():
    """A position opened by the outbox and gone since is replayed whole although its deal carries a time before the snapshot's."""
    outbox = [{"ActionID": "OpenBuyPosition", "Security": None, "PositionType": "Normal", "Volume": 10000.0, "StopLoss": 50.0, "TakeProfit": None, "Net": False, "Trailing": False, "Reference": "xyz"}]
    deals = [_deal_(700, 79, 104, 1.1000, datetime(2026, 10, 20, 11, 59, 59), closing=False), _deal_(701, 80, 104, 1.0950, datetime(2026, 10, 20, 14, 0))]
    history = [_history_(79, 104, "Market", closing=False, comment="Normal|xyz", direction="Buy"), _history_(80, 104, "StopLossTakeProfit")]
    assert _updates_(_reconcile_(deals=deals, history=history, outbox=outbox)) == ["OpenedBuyPosition", "StopLossBuyPosition"]
    assert _updates_(_reconcile_(deals=deals, history=history)) == []

def test_a_pending_order_the_outbox_was_sending_is_placed_before_anything_else_happens_to_it():
    """An order placed just before the crash is reported as placed and then as filled, expired or canceled, for the snapshot never saw it."""
    outbox = [{"ActionID": "OpenBuyLimitOrder", "Security": None, "Volume": 10000.0, "LimitPrice": 1.0900, "StopLoss": None, "TakeProfit": None, "Reference": "xyz"}]
    fill = _deal_(600, 77, 102, 1.0900, datetime(2026, 10, 20, 16, 0), closing=False)
    filled = _reconcile_(live=[_live_(uid=102, stop=None, comment="Normal|xyz", entry=datetime(2026, 10, 20, 16, 0))], deals=[fill], history=[_history_(77, 102, "Limit", closing=False, direction="Buy", comment="Normal|xyz")], outbox=outbox)
    assert _updates_(filled) == ["OpenedBuyLimitOrder", "FilledBuyLimitOrder", "OpenedBuyPosition"]
    for status, update in (("Expired", "ExpiredBuyLimitOrder"), ("Cancelled", "ClosedBuyLimitOrder")):
        gone = _reconcile_(history=[_history_(78, None, "Limit", status=status, closing=False, direction="Buy", comment="Normal|xyz")], outbox=outbox)
        assert _updates_(gone) == ["OpenedBuyLimitOrder", update] and not gone.Problems

def test_a_pending_order_gone_before_the_snapshot_is_not_replayed():
    """An order of an earlier run that ended before the snapshot produces no event."""
    assert _updates_(_reconcile_(history=[_history_(78, None, "Limit", status="Cancelled", closing=False, direction="Buy", comment="Normal|old")])) == []

def test_an_increase_and_the_close_that_followed_are_both_replayed():
    """A position enlarged and then closed while down reports the increase, at the average price and volume it left, and then the whole close."""
    deals = [_deal_(501, 8, 101, 1.1030, datetime(2026, 10, 20, 14, 0), closing=False, volume=5000.0), _deal_(502, 9, 101, 1.0950, datetime(2026, 10, 20, 15, 0), volume=15000.0)]
    reconcile = _reconcile_(positions=[_known_()], deals=deals, history=[_history_(8, 101, "Market", closing=False, direction="Buy"), _history_(9, 101, "StopLossTakeProfit")])
    increased, closed = reconcile.events(CREATED)
    assert (increased["Update"], closed["Update"]) == ("IncreasedBuyPositionVolume", "StopLossBuyPosition") and not reconcile.Problems
    assert increased["Position"]["Volume"] == 15000.0 and abs(increased["Position"]["EntryPrice"] - 1.1010) < 1e-9 and abs(increased["Position"]["CommissionPnL"] + 0.6) < 1e-9
    assert closed["Trade"]["Volume"] == 15000.0

def test_changes_that_cancel_out_are_still_replayed_in_order():
    """A position reduced and enlarged back to the same volume while down reports both changes, the last one as the broker shows the position now."""
    deals = [_deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 14, 0), volume=4000.0), _deal_(502, 9, 101, 1.1050, datetime(2026, 10, 20, 15, 0), closing=False, volume=4000.0)]
    reconcile = _reconcile_(positions=[_known_()], live=[{**_live_(), "EntryPrice": 1.1020}], deals=deals, history=[_history_(8, 101, "Market"), _history_(9, 101, "Market", closing=False, direction="Buy")])
    decreased, increased = reconcile.events(CREATED)
    assert (decreased["Update"], increased["Update"]) == ("DecreasedBuyPositionVolume", "IncreasedBuyPositionVolume") and not reconcile.Problems
    assert (decreased["Position"]["Volume"], increased["Position"]["Volume"], increased["Position"]["EntryPrice"]) == (6000.0, 10000.0, 1.1020)

def test_volumes_settle_what_two_clocks_disagree_on():
    """A change stamped before the snapshot by a slow broker clock is still replayed, and one the snapshot already holds is not repeated when a fast one stamps it after."""
    history = [_history_(8, 101, "Market")]
    slow = _reconcile_(positions=[_known_()], live=[_live_(volume=6000.0)], deals=[_deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 11, 59, 59), volume=4000.0)], history=history)
    assert _updates_(slow) == ["DecreasedBuyPositionVolume"] and not slow.Problems
    fast = _reconcile_(positions=[_known_(volume=6000.0)], live=[_live_(volume=6000.0)], deals=[_deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 12, 0, 1), volume=4000.0)], history=history)
    assert _updates_(fast) == [] and not fast.Problems

def test_a_volume_no_deal_explains_is_a_problem_not_a_guess():
    """A change of volume that the broker's deals do not add up to is reported as a problem and not as an event."""
    reconcile = _reconcile_(positions=[_known_()], live=[_live_(volume=3000.0)], deals=[_deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 14, 0), volume=4000.0)], history=[_history_(8, 101, "Market")])
    assert _updates_(reconcile) == [] and len(reconcile.Problems) == 1

def _modify_(stop: float, uid: int = 101) -> dict:
    """Build the outbox record of a stop loss about to be sent for a buy position."""
    return {"ActionID": "ModifyBuyPositionStopLoss", "Security": None, "PositionID": uid, "StopLoss": stop}

def test_a_level_sent_unrounded_is_recognized_at_the_price_the_broker_rounded_it_to():
    """A stop the outbox was sending is told as moved, at the snapshot's time, when the broker holds it to the nearest point, and denied when it holds another one."""
    moved = _reconcile_(positions=[_known_()], live=[_live_(stop=1.09764)], outbox=[_modify_(1.097643348)]).events(CREATED)
    assert [(event["Update"], event["Time"]) for event in moved] == [("ModifiedBuyPositionStopLoss", CREATED)] and moved[0]["Position"]["StopLossPrice"] == 1.09764
    assert _updates_(_reconcile_(positions=[_known_()], live=[_live_()], outbox=[_modify_(1.09764)])) == ["Denied"]
    assert _updates_(_reconcile_(positions=[_known_()], live=[_live_(stop=1.09764)], outbox=[_modify_(1.09765)])) == ["Denied", "ModifiedBuyPositionStopLoss"]

def test_a_stop_sent_before_the_position_was_closed_is_read_from_the_order_that_held_it():
    """The broker keeps the last levels of a gone position, so a stop that was being sent is told as moved when they show it, as denied when they do not."""
    deals = [_deal_(501, 9, 101, 1.0976, datetime(2026, 10, 20, 15, 0))]
    stopped = lambda stop: [{**_history_(9, 101, "StopLossTakeProfit"), "StopPrice": stop}]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=stopped(1.09764), outbox=[_modify_(1.09764)])) == ["ModifiedBuyPositionStopLoss", "StopLossBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=stopped(1.0950), outbox=[_modify_(1.09764)])) == ["Denied", "StopLossBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=stopped(1.09764))) == ["ModifiedBuyPositionStopLoss", "StopLossBuyPosition"]
    canceled = [_history_(9, 101, "Market"), {**_history_(10, 101, "StopLossTakeProfit", status="Cancelled"), "StopPrice": 1.09764}]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=canceled, outbox=[_modify_(1.09764)])) == ["ModifiedBuyPositionStopLoss", "ClosedBuyPosition"]

def test_a_close_is_denied_when_something_else_closed_the_position_first():
    """A close about to be sent took place only if the position was closed as one: a stop loss or a stop-out that came first means it never did."""
    outbox, deals = [{"ActionID": "CloseBuyPosition", "Security": None, "PositionID": 101}], [_deal_(501, 9, 101, 1.0950, datetime(2026, 10, 20, 15, 0))]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=[_history_(9, 101, "Market")], outbox=outbox)) == ["ClosedBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=[_history_(9, 101, "StopLossTakeProfit")], outbox=outbox)) == ["Denied", "StopLossBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=[_history_(9, 101, "Market", stop_out=True)], outbox=outbox)) == ["Denied", "MarginCallBuyPosition"]
    assert _updates_(_reconcile_(positions=[_known_()], live=[_live_()], outbox=outbox)) == ["Denied"]

def test_a_volume_change_sent_before_the_position_was_closed_is_not_denied():
    """A decrease about to be sent that took place is told once, even though the position is gone since."""
    outbox = [{"ActionID": "DecreaseBuyPositionVolume", "Security": None, "PositionID": 101, "Volume": 4000.0}]
    deals = [_deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 12, 0, 1), volume=6000.0), _deal_(502, 9, 101, 1.0950, datetime(2026, 10, 20, 15, 0), volume=4000.0)]
    assert _updates_(_reconcile_(positions=[_known_()], deals=deals, history=[_history_(8, 101, "Market"), _history_(9, 101, "StopLossTakeProfit")], outbox=outbox)) == ["DecreasedBuyPositionVolume", "StopLossBuyPosition"]

def test_events_of_one_moment_keep_the_order_of_their_deals():
    """Two positions changed in the same millisecond are told in the order the broker dealt them, whatever their identifiers."""
    moment = datetime(2026, 10, 20, 15, 0)
    reconcile = _reconcile_(positions=[_known_(), _known_(uid=102)], deals=[_deal_(501, 8, 102, 1.0950, moment), _deal_(502, 9, 101, 1.0950, moment)], history=[_history_(8, 102, "StopLossTakeProfit"), _history_(9, 101, "Market")])
    assert [event["Position"]["UID"] for event in reconcile.events(CREATED)] == [102, 101]

def test_a_volume_set_by_one_action_is_answered_as_the_increase_or_decrease_it_was():
    """The action that sets a position's volume outright took place when a deal brought the position to that volume."""
    outbox = [{"ActionID": "ModifyBuyPositionVolume", "Security": None, "PositionID": 101, "Volume": 4000.0}]
    deal = _deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 12, 0, 1), volume=6000.0)
    assert _updates_(_reconcile_(positions=[_known_()], live=[_live_(volume=4000.0)], deals=[deal], history=[_history_(8, 101, "Market")], outbox=outbox)) == ["DecreasedBuyPositionVolume"]
    assert _updates_(_reconcile_(positions=[_known_()], live=[_live_()], outbox=outbox)) == ["Denied"]

def test_changes_being_sent_are_told_in_the_order_they_were_sent():
    """Two stops moved on two positions in one cycle are told as the strategy asked for them."""
    reconcile = _reconcile_(positions=[_known_(), _known_(uid=102)], live=[_live_(stop=1.0970), _live_(uid=102, stop=1.0980)], outbox=[_modify_(1.0980, uid=102), _modify_(1.0970)])
    assert [event["Position"]["UID"] for event in reconcile.events(CREATED)] == [102, 101]

def test_a_position_opened_and_a_stop_moved_in_one_cycle_are_told_in_the_order_they_were_sent():
    """An opening and a stop change answered in the same millisecond keep the order of the outbox, whichever came first."""
    opening = {"ActionID": "OpenBuyPosition", "Security": None, "Reference": "ref2"}
    broker = {"positions": [_known_()], "live": [_live_(stop=1.0980), _live_(uid=102, comment="Normal|ref2", entry=CREATED)], "deals": [_deal_(600, 80, 102, 1.1000, CREATED, closing=False)], "history": [_history_(80, 102, "Market", closing=False, comment="Normal|ref2", direction="Buy", moment=CREATED)]}
    assert _updates_(_reconcile_(**broker, outbox=[opening, _modify_(1.0980)])) == ["OpenedBuyPosition", "ModifiedBuyPositionStopLoss"]
    assert _updates_(_reconcile_(**broker, outbox=[_modify_(1.0980), opening])) == ["ModifiedBuyPositionStopLoss", "OpenedBuyPosition"]

def test_a_partial_close_that_takes_the_oldest_volume_leaves_the_price_of_the_rest():
    """After an increase, closing the volume opened first leaves the entry price of the volume added, and closing at the average leaves the average."""
    increase = _deal_(501, 8, 101, 1.1020, datetime(2026, 10, 20, 13, 0), closing=False)
    partial, last = _deal_(502, 9, 101, 1.1050, datetime(2026, 10, 20, 14, 0)), _deal_(503, 10, 101, 1.1060, datetime(2026, 10, 20, 15, 0))
    for closed, remaining in ((1.1000, 1.1020), (1.1010, 1.1010)):
        events = _reconcile_(positions=[_known_()], deals=[increase, {**partial, "EntryPrice": closed}, last], history=[_history_(8, 101, "Market", closing=False), _history_(9, 101, "Market"), _history_(10, 101, "Market")]).events(CREATED)
        assert [event["Update"] for event in events] == ["IncreasedBuyPositionVolume", "DecreasedBuyPositionVolume", "ClosedBuyPosition"]
        assert [round(event["Position"]["EntryPrice"], 8) for event in events] == [1.1010, remaining, remaining]

def test_a_volume_change_is_told_with_the_levels_of_its_moment():
    """The stop moved after the last volume change is told by its own event, not by the change before it."""
    events = _reconcile_(positions=[_known_()], live=[_live_(volume=4000.0, stop=1.0990)], deals=[_deal_(501, 9, 101, 1.1020, datetime(2026, 10, 20, 15, 0), volume=6000.0)], history=[_history_(9, 101, "Market")]).events(CREATED)
    assert [(event["Update"], event["Position"]["StopLossPrice"]) for event in events] == [("DecreasedBuyPositionVolume", 1.0950), ("ModifiedBuyPositionStopLoss", 1.0990)]

def test_an_event_changes_only_what_it_names_whatever_the_order():
    """A partial close and a target moved in the same millisecond leave the new volume and the new target in either order."""
    close = {"ActionID": "DecreaseBuyPositionVolume", "Security": None, "PositionID": 101, "Volume": 4000.0}
    target = {"ActionID": "ModifyBuyPositionTakeProfit", "Security": None, "PositionID": 101, "TakeProfit": 1.1050}
    broker = {"positions": [_known_()], "live": [_live_(volume=4000.0, target=1.1050)], "deals": [_deal_(501, 9, 101, 1.1020, CREATED, volume=6000.0)], "history": [_history_(9, 101, "Market")]}
    told = lambda *outbox: [(event["Update"], event["Position"]["Volume"], event["Position"]["TakeProfitPrice"]) for event in _reconcile_(**broker, outbox=outbox).events(CREATED)]
    assert told(close, target) == [("DecreasedBuyPositionVolume", 4000.0, None), ("ModifiedBuyPositionTakeProfit", 4000.0, 1.1050)]
    assert told(target, close) == [("ModifiedBuyPositionTakeProfit", 10000.0, 1.1050), ("DecreasedBuyPositionVolume", 4000.0, 1.1050)]

def test_of_two_closes_being_sent_the_first_one_is_answered():
    """A position whose close was asked for twice in one cycle closed at the first request, before the opening sent between the two."""
    closing, opening = {"ActionID": "CloseBuyPosition", "Security": None, "PositionID": 101}, {"ActionID": "OpenBuyPosition", "Security": None, "Reference": "ref2"}
    broker = {"positions": [_known_()], "live": [_live_(uid=102, comment="Normal|ref2", entry=CREATED)], "deals": [_deal_(600, 79, 101, 1.1000, CREATED), _deal_(601, 80, 102, 1.1000, CREATED, closing=False)]}
    history = [_history_(79, 101, "Market", moment=CREATED), _history_(80, 102, "Market", closing=False, comment="Normal|ref2", direction="Buy", moment=CREATED)]
    assert _updates_(_reconcile_(**broker, history=history, outbox=[closing, opening, closing])) == ["ClosedBuyPosition", "OpenedBuyPosition"]

def _shared_(outbox: list = (), **broker) -> ReconcileAPI:
    """Build a ReconcileAPI over two mandates that trade EURUSD, `Fast` holding position 101 and order 77 and `Slow` position 102, on 10 and 1 units a lot.

    Args:
        outbox: The actions that were being sent.
        **broker: The broker's `positions`, `orders`, `deals` and `history`.
    """
    state = {"Mandates": [{"Mandate": "Fast", "Ticker": "EURUSD", "Positions": [_known_(comment="Normal|ref1|Fast")], "Orders": [_pending_()]},
                          {"Mandate": "Slow", "Ticker": "EURUSD", "Positions": [_known_(uid=102, comment="Normal|ref2|Slow")], "Orders": []}]}
    rows = {name: list(broker.get(name, ())) for name in ("positions", "orders", "deals", "history")}
    return ReconcileAPI(state=state, outbox=list(outbox), **rows, symbols={1: "EURUSD"}, lots={"Fast": 10.0, "Slow": 1.0}, points={"Fast": 0.00001, "Slow": 0.00001}, label=LABEL, moment=NOW)

def _waiting_(order: int = 77, comment: str = "Normal|ref0|Fast") -> dict:
    """Build a pending order as the broker reports it, at the price of `_pending_`."""
    return {**_pending_(order), "OrderID": order, "Symbol": 1, "Label": LABEL, "Comment": comment, "EntryTimestamp": datetime(2026, 10, 20, 11, 0), "LastUpdateTimestamp": datetime(2026, 10, 20, 11, 0)}

def test_each_mandate_is_told_what_happened_to_its_own_on_a_product_it_shares():
    """Two mandates on one product are told apart by the name in the comment: what is held, what was opened while down, what came and went, and the orders placed."""
    opened = _live_(uid=103, comment="Normal|new1|Slow", entry=datetime(2026, 10, 20, 13, 0))
    deals = [_deal_(501, 9, 101, 1.0950, datetime(2026, 10, 20, 15, 0)), _deal_(502, 90, 103, 1.1000, datetime(2026, 10, 20, 13, 0), closing=False),
             _deal_(503, 91, 104, 1.1000, datetime(2026, 10, 20, 16, 0), closing=False), _deal_(504, 92, 104, 1.1010, datetime(2026, 10, 20, 17, 0))]
    history = [_history_(9, 101, "StopLossTakeProfit"), _history_(90, 103, "Market", closing=False, comment="Normal|new1|Slow", direction="Buy"),
               _history_(91, 104, "Market", closing=False, comment="Normal|new2|Fast", direction="Buy"), _history_(92, 104, "Market")]
    reconcile = _shared_(positions=[_live_(uid=102, comment="Normal|ref2|Slow"), opened], orders=[_waiting_(), _waiting_(78, "Normal|new3|Slow")], deals=deals, history=history)
    told = [(event["Mandate"], event["Update"], (event["Position"] or event["Order"])["UID"]) for event in reconcile.events(datetime(2026, 10, 20, 10, 30))]
    assert told == [("Slow", "OpenedBuyLimitOrder", 78), ("Slow", "OpenedBuyPosition", 103), ("Fast", "StopLossBuyPosition", 101), ("Fast", "OpenedBuyPosition", 104), ("Fast", "ClosedBuyPosition", 104)]
    assert not reconcile.Problems

def test_a_refusal_goes_back_to_the_mandate_that_asked():
    """An order that never left is refused to the mandate it names, and a volume is counted in the lots of the mandate it belongs to."""
    asked = [{"ActionID": "OpenBuyPosition", "Mandate": "Slow", "Security": "EURUSD", "Reference": "lost"}, {"ActionID": "CloseBuyPosition", "Mandate": "Fast", "Security": "EURUSD", "PositionID": 101}]
    held = [_live_(comment="Normal|ref1|Fast"), _live_(uid=102, volume=4000.0, comment="Normal|ref2|Slow")]
    events = _shared_(asked, positions=held, orders=[_waiting_()], deals=[_deal_(501, 9, 102, 1.1020, datetime(2026, 10, 20, 15, 0), volume=6000.0)], history=[_history_(9, 102, "Market")]).events(CREATED)
    assert [(event["Mandate"], event["Update"], event["Action"]) for event in events] == [("Slow", "Denied", "OpenBuyPosition"), ("Fast", "Denied", "CloseBuyPosition"), ("Slow", "DecreasedBuyPositionVolume", None)]
    assert events[2]["Position"]["Quantity"] == 4000.0 and events[2]["Trade"]["Quantity"] == 6000.0

def test_what_no_mandate_of_the_run_opened_is_a_problem_not_a_guess():
    """A position or an order under the deployment's label that names a mandate the run does not have is reported, since nobody would manage it."""
    reconcile = _shared_(positions=[_live_(comment="Normal|ref1|Fast"), _live_(uid=102, comment="Normal|ref2|Slow"), _live_(uid=103, comment="Normal|ref3|Gone")], orders=[_waiting_(), _waiting_(79, "Normal|ref4")])
    assert reconcile.events(CREATED) == [] and reconcile.Problems == ["Position 103: opened by Gone, which the run does not have", "Order 79: placed by EURUSD, which the run does not have"]

@pytest.mark.parametrize("comment, reference", [(None, None), ("", None), ("a1b2", "a1b2"), ("Normal|a1b2", "a1b2"), ("Continuation|a1b2|Fade", "a1b2"), ("Normal||Fade", None)])
def test_a_reference_is_read_whether_or_not_the_comment_names_its_mandate(comment, reference):
    """An order's comment is its reference alone, a position's its type and reference, and either has the mandate's name after both when that is not its product's."""
    assert ReconcileAPI._reference_(comment) == reference