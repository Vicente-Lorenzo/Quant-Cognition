"""Tests of ReconcileAPI: it turns what the broker did while the system was down into the events the strategy would have received."""
from datetime import datetime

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
    """Build a ReconcileAPI over one EURUSD lane holding the given snapshot positions and orders and the given broker data."""
    state = {"Lanes": [{"Ticker": "EURUSD", "Machines": ["Execution", "Waiting Signal", "Waiting TSL"], "Memory": {}, "Positions": list(positions), "Orders": list(orders), "Bars": {}}], "Portfolio": None, "Proposed": [], "Boundary": None, "Released": None, "Frontier": [None]}
    return ReconcileAPI(state=state, outbox=list(outbox), positions=list(live), orders=list(pending), deals=list(deals), history=list(history), symbols={1: "EURUSD"}, lots={"EURUSD": 100000.0}, label=LABEL, moment=NOW)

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