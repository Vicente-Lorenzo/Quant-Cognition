"""Tests of the `Script` strategy: step grouping and the translation of script verbs into actions."""
import pytest

from types import SimpleNamespace
from datetime import datetime

from Library.Book.Order import OrderType
from Library.Market.Price import Direction
from Library.Protocol.Action import CloseSellLimitOrderActionAPI, ModifyBuyStopLimitOrderLimitPriceActionAPI, ModifyBuyStopLimitOrderStopPriceActionAPI, OpenBuyLimitOrderActionAPI, OpenBuyPositionActionAPI
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Strategy import StrategyType
from Library.Utility.Parameter import Parameter

def _strategy_(*steps):
    """Builds a `Script` strategy from the realtime defaults with the given script steps.

    Args:
        *steps: The script lines, each starting with the bar number.

    Returns:
        The strategy instance.
    """
    strategy = CatalogAPI.CATALOG["Script"]
    sections = strategy.defaults("Realtime")
    parameter = lambda name: Parameter(sections[name] or {}, ".")
    return strategy(parameter("MoneyManagement"), parameter("RiskManagement"), Parameter({"Script": list(steps)}, "."), parameter("TechnicalManagement"), parameter("FundamentalManagement"), parameter("SentimentalManagement"), parameter("PortfolioManagement"))

def _update_(orders: dict = {}):
    """Builds a bar update stub with fixed bid and ask closes, an EURUSD-like contract and a book that looks orders up by ID.

    Args:
        orders: The orders the book returns, by ID.

    Returns:
        A namespace shaped like the bar update that the strategy reads.
    """
    price = lambda value: SimpleNamespace(Price=value)
    contract = SimpleNamespace(Digits=5, PipSize=0.0001)
    book = SimpleNamespace(Security=SimpleNamespace(Contract=contract), order=lambda uid: orders.get(uid))
    return SimpleNamespace(Bar=SimpleNamespace(Timestamp=SimpleNamespace(DateTime=datetime(2023, 1, 9, 8)), ClosePoint=SimpleNamespace(Ask=price(1.1002), Bid=price(1.1))), Book=book)

def _order_(uid, direction, kind, limit=None, stop=None):
    """Builds a stub order.

    Args:
        uid: The order ID.
        direction: The order direction.
        kind: The order type.
        limit: The limit price, if any.
        stop: The stop price, if any.

    Returns:
        A namespace shaped like an order.
    """
    price = lambda value: None if value is None else SimpleNamespace(Price=value)
    return SimpleNamespace(UID=uid, Direction=direction, OrderType=kind, LimitPrice=price(limit), StopPrice=price(stop))

def test_script_is_registered():
    """The `Script` strategy has its type value and resolves from the catalog."""
    assert StrategyType.Script.value == 7 and CatalogAPI.resolve("Script").key() == "Script"

def test_the_steps_are_grouped_by_bar_in_their_written_order():
    """Steps are grouped by bar number and keep their written order within a bar."""
    strategy = _strategy_("2 Buy 10000", "4 Close P1", "2 Sell 5000 Stop 10")
    assert strategy._script_ == {2: [["Buy", "10000"], ["Sell", "5000", "Stop", "10"]], 4: [["Close", "P1"]]}

def test_a_position_takes_its_protection_in_pips_and_an_order_its_levels_from_the_close():
    """A position step carries its protection in pips and an order step derives its price levels from the close."""
    strategy, update = _strategy_(), _update_()
    [opening] = strategy._act_(update, "Buy 10000 Stop 30 Target None".split())
    assert isinstance(opening, OpenBuyPositionActionAPI) and (opening.Volume, opening.StopLoss, opening.TakeProfit) == (10000.0, 30.0, None)
    [placing] = strategy._act_(update, "BuyLimit 10000 30 Stop 20 Target 40".split())
    assert isinstance(placing, OpenBuyLimitOrderActionAPI) and (placing.LimitPrice, placing.StopLoss, placing.TakeProfit) == (1.0972, 1.0952, 1.1012)

def test_a_cancel_takes_no_value_and_a_reference_never_placed_is_skipped():
    """A cancel closes the referenced order and a reference to an order never placed yields no action."""
    strategy = _strategy_()
    strategy._placed_ = [7]
    update = _update_({7: _order_(7, Direction.Sell, OrderType.Limit, limit=1.103)})
    [cancel] = strategy._act_(update, ["Cancel", "O1"])
    assert isinstance(cancel, CloseSellLimitOrderActionAPI) and cancel.OrderID == 7
    assert strategy._act_(update, ["Cancel", "O2"]) == []

def test_a_stop_limit_moves_its_trigger_and_takes_its_range_from_the_trigger():
    """Moving a stop-limit order shifts its stop price and a range step sets its limit price relative to the stop."""
    strategy = _strategy_()
    strategy._placed_ = [9]
    update = _update_({9: _order_(9, Direction.Buy, OrderType.StopLimit, limit=1.1057, stop=1.1052)})
    [move] = strategy._act_(update, ["Move", "O1", "20"])
    assert isinstance(move, ModifyBuyStopLimitOrderStopPriceActionAPI) and move.StopPrice == 1.1022
    [widen] = strategy._act_(update, ["Range", "O1", "10"])
    assert isinstance(widen, ModifyBuyStopLimitOrderLimitPriceActionAPI) and widen.LimitPrice == 1.1062

def test_an_unknown_verb_is_refused_by_name():
    """An unknown verb raises a `ValueError` naming it."""
    with pytest.raises(ValueError, match="Unknown verb Hold"): _strategy_()._act_(_update_(), ["Hold", "P1"])

def test_an_order_step_expires_minutes_after_its_bar_opens_and_never_without_the_option():
    """An order step expires the given minutes after its bar opens and never expires without the option."""
    strategy, update = _strategy_(), _update_()
    [placing] = strategy._act_(update, "BuyLimit 10000 30 Expiry 120".split())
    assert placing.Expiry == datetime(2023, 1, 9, 10) and placing.LimitPrice == 1.0972
    [placing] = strategy._act_(update, "SellStop 10000 30".split())
    assert placing.Expiry is None

def test_a_position_step_can_trail_its_stop():
    """A position step trails its stop only when the trail option is present, in any option order."""
    strategy, update = _strategy_(), _update_()
    [opening] = strategy._act_(update, "Buy 10000 Stop 10 Trail".split())
    assert opening.Trailing is True and opening.StopLoss == 10.0
    [opening] = strategy._act_(update, "Sell 10000 Trail Stop 15 Target 30".split())
    assert (opening.Trailing, opening.StopLoss, opening.TakeProfit) == (True, 15.0, 30.0)
    assert strategy._act_(update, "Buy 10000 Stop 10".split())[0].Trailing is False

def test_an_order_expiry_moves_to_minutes_after_the_bar_opens_or_goes():
    """An expire step moves the order's expiry to the given minutes after the bar opens, or removes it with `None`."""
    strategy = _strategy_()
    strategy._placed_ = [7]
    update = _update_({7: _order_(7, Direction.Sell, OrderType.Limit, limit=1.103)})
    [moved] = strategy._act_(update, ["Expire", "O1", "90"])
    assert type(moved).__name__ == "ModifySellLimitOrderExpiryActionAPI" and moved.Expiry == datetime(2023, 1, 9, 9, 30)
    assert strategy._act_(update, ["Expire", "O1", "None"])[0].Expiry is None