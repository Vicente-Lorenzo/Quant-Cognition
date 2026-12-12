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

class _Stub_(StrategyAPI):

    def risk_management(self) -> None:
        return None

    def signal_management(self) -> None:
        return None

def _make_system_(system: SystemType = SystemType.Live, database: str = "Quant", **kwargs) -> RealtimeAPI:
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

@pytest.fixture
def realtime_system():
    return _make_system_()

def test_receive_update_id_reads_one_record(realtime_system):
    from Library.Protocol.Update import UpdateID
    record = bytes([UpdateID.Tick.value, 1, 2, 3])
    realtime_system._receive_ = MagicMock(side_effect=[record, bytes([UpdateID.Complete.value])])
    assert realtime_system.receive_update_id() == UpdateID.Tick
    assert realtime_system._last_update_data_ == record
    assert realtime_system.receive_update_id() == UpdateID.Complete
    assert realtime_system._receive_.call_count == 2

def test_realtime_system_initialization(realtime_system):
    assert realtime_system._iid_ == "12345"

def test_realtime_system_management_initial_state(realtime_system):
    engine = realtime_system.system_management()
    assert engine.At.Name == "Initialization"

def test_realtime_system_management_has_three_states(realtime_system):
    engine = realtime_system.system_management()
    names = {s for s in engine._states_}
    assert names == {"Initialization", "Execution", "Termination"}

def test_direct_attribute_state(realtime_system):
    assert realtime_system.account is None
    assert realtime_system.security is realtime_system._security_
    assert realtime_system.market is None
    assert realtime_system.technical is None
    assert realtime_system.fundamental is None
    assert realtime_system.sentimental is None
    assert realtime_system.book is None

def test_a_cbot_run_keeps_no_write_buffer(realtime_system):
    assert not hasattr(realtime_system, "_book_") and not hasattr(realtime_system, "_universe_") and not hasattr(realtime_system, "_session_")

def test_market_updates_are_never_stored(realtime_system):
    tick, bar = MagicMock(), MagicMock()
    realtime_system.receive_update_tick = MagicMock(return_value=tick)
    realtime_system.receive_update_bar = MagicMock(return_value=bar)
    assert realtime_system._receive_update_tick_() is tick and realtime_system._receive_update_bar_() is bar
    assert not hasattr(realtime_system, "_market_")

def test_book_updates_pass_through_without_being_stored(realtime_system):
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
    realtime_system._db_ = None
    realtime_system._indicator_window_ = lambda: 999
    bar = MagicMock()
    update = MagicMock(); update.Bar = bar
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(t for t in initialization._transitions_ if t is not None and getattr(t, "Action", None) and t.Action.__name__ == "warmup")
    transition.perform(update)
    assert realtime_system._warmups_[0].Bars == [bar]

def test_warmup_reuses_the_database_frame_at_execution(realtime_system, monkeypatch):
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
    warmup = next(t for t in initialization._transitions_ if t is not None and getattr(t, "Action", None) and t.Action.__name__ == "warmup")
    execute = next(t for t in initialization._transitions_ if t is not None and getattr(t, "Action", None) and t.Action.__name__ == "execute")
    warmup.perform(MagicMock(Bar=bar))
    update = MagicMock()
    update.Market.Name = "Default"
    realtime_system.markets, realtime_system.indicators = {"Default": update.Market}, {"Default": MagicMock()}
    realtime_system._timeframes_ = {"Default": realtime_system._timeframe_}
    execute.perform(update)
    assert len(pulls) == 1
    assert update.Market.init_data.call_args.args[0]["Timestamp"].to_list() == stamps

def test_warmup_emits_execution_when_window_reached(realtime_system):
    realtime_system._db_ = None
    realtime_system._indicator_window_ = lambda: 1
    bar = MagicMock()
    update = MagicMock(); update.Bar = bar
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(t for t in initialization._transitions_ if t is not None and getattr(t, "Action", None) and t.Action.__name__ == "warmup")
    actions = transition.perform(update)
    assert realtime_system._warmups_[0].Ready is True
    assert actions[0].ActionID == ActionID.Execution

def test_init_market_clears_sync_buffer(realtime_system):
    bar = MagicMock()
    bar.Timestamp.DateTime = "ts"
    bar.dict.return_value = {}
    realtime_system._warmups_[0].Bars.append(bar)
    update = MagicMock()
    update.Book.Account = MagicMock()
    engine = realtime_system.system_management()
    initialization = engine.state(name="Initialization")
    transition = next(t for t in initialization._transitions_ if t is not None and getattr(t, "Action", None) and t.Action.__name__ == "execute")
    transition.perform(update)
    assert realtime_system._warmups_[0].Bars == []

def test_send_serializes_to_transport(realtime_system):
    from Library.Protocol.Action import CompleteActionAPI
    realtime_system.send_action(CompleteActionAPI())
    realtime_system._transport_.send.assert_called_once()
    sent_payload = realtime_system._transport_.send.call_args[0][0]
    assert isinstance(sent_payload, bytes)
    assert sent_payload[:2] == bytes((ActionID.Complete.value, 0))

def test_receive_update_denied_returns_action_id_and_reason(realtime_system):
    denied_codec = BinaryAPI('B', 'B', 'B', 's')
    realtime_system._last_update_data_ = denied_codec.pack(77, 0, ActionID.OpenBuyPosition.value, "no margin")
    action_id, reason = realtime_system.receive_update_denied()
    assert action_id == ActionID.OpenBuyPosition
    assert reason == "no margin"

def test_receive_update_exception_returns_reason(realtime_system):
    exception_codec = BinaryAPI('B', 'B', 's')
    realtime_system._last_update_data_ = exception_codec.pack(78, 0, "disconnect")
    assert realtime_system.receive_update_exception() == "disconnect"

def _security_payload_(extra_day: int = 3, trading_mode: int = 0, leverage: str = "1000000:500|5000000:200") -> bytes:
    return b'\x00\x00' + RealtimeAPI._binary_security_.pack(1, "EUR", "USD", "Euro vs US Dollar", 5, 0.00001, 0.0001, 100000, 1000.0, 10000000.0, 1000.0, 1, 30.0, 0, -1.5, -1.2, extra_day, trading_mode, leverage)

def _stored_security_():
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    return SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(UID=1))

def test_receive_update_security_updates_and_returns_security(realtime_system):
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
    from Library.Universe.Contract import TradingMode
    expected = {0: TradingMode.Enabled, 1: TradingMode.CloseOnlyMode, 2: TradingMode.DisabledWithPendingsExecution, 3: TradingMode.DisabledWithoutPendingsExecution}
    for mode, trading in expected.items():
        realtime_system._security_ = _stored_security_()
        realtime_system._last_update_data_ = _security_payload_(extra_day=-1, trading_mode=mode)
        contract = realtime_system.receive_update_security().Contract
        assert contract.TradingMode == trading and contract.SwapExtraDay is None

def test_a_security_without_stored_terms_takes_the_ones_the_connector_sends(realtime_system):
    security = _stored_security_()
    security._contract_ = None
    realtime_system._security_ = security
    realtime_system._last_update_data_ = _security_payload_()
    contract = realtime_system.receive_update_security().Contract
    assert contract is not None and contract.Digits == 5 and contract._owner_ is security

def test_a_stop_limit_order_takes_its_limit_from_the_trigger_and_the_range_and_a_limit_order_from_its_price(realtime_system):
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
    system = _make_system_()
    calls = []
    system._connected_ = True
    system._stack_ = MagicMock()
    system._stack_.__exit__ = MagicMock(side_effect=lambda *a, **k: calls.append("stack_exit"))
    system.__exit__(None, None, None)
    assert calls == ["stack_exit"] and system._connected_ is False

def test_a_wire_contract_is_recorded_with_its_own_provenance(tmp_path):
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
    from Library.Market.Price import PriceMode
    system = _make_system_()
    system._assemble_()
    assert system.market.ClosePoints.Price is system.market.ClosePoints.Bid
    system._strategy_ = type("_Mid_", (_Stub_,), {"Pricing": PriceMode.Mid})
    system._assemble_()
    assert system.market.ClosePoints.Price is system.market.ClosePoints.Mid and system.market.Ticks.Price is system.market.Ticks.Mid

def test_a_wire_bar_names_its_market_and_carries_that_markets_timeframe(realtime_system):
    import struct
    from Library.Protocol.Update import UpdateID
    from Library.Strategy.Markets import MarketsAPI
    realtime_system._markets_ = MarketsAPI.declare({"Minute": "M1", "Signal": "H1", "Daily": "D1"}, "M1")
    realtime_system._timeframes_ = {market.Name: TimeframeAPI(UID=market.Timeframes[0]) for market in realtime_system._markets_}
    ticks = [(1706745600000 + index, 1.1 + index / 1000, 1.0 + index / 1000, 1.0, 1.0, 1.0, 1.0, 1.0) for index in range(9)]
    realtime_system._last_update_data_ = struct.pack("<BBBq", UpdateID.BarClosed.value, 0, 2, 1706745600000) + b"".join(realtime_system._binary_tick_.pack(*tick) for tick in ticks) + struct.pack("<d", 42.0)
    name, bar = realtime_system._receive_update_market_bar_()
    assert name == "Daily" and bar.Timeframe.UID == "D1" and bar.ClosePoint.Bid.Price == ticks[8][2] and bar.Volume == 42.0

def test_the_handshake_names_the_markets_and_the_tickers_in_order(realtime_system):
    from types import SimpleNamespace
    from Library.Strategy.Markets import MarketsAPI
    realtime_system._markets_ = MarketsAPI.declare({"Signal": "H1", "Daily": "D1", "Minute": "M1"}, "M1")
    realtime_system._securities_ = tuple(SimpleNamespace(Ticker=SimpleNamespace(UID=ticker)) for ticker in ("EURUSD", "US500"))
    realtime_system._symbols_ = ("EURUSD", "US 500")
    realtime_system.strategy = type("S", (), {"Subscription": 7})()
    init = next(transition for transition in realtime_system.system_management().state(name="Initialization")._transitions_ if transition is not None and getattr(transition.Action, "__name__", "") == "init")
    actions = init.perform(MagicMock(ProcessID=1))
    assert (actions[0].Markets, actions[0].Tickers) == ("H1|D1|M1", "EURUSD|US 500")

def test_a_refused_run_reads_the_handshake_and_answers_shutdown(realtime_system):
    from Library.Protocol.Update import UpdateID
    realtime_system._transport_.receive.side_effect = [bytes([UpdateID.Init.value, 0]) + RealtimeAPI._binary_init_.pack(4242), bytes([UpdateID.Account.value, 0]), bytes([UpdateID.Complete.value, 0])]
    realtime_system._refuse_()
    realtime_system._transport_.watchdog.assert_called_once_with(4242)
    assert realtime_system._transport_.send.call_args.args[0][:2] == bytes((ActionID.Shutdown.value, 0))
    realtime_system._transport_.receive.side_effect = TimeoutError("Transport Wait: Failed")
    realtime_system._refuse_()

def test_the_spread_cost_follows_each_fill_like_the_broker_mirror(realtime_system):
    from Library.Protocol.Binary import BinaryAPI
    from Library.Protocol.Update import UpdateID
    def prefix(update_id, ask, bid, rate):
        ticks = b"".join(RealtimeAPI._binary_tick_.pack(0, ask, bid, 1.0, 1.0, rate, rate, 1.0) for _ in range(9))
        return bytes([update_id.value, 0]) + BinaryAPI.INT64.pack(0) + ticks + BinaryAPI.FLOAT64.pack(0.0)
    held = MagicMock(Volume=10000.0, SpreadPnL=MagicMock(PnL=-1.0))
    realtime_system.book = MagicMock(position=lambda uid: held if uid == 7 else None)
    realtime_system._last_update_data_ = prefix(UpdateID.OpenedBuyPosition, 1.10002, 1.10000, 0.9)
    assert realtime_system._position_spread_(8, 10000.0) == pytest.approx(-0.00002 * 10000.0 * 0.9)
    realtime_system._last_update_data_ = prefix(UpdateID.IncreasedBuyPositionVolume, 1.10003, 1.10000, 0.9)
    assert realtime_system._position_spread_(7, 15000.0) == pytest.approx(-1.0 - 0.00003 * 5000.0 * 0.9)
    realtime_system._last_update_data_ = prefix(UpdateID.DecreasedBuyPositionVolume, 1.10003, 1.10000, 0.9)
    assert (realtime_system._position_spread_(7, 4000.0), realtime_system._trade_spread_(7, 6000.0)) == pytest.approx((-0.4, -0.6))
    assert realtime_system._position_spread_(9, 4000.0) is None and realtime_system._trade_spread_(9, 4000.0) is None

def test_a_context_warmup_keeps_one_bar_per_label_and_prefers_the_wire():
    from datetime import datetime
    from Library.Database.Dataframe import pl
    hours = [datetime(2026, 10, 7, hour) for hour in (19, 20, 21)]
    frame = pl.DataFrame({"Timestamp": hours[:2], "Volume": [1.0, 2.0]})
    stream = pl.DataFrame({"Timestamp": hours[1:], "Volume": [20.0, 30.0]})
    spliced = RealtimeAPI._splice_(frame, stream)
    assert (spliced["Timestamp"].to_list(), spliced["Volume"].to_list()) == (hours, [1.0, 20.0, 30.0])
    assert RealtimeAPI._splice_(frame, None) is frame and RealtimeAPI._splice_(frame.clear(), stream) is stream

def test_an_account_update_records_its_currency_type_digits_and_margin_terms_in_the_manifest(realtime_system, tmp_path):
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
    realtime_system._refuse_ = MagicMock()
    realtime_system._last_update_data_ = b'\x00\x00' + RealtimeAPI._binary_account_.pack("1", "Demo", 1, "EUR", 2, 10000.0, 10000.0, 0.0, 100.0, 0.0, 10000.0, 0.0, 50.0, 1)
    with pytest.raises(ValueError, match="Position Mode Hedging: Refused · Needs a Hedged account · Got Netted"): realtime_system.receive_update_account()
    realtime_system._refuse_.assert_called_once()

def test_a_currency_without_decimals_records_zero_digits(realtime_system, tmp_path):
    import json
    realtime_system._run_ = tmp_path
    (tmp_path / "Run.json").write_text(json.dumps({"System": "Live"}), encoding="utf-8")
    realtime_system._last_update_data_ = b'\x00\x00' + RealtimeAPI._binary_account_.pack("1", "Demo", 0, "JPY", 0, 1500000.0, 1500000.0, 0.0, 100.0, 0.0, 1500000.0, 0.0, 50.0, 1)
    assert realtime_system.receive_update_account().AssetDigits == 0
    assert json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))["AssetDigits"] == 0

def _lanes_system_() -> RealtimeAPI:
    securities = [_stored_security_(), _stored_security_()]
    securities[1].Ticker.UID = "GBPUSD"
    system = RealtimeAPI(system=SystemType.Live, strategy=_Stub_, security=securities, timeframe=TimeframeAPI(UID="H1"), parameters=Parameter({}, "test.yml"), iid="12345", database="Quant")
    system._transport_, system._db_ = MagicMock(), None
    system._assemble_()
    return system

def test_a_record_names_its_lane_in_the_byte_after_its_identity():
    from Library.Protocol.Update import UpdateID
    system = _lanes_system_()
    system._last_update_data_ = bytes([UpdateID.Tick.value, 1])
    assert system._receive_update_lane_() == 1 and [lane.Ticker for lane in system.lanes] == ["EURUSD", "GBPUSD"]

def test_an_action_carries_the_lane_of_its_security():
    from Library.Protocol.Action import CloseBuyPositionActionAPI
    system = _lanes_system_()
    system.send_action(CloseBuyPositionActionAPI(PositionID=5, Security="GBPUSD"))
    assert system._transport_.send.call_args.args[0][:2] == bytes((ActionID.CloseBuyPosition.value, 1))
    system.send_action(CloseBuyPositionActionAPI(PositionID=5))
    assert system._transport_.send.call_args.args[0][:2] == bytes((ActionID.CloseBuyPosition.value, 0))

def test_execution_waits_for_every_lane_to_warm_up():
    system = _lanes_system_()
    system._indicator_window_ = lambda *args: 1
    warmup = next(transition for transition in system.system_management().state(name="Initialization")._transitions_ if transition is not None and getattr(transition.Action, "__name__", "") == "warmup")
    assert not warmup.perform(MagicMock())
    system._enter_(1)
    assert warmup.perform(MagicMock())[0].ActionID == ActionID.Execution
    assert [state.Ready for state in system._warmups_] == [True, True]

def test_a_security_update_fills_its_own_lanes_contract():
    system = _lanes_system_()
    system._enter_(1)
    system._last_update_data_ = _security_payload_()
    security = system.receive_update_security()
    assert security is system.lanes[1].Security and security.Contract.Digits == 5 and system.lanes[0].Security.Contract.Digits is None