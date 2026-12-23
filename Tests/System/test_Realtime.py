"""Tests for `RealtimeAPI`: its state machine and warmup, decoding of wire updates (ticks, bars, orders, positions, accounts and securities), action encoding, mandates and the contract and manifest records."""
from unittest.mock import MagicMock

import pytest

from Library.Utility.Parameter import Parameter
from Library.Book.Account import AccountAPI
from Library.Book.Order import OrderAPI
from Library.Book.Position import PositionAPI
from Library.Book.Trade import TradeAPI
from Library.Protocol.Action import ActionID
from Library.Protocol.Binary import BinaryAPI
from Library.Strategy.Strategy import StrategyAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Typing import MISSING

class _Stub_(StrategyAPI):
    """Strategy without risk or signal management."""

    def risk_management(self) -> None:
        """Declare no risk management.

        Returns:
            `None`.
        """
        return None

    def signal_management(self) -> None:
        """Declare no signal management.

        Returns:
            `None`.
        """
        return None

def _make_system_(system: SystemType = SystemType.Live, database: str = "Quant", **kwargs) -> RealtimeAPI:
    """Build a realtime system over a mocked security, transport and database.

    Args:
        system: System type.
        database: Database name.
        **kwargs: Further arguments of the system.

    Returns:
        The system.
    """
    p = Parameter({}, "test.yml")
    system = RealtimeAPI(
        system=system,
        strategy=_Stub_,
        security=MagicMock(),
        timeframe=TimeframeAPI(UID="H1"),
        parameters=p,
        iid="12345",
        database=database,
        **kwargs
    )
    system._transport_ = MagicMock()
    system._db_ = MagicMock()
    return system

def _complete_(moment: int = 1_706_745_600_000, *held: tuple) -> bytes:
    """Build the update that ends a batch.

    Args:
        moment: The platform's time in epoch milliseconds.
        *held: For each mandate that holds a position, its index, its open result, and the ask and bid of its product.

    Returns:
        The packed bytes.
    """
    from Library.Protocol.Update import UpdateID
    records = b"".join(RealtimeAPI._binary_held_.pack(index, result, moment, ask, bid, 1.0, 1.0, 0.9, 0.9, 1.0) for index, result, ask, bid in held)
    return bytes([UpdateID.Complete.value, 0]) + BinaryAPI.INT64.pack(moment) + records

@pytest.fixture
def realtime_system():
    """A live realtime system over mocked transport and database."""
    return _make_system_()

def test_receive_update_id_reads_one_record(realtime_system):
    """`receive_update_id` reads one record, keeps it as the last update and returns its identity."""
    from Library.Protocol.Update import UpdateID
    record = bytes([UpdateID.Tick.value, 1, 2, 3])
    realtime_system._receive_ = MagicMock(side_effect=[record, _complete_()])
    assert realtime_system.receive_update_id() == UpdateID.Tick
    assert realtime_system._last_update_data_ == record
    assert realtime_system.receive_update_id() == UpdateID.Complete
    assert realtime_system._receive_.call_count == 2

def test_realtime_system_initialization(realtime_system):
    """The system keeps the instance identifier it is given."""
    assert realtime_system._iid_ == "12345"

def test_realtime_system_management_initial_state(realtime_system):
    """The system machine starts in `Initialization`."""
    engine = realtime_system.system_management()
    assert engine.At.Name == "Initialization"

def test_realtime_system_management_has_three_states(realtime_system):
    """The system machine has the states `Initialization`, `Execution` and `Termination`."""
    engine = realtime_system.system_management()
    names = {s for s in engine._states_}
    assert names == {"Initialization", "Execution", "Termination"}

def test_direct_attribute_state(realtime_system):
    """Before a run starts, the account, book and analyses are unset and the security is the one given."""
    assert realtime_system.account is None
    assert realtime_system.security is realtime_system._security_
    assert realtime_system.market is None
    assert realtime_system.technical is None
    assert realtime_system.fundamental is None
    assert realtime_system.sentimental is None
    assert realtime_system.book is None

def test_a_cbot_run_keeps_no_write_buffer(realtime_system):
    """A cBot run holds no book, universe or session to write to."""
    assert not hasattr(realtime_system, "_book_") and not hasattr(realtime_system, "_universe_") and not hasattr(realtime_system, "_session_")

def test_market_updates_are_never_stored(realtime_system):
    """Tick and bar updates are returned as received and never stored."""
    tick, bar = MagicMock(), MagicMock()
    realtime_system.receive_update_tick = MagicMock(return_value=tick)
    realtime_system.receive_update_bar = MagicMock(return_value=bar)
    realtime_system.mandates = [MagicMock()]
    assert realtime_system._receive_update_tick_() is tick is realtime_system.mandates[0].Tick and realtime_system._receive_update_bar_() is bar
    assert not hasattr(realtime_system, "_market_")

def test_book_updates_pass_through_without_being_stored(realtime_system):
    """Order, position, trade, account and security updates are returned without being saved."""
    order, position, trade, account, security = MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock()
    realtime_system.receive_update_order = MagicMock(return_value=order)
    realtime_system.receive_update_position = MagicMock(return_value=position)
    realtime_system.receive_update_trade = MagicMock(return_value=trade)
    realtime_system.receive_update_account = MagicMock(return_value=account)
    realtime_system.receive_update_security = MagicMock(return_value=security)
    assert realtime_system._receive_update_order_() is order and realtime_system._receive_update_position_() is position and realtime_system._receive_update_trade_() is trade
    assert realtime_system._receive_update_account_() is account and realtime_system._receive_update_security_() is security
    account.save.assert_not_called()
    security.save.assert_not_called()

def test_warmup_leaves_buffering_to_the_bar_receiver(realtime_system):
    """The warmup transition reads the bar the receiver already buffered."""
    realtime_system._db_ = None
    realtime_system._indicator_window_ = lambda: 999
    bar = MagicMock()
    update = MagicMock(); update.Bar = bar
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "warmup")
    transition.perform(update)
    assert realtime_system._warmups_[0].Bars == [bar]

@pytest.mark.parametrize("saved, limit", [(None, 5), ({"Mandates": []}, 5), ({"Mandates": [{"Mandate": "Fade"}]}, 24)], ids=["first start", "joined", "restart"])
def test_a_restart_gives_the_portfolio_the_bars_it_reads(realtime_system, monkeypatch, saved, limit):
    """A portfolio that measures the mandates' bars finds as many as it reads after a restart; on a mandate's first start it waits for them, as in a backtest."""
    from datetime import datetime
    from Library.Database.Dataframe import pl
    from Library.Market.Market import MarketAPI
    pulls = []
    monkeypatch.setattr(MarketAPI, "pull_bars", staticmethod(lambda *args, **kwargs: (pulls.append(kwargs), pl.DataFrame({"Timestamp": [datetime(2024, 1, 1)]}))[1]))
    realtime_system._indicator_window_, realtime_system._behind_ = lambda *args: 2, lambda *args: 3
    realtime_system._security_.UID, realtime_system._saved_, realtime_system.portfolio, realtime_system._names_ = 1, saved, MagicMock(Window=21), ("Fade",)
    bar = MagicMock()
    bar.Timestamp.DateTime = datetime(2024, 1, 2)
    initialization = realtime_system.system_management().state(name="Initialization")
    warmup = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "warmup")
    warmup.perform(MagicMock(Bar=bar))
    assert [pull["limit"] for pull in pulls] == [limit]

def test_warmup_reuses_the_database_frame_at_execution(realtime_system, monkeypatch):
    """The history pulled at warmup is reused at execution and spliced with the buffered bars, with one database pull in all.

    Args:
        realtime_system: System under test.
        monkeypatch: Pytest fixture that stubs the bar pull.
    """
    from datetime import datetime, timedelta
    from Library.Database.Dataframe import pl
    from Library.Market.Market import MarketAPI
    stamps = [datetime(2024, 1, 1) + timedelta(hours=hour) for hour in range(3)]
    pulls = []
    monkeypatch.setattr(MarketAPI, "pull_bars", staticmethod(lambda *args, **kwargs: (pulls.append(kwargs), pl.DataFrame({"Timestamp": stamps[:2]}))[1]))
    realtime_system._indicator_window_ = lambda: 2
    realtime_system._security_.UID = 1
    bar = MagicMock()
    bar.Timestamp.DateTime = stamps[2]
    bar.dict.return_value = {"Timestamp": stamps[2]}
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    warmup = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "warmup")
    execute = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "execute")
    warmup.perform(MagicMock(Bar=bar))
    update = MagicMock()
    update.Market.Name = "Default"
    realtime_system.markets, realtime_system.indicators = {"Default": update.Market}, {"Default": MagicMock()}
    realtime_system._timeframes_ = {"Default": realtime_system._timeframe_}
    execute.perform(update)
    assert len(pulls) == 1
    assert update.Market.init_data.call_args.args[0]["Timestamp"].to_list() == stamps

def test_warmup_emits_execution_when_window_reached(realtime_system):
    """Warmup marks the mandate ready and emits `Execution` once the indicator window is reached."""
    realtime_system._db_ = None
    realtime_system._indicator_window_ = lambda: 1
    bar = MagicMock()
    update = MagicMock(); update.Bar = bar
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "warmup")
    actions = transition.perform(update)
    assert realtime_system._warmups_[0].Ready is True
    assert actions[0].ActionID == ActionID.Execution

def test_init_market_clears_sync_buffer(realtime_system):
    """Entering execution clears the warmup bar buffer."""
    bar = MagicMock()
    bar.Timestamp.DateTime = "ts"
    bar.dict.return_value = {}
    realtime_system._warmups_[0].Bars.append(bar)
    update = MagicMock()
    update.Book.Account = MagicMock()
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(route for routes in initialization._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "execute")
    transition.perform(update)
    assert realtime_system._warmups_[0].Bars == []

def test_send_serializes_to_transport(realtime_system):
    """An action is serialized to bytes, led by its identity and mandate, and sent through the transport."""
    from Library.Protocol.Action import CompleteActionAPI
    realtime_system.send_action(CompleteActionAPI())
    realtime_system._transport_.send.assert_called_once()
    sent_payload = realtime_system._transport_.send.call_args[0][0]
    assert isinstance(sent_payload, bytes)
    assert sent_payload[:2] == bytes((ActionID.Complete.value, 0))

def test_receive_update_denied_returns_action_id_and_reason(realtime_system):
    """A denied update decodes to the denied action's identity and the reason."""
    denied_codec = BinaryAPI('B', 'B', 'B', 's')
    realtime_system._last_update_data_ = denied_codec.pack(77, 0, ActionID.OpenBuyPosition.value, "no margin")
    action_id, reason = realtime_system.receive_update_denied()
    assert action_id == ActionID.OpenBuyPosition
    assert reason == "no margin"

def test_receive_update_exception_returns_reason(realtime_system):
    """An exception update decodes to its reason."""
    exception_codec = BinaryAPI('B', 'B', 's')
    realtime_system._last_update_data_ = exception_codec.pack(78, 0, "disconnect")
    assert realtime_system.receive_update_exception() == "disconnect"

def _security_payload_(extra_day: int = 3, trading_mode: int = 0, leverage: str = "1000000:500|5000000:200") -> bytes:
    """Build a security update as the connector sends it.

    Args:
        extra_day: Triple swap weekday, or -1 for none.
        trading_mode: cTrader trading mode code.
        leverage: Leverage tiers.

    Returns:
        The packed update.
    """
    return b'\x00\x00' + RealtimeAPI._binary_security_.pack(1, "EUR", "USD", "Euro vs US Dollar", 5, 0.00001, 0.0001, 100000, 1000.0, 10000000.0, 1000.0, 1, 30.0, 0, -1.5, -1.2, extra_day, trading_mode, leverage)

def _stored_security_():
    """Build a stored EURUSD security with an empty contract.

    Returns:
        The security.
    """
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    return SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(UID=1))

def test_receive_update_security_updates_and_returns_security(realtime_system):
    """A security update fills the stored security's ticker and contract and returns it."""
    from Library.Universe.Contract import CommissionMode, SwapMode, TradingMode
    from Library.Utility.Datetime import Weekday
    realtime_system._security_ = _stored_security_()
    realtime_system._last_update_data_ = _security_payload_()
    sec = realtime_system.receive_update_security()
    assert sec is realtime_system._security_ and sec.Symbol == 1
    assert (sec.Ticker.BaseAsset, sec.Ticker.QuoteAsset, sec.Ticker.Description) == ("EUR", "USD", "Euro vs US Dollar")
    assert (sec.Contract.Digits, sec.Contract.PointSize, sec.Contract.PipSize, sec.Contract.LotSize) == (5, 0.00001, 0.0001, 100000)
    assert (sec.Contract.VolumeMin, sec.Contract.VolumeMax, sec.Contract.VolumeStep) == (1000.0, 10000000.0, 1000.0)
    assert (sec.Contract.CommissionMode, sec.Contract.Commission) == (CommissionMode.BaseAssetPerOneLot, 30.0)
    assert (sec.Contract.SwapMode, sec.Contract.SwapLong, sec.Contract.SwapShort, sec.Contract.SwapExtraDay) == (SwapMode.Pips, -1.5, -1.2, Weekday.Wednesday)
    assert sec.Contract.TradingMode == TradingMode.Enabled and sec.Contract.UpdatedBy == "Connector"
    assert sec.Contract.Leverage == "1000000:500|5000000:200" and sec.Contract.tiers() == [(1000000.0, 500.0), (5000000.0, 200.0)]

def test_a_security_update_reads_ctraders_own_trading_modes_and_a_missing_triple_swap_day(realtime_system):
    """A security update maps cTrader's trading modes and reads a missing triple-swap day as `None`."""
    from Library.Universe.Contract import TradingMode
    expected = {0: TradingMode.Enabled, 1: TradingMode.CloseOnlyMode, 2: TradingMode.DisabledWithPendingsExecution, 3: TradingMode.DisabledWithoutPendingsExecution}
    for mode, trading in expected.items():
        realtime_system._security_ = _stored_security_()
        realtime_system._last_update_data_ = _security_payload_(extra_day=-1, trading_mode=mode)
        contract = realtime_system.receive_update_security().Contract
        assert contract.TradingMode == trading and contract.SwapExtraDay is None

def test_a_security_without_stored_terms_takes_the_ones_the_connector_sends(realtime_system):
    """A security without a stored contract takes the one the connector sends."""
    security = _stored_security_()
    security._contract_ = None
    realtime_system._security_ = security
    realtime_system._last_update_data_ = _security_payload_()
    contract = realtime_system.receive_update_security().Contract
    assert contract is not None and contract.Digits == 5 and contract._owner_ is security

def test_a_stop_limit_order_takes_its_limit_from_the_trigger_and_the_range_and_a_limit_order_from_its_price(realtime_system):
    """A stop-limit order's limit is its stop price offset by the limit range, and a limit order's limit is its own price."""
    from Library.Book.Order import OrderType
    from Library.Market.Price import Direction
    realtime_system._security_ = _stored_security_()
    realtime_system._last_update_data_ = _security_payload_()
    realtime_system.security = realtime_system.receive_update_security()
    pack = lambda kind, side, target, limit_range: RealtimeAPI._binary_order_.pack(9, kind, side, 10000.0, target, 1.0700, 1.0800, limit_range, 0, "lb")
    realtime_system._last_update_data_ = pack(2, 0, 1.07753, 5.0)
    order = realtime_system.receive_update_order(offset=0)
    assert (order.OrderType, order.Direction, order.StopPrice.Price, order.LimitPrice.Price) == (OrderType.StopLimit, Direction.Buy, 1.07753, 1.07803)
    realtime_system._last_update_data_ = pack(2, 1, 1.0675, 5.0)
    assert realtime_system.receive_update_order(offset=0).LimitPrice.Price == 1.067
    realtime_system._last_update_data_ = pack(0, 0, 1.06953, None)
    order = realtime_system.receive_update_order(offset=0)
    assert (order.OrderType, order.LimitPrice.Price, order.StopPrice) == (OrderType.Limit, 1.06953, None)

def test_a_position_update_carries_the_accounts_used_margin_and_its_trade_follows(realtime_system):
    """A position update sets the position's margin and the account's used margin, and the trade record after it is decoded together."""
    from Library.Book.Account import AccountAPI
    realtime_system._security_ = _stored_security_()
    realtime_system._last_update_data_ = _security_payload_()
    realtime_system.security = realtime_system.receive_update_security()
    realtime_system.account, realtime_system._db_ = AccountAPI(MarginUsed=0.0, db=None), None
    position = RealtimeAPI._binary_position_.pack(7, 0, 0, 1673222400000, 1.07, 10000.0, 0.1, 5.0, -0.3, 0.0, 4.7, 100.0, 250.5, 1.06, 1.08, "lb")
    trade = RealtimeAPI._binary_trade_.pack(9, 7, 0, 0, 1673222400000, 1673226000000, 1.07, 1.075, 10000.0, 0.1, 50.0, -0.6, 0.0, 49.4, "lb")
    realtime_system._last_update_data_ = position + trade
    held, closed = realtime_system.receive_update_position_trade(offset=0)
    assert (held.UsedMargin, realtime_system.account.MarginUsed, held.StopLossPrice.Price, held.Label) == (100.0, 250.5, 1.06, "lb")
    assert (closed.UID, closed.Position.UID, closed.ExitPrice.Price, closed.Label) == (9, 7, 1.075, "lb")

def test_exit_closes_the_stack():
    """Leaving the system closes its stack and marks it disconnected."""
    system = _make_system_()
    calls = []
    system._connected_ = True
    system._stack_ = MagicMock()
    system._stack_.__exit__ = MagicMock(side_effect=lambda *a, **k: calls.append("stack_exit"))
    system.__exit__(None, None, None)
    assert calls == ["stack_exit"] and system._connected_ is False

def test_a_wire_contract_is_recorded_with_its_own_provenance(tmp_path):
    """A contract received from the wire is written to the run's input with the connector as its source.

    Args:
        tmp_path: Run folder.
    """
    from datetime import datetime
    from types import SimpleNamespace
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    from Library.Utility.IO import read_yaml
    system = _make_system_(run=str(tmp_path))
    stored = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-2.445, SwapShort=-0.105, UpdatedAt=datetime(2026, 9, 10, 18, 30), UpdatedBy="Autosave")).Contract
    system._security_ = SimpleNamespace(Ticker=None, Contract=stored)
    system._binary_security_ = SimpleNamespace(unpack=lambda data, offset: (1, "EUR", "USD", "Euro vs US Dollar", 5, 0.00001, 0.0001, 100000, 1000.0, 10000000.0, 1000.0, 0, 45.0, 0, -9.0, -1.0, 3, 0, "1000000:500"))
    system._last_update_data_ = b""
    system.receive_update_security()
    written = read_yaml(tmp_path / "Input" / "Contract.yml", safe=False)
    assert (written["SwapLong"], written["SwapShort"], written["Leverage"], written["UpdatedBy"]) == (-9.0, -1.0, "1000000:500", "Connector")
    assert written["UpdatedAt"] > datetime(2026, 9, 10, 18, 30)

def test_a_wire_bar_carries_both_sides_and_the_mid_of_each_extreme(realtime_system):
    """A wire bar carries the ask and bid sides and the mid of each extreme point."""
    import struct
    from Library.Protocol.Update import UpdateID
    realtime_system._security_ = None
    realtime_system._timeframe_ = None
    ticks = [(1706745600000 + index, 1.1 + index / 1000, 1.0 + index / 1000, 1.0, 1.0, 1.0, 1.0, 1.0) for index in range(9)]
    payload = struct.pack("<BBq", UpdateID.BarClosed.value, 0, 1706745600000) + b"".join(realtime_system._binary_tick_.pack(*tick) for tick in ticks) + struct.pack("<d", 42.0)
    assert len(payload) == realtime_system._bar_payload_ == 594
    realtime_system._last_update_data_ = payload
    bar = realtime_system.receive_update_bar()
    assert (bar.HighPoint.Ask.Price, bar.HighPoint.Bid.Price, bar.LowPoint.Ask.Price, bar.LowPoint.Bid.Price) == (ticks[2][1], ticks[3][2], ticks[5][1], ticks[6][2])
    assert (bar.HighPoint.Mid.Price, bar.LowPoint.Mid.Price) == ((ticks[4][1] + ticks[4][2]) / 2, (ticks[7][1] + ticks[7][2]) / 2)
    assert bar.ClosePoint.AskTick is bar.ClosePoint.BidTick is bar.ClosePoint.MidTick and bar.ClosePoint.Bid.Price == ticks[8][2] and bar.Volume == 42.0
    assert bar.OpenPoint.MidTick is bar.OpenPoint.AskTick and bar.GapPoint.MidTick is bar.GapPoint.BidTick

def test_the_market_prices_at_the_side_its_strategy_declares():
    """The market prices at the bid by default and at the mid when the strategy declares it."""
    from Library.Market.Price import PriceMode
    system = _make_system_()
    system._assemble_()
    assert system.market.ClosePoints.Price is system.market.ClosePoints.Bid
    system._mandate_strategies_ = (type("_Mid_", (_Stub_,), {"Pricing": PriceMode.Mid}),)
    system._assemble_()
    assert system.market.ClosePoints.Price is system.market.ClosePoints.Mid and system.market.Ticks.Price is system.market.Ticks.Mid

def test_a_wire_bar_names_its_market_and_carries_that_markets_timeframe(realtime_system):
    """A wire bar names its market by index and carries that market's timeframe."""
    import struct
    from Library.Protocol.Update import UpdateID
    from Library.Strategy.Markets import MarketsAPI
    realtime_system._markets_ = MarketsAPI.declare({"Minute": "M1", "Signal": "H1", "Daily": "D1"}, "M1")
    realtime_system._timeframes_ = {market.Name: TimeframeAPI(UID=market.Timeframes[0]) for market in realtime_system._markets_}
    ticks = [(1706745600000 + index, 1.1 + index / 1000, 1.0 + index / 1000, 1.0, 1.0, 1.0, 1.0, 1.0) for index in range(9)]
    realtime_system._last_update_data_ = struct.pack("<BBBq", UpdateID.BarClosed.value, 0, 2, 1706745600000) + b"".join(realtime_system._binary_tick_.pack(*tick) for tick in ticks) + struct.pack("<d", 42.0)
    name, bar = realtime_system._receive_update_market_bar_()
    assert name == "Daily" and bar.Timeframe.UID == "D1" and bar.ClosePoint.Bid.Price == ticks[8][2] and bar.Volume == 42.0

def test_the_handshake_names_each_mandate_with_its_product_and_its_markets(monkeypatch):
    """The handshake has a line for each mandate, under the platform's spelling of its product, and subscribes each to its own streams."""
    from Library.Protocol.Action import Stream
    markets = {"MarketManagement": {"Signal": "M1", "Hour": "H1", "Daily": "D1"}}
    system = _mandates_system_(markets, ("EURUSD", "US500"), symbols=["EURUSD", "US 500"])
    monkeypatch.setattr(type(system.mandates[1].Strategy), "Subscription", property(lambda strategy: Stream.BarClosed if strategy is system.mandates[1].Strategy else Stream.All), raising=False)
    init = next(route for routes in system.system_management().state(name="Initialization")._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "init")
    actions = init.perform(MagicMock(ProcessID=1))
    assert actions[0].Mandates == "|EURUSD|EURUSD M1|EURUSD H1|EURUSD D1\n|US 500|US 500 M1|US 500 H1|US 500 D1"
    assert [(action.ActionID, action.Streams, action.Mandate) for action in actions[1:]] == [(ActionID.Subscribe, int(Stream.All), "EURUSD"), (ActionID.Subscribe, int(Stream.BarClosed), "US500"),
                                                                                             (ActionID.Unsubscribe, int(Stream.All & ~Stream.BarClosed), "US500")]
    system._names_, system.mandates[0].Name = ("Fade", "US500"), "Fade"
    assert system._roster_().split("\n")[0].startswith("Fade|EURUSD|EURUSD M1")
    alone = _mandates_system_(markets, ("EURUSD",))
    assert alone._roster_().startswith("|EURUSD|EURUSD M1")
    alone.mandates[0].Name = "Fade EURUSD"
    assert alone._roster_().startswith("Fade EURUSD|EURUSD|EURUSD M1")

def test_a_batch_ends_with_the_platforms_time_and_what_each_mandate_is_worth():
    """The limits follow the platform's clock and its open results: the account's is its balance and all of them, a mandate's own its balance and its own."""
    from datetime import datetime
    system = _mandates_system_()
    system.account = MagicMock(Balance=10000.0)
    system._receive_ = MagicMock(side_effect=[_complete_(1_706_745_600_000, (0, -12.5, 1.1001, 1.1), (1, 30.0, 1.2502, 1.25)), _complete_(1_706_745_601_000, (1, 25.0, 1.2502, 1.25))])
    system.mandates[0].Book._initial_balance_ = system.mandates[1].Book._initial_balance_ = 5000.0
    system.receive_update_id()
    assert system._now_() == datetime(2024, 2, 1) and system._worth_() == 10017.5
    assert (system._worth_(system.mandates[0]), system._worth_(system.mandates[1])) == (4987.5, 5030.0)
    assert (system._quotes_[1].Ask.Price, system._quotes_[1].Bid.Price) == (1.2502, 1.25)
    system.receive_update_id()
    assert system._now_() == datetime(2024, 2, 1, 0, 0, 1) and system._worth_() == 10025.0 and system._worth_(system.mandates[0]) == 5000.0

def test_a_live_book_is_charged_the_swap_of_each_roll_as_it_passes():
    """The platform sends a position again only when it changes, so the book charges each roll itself, by the contract's terms, once, and to what was held then; a platform position replaces it."""
    from datetime import datetime, timezone
    from Library.Universe.Contract import ContractAPI, SwapMode
    from Library.Utility.Datetime import Weekday
    system = _mandates_system_()
    system.account = AccountAPI(Balance=10000.0, Asset="EUR", AssetDigits=2)
    system.mandates[0].Security.Contract = ContractAPI(UID=1, PointSize=0.00001, PipSize=0.0001, LotSize=100000, SwapLong=-1.0, SwapShort=0.5, SwapMode=SwapMode.Pips, SwapPeriod=24, SwapTime=1290, SwapSkip=0, SwapExtraDay=Weekday.Wednesday)
    stamp = lambda day, hour: int(datetime(2024, 1, day, hour, tzinfo=timezone.utc).timestamp() * 1000)
    held = lambda uid, day, hour, direction: PositionAPI(UID=uid, Type="Normal", Direction=direction, Volume=100_000.0, EntryPrice=1.1, EntryTimestamp=datetime(2024, 1, day, hour), GrossPnL=0.0, CommissionPnL=-3.0, SwapPnL=0.0, NetPnL=-3.0, Security=system.mandates[0].Security)
    book, moments = system.mandates[0].Book, [(8, 20), (8, 21), (8, 22), (9, 10), (9, 22), (10, 22)]
    book.Account = system.account
    system._receive_ = MagicMock(side_effect=[_complete_(stamp(*moment), (0, 0.0, 1.1001, 1.1)) for moment in moments])
    charged = []
    system.receive_update_id()
    book.open_position(None, held(1, 8, 15, "Buy"))
    for day, _ in moments[1:]:
        system.receive_update_id()
        charged.append([round(position.SwapPnL.PnL, 2) for position in (*book.BuyPositions, *book.SellPositions)])
        if day == 9 and len(book.SellPositions) == 0: book.open_position(None, held(2, 9, 11, "Sell"))
    # A pip on a hundred thousand is worth ten dollars, nine euros at the rate of these quotes; Wednesday the 10th counts three days
    assert charged == [[0.0], [-9.0], [-9.0], [-18.0, 4.5], [-45.0, 18.0]]
    assert book.position(1).NetPnL.PnL == pytest.approx(-48.0) and system.mandates[1].Book.Equity is not None

def test_a_refused_run_reads_the_handshake_and_answers_shutdown(realtime_system):
    """A refused run reads the handshake, arms the watchdog and answers shutdown, and tolerates a transport timeout."""
    from Library.Protocol.Update import UpdateID
    realtime_system._transport_.receive.side_effect = [bytes([UpdateID.Init.value, 0]) + RealtimeAPI._binary_init_.pack(4242), bytes([UpdateID.Account.value, 0]), bytes([UpdateID.Complete.value, 0])]
    realtime_system._refuse_()
    realtime_system._transport_.watchdog.assert_called_once_with(4242)
    assert realtime_system._transport_.send.call_args.args[0][:2] == bytes((ActionID.Shutdown.value, 0))
    realtime_system._transport_.receive.side_effect = TimeoutError("Transport Wait: Failed")
    realtime_system._refuse_()

def test_the_spread_cost_follows_each_fill_like_the_broker_mirror(realtime_system):
    """The spread cost of a position follows each fill, as the broker mirror computes it."""
    from Library.Protocol.Binary import BinaryAPI
    from Library.Protocol.Update import UpdateID
    def prefix(update_id, ask, bid, rate):
        """Build the head of a bar-style update that holds nine identical ticks.

        Args:
            update_id: Update identity.
            ask: Ask price of every tick.
            bid: Bid price of every tick.
            rate: Quote conversion of every tick.

        Returns:
            The packed bytes.
        """
        ticks = b"".join(RealtimeAPI._binary_tick_.pack(0, ask, bid, 1.0, 1.0, rate, rate, 1.0) for _ in range(9))
        return bytes([update_id.value, 0]) + BinaryAPI.INT64.pack(0) + ticks + BinaryAPI.FLOAT64.pack(0.0)
    held = MagicMock(Volume=10000.0, SpreadPnL=MagicMock(PnL=-1.0), UsedMargin=355.55)
    realtime_system.book = MagicMock(position=lambda uid: held if uid == 7 else None)
    realtime_system._last_update_data_ = prefix(UpdateID.OpenedBuyPosition, 1.10002, 1.10000, 0.9)
    assert realtime_system._position_spread_(8, 10000.0) == pytest.approx(-0.00002 * 10000.0 * 0.9)
    realtime_system._last_update_data_ = prefix(UpdateID.IncreasedBuyPositionVolume, 1.10003, 1.10000, 0.9)
    assert realtime_system._position_spread_(7, 15000.0) == pytest.approx(-1.0 - 0.00003 * 5000.0 * 0.9)
    realtime_system._last_update_data_ = prefix(UpdateID.DecreasedBuyPositionVolume, 1.10003, 1.10000, 0.9)
    assert (realtime_system._position_spread_(7, 4000.0), realtime_system._trade_spread_(7, 6000.0)) == pytest.approx((-0.4, -0.6))
    assert realtime_system._position_spread_(9, 4000.0) is None and realtime_system._trade_spread_(9, 4000.0) is None
    realtime_system.account = MagicMock(AssetDigits=2)
    assert realtime_system._trade_margin_(7, 6000.0) == 213.33 and realtime_system._trade_margin_(9, 4000.0) is None

def test_a_context_warmup_keeps_one_bar_per_label_and_prefers_the_wire():
    """Splicing the database history with the wire bars keeps one bar per label and prefers the wire's."""
    from datetime import datetime
    from Library.Database.Dataframe import pl
    hours = [datetime(2026, 10, 7, hour) for hour in (19, 20, 21)]
    frame = pl.DataFrame({"Timestamp": hours[:2], "Volume": [1.0, 2.0]})
    stream = pl.DataFrame({"Timestamp": hours[1:], "Volume": [20.0, 30.0]})
    spliced = RealtimeAPI._splice_(frame, stream)
    assert (spliced["Timestamp"].to_list(), spliced["Volume"].to_list()) == (hours, [1.0, 20.0, 30.0])
    assert RealtimeAPI._splice_(frame, None) is frame and RealtimeAPI._splice_(frame.clear(), stream) is stream

def test_an_account_update_records_its_currency_type_digits_and_margin_terms_in_the_manifest(realtime_system, tmp_path):
    """An account update records the currency, account type, digits, leverage, stop-out and margin mode in the run manifest.

    Args:
        realtime_system: System under test.
        tmp_path: Run folder.
    """
    import json
    from Library.Book.Account import AccountType
    realtime_system._run_ = tmp_path
    realtime_system._parameters_ = Parameter({"PortfolioManagement": {"PositionMode": ["Native"]}}, "test.yml")
    (tmp_path / "Run.json").write_text(json.dumps({"System": "Live"}), encoding="utf-8")
    realtime_system._last_update_data_ = b'\x00\x00' + RealtimeAPI._binary_account_.pack("1", "Demo", 1, "EUR", 2, 10000.0, 10000.0, 0.0, 100.0, 0.0, 10000.0, 0.0, 50.0, 1)
    account = realtime_system.receive_update_account()
    assert account.AccountType is AccountType.Netted and account.Asset == "EUR" and account.AssetDigits == 2
    assert json.loads((tmp_path / "Run.json").read_text(encoding="utf-8")) == {"System": "Live", "Currency": "EUR", "AccountType": "Netted", "AssetDigits": 2, "Leverage": 100.0, "StopOut": 50.0, "MarginMode": "Max"}

def test_an_account_the_strategy_cannot_trade_on_is_refused_before_any_action(realtime_system):
    """An account the strategy's position mode cannot trade on is refused with `ValueError` before any action."""
    realtime_system._refuse_ = MagicMock()
    realtime_system._last_update_data_ = b'\x00\x00' + RealtimeAPI._binary_account_.pack("1", "Demo", 1, "EUR", 2, 10000.0, 10000.0, 0.0, 100.0, 0.0, 10000.0, 0.0, 50.0, 1)
    with pytest.raises(ValueError, match="Position Mode Hedging: Refused · Needs a Hedged account · Got Netted"): realtime_system.receive_update_account()
    realtime_system._refuse_.assert_called_once()

def test_a_currency_without_decimals_records_zero_digits(realtime_system, tmp_path):
    """A currency without decimals records zero digits.

    Args:
        realtime_system: System under test.
        tmp_path: Run folder.
    """
    import json
    realtime_system._run_ = tmp_path
    (tmp_path / "Run.json").write_text(json.dumps({"System": "Live"}), encoding="utf-8")
    realtime_system._last_update_data_ = b'\x00\x00' + RealtimeAPI._binary_account_.pack("1", "Demo", 0, "JPY", 0, 1500000.0, 1500000.0, 0.0, 100.0, 0.0, 1500000.0, 0.0, 50.0, 1)
    assert realtime_system.receive_update_account().AssetDigits == 0
    assert json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))["AssetDigits"] == 0

def _mandates_system_(sections: dict = MISSING, tickers: tuple = ("EURUSD", "GBPUSD"), **kwargs) -> RealtimeAPI:
    """Build a realtime system of several mandates.

    Args:
        sections: The parameters they share; none when missing.
        tickers: The products.
        **kwargs: Other arguments of the system.

    Returns:
        The assembled system.
    """
    securities = [_stored_security_() for _ in tickers]
    for security, ticker in zip(securities, tickers): security.Ticker.UID = ticker
    timeframe = TimeframeAPI(UID=sections["MarketManagement"]["Signal"] if sections else "H1")
    system = RealtimeAPI(system=SystemType.Live, strategy=_Stub_, security=securities, timeframe=timeframe, parameters=Parameter(sections or {}, "test.yml"), iid="12345", database="Quant", **kwargs)
    system._transport_, system._db_ = MagicMock(), None
    system._assemble_()
    return system

def test_a_record_names_its_mandate_in_the_byte_after_its_identity():
    """A record names its mandate in the byte after its identity."""
    from Library.Protocol.Update import UpdateID
    system = _mandates_system_()
    system._last_update_data_ = bytes([UpdateID.Tick.value, 1])
    assert system._receive_update_mandate_() == 1 and [mandate.Ticker for mandate in system.mandates] == ["EURUSD", "GBPUSD"]

def test_an_action_carries_the_mandate_of_its_security():
    """A sent action carries the mandate of its security, and mandate 0 without one."""
    from Library.Protocol.Action import CloseBuyPositionActionAPI
    system = _mandates_system_()
    system.send_action(CloseBuyPositionActionAPI(PositionID=5, Security="GBPUSD"))
    assert system._transport_.send.call_args.args[0][:2] == bytes((ActionID.CloseBuyPosition.value, 1))
    system.send_action(CloseBuyPositionActionAPI(PositionID=5))
    assert system._transport_.send.call_args.args[0][:2] == bytes((ActionID.CloseBuyPosition.value, 0))

def test_execution_waits_for_every_mandate_to_warm_up():
    """Execution starts only once every mandate has warmed up."""
    system = _mandates_system_()
    system._indicator_window_ = lambda *args: 1
    warmup = next(route for routes in system.system_management().state(name="Initialization")._transitions_ if routes for route in routes if getattr(route.Action, "__name__", "") == "warmup")
    assert not warmup.perform(MagicMock())
    system._enter_(1)
    assert warmup.perform(MagicMock())[0].ActionID == ActionID.Execution
    assert [state.Ready for state in system._warmups_] == [True, True]

def test_a_security_update_fills_its_own_mandates_contract():
    """A security update fills the contract of the mandate it names and leaves the others."""
    system = _mandates_system_()
    system._enter_(1)
    system._last_update_data_ = _security_payload_()
    security = system.receive_update_security()
    assert security is system.mandates[1].Security and security.Contract.Digits == 5 and system.mandates[0].Security.Contract.Digits is None