"""Tests of `NNFXStrategyAPI`: drawdown scaling, position sizing, and the risk machine built from the risk settings."""
from types import SimpleNamespace

import pytest

from Library.Utility.Parameter import Parameter
from Library.Book.Position import PositionType
from Library.Protocol.Action import CloseBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Rule.NNFX import NNFXStrategyAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI

def _indicator_(value):
    """Builds an indicator stub whose last result is fixed.

    Args:
        value: The last result value.

    Returns:
        A namespace shaped like an indicator.
    """
    return SimpleNamespace(Result=SimpleNamespace(last=lambda: value))

def _position_(volume, long, uid=1):
    """Builds a position stub.

    Args:
        volume: The position volume.
        long: True for a buy position and False for a sell.
        uid: The position ID.

    Returns:
        A namespace shaped like a position.
    """
    return SimpleNamespace(Volume=volume, IsLong=long, IsShort=not long, UID=uid)

def _update_(buys=None, sells=None, drawdown=0.0, atr=0.01, close=1.0):
    """Builds a bar update stub with an ATR indicator, a contract, a balance and open positions.

    Args:
        buys: The open buy positions.
        sells: The open sell positions.
        drawdown: The equity drawdown.
        atr: The ATR value.
        close: The close bid price.

    Returns:
        A namespace shaped like the bar update that the strategy reads.
    """
    technical = SimpleNamespace(ATR=_indicator_(atr))
    bar = SimpleNamespace(ClosePoint=SimpleNamespace(Bid=SimpleNamespace(Price=close), BidTick=SimpleNamespace(BidBaseConversion=SimpleNamespace(Price=close), BidQuoteConversion=SimpleNamespace(Price=1.0))))
    book = SimpleNamespace(
        BuyPositions=buys or [],
        SellPositions=sells or [],
        Account=SimpleNamespace(Balance=10000.0),
        EquityDrawdown=drawdown,
        Security=SimpleNamespace(Contract=SimpleNamespace(VolumeStep=1000.0, VolumeMin=1000.0, VolumeMax=100000.0, PipSize=0.0001, PointSize=0.00001))
    )
    return SimpleNamespace(Bar=bar, Technical=technical, Book=book)

def _strategy_(time_stop=0, threshold=0.0, factor=1.0, mode="Risk", maximum=2.0):
    """Builds an NNFX strategy with the given sizing and a fixed set of risk settings.

    Args:
        time_stop: The stagnation stop in bars, 0 to disable it.
        threshold: The drawdown threshold in percent.
        factor: The risk factor applied beyond the threshold.
        mode: The sizing mode.
        maximum: The risk percentage, volume or balance percentage, by mode.

    Returns:
        The strategy.
    """
    money = Parameter({"SizingMode": [mode], "RiskPercentage": [maximum], "DrawdownThreshold": [threshold], "DrawdownFactor": [factor]}, ".")
    risk = Parameter({"StopLossScale": [1.5], "ScalingOutScale": [1.0], "ScalingOutPercentage": [50.0], "TrailingStopLossScale": [1.5], "TrailingStopLossStep": [0.25], "StagnationStopLoss": [time_stop]}, ".")
    empty = Parameter({}, ".")
    return NNFXStrategyAPI(money_management=money, risk_management=risk, signal_management=empty, technical_management=empty, fundamental_management=empty, sentimental_management=empty, portfolio_management=empty)

def test_risk_scale_off_by_default():
    """Without a drawdown threshold the risk scale is always one."""
    strategy = _strategy_()
    assert strategy._risk_scale_(_update_(drawdown=-0.5)) == 1.0

def test_risk_scale_cuts_risk_beyond_drawdown_threshold():
    """The risk scale equals the factor once the drawdown passes the threshold and one before."""
    strategy = _strategy_(threshold=10.0, factor=0.5)
    assert strategy._risk_scale_(_update_(drawdown=-0.05)) == 1.0
    assert strategy._risk_scale_(_update_(drawdown=-0.15)) == 0.5

def test_drawdown_halves_position_volume():
    """A drawdown beyond the threshold scales the position volume by the factor."""
    strategy = _strategy_(threshold=10.0, factor=0.5)
    full, sl_pips = strategy.calculate_position(_update_(drawdown=0.0))
    halved, _ = strategy.calculate_position(_update_(drawdown=-0.15))
    assert sl_pips == 150.0 and full == 13000.0 and halved == 6000.0

def test_risk_mode_sizes_by_stop_distance():
    """In risk mode the volume follows the stop-loss distance."""
    strategy = _strategy_(mode="Risk", maximum=2.0)
    volume, sl_pips = strategy.calculate_position(_update_(atr=0.01))
    assert sl_pips == 150.0 and volume == 13000.0

def test_volume_mode_uses_fixed_units():
    """In volume mode the position volume is the fixed number of units."""
    strategy = _strategy_(mode="Volume", maximum=5000.0)
    volume, sl_pips = strategy.calculate_position(_update_(atr=0.01))
    assert sl_pips == 150.0 and volume == 5000.0

def test_balance_mode_uses_percent_of_balance_notional():
    """In balance mode the volume is the given percent of the balance as notional."""
    strategy = _strategy_(mode="Balance", maximum=50.0)
    volume, _ = strategy.calculate_position(_update_(atr=0.01, close=1.0))
    assert volume == 5000.0

def test_drawdown_scaling_applies_across_modes():
    """Drawdown scaling applies to the fixed-volume mode as well."""
    strategy = _strategy_(mode="Volume", maximum=6000.0, threshold=10.0, factor=0.5)
    full, _ = strategy.calculate_position(_update_(drawdown=0.0))
    cut, _ = strategy.calculate_position(_update_(drawdown=-0.15))
    assert full == 6000.0 and cut == 3000.0

def test_time_stop_closes_after_configured_bars():
    """The stagnation stop closes the position on the configured number of bars after the entry."""
    strategy = _strategy_(time_stop=3)
    strategy._last_position_id_ = 7
    strategy._last_position_atr_ = 0.01
    strategy.define_so_buy_action(SimpleNamespace(Position=SimpleNamespace(UID=7, EntryPrice=SimpleNamespace(Price=1.10))))
    update = _update_(buys=[_position_(5000.0, True, uid=7)])
    assert strategy.stagnation_stop_loss_action(update) == []
    assert strategy.stagnation_stop_loss_action(update) == []
    actions = strategy.stagnation_stop_loss_action(update)
    assert len(actions) == 1 and isinstance(actions[0], CloseBuyPositionActionAPI) and actions[0].PositionID == 7

def test_time_stop_counter_resets_on_new_position():
    """Defining the scale-out of a newly opened position resets the bars-held counter."""
    strategy = _strategy_(time_stop=3)
    strategy._position_bars_held_ = 2
    strategy._last_position_atr_ = 0.01
    strategy.define_so_buy_action(SimpleNamespace(Position=SimpleNamespace(UID=8, EntryPrice=SimpleNamespace(Price=1.10))))
    assert strategy._position_bars_held_ == 0

def test_machine_gains_bar_transition_only_when_enabled():
    """The Waiting SO state reacts to a closed bar only when the stagnation stop is enabled."""
    enabled = _strategy_(time_stop=3).risk_management()
    disabled = _strategy_(time_stop=0).risk_management()
    assert enabled.state(name="Waiting SO")._transitions_[UpdateID.BarClosed.value] is not None
    assert disabled.state(name="Waiting SO")._transitions_[UpdateID.BarClosed.value] is None

def test_pure_tsl_when_scaling_out_disabled():
    """Without scaling out an opened position goes straight to trailing and arms its trigger from the stop price."""
    money = Parameter({"SizingMode": ["Risk"], "RiskPercentage": [2.0], "DrawdownThreshold": [0.0], "DrawdownFactor": [1.0]}, ".")
    risk = Parameter({"StopLossScale": [1.5], "ScalingOutScale": [1.0], "ScalingOutPercentage": [0.0], "TrailingStopLossScale": [1.5], "TrailingStopLossStep": [0.25], "StagnationStopLoss": [0]}, ".")
    strategy = NNFXStrategyAPI(money_management=money, risk_management=risk, signal_management=Parameter({}, "."), technical_management=Parameter({}, "."), fundamental_management=Parameter({}, "."), sentimental_management=Parameter({}, "."), portfolio_management=Parameter({}, "."))
    engine = strategy.risk_management()
    transition = engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0]
    assert transition.To.Name == "Waiting TSL"
    strategy._last_position_atr_ = 0.01
    update = SimpleNamespace(Position=SimpleNamespace(UID=4, StopLossPrice=SimpleNamespace(Price=1.0850)), Book=SimpleNamespace(Security=SimpleNamespace(Contract=SimpleNamespace(PointSize=0.00001))))
    actions = strategy.define_tsl_open_buy_action(update)
    assert abs(actions[0].Bid - (1.0850 + 1.75 * 0.01 + 0.00001)) < 1e-12

def _no_risk_strategy_(mode="Volume", maximum=5000.0):
    """Builds an NNFX strategy whose stop-loss, scaling-out, trailing and stagnation settings are all off.

    Args:
        mode: The sizing mode.
        maximum: The sizing value, by mode.

    Returns:
        The strategy.
    """
    money = Parameter({"SizingMode": [mode], "RiskPercentage": [maximum], "DrawdownThreshold": [0.0], "DrawdownFactor": [1.0]}, ".")
    risk = Parameter({"StopLossScale": [0.0], "ScalingOutScale": [0.0], "ScalingOutPercentage": [0.0], "TrailingStopLossScale": [0.0], "TrailingStopLossStep": [0.0], "StagnationStopLoss": [0]}, ".")
    empty = Parameter({}, ".")
    return NNFXStrategyAPI(money_management=money, risk_management=risk, signal_management=empty, technical_management=empty, fundamental_management=empty, sentimental_management=empty, portfolio_management=empty)

def test_no_risk_management_idles_machine_and_drops_stop_loss():
    """Without risk settings the risk machine idles in No Position and an entry carries no stop loss or take profit."""
    strategy = _no_risk_strategy_(mode="Volume", maximum=5000.0)
    assert strategy._managed_risk_ is False and strategy._use_stop_loss_ is False
    engine = strategy.risk_management()
    open_transition = engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0]
    assert open_transition.To.Name == "No Position"
    assert engine.state(name="Initialization")._transitions_[UpdateID.Execution.value] is not None
    actions = strategy.open_buy_position(_update_(), PositionType.Normal)
    assert actions[-1].Volume == 5000.0 and actions[-1].StopLoss is None and actions[-1].TakeProfit is None

def test_no_risk_management_records_position_id_on_open():
    """Without risk settings an opened position still records its ID and resets the bars-held counter."""
    strategy = _no_risk_strategy_(mode="Volume", maximum=5000.0)
    strategy.register_open_sell_action(SimpleNamespace(Position=SimpleNamespace(UID=99)))
    assert strategy._last_position_id_ == 99 and strategy._position_bars_held_ == 0

def test_managed_open_attaches_stop_loss():
    """With risk settings an entry carries the stop loss in pips."""
    strategy = _strategy_(mode="Risk", maximum=2.0)
    assert strategy._managed_risk_ is True and strategy._use_stop_loss_ is True
    actions = strategy.open_sell_position(_update_(atr=0.01), PositionType.Normal)
    assert actions[-1].StopLoss == 150.0

def _risk_strategy_(stop_loss=1.5, scaling_scale=1.0, scaling_percentage=50.0, trailing=1.5, time_stop=0, mode="Risk", maximum=2.0):
    """Builds an NNFX strategy with the given risk settings and a fixed sizing.

    Args:
        stop_loss: The stop-loss scale.
        scaling_scale: The scaling-out scale.
        scaling_percentage: The scaling-out percentage.
        trailing: The trailing stop-loss scale.
        time_stop: The stagnation stop in bars, 0 to disable it.
        mode: The sizing mode.
        maximum: The sizing value, by mode.

    Returns:
        The strategy.
    """
    money = Parameter({"SizingMode": [mode], "RiskPercentage": [maximum], "DrawdownThreshold": [0.0], "DrawdownFactor": [1.0]}, ".")
    risk = Parameter({"StopLossScale": [stop_loss], "ScalingOutScale": [scaling_scale], "ScalingOutPercentage": [scaling_percentage], "TrailingStopLossScale": [trailing], "TrailingStopLossStep": [0.25], "StagnationStopLoss": [time_stop]}, ".")
    empty = Parameter({}, ".")
    return NNFXStrategyAPI(money_management=money, risk_management=risk, signal_management=empty, technical_management=empty, fundamental_management=empty, sentimental_management=empty, portfolio_management=empty)

def test_stagnation_ignored_after_scale_out_milestone():
    """The stagnation stop counts bars only before the scale-out milestone."""
    engine = _strategy_(time_stop=3).risk_management()
    assert engine.state(name="Waiting SO")._transitions_[UpdateID.BarClosed.value] is not None
    assert engine.state(name="Waiting TSL")._transitions_[UpdateID.BarClosed.value] is None
    assert engine.state(name="Waiting Close")._transitions_[UpdateID.BarClosed.value] is None

def test_stagnation_counts_without_scaling_out():
    """Without scaling out or trailing, an opened position goes to Waiting Close and counts bars there."""
    strategy = _risk_strategy_(scaling_scale=0.0, trailing=0.0, time_stop=3)
    assert strategy._use_scaling_out_ is False and strategy._use_stagnation_ is True
    engine = strategy.risk_management()
    assert engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0].To.Name == "Waiting Close"
    assert engine.state(name="Waiting Close")._transitions_[UpdateID.BarClosed.value] is not None

def test_stagnation_counts_before_trailing_arms():
    """Without scaling out but with trailing, the stagnation stop counts bars while waiting for the trailing stop."""
    strategy = _risk_strategy_(scaling_scale=0.0, time_stop=3)
    assert strategy._use_trailing_stop_loss_ is True
    engine = strategy.risk_management()
    assert engine.state(name="Waiting TSL")._transitions_[UpdateID.BarClosed.value] is not None
    assert engine.state(name="Waiting Close")._transitions_[UpdateID.BarClosed.value] is None

def test_stagnation_alone_manages_machine_and_closes_position():
    """With only the stagnation stop enabled, the risk is managed and the position is closed after the configured bars."""
    strategy = _risk_strategy_(stop_loss=0.0, scaling_scale=0.0, scaling_percentage=0.0, trailing=0.0, time_stop=2, mode="Volume", maximum=5000.0)
    assert strategy._managed_risk_ is True and strategy._use_stop_loss_ is False
    engine = strategy.risk_management()
    assert engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0].To.Name == "Waiting Close"
    strategy.register_open_buy_action(SimpleNamespace(Position=SimpleNamespace(UID=5)))
    update = _update_(buys=[_position_(5000.0, True, uid=5)])
    assert strategy.stagnation_stop_loss_action(update) == []
    actions = strategy.stagnation_stop_loss_action(update)
    assert len(actions) == 1 and isinstance(actions[0], CloseBuyPositionActionAPI) and actions[0].PositionID == 5

def test_null_scales_disable_risk_without_crashing():
    """Null risk scales disable the risk management, leaving entries without a stop loss."""
    strategy = _risk_strategy_(stop_loss=None, scaling_scale=None, scaling_percentage=None, trailing=None, mode="Volume", maximum=5000.0)
    assert strategy._managed_risk_ is False and strategy._use_stop_loss_ is False and strategy._use_trailing_stop_loss_ is False
    engine = strategy.risk_management()
    assert engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0].To.Name == "No Position"
    actions = strategy.open_buy_position(_update_(), PositionType.Normal)
    assert actions[-1].StopLoss is None

def test_trailing_disabled_holds_after_break_even():
    """With trailing disabled the position waits to close after its break-even stop."""
    strategy = _risk_strategy_(trailing=0.0)
    assert strategy._use_scaling_out_ is True and strategy._use_trailing_stop_loss_ is False
    engine = strategy.risk_management()
    assert engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0].To.Name == "Waiting SO"
    bridge = engine.state(name="Waiting SO")._transitions_[UpdateID.ModifiedBuyPositionStopLoss.value][0]
    assert bridge.To.Name == "Waiting Close" and bridge.Action is None

def test_scaling_out_disabled_via_null_percentage_keeps_stop_loss():
    """A null scaling-out percentage disables scaling out while the stop loss and trailing stay on."""
    strategy = _risk_strategy_(scaling_percentage=None)
    assert strategy._use_scaling_out_ is False and strategy._use_trailing_stop_loss_ is True
    engine = strategy.risk_management()
    assert engine.state(name="No Position")._transitions_[UpdateID.OpenedBuyPosition.value][0].To.Name == "Waiting TSL"

FEATURES = {"StopLossScale": 1.5, "ScalingOutScale": 1.0, "ScalingOutPercentage": 50.0, "TrailingStopLossScale": 1.5, "TrailingStopLossStep": 0.25, "StagnationStopLoss": 3}

@pytest.mark.parametrize("key", [key for key in CatalogAPI.CATALOG if key != "DDPG"])
@pytest.mark.parametrize("off", [(), ("ScalingOutScale",), ("TrailingStopLossScale",), ("StagnationStopLoss",), ("ScalingOutScale", "TrailingStopLossScale"), ("StopLossScale", "ScalingOutScale", "TrailingStopLossScale"), tuple(FEATURES)])
def test_every_strategy_compiles_whatever_risk_features_are_on(key, off):
    """Each rule strategy builds machines that pass every check with each combination of the risk features, and end on a shutdown from any state."""
    strategy_type = CatalogAPI.CATALOG[key]
    sections = strategy_type.defaults("Realtime") or TrendStrategyAPI.defaults("Realtime")
    if key != "Script": sections["RiskManagement"] = {**sections["RiskManagement"], **{name: [0 if name in off else value] for name, value in FEATURES.items()}}
    strategy = strategy_type(*[Parameter(sections.get(f"{name}Management") or {}, "test.yml") for name in ("Money", "Risk", "Signal", "Technical", "Fundamental", "Sentimental", "Portfolio")])
    strategy.Markets = {"Default": None, "Signal": None, "Daily": None, "Minute": None}
    for machine in (strategy.strategy_management(), strategy.signal_management(), strategy.risk_management()):
        if machine is not None: machine.compile(finish=UpdateID.Shutdown)

def test_the_risk_machine_holds_only_the_states_of_the_features_that_are_on():
    """With every feature on the states and their order are those a saved run was restored into before; a feature that is off takes its state away."""
    names = {}
    for label, off in (("All", ()), ("No Scaling Out", ("ScalingOutScale",)), ("No Trailing", ("TrailingStopLossScale",))):
        risk = Parameter({name: [0 if name in off else value] for name, value in FEATURES.items()}, "test.yml")
        sections = TrendStrategyAPI.defaults("Realtime")
        names[label] = TrendStrategyAPI(Parameter(sections["MoneyManagement"], "test.yml"), risk, Parameter(sections["SignalManagement"], "test.yml"), Parameter(sections["TechnicalManagement"], "test.yml"), None, None, None).risk_management().states()
    assert names["All"] == ["Initialization", "No Position", "Waiting SO", "Waiting TSL", "Waiting Close", "Termination"]
    assert names["No Scaling Out"] == ["Initialization", "No Position", "Waiting TSL", "Waiting Close", "Termination"]
    assert names["No Trailing"] == ["Initialization", "No Position", "Waiting SO", "Waiting Close", "Termination"]