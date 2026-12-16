"""Tests of `DDPGStrategyAPI`: signal-to-volume control, thresholds, reward and learning steps, and the weights layout check."""
import math
import pytest

from datetime import datetime
from types import SimpleNamespace

from Library.Database.Dataframe import np
from Library.Logging import LoggingAPI
from Library.Market.Price import Direction
from Library.Engine import MachineAPI
from Library.Utility.Parameter import Parameter
from Library.Protocol.Action import OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Strategy.Hybrid.DDPG import DDPGStrategyAPI
from Library.Strategy.Rule.NNFX import NNFXStrategyAPI
from Library.Strategy.Model.Reward import RewardType
from Library.Strategy.Strategy import StrategyType
from Library.Utility.IO import read_json

class _FakeAgent_:
    """A scripted agent that returns a fixed action and counts its calls, standing in for the DDPG agent."""

    def __init__(self, action=0.0):
        """Stores the fixed action and zeroes the call counters."""
        self._action_ = np.array([action], dtype=np.float32)
        self.transitions = []
        self.learned = 0
        self.resets = 0
        self.saved = 0
        self.loaded = 0

    def decide(self, state, explore=True):
        """Returns the fixed action."""
        return self._action_

    def memorize(self, state, action, reward, next_state, done):
        """Records the transition."""
        self.transitions.append((state, action, reward, next_state, done))

    def learn(self):
        """Counts a learning call."""
        self.learned += 1

    def reset(self):
        """Counts a reset."""
        self.resets += 1

    def save(self):
        """Counts a save."""
        self.saved += 1

    def load(self):
        """Counts a load."""
        self.loaded += 1

class _FakeDDPG_(DDPGStrategyAPI):
    """A DDPG strategy that builds a `_FakeAgent_` instead of a neural agent."""

    def _create_agent_(self, observation_shape, action_shape):
        """Returns a fake agent that acts with the class-level `Fake` action."""
        return _FakeAgent_(self.Fake)

def _technical_():
    """Builds the technical parameters of the default indicators.

    Returns:
        The parameters.
    """
    return Parameter({"ATR": ["ATR", 14], "RVFast": ["RV", 16], "RVSlow": ["RV", 63], "MOMFast": ["ROC", 5], "MOMMedium": ["ROC", 21], "MOMSlow": ["ROC", 63]}, ".")

def _reordered_():
    """Builds the technical parameters of `_technical_` with the momentum features in reverse order.

    Returns:
        The parameters.
    """
    return Parameter({"ATR": ["ATR", 14], "RVFast": ["RV", 16], "RVSlow": ["RV", 63], "MOMSlow": ["ROC", 63], "MOMMedium": ["ROC", 21], "MOMFast": ["ROC", 5]}, ".")

def _captured_(monkeypatch):
    """Redirects logger warnings into a list.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The list that receives each warning message.
    """
    messages = []
    monkeypatch.setattr(LoggingAPI, "warning", lambda self, content, *args: messages.append(content() if callable(content) else content))
    return messages

def _indicator_(value):
    """Builds an indicator stub whose last result is fixed.

    Args:
        value: The last result value.

    Returns:
        A namespace shaped like an indicator.
    """
    return SimpleNamespace(Result=SimpleNamespace(last=lambda: value))

def _position_(volume, long, uid=1):
    """Builds a position stub with zero PnL statistics.

    Args:
        volume: The position volume.
        long: True for a buy position and False for a sell.
        uid: The position ID.

    Returns:
        A namespace shaped like a position.
    """
    return SimpleNamespace(Volume=volume, Direction=Direction.Buy if long else Direction.Sell, UID=uid, EntryBalance=10000.0, NetPnL=SimpleNamespace(PnL=0.0), MaxEquityDrawdownPnL=SimpleNamespace(PnL=0.0), MaxEquityRunupPnL=SimpleNamespace(PnL=0.0))

def _update_(buys=None, sells=None, close=1.11, atr=0.01, equity=10000.0):
    """Builds a bar update stub with a bar, a book with positions and the ATR and fast volatility indicators.

    Args:
        buys: The open buy positions.
        sells: The open sell positions.
        close: The close bid price.
        atr: The ATR value.
        equity: The book equity.

    Returns:
        A namespace shaped like the bar update that the strategy reads.
    """
    technical = SimpleNamespace(ATR=_indicator_(atr), RVFast=_indicator_(0.008))
    bar = SimpleNamespace(
        Timestamp=SimpleNamespace(DateTime=datetime(2020, 6, 15, 13, 30, 0)),
        OpenPoint=SimpleNamespace(Bid=SimpleNamespace(Price=1.10)),
        HighPoint=SimpleNamespace(Bid=SimpleNamespace(Price=1.13)),
        LowPoint=SimpleNamespace(Bid=SimpleNamespace(Price=1.09)),
        ClosePoint=SimpleNamespace(Bid=SimpleNamespace(Price=close), BidTick=SimpleNamespace(BidBaseConversion=SimpleNamespace(Price=close), BidQuoteConversion=SimpleNamespace(Price=1.0))),
        Volume=5000.0
    )
    book = SimpleNamespace(
        BuyPositions=buys or [],
        SellPositions=sells or [],
        Account=SimpleNamespace(Balance=10000.0),
        InitialBalance=10000.0,
        Equity=equity,
        EquityDrawdown=0.0,
        EquityRunup=0.0,
        Security=SimpleNamespace(Contract=SimpleNamespace(VolumeStep=1000.0, VolumeMin=1000.0, VolumeMax=100000.0, PipSize=0.0001, PointSize=0.00001))
    )
    return SimpleNamespace(Bar=bar, Technical=technical, Book=book)

def _strategy_(risk=1.0, atr_scale=1.5, entry=None, exit=None, action=0.0, training=False, neutralize=False, technical=None):
    """Builds a `_FakeDDPG_` and configures its class-level agent, training and reward settings.

    Args:
        risk: The risk percentage.
        atr_scale: The ATR scale.
        entry: The directional entry threshold band, or `None` to disable it.
        exit: The directional exit threshold band, or `None` to disable it.
        action: The fixed action of the fake agent.
        training: Whether the strategy is training.
        neutralize: Whether the reward is neutralized for market exposure.
        technical: The technical parameters, or `None` for `_technical_`.

    Returns:
        The strategy.
    """
    _FakeDDPG_.Fake = action
    _FakeDDPG_.Agent = None
    _FakeDDPG_.Training = training
    _FakeDDPG_.Reward = RewardType.LogReturn
    _FakeDDPG_.RewardScale = 1.0
    money = Parameter({"RiskPercentage": [risk], "ATRScale": [atr_scale]}, ".")
    signal = Parameter({"DirectionalEntryThreshold": list(entry) if entry else None, "DirectionalExitThreshold": list(exit) if exit else None, "ObservationWindow": [1], "NormalizeWindow": [200], "NeutralizeReward": [neutralize]}, ".")
    return _FakeDDPG_(money_management=money, risk_management=None, signal_management=signal, technical_management=technical if technical is not None else _technical_(), fundamental_management=Parameter({}, "."), sentimental_management=Parameter({}, "."), portfolio_management=Parameter({}, "."))

def test_strategy_type_registers_three_strategies():
    """`StrategyType` registers NNFX, DDPG and Trend with fixed values."""
    assert StrategyType.NNFX.value == 2
    assert StrategyType.DDPG.value == 3
    assert StrategyType.Trend.value == 4

def test_ddpg_subscribes_to_bar_closes_and_its_own_positions_and_trades_only():
    """The DDPG strategy subscribes to bar closes, positions and trades only."""
    from Library.Protocol.Action import Stream
    assert DDPGStrategyAPI.Subscription == Stream.BarClosed | Stream.Position | Stream.Trade

def test_signal_maps_to_proportional_target_exposure():
    """A signal scales the reference volume into a target volume and its sign picks the side."""
    strategy = _strategy_()
    full = strategy._control_(_update_(), 1.0)
    assert len(full) == 1 and isinstance(full[0], OpenBuyPositionActionAPI)
    assert full[0].Volume == 6000.0 and full[0].StopLoss is None
    partial = _strategy_()._control_(_update_(), 0.7)
    assert isinstance(partial[0], OpenBuyPositionActionAPI) and partial[0].Volume == 4000.0
    short = _strategy_()._control_(_update_(), -1.0)
    assert isinstance(short[0], OpenSellPositionActionAPI) and short[0].Volume == 6000.0

def test_reference_volume_tracks_the_rolling_atr():
    """The reference volume is inversely proportional to the ATR and proportional to the risk percentage."""
    assert _strategy_()._reference_volume_(_update_(atr=0.01)) == 6000.0
    assert _strategy_()._reference_volume_(_update_(atr=0.02)) == 3000.0
    assert _strategy_(risk=2.0)._reference_volume_(_update_(atr=0.01)) == 13000.0

def test_unchanged_signal_still_reduces_when_volatility_rises():
    """With an unchanged signal the position is reduced when a higher ATR lowers the reference volume."""
    strategy = _strategy_()
    assert strategy._control_(_update_(atr=0.01), 1.0)[0].Volume == 6000.0
    reduced = strategy._control_(_update_(buys=[_position_(6000.0, True)], atr=0.02), 1.0)
    assert len(reduced) == 1 and isinstance(reduced[0], OpenSellPositionActionAPI)
    assert reduced[0].Volume == 3000.0

def test_netting_adjusts_only_the_delta():
    """The strategy opens only the difference between the target and the held volume."""
    strategy = _strategy_()
    actions = strategy._control_(_update_(buys=[_position_(2000.0, True)]), 1.0)
    assert len(actions) == 1 and isinstance(actions[0], OpenBuyPositionActionAPI)
    assert actions[0].Volume == 4000.0

def test_zero_signal_flattens_open_exposure():
    """A zero signal closes the open exposure with an opposite order of the same volume."""
    strategy = _strategy_()
    actions = strategy._control_(_update_(buys=[_position_(8000.0, True)]), 0.0)
    assert len(actions) == 1 and isinstance(actions[0], OpenSellPositionActionAPI)
    assert actions[0].Volume == 8000.0

def test_opposite_signal_flips_through_a_single_oversized_action():
    """An opposite signal reverses the position with one order covering the held volume plus the new target."""
    strategy = _strategy_()
    actions = strategy._control_(_update_(buys=[_position_(8000.0, True)]), -0.7)
    assert len(actions) == 1 and isinstance(actions[0], OpenSellPositionActionAPI)
    assert actions[0].Volume == 12000.0

def test_delta_below_volume_minimum_is_silent():
    """A volume change below the contract minimum issues no action."""
    strategy = _strategy_()
    assert strategy._control_(_update_(), 0.0) is None
    assert strategy._control_(_update_(buys=[_position_(4000.0, True)]), 0.7) is None

def test_thresholds_are_disabled_by_default():
    """Without settings every entry and exit threshold is disabled and any signal trades."""
    strategy = _strategy_()
    assert strategy.DirectionalEntryThreshold == (None, None)
    assert strategy.DirectionalExitThreshold == (None, None)
    assert strategy.VolumeEntryThreshold == (None, None)
    assert strategy.VolumeExitThreshold == (None, None)
    assert strategy._control_(_update_(), 0.25) is not None

def test_entry_threshold_blocks_signals_inside_the_band():
    """A signal inside the entry band opens or changes no position."""
    strategy = _strategy_(entry=(-0.4, 0.4))
    assert strategy._control_(_update_(), 0.25) is None
    assert strategy._control_(_update_(buys=[_position_(8000.0, True)]), 0.25) is None
    assert strategy._control_(_update_(), 0.7) is not None

def test_exit_threshold_flattens_inside_the_band():
    """A signal inside the exit band closes the open position."""
    strategy = _strategy_(exit=(-0.1, 0.1))
    actions = strategy._control_(_update_(buys=[_position_(8000.0, True)]), 0.05)
    assert len(actions) == 1 and isinstance(actions[0], OpenSellPositionActionAPI)
    assert actions[0].Volume == 8000.0
    assert strategy._control_(_update_(), 0.05) is None

def test_one_sided_threshold_constrains_only_that_side():
    """A threshold with one bound blocks only the signals on that side."""
    strategy = _strategy_(entry=(None, 0.4))
    assert strategy.DirectionalEntryThreshold == (None, 0.4)
    assert strategy._control_(_update_(), 0.25) is None
    assert isinstance(strategy._control_(_update_(), -0.25)[0], OpenSellPositionActionAPI)

def test_every_position_is_opened_as_normal():
    """Every position the strategy opens has the normal type."""
    strategy = _strategy_()
    assert strategy._control_(_update_(), 0.7)[0].PositionType.name == "Normal"
    assert strategy._control_(_update_(buys=[_position_(8000.0, True)]), -0.7)[0].PositionType.name == "Normal"

def test_strategy_owns_no_rule_based_risk_machine():
    """The strategy has no risk machine, has a signal machine and is not an NNFX strategy."""
    strategy = _strategy_()
    assert strategy.risk_management() is None
    assert isinstance(strategy.signal_management(), MachineAPI)
    assert not isinstance(strategy, NNFXStrategyAPI)

def test_step_records_transition_reward_and_learns():
    """While training, a step after the first records the transition with its log-return reward and triggers learning."""
    strategy = _strategy_(action=0.5, training=True)
    strategy._step_(_update_(equity=10000.0))
    assert strategy._agent_.transitions == []
    strategy._step_(_update_(equity=10050.0))
    assert len(strategy._agent_.transitions) == 1
    _, _, reward, _, done = strategy._agent_.transitions[0]
    assert abs(reward - math.log(10050.0 / 10000.0)) < 1e-9 and done is False
    assert strategy._agent_.learned >= 1

def test_step_does_not_record_when_not_training():
    """Outside training a step records no transition and does not learn."""
    strategy = _strategy_(action=0.5, training=False)
    strategy._step_(_update_(equity=10000.0))
    strategy._step_(_update_(equity=10100.0))
    assert strategy._agent_.transitions == [] and strategy._agent_.learned == 0

def test_neutral_reward_off_by_default_matches_raw_log_return():
    """By default the reward is the raw equity log return."""
    strategy = _strategy_(action=0.5, training=True)
    assert strategy._neutralize_reward_ is False
    strategy._step_(_update_(equity=10000.0, sells=[_position_(10000.0, False)]))
    strategy._step_(_update_(equity=10100.0, close=1.089))
    _, _, reward, _, _ = strategy._agent_.transitions[0]
    assert abs(reward - math.log(10100.0 / 10000.0)) < 1e-9

def test_neutral_reward_subtracts_held_exposure_times_market_return():
    """A neutralized reward subtracts the held exposure times the market log return from the equity log return."""
    strategy = _strategy_(action=0.5, training=True, neutralize=True)
    assert strategy._neutralize_reward_ is True
    strategy._step_(_update_(equity=10000.0, close=1.10, sells=[_position_(10000.0, False)]))
    assert abs(strategy._previous_exposure_ - (-1.10)) < 1e-9
    strategy._step_(_update_(equity=10100.0, close=1.089))
    _, _, reward, _, _ = strategy._agent_.transitions[0]
    hedge = -1.10 * math.log(1.089 / 1.10)
    assert abs(reward - (math.log(10100.0 / 10000.0) - hedge)) < 1e-9

def test_neutral_reward_flat_bar_has_no_hedge():
    """A neutralized reward has nothing to subtract when no position was held."""
    strategy = _strategy_(action=0.5, training=True, neutralize=True)
    strategy._step_(_update_(equity=10000.0, close=1.10))
    assert strategy._previous_exposure_ == 0.0
    strategy._step_(_update_(equity=10000.0, close=1.089))
    _, _, reward, _, _ = strategy._agent_.transitions[0]
    assert reward == 0.0

def test_initialize_resets_episode_state():
    """Initializing clears the previous observation, action and equity and resets the agent."""
    strategy = _strategy_(action=0.5, training=True)
    strategy._step_(_update_())
    strategy._initialize_(None)
    assert strategy._previous_observation_ is None
    assert strategy._previous_action_ is None
    assert strategy._previous_equity_ is None
    assert strategy._agent_.resets == 1

def test_ddpg_builds_agent_and_regularization_is_parameter_driven():
    """The strategy builds a DDPG agent whose actor regularization comes from the parameters."""
    from Library.Model import DDPGAgentAPI
    DDPGStrategyAPI.Agent = None
    DDPGStrategyAPI.Training = False
    money = Parameter({"RiskPercentage": [1.0], "ATRScale": [1.5]}, ".")
    agent = {"ActorLearningRate": [0.0001], "CriticLearningRate": [0.001], "SoftUpdate": [0.001], "HiddenShape1": [400], "HiddenShape2": [300], "MemorySize": [1000000], "BatchSize": [64], "DiscountFactor": [0.99], "GradientClip": [1.0]}
    common = {"DirectionalEntryThreshold": None, "DirectionalExitThreshold": None, "ObservationWindow": [1], "NormalizeWindow": [200]}
    technical = _technical_()
    ddpg = DDPGStrategyAPI(money_management=money, risk_management=None, signal_management=Parameter({**common, **agent, "ActorRegularization": [0.0]}, "."), technical_management=technical, fundamental_management=Parameter({}, "."), sentimental_management=Parameter({}, "."), portfolio_management=Parameter({}, "."))
    rddpg = DDPGStrategyAPI(money_management=money, risk_management=None, signal_management=Parameter({**common, **agent, "ActorRegularization": [0.01]}, "."), technical_management=technical, fundamental_management=Parameter({}, "."), sentimental_management=Parameter({}, "."), portfolio_management=Parameter({}, "."))
    assert isinstance(ddpg._agent_, DDPGAgentAPI)
    assert ddpg._agent_.actor_regularization == 0.0 and rddpg._agent_.actor_regularization == 0.01
    assert ddpg._observation_.shape() == 30

def test_saving_records_the_observation_layout_beside_the_weights(tmp_path, monkeypatch):
    """Saving writes the agent weights and the observation layout file beside them."""
    monkeypatch.setattr(_FakeDDPG_, "Weights", tmp_path)
    strategy = _strategy_(training=True)
    strategy.save()
    assert strategy._agent_.saved == 1 and strategy._agent_.loaded == 0
    assert read_json(tmp_path / DDPGStrategyAPI.LAYOUT) == {"Account": True, "Momentum": ["MOMFast", "MOMMedium", "MOMSlow"], "Overlap": [], "Shape": 30, "Window": 1}

def test_loading_with_the_recorded_layout_is_silent(tmp_path, monkeypatch):
    """Loading weights whose recorded layout matches loads the agent without a warning."""
    messages = _captured_(monkeypatch)
    monkeypatch.setattr(_FakeDDPG_, "Weights", tmp_path)
    _strategy_(training=True).save()
    strategy = _strategy_()
    assert strategy._agent_.loaded == 1 and messages == []

def test_loading_with_a_reordered_technical_management_refuses(tmp_path, monkeypatch):
    """Loading weights recorded for another feature order raises a `ValueError` showing both orders."""
    monkeypatch.setattr(_FakeDDPG_, "Weights", tmp_path)
    _strategy_(training=True).save()
    with pytest.raises(ValueError) as refusal:
        _strategy_(technical=_reordered_())
    assert "Momentum Recorded [MOMFast MOMMedium MOMSlow] · Built [MOMSlow MOMMedium MOMFast]" in str(refusal.value)

def test_loading_legacy_weights_warns_and_still_loads(tmp_path, monkeypatch):
    """Weights without a recorded layout load with an unverified warning."""
    messages = _captured_(monkeypatch)
    monkeypatch.setattr(_FakeDDPG_, "Weights", tmp_path)
    strategy = _strategy_()
    assert strategy._agent_.loaded == 1
    assert messages == [f"Weights Load: Unverified · No observation layout recorded · {tmp_path}"]