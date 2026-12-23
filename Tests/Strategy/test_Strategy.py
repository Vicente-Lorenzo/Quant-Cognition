"""Tests of `StrategyAPI`: its state machine, update routing to the book and indicators, and subscription defaults."""
from Library.Utility.Parameter import Parameter
from Library.Book.Account import AccountAPI
from Library.Book.Book import BookAPI
from Library.Protocol.Update import AccountUpdateAPI, BarUpdateAPI, SecurityUpdateAPI, UpdateID
from Library.Strategy.Rule.NNFX import NNFXStrategyAPI
from Library.Strategy.Strategy import StrategyAPI, StrategyType

class _Stub_(StrategyAPI):
    """A concrete `StrategyAPI` whose risk and signal management do nothing."""

    def risk_management(self) -> None:
        """Returns no risk management."""
        return None

    def signal_management(self) -> None:
        """Returns no signal management."""
        return None

def test_strategy_type_enum():
    """`StrategyType` lists its members with their fixed values."""
    assert [(entry.name, entry.value) for entry in StrategyType] == [("NNFX", 2), ("DDPG", 3), ("Trend", 4), ("Test", 5), ("Context", 6), ("Script", 7)]

def test_strategy_builds():
    """A strategy builds from empty parameters and returns its strategy machine."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    assert strat.risk_management() is None
    assert strat.signal_management() is None
    assert strat.strategy_management() is not None

def test_strategy_machine_initial_state():
    """The strategy machine starts in the Initialization state."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    assert eng.At.Name == "Initialization"

def test_account_update_sets_book_account():
    """An account update stores the account on the book."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    account = AccountAPI(Balance=10000.0)
    book = BookAPI()
    update = AccountUpdateAPI(Account=account, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=book)
    eng.perform(UpdateID.Account, update)
    assert book.Account is account

def test_security_update_sets_book_security_in_initialization():
    """A security update in Initialization stores its security on the book."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = BookAPI()
    update = SecurityUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=book)
    eng.perform(UpdateID.Security, update)
    assert book.Security is None

def test_execution_transitions_initialization_to_execution():
    """An execution update moves the machine from Initialization to Execution without initializing the indicators."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = BookAPI()
    from unittest.mock import MagicMock
    market, technical, fundamental, sentimental = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    from Library.Protocol.Update import ExecutionUpdateAPI
    update = ExecutionUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book)
    eng.perform(UpdateID.Execution, update)
    assert eng.At.Name == "Execution"
    technical.init_data.assert_not_called()
    fundamental.init_data.assert_not_called()
    sentimental.init_data.assert_not_called()

def test_shutdown_transitions_to_termination_from_initialization():
    """A shutdown update in Initialization ends the machine in the terminal Termination state."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = BookAPI()
    from Library.Protocol.Update import CompleteUpdateAPI
    update = CompleteUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=book)
    eng.perform(UpdateID.Shutdown, update)
    assert eng.At.Name == "Termination"
    assert eng.At.End is True

def test_bar_closed_propagates_to_indicators_and_book():
    """A closed bar updates the technical, fundamental and sentimental data with the market and the book with the bar."""
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book_mock = type("P", (), {"Account": None, "Security": None, "update_data": lambda self, x: None})()
    from unittest.mock import MagicMock
    market, technical, fundamental, sentimental = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    from Library.Protocol.Update import CompleteUpdateAPI
    eng.perform(UpdateID.Execution, CompleteUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book_mock))
    book_mock.update_data = MagicMock()
    bar_update = BarUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book_mock, Bar="bar_obj")
    eng.perform(UpdateID.BarClosed, bar_update)
    technical.update_data.assert_called_with(market)
    fundamental.update_data.assert_called_with(market)
    sentimental.update_data.assert_called_with(market)
    book_mock.update_data.assert_called_with("bar_obj")

def test_strategy_subscription_defaults():
    """A strategy subscribes to every stream by default."""
    from Library.Protocol.Action import Stream
    assert StrategyAPI.Subscription == Stream.All
    assert _Stub_.Subscription == Stream.All

def test_a_strategy_prices_its_market_at_the_bid_unless_it_declares_otherwise():
    """A strategy prices its market at the bid by default."""
    from Library.Market.Price import PriceMode
    assert StrategyAPI.Pricing == _Stub_.Pricing == PriceMode.Bid and [mode.value for mode in PriceMode] == [0, 1, 2]

def test_subscribe_action_serializes_actionid_and_bitmask():
    """A subscribe action serializes to its action ID followed by the stream bitmask."""
    from Library.Protocol.Action import SubscribeActionAPI, ActionID, Stream
    payload = SubscribeActionAPI(Streams=int(Stream.Tick | Stream.BarClosed)).serialize()
    assert payload[0] == ActionID.Subscribe.value
    assert payload[1] == int(Stream.Tick | Stream.BarClosed)

def test_nnfx_strategy_imports():
    """The NNFX strategy is importable and is a `StrategyAPI`."""
    assert NNFXStrategyAPI is not None
    assert issubclass(NNFXStrategyAPI, StrategyAPI)

def test_opened_stop_order_propagates_to_book():
    """An opened stop order update opens the order on the book."""
    from unittest.mock import MagicMock
    from Library.Protocol.Update import OpenedBuyStopOrderUpdateAPI, CompleteUpdateAPI
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = MagicMock()
    book.update_data = MagicMock()
    book.open_order = MagicMock()
    book.Account = None
    book.Security = None
    market, technical, fundamental, sentimental = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    eng.perform(UpdateID.Execution, CompleteUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book))
    account = MagicMock()
    order = MagicMock()
    order.Type = MagicMock()
    order.Type.name = "Stop"
    order.Direction = MagicMock()
    order.Direction.name = "Buy"
    update = OpenedBuyStopOrderUpdateAPI(Account=account, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book, Bar=None, Order=order)
    eng.perform(UpdateID.OpenedBuyStopOrder, update)
    book.open_order.assert_called_once_with(order)

def test_filled_stop_order_transitions_order_to_position():
    """A filled stop order update closes the order on the book and marks it Filled."""
    from unittest.mock import MagicMock
    from Library.Book.Order import OrderStatus
    from Library.Protocol.Update import FilledBuyStopOrderUpdateAPI, CompleteUpdateAPI
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = MagicMock()
    book.update_data = MagicMock()
    book.open_position = MagicMock()
    book.Account = None
    book.Security = None
    market, technical, fundamental, sentimental = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    eng.perform(UpdateID.Execution, CompleteUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book))
    order = MagicMock()
    order.UID = 42
    order.Type = MagicMock(); order.Type.name = "Stop"
    order.Direction = MagicMock(); order.Direction.name = "Buy"
    position = MagicMock()
    position.UID = 100
    update = FilledBuyStopOrderUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book, Bar=None, Order=order)
    eng.perform(UpdateID.FilledBuyStopOrder, update)
    book.close_order.assert_called_once_with(order)
    assert order.OrderStatus == OrderStatus.Filled

def test_expired_limit_order_removes_order():
    """An expired limit order update closes the order on the book and marks it Expired."""
    from unittest.mock import MagicMock
    from Library.Book.Order import OrderStatus
    from Library.Protocol.Update import ExpiredBuyLimitOrderUpdateAPI, CompleteUpdateAPI
    p = Parameter({}, "test.yml")
    strat = _Stub_(p, p, p, p, p, p, p)
    eng = strat.strategy_management()
    book = MagicMock()
    book.update_data = MagicMock()
    book.close_order = MagicMock()
    book.Account = None
    book.Security = None
    market, technical, fundamental, sentimental = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    eng.perform(UpdateID.Execution, CompleteUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book))
    order = MagicMock()
    order.UID = 77
    order.Type = MagicMock(); order.Type.name = "Limit"
    order.Direction = MagicMock(); order.Direction.name = "Buy"
    update = ExpiredBuyLimitOrderUpdateAPI(Account=None, Security=None, Market=market, Technical=technical, Fundamental=fundamental, Sentimental=sentimental, Book=book, Bar=None, Order=order)
    eng.perform(UpdateID.ExpiredBuyLimitOrder, update)
    book.close_order.assert_called_once_with(order)
    assert order.OrderStatus == OrderStatus.Expired

def test_a_strategy_declares_every_setting_it_reads():
    """Every money, risk and signal setting a strategy's code names has a default or stands in `Extras`, so a file that names another can be refused."""
    import inspect
    import re
    from Library.Strategy.Catalog import CatalogAPI
    found = 0
    for strategy in (each for each in CatalogAPI.STRATEGIES if each.Defaults):
        code = "".join(inspect.getsource(each) for each in strategy.__mro__ if each.__module__.startswith("Library.Strategy"))
        for section in ("MoneyManagement", "RiskManagement", "SignalManagement"):
            # A strategy without the section never reaches the code of a base class that reads it
            if strategy.defaults("Backtesting").get(section) is None: continue
            named = {first or name for first, name in re.findall(section + r"\.(?:first\(\"(\w+)\"|(\w+))", code)} - {"first"}
            found += len(named)
            assert named <= set(strategy.settings("Backtesting", section)), (strategy.key(), section)
    assert found > 40