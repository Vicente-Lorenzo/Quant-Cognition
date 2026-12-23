"""Tests of the wire protocol: identifiers against the C# enums, action serialization, binary layouts of updates and update construction."""
import math
import struct
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from Library.Book.Position import PositionType
from Library.Protocol.Action import (
    ActionID,
    BidAboveTargetActionAPI,
    CloseBuyPositionActionAPI,
    CompleteActionAPI,
    DecreaseBuyPositionVolumeActionAPI,
    DecreaseSellPositionVolumeActionAPI,
    EquityBelowTargetActionAPI,
    IncreaseBuyPositionVolumeActionAPI,
    IncreaseSellPositionVolumeActionAPI,
    InitActionAPI,
    ModifyBuyPositionStopLossActionAPI,
    ModifyBuyPositionVolumeActionAPI,
    ModifySellPositionVolumeActionAPI,
    OpenBuyPositionActionAPI,
    OpenBuyStopLimitOrderActionAPI,
    OpenBuyStopOrderActionAPI
)
from Library.Protocol.Update import (
    UpdateID,
    CompleteUpdateAPI,
    DeniedUpdateAPI,
    ExceptionUpdateAPI,
    FilledBuyStopOrderUpdateAPI,
    StopLossBuyPositionUpdateAPI,
    TickUpdateAPI
)
from Library.Protocol.Binary import BinaryAPI
from Library.System.Realtime import RealtimeAPI

def test_action_id_enum_values():
    """Key `ActionID` members have their wire numbers."""
    assert ActionID.Init.value == 0
    assert ActionID.Execution.value == 1
    assert ActionID.OpenBuyPosition.value == 44
    assert ActionID.OpenBuyStopOrder.value == 6
    assert ActionID.OpenBuyLimitOrder.value == 18
    assert ActionID.OpenBuyStopLimitOrder.value == 30
    assert ActionID.IncreaseBuyPositionVolume.value == 46
    assert ActionID.DecreaseBuyPositionVolume.value == 48
    assert ActionID.ModifyBuyPositionVolume.value == 50
    assert ActionID.Subscribe.value == 58
    assert ActionID.Unsubscribe.value == 59
    assert ActionID.Shutdown.value == 60
    assert ActionID.Complete.value == 61

def test_update_id_enum_values():
    """Key `UpdateID` members have their wire numbers."""
    assert UpdateID.Init.value == 0
    assert UpdateID.Account.value == 1
    assert UpdateID.Security.value == 2
    assert UpdateID.Execution.value == 3
    assert UpdateID.Tick.value == 4
    assert UpdateID.BarOpened.value == 5
    assert UpdateID.BarClosed.value == 6
    assert UpdateID.OpenedBuyStopOrder.value == 11
    assert UpdateID.OpenedBuyPosition.value == 61
    assert UpdateID.IncreasedBuyPositionVolume.value == 63
    assert UpdateID.DecreasedBuyPositionVolume.value == 65
    assert UpdateID.StopLossBuyPosition.value == 73
    assert UpdateID.Denied.value == 79
    assert UpdateID.Exception.value == 80
    assert UpdateID.Shutdown.value == 81
    assert UpdateID.Complete.value == 82

def test_open_buy_position_action_serialization():
    """An open-position action starts with its action number."""
    action = OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=1.0500, TakeProfit=1.0600)
    assert action.ActionID == ActionID.OpenBuyPosition
    data = action.serialize()
    assert isinstance(data, bytes)
    assert data[0] == ActionID.OpenBuyPosition.value

def test_open_buy_stop_order_action_serialization():
    """An open stop order action starts with its action number."""
    action = OpenBuyStopOrderActionAPI(Volume=500.0, StopPrice=1.10, StopLoss=1.09, TakeProfit=1.15)
    data = action.serialize()
    assert data[0] == ActionID.OpenBuyStopOrder.value

def test_open_buy_stop_limit_order_action_serialization():
    """An open stop-limit order action starts with its action number."""
    action = OpenBuyStopLimitOrderActionAPI(Volume=500.0, StopPrice=1.10, LimitPrice=1.105, StopLoss=1.09, TakeProfit=1.15)
    data = action.serialize()
    assert data[0] == ActionID.OpenBuyStopLimitOrder.value

def test_target_volume_actions_share_wire_shape():
    """Increase, decrease and modify volume actions differ only in their action number."""
    increase = IncreaseBuyPositionVolumeActionAPI(PositionID=7, Volume=3000.0)
    decrease = DecreaseBuyPositionVolumeActionAPI(PositionID=7, Volume=3000.0)
    modify = ModifyBuyPositionVolumeActionAPI(PositionID=7, Volume=3000.0)
    assert increase.serialize()[0] == ActionID.IncreaseBuyPositionVolume.value
    assert decrease.serialize()[0] == ActionID.DecreaseBuyPositionVolume.value
    assert modify.serialize()[0] == ActionID.ModifyBuyPositionVolume.value
    assert len({len(increase.serialize()), len(decrease.serialize()), len(modify.serialize())}) == 1
    assert increase.serialize()[1:] == decrease.serialize()[1:] == modify.serialize()[1:]

def test_target_volume_actions_cover_both_directions():
    """The sell forms of the volume actions carry their own action numbers."""
    for action, identifier in ((IncreaseSellPositionVolumeActionAPI, ActionID.IncreaseSellPositionVolume),
                               (DecreaseSellPositionVolumeActionAPI, ActionID.DecreaseSellPositionVolume),
                               (ModifySellPositionVolumeActionAPI, ActionID.ModifySellPositionVolume)):
        assert action(PositionID=1, Volume=1000.0).serialize()[0] == identifier.value

def test_modify_action_only_carries_relevant_field():
    """A stop loss modification carries the position and the price only."""
    a = ModifyBuyPositionStopLossActionAPI(PositionID=42, StopLoss=1.0400)
    data = a.serialize()
    assert data[0] == ActionID.ModifyBuyPositionStopLoss.value
    _, pid, sl = struct.unpack_from("<Bid", data)
    assert pid == 42
    assert abs(sl - 1.04) < 1e-10

def test_close_action_minimal_payload():
    """A close action is five bytes: the action number and the position."""
    a = CloseBuyPositionActionAPI(PositionID=99)
    data = a.serialize()
    assert data[0] == ActionID.CloseBuyPosition.value
    pid = struct.unpack_from("<i", data, 1)[0]
    assert pid == 99
    assert len(data) == 5

def test_complete_action_no_fields():
    """A complete action is its action number alone, and one more byte asks the Connector to call again."""
    assert CompleteActionAPI().serialize() == bytes((ActionID.Complete.value,))
    assert CompleteActionAPI(Again=True).serialize() == bytes((ActionID.Complete.value, 1))

def test_target_action_with_none_clears_target():
    """A target action without a price sends NaN, which reads as no target."""
    a = BidAboveTargetActionAPI(Bid=None)
    data = a.serialize()
    assert data[0] == ActionID.BidAboveTarget.value
    price = struct.unpack_from("<d", data, 1)[0]
    assert math.isnan(price)

def test_codec_tick_round_trip():
    """A tick layout packs and unpacks without loss."""
    codec = BinaryAPI('B', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd')
    data = codec.pack(UpdateID.Tick.value, 1706745600000, 1.08432, 1.08430, 1.0, 1.0, 1.08432, 1.08430, 100.0)
    _, ts, ask, bid, ab, bb, aq, bq, vol = codec.unpack(data)
    assert ts == 1706745600000
    assert abs(ask - 1.08432) < 1e-10
    assert abs(bid - 1.08430) < 1e-10
    assert vol == 100.0

def test_codec_bar_subtick_round_trip():
    """A bar update of nine sub-ticks has the expected size and unpacks tick by tick."""
    tick_codec = BinaryAPI('q', 'd', 'd', 'd', 'd', 'd', 'd', 'd')
    ts = 1706745600000
    tick_values = (ts, 1.08, 1.07, 1.0, 1.0, 1.08, 1.07, 50.0)
    bar_data = struct.pack('<BBq', UpdateID.BarClosed.value, 0, ts)
    for _ in range(9):
        bar_data += tick_codec.pack(*tick_values)
    bar_data += struct.pack('<d', 1000.0)
    assert len(bar_data) == RealtimeAPI._bar_payload_ == 594
    bar_ts = struct.unpack_from('<q', bar_data, 2)[0]
    assert bar_ts == ts
    off = 10
    for _ in range(9):
        sub_ts, ask, bid, ab, bb, aq, bq, vol = tick_codec.unpack(bar_data, off)
        assert sub_ts == ts
        assert abs(ask - 1.08) < 1e-10
        off += tick_codec._size_
    volume = struct.unpack_from('<d', bar_data, off)[0]
    assert volume == 1000.0

def test_codec_account_round_trip():
    """An account layout packs and unpacks without loss."""
    codec = BinaryAPI('B', 's', 's', 'B', 's', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'B')
    data = codec.pack(UpdateID.Account.value, "12345", "Live", 1, "USD", 10000.0, 10500.0, 0.0, 100.0, 500.0, 9500.0, 2100.0, 50.0, 0)
    _, number, env, acct_type, asset, bal, eq, cr, lev, mu, mf, ml, ms_, mm = codec.unpack(data)
    assert number == "12345"
    assert env == "Live"
    assert bal == 10000.0
    assert asset == "USD"

def test_codec_security_round_trip():
    """The security layout of the realtime engine packs and unpacks without loss."""
    codec = RealtimeAPI._binary_security_
    data = bytes([UpdateID.Security.value]) + codec.pack(1, "EUR", "USD", "Euro vs US Dollar", 5, 0.00001, 0.0001, 100000, 1000.0, 10000000.0, 1000.0, 0, 45.0, 0, -9.71, 4.4, -1, 3, "1000000:500|5000000:200")
    symbol, base, quote, description, digits, ps, pips, lots, vmin, vmax, vstep, cm, comm, sm, sl, ss, sed, tm, leverage = codec.unpack(data, 1)
    assert (symbol, base, quote, description) == (1, "EUR", "USD", "Euro vs US Dollar")
    assert digits == 5 and lots == 100000
    assert abs(pips - 0.0001) < 1e-15
    assert (cm, comm, sm, sl, ss) == (0, 45.0, 0, -9.71, 4.4)
    assert (sed, tm, leverage) == (-1, 3, "1000000:500|5000000:200")

def test_codec_position_round_trip():
    """A position layout packs and unpacks without loss."""
    codec = BinaryAPI('B', 'i', 'B', 'B', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'D', 'D', 's')
    data = codec.pack(UpdateID.OpenedBuyPosition.value, 42, 0, 0, 1706745600000, 1.08, 1000.0, 0.01, 50.0, -5.0, -1.0, 44.0, 100.0, 1.07, 1.09, "label")
    _, uid, pos_type, direction, entry_ts, ep, vol, qty, gp, cp, sp, np_, um, sl, tp, label = codec.unpack(data)
    assert uid == 42
    assert pos_type == 0
    assert sl == 1.07
    assert tp == 1.09
    assert label == "label"

def test_codec_position_nullable_fields():
    """Missing stop loss, take profit and label unpack as `None`."""
    codec = BinaryAPI('B', 'i', 'B', 'B', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'D', 'D', 's')
    data = codec.pack(UpdateID.OpenedBuyPosition.value, 1, 0, 0, 1706745600000, 1.08, 1000.0, 0.01, 0.0, 0.0, 0.0, 0.0, 0.0, None, None, None)
    _, uid, pos_type, direction, entry_ts, ep, vol, qty, gp, cp, sp, np_, um, sl, tp, label = codec.unpack(data)
    assert sl is None
    assert tp is None
    assert label is None

def test_codec_trade_round_trip():
    """A trade layout packs and unpacks without loss."""
    codec = BinaryAPI('B', 'i', 'i', 'B', 'B', 'q', 'q', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 'd', 's')
    data = codec.pack(UpdateID.ClosedBuyPosition.value, 99, 42, 0, 0, 1706745600000, 1706745700000, 1.08, 1.09, 1000.0, 0.01, 100.0, -5.0, -1.0, 94.0, "lb")
    _, uid, pos_id, trade_type, direction, ets, xts, ep, xp, vol, qty, gp, cp, sp, np_, label = codec.unpack(data)
    assert uid == 99
    assert pos_id == 42
    assert ep == 1.08
    assert xp == 1.09

def test_codec_order_round_trip():
    """An order layout packs and unpacks without loss."""
    codec = BinaryAPI('B', 'i', 'B', 'B', 'd', 'd', 'D', 'D', 'D', 'q', 's')
    data = codec.pack(UpdateID.OpenedBuyStopLimitOrder.value, 7, 2, 0, 500.0, 1.10, 1.09, 1.15, 5.0, 1706745600000, "lb")
    _, uid, otype, direction, vol, target, sl, tp, limit_range, exp, label = codec.unpack(data)
    assert uid == 7
    assert otype == 2
    assert direction == 0
    assert sl == 1.09
    assert limit_range == 5.0
    assert exp == 1706745600000

def test_codec_order_nullable_expiration():
    """Missing prices and label of an order unpack as `None`."""
    codec = BinaryAPI('B', 'i', 'B', 'B', 'd', 'd', 'D', 'D', 'D', 'q', 's')
    data = codec.pack(UpdateID.OpenedBuyLimitOrder.value, 8, 1, 0, 500.0, 1.10, None, None, None, 0, None)
    _, uid, otype, direction, vol, target, sl, tp, limit_range, exp, label = codec.unpack(data)
    assert sl is None
    assert tp is None
    assert limit_range is None
    assert label is None

def test_codec_denied_round_trip():
    """A denied layout carries the refused action and the reason."""
    codec = BinaryAPI('B', 'B', 's')
    data = codec.pack(UpdateID.Denied.value, ActionID.OpenBuyPosition.value, "no margin")
    _, action_id, reason = codec.unpack(data)
    assert action_id == ActionID.OpenBuyPosition.value
    assert reason == "no margin"

def test_codec_exception_round_trip():
    """An exception layout carries the reason."""
    codec = BinaryAPI('B', 's')
    data = codec.pack(UpdateID.Exception.value, "disconnect")
    _, reason = codec.unpack(data)
    assert reason == "disconnect"

def test_codec_init_round_trip():
    """An init layout carries the process id."""
    codec = BinaryAPI('B', 'i')
    data = codec.pack(UpdateID.Init.value, 1234)
    assert data[0] == UpdateID.Init.value
    _, pid = codec.unpack(data)
    assert pid == 1234

def test_the_handshake_carries_the_run_label_and_the_mandates():
    """The init action carries the label, the mandates, a line for each, and the widest spread and the oldest quote an order may leave on."""
    data = InitActionAPI(ProcessID=1234, Label="9f2c4e", Mandates="|EURUSD|EURUSD M1\nFade|US 500|US 500 H1", Spread=1.5).serialize()
    assert BinaryAPI('B', 'i', 's', 's', 'D', 'D').unpack(data) == (ActionID.Init.value, 1234, "9f2c4e", "|EURUSD|EURUSD M1\nFade|US 500|US 500 H1", 1.5, None)

def test_a_loss_limit_travels_as_the_open_result_that_reaches_it():
    """The action carries whose result counts, the result and the moment from which it no longer holds; without a limit nothing reaches it."""
    layout = BinaryAPI('B', 'B', 'd', 'q')
    data = EquityBelowTargetActionAPI(Alone=True, Result=-250.5, Until=datetime(2023, 1, 3, 23)).serialize()
    assert layout.unpack(data) == (ActionID.EquityBelowTarget.value, 1, -250.5, 1672786800000)
    assert layout.unpack(EquityBelowTargetActionAPI().serialize()) == (ActionID.EquityBelowTarget.value, 0, float("-inf"), 0)

def test_a_realtime_run_labels_its_orders_with_its_run_folder():
    """A run's label is its run folder's name, or its instance id without one."""
    assert RealtimeAPI.label(SimpleNamespace(_deployment_=None, _run_=Path("Runs") / "9f2c4e", _iid_="instance")) == "9f2c4e"
    assert RealtimeAPI.label(SimpleNamespace(_deployment_=None, _run_=None, _iid_="instance")) == "instance"

def test_a_deployment_labels_every_run_of_it_alike_so_a_restart_finds_its_positions():
    """A deployment's label is its own for every run, so a restart finds the positions of the one before."""
    assert RealtimeAPI.label(SimpleNamespace(_deployment_="a1b2c3", _run_=Path("Runs") / "9f2c4e", _iid_="instance")) == "a1b2c3"

def test_codec_field_count_validation():
    """Packing the wrong number of values raises `ValueError`."""
    codec = BinaryAPI('B', 'i', 'd')
    with pytest.raises(ValueError): codec.pack(1, 2)

def test_codec_fixed_size():
    """A layout without strings has a fixed size; one with a string has none."""
    tick = BinaryAPI('q', 'd', 'd', 'd', 'd', 'd', 'd', 'd')
    assert tick._size_ == 64
    single = BinaryAPI('B')
    assert single._size_ == 1
    with_str = BinaryAPI('i', 's', 'd')
    assert with_str._size_ is None

def test_update_construction_with_security_field():
    """A tick update holds its fields."""
    update = TickUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None, Tick=None)
    assert update.Tick is None
    assert update.Security is None
    assert update.Account is None

def test_complete_update_construction():
    """A complete update holds its fields."""
    update = CompleteUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None)
    assert update.Account is None
    assert update.Security is None

def test_filled_order_carries_order():
    """A filled order update has an `Order`."""
    update = FilledBuyStopOrderUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None, Bar=None, Order=None)
    assert hasattr(update, "Order")

def test_denied_update_fields():
    """A denied update holds the refused action and the reason."""
    update = DeniedUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None, ActionID=ActionID.OpenBuyPosition, Reason="margin")
    assert update.ActionID == ActionID.OpenBuyPosition
    assert update.Reason == "margin"

def test_exception_update_fields():
    """An exception update holds the reason."""
    update = ExceptionUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None, Reason="disconnect")
    assert update.Reason == "disconnect"

def test_position_close_carries_trade():
    """A stop loss update has a `Trade`."""
    update = StopLossBuyPositionUpdateAPI(Account=None, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=None, Bar=None, Position=None, Trade=None)
    assert hasattr(update, "Trade")

def test_update_id_matches_connector_enum(connector_enums):
    """`UpdateID` equals the C# Connector's enumeration."""
    assert connector_enums["UpdateID"] == {member.name: member.value for member in UpdateID}

def test_action_id_matches_connector_enum(connector_enums):
    """`ActionID` equals the C# Connector's enumeration."""
    assert connector_enums["ActionID"] == {member.name: member.value for member in ActionID}

def test_an_order_carries_its_expiry_in_epoch_milliseconds_and_zero_without_one():
    """An order's expiry travels as epoch milliseconds, 0 without one."""
    from datetime import datetime
    from Library.Protocol.Action import OpenBuyLimitOrderActionAPI, OpenSellStopLimitOrderActionAPI
    _, volume, price, stop, target, expiry = BinaryAPI('B', 'd', 'd', 'D', 'D', 'q').unpack(OpenBuyLimitOrderActionAPI(Volume=1000.0, LimitPrice=1.1, StopLoss=None, TakeProfit=1.2, Expiry=datetime(2023, 1, 9, 12)).serialize())
    assert (volume, price, stop, target, expiry) == (1000.0, 1.1, None, 1.2, 1673265600000)
    unpacked = BinaryAPI('B', 'd', 'd', 'd', 'D', 'D', 'q').unpack(OpenSellStopLimitOrderActionAPI(Volume=1000.0, StopPrice=1.1, LimitPrice=1.09, StopLoss=None, TakeProfit=None).serialize())
    assert unpacked[-1] == 0

def test_an_open_position_carries_its_trailing_flag_as_one_byte():
    """An open position's trailing flag travels as one byte."""
    from Library.Protocol.Action import OpenBuyPositionActionAPI
    codec = BinaryAPI('B', 's', 'd', 'D', 'D', 'B')
    assert codec.unpack(OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=10.0, TakeProfit=None, Trailing=True).serialize())[-1] == 1
    assert codec.unpack(OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=10.0, TakeProfit=None).serialize())[-1] == 0

def test_an_order_expiry_change_carries_epoch_milliseconds_and_zero_to_remove_it():
    """An expiry change travels as epoch milliseconds, 0 to remove it."""
    from datetime import datetime
    from Library.Protocol.Action import ModifySellStopOrderExpiryActionAPI
    codec = BinaryAPI('B', 'i', 'q')
    assert codec.unpack(ModifySellStopOrderExpiryActionAPI(OrderID=5, Expiry=datetime(2023, 1, 9, 12)).serialize())[1:] == (5, 1673265600000)
    assert codec.unpack(ModifySellStopOrderExpiryActionAPI(OrderID=5, Expiry=None).serialize())[-1] == 0

def test_every_update_names_the_stream_that_carries_it():
    """Each update belongs to the stream the Connector sends it on, and those it always sends belong to none."""
    from Library.Protocol.Action import Stream
    from Library.Protocol.Update import UpdateID
    streams = {update.name: Stream.of(update.name) for update in UpdateID}
    always = {"Init", "Account", "Security", "Execution", "AskAboveTarget", "AskBelowTarget", "BidAboveTarget", "BidBelowTarget", "EquityBelowTarget", "Denied", "Exception", "MarginCallTrigger", "Complete", "Shutdown", "Proposals", "Approved", "Message"}
    assert {name for name, stream in streams.items() if stream is None} == always
    assert {name for name, stream in streams.items() if stream is Stream.Trade} == {f"{verb}{side}Position{what}" for side in ("Buy", "Sell") for verb, what in (("Decreased", "Volume"), ("Closed", ""), ("StopLoss", ""), ("TakeProfit", ""), ("MarginCall", ""), ("MarginCallDecreased", "Volume"))}
    assert {name for name, stream in streams.items() if stream is Stream.Position} == {f"{verb}{side}Position{what}" for side in ("Buy", "Sell") for verb, what in (("Opened", ""), ("Increased", "Volume"), ("Modified", "StopLoss"), ("Modified", "TakeProfit"))}
    assert all(stream is Stream.Order for name, stream in streams.items() if name.endswith("Order") or "Order" in name)