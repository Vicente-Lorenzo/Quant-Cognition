"""The DDPG strategy: a deep deterministic policy gradient agent that sets the net exposure of one security.

Main classes: `DDPGNormalizationAPI` (causal EWMA z-score), `DDPGObservationAPI` (the scale-free observation vector) and `DDPGStrategyAPI`.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import ClassVar, Any, Callable, Union, TYPE_CHECKING

from Library.Database.Dataframe import np
from Library.Engine import MachineAPI
from Library.Indicator.Indicator import IndicatorAPI
from Library.Indicator.Technical.Technical import TechnicalType
from Library.Book import PositionType
from Library.Book.Sizing import calculate_conversion_rate, calculate_fixed_fractional_volume, calculate_normalized_volume
from Library.Protocol.Action import Stream, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import UpdateID, BarUpdateAPI
from Library.Strategy.Markets import MarketsAPI
from Library.Strategy.Model.Normalizer import NormalizerAPI
from Library.Strategy.Model.Observation import ObservationAPI
from Library.Strategy.Model.Reward import RewardAPI, RewardType
from Library.Strategy.Strategy import StrategyAPI
from Library.Utility.IO import read_json, write_json
from Library.Utility.Math import EPSILON
from Library.Utility.Path import inspect_persistent
from Library.Utility.Typing import MISSING

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter
    from Library.Model.Core.Agent import AgentAPI

class DDPGNormalizationAPI(NormalizerAPI):
    """
    DDPG normalizer — causal EWMA z-score (no look-ahead).

    Maintains a per-feature exponential mean/variance and standardizes each flagged
    value with statistics through the PREVIOUS step only (the current value is folded
    in after it is emitted). Features flagged False by the encoder (sin/cos, exposure,
    drawdown) bypass this layer so their natural bounds are preserved.
    """

    def __init__(self, window: int) -> None:
        """
        Sets the EWMA rate of the running statistics.

        Args:
            window: The EWMA span in bars; 0 freezes the statistics.
        """
        self._alpha_ = 1.0 / window if window else 0.0
        self._mean_: Union[np.ndarray, None] = None
        self._variance_: Union[np.ndarray, None] = None

    def reset(self) -> None:
        """Forgets the running mean and variance for a new episode."""
        self._mean_ = None
        self._variance_ = None

    def memory(self) -> dict:
        """Returns the EWMA mean and variance as plain values."""
        return {"Mean": ObservationAPI.plain(self._mean_), "Variance": ObservationAPI.plain(self._variance_)}

    def recall(self, memory: dict) -> None:
        """Restores the EWMA mean and variance saved by memory()."""
        self._mean_ = ObservationAPI.array(memory["Mean"])
        self._variance_ = ObservationAPI.array(memory["Variance"])

    def transform(self, values: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """
        Standardizes the flagged features with the statistics of the previous steps, then folds the frame into them.

        The first frame seeds the statistics and standardizes to 0.0.

        Args:
            values: The raw feature values of the bar.
            mask: Which features to standardize; the others pass through.

        Returns:
            The float32 frame.
        """
        if self._mean_ is None:
            self._mean_ = values.copy()
            self._variance_ = np.zeros_like(values)
            return np.where(mask, 0.0, values).astype(np.float32)
        standardized = (values - self._mean_) / np.sqrt(self._variance_ + EPSILON)
        output = np.where(mask, standardized, values)
        delta = values - self._mean_
        mean = self._mean_ + self._alpha_ * delta
        variance = (1.0 - self._alpha_) * (self._variance_ + self._alpha_ * delta * delta)
        self._mean_ = np.where(mask, mean, self._mean_)
        self._variance_ = np.where(mask, variance, self._variance_)
        return output.astype(np.float32)

class DDPGObservationAPI(ObservationAPI):
    """
    DDPG observation encoder — the scale-free, transferable observation vector.

    Defines the DDPG feature design (calendar, wealth trajectory, open-trade state,
    bar geometry, and dimensionless technicals) with two normalization layers. The
    guiding principle is invariance to price level, volatility regime, and account
    size, so the agent learns patterns rather than the idiosyncrasies of one security.
    Layer 1 is the per-feature causal encoding below (log-returns, ratios, vol-scaling,
    sin/cos), which makes every feature dimensionless; layer 2 is the rolling EWMA
    z-score (DDPGNormalizationAPI) applied by the base over the unbounded features.

    The encoder consumes technical primitives by role. The realized-volatility and
    ATR proxies (_REALIZED_FAST_, _REALIZED_SLOW_, _ATR_) are its fixed contract with
    the technical layer. The momentum and overlap features are the strategy's momentum
    and overlap indicators (discovered from TechnicalManagement by type), each read by
    name; the momentum lookback is read from the indicator itself.

    Feature groups, in canonical order:

      Timestamp (8) — calendar cyclicality. sin/cos pairs of Month/Weekday/Hour/Minute.
      Account (4)   — wealth trajectory, scale-free. Balance and Equity as returns from
                      initial capital; EquityDrawdown (bounded [-1, 0], bypass) and
                      EquityRunup.
      Position (5)  — open-trade state, scale-free. Signed exposure (volume divided by
                      the order sizer's reference volume, the risk-sized volume a full
                      action trades, bounded [-1, 1], bypass);
                      unrealized return, max drawdown and max runup as fractions of the
                      entry balance; duration as ln(1 + bars held).
      Market (6)    — bar geometry and microstructure, Bid series. Gap/High/Low/Close as
                      vol-scaled log-moves vs the previous close; Volume as ln(1 + V);
                      Spread as the relative quote spread of the close tick.
      Indicator     — dimensionless technicals: ATR/Close, the RV_fast level, the
                      volatility regime ln(RV_fast / RV_slow), and the Efficiency Ratio
                      (net move over summed absolute moves, bounded [0, 1], bypass — it
                      separates trending from ranging regimes); then one momentum feature
                      per momentum indicator (value / (RV_fast * sqrt(lookback))) and one
                      feature pair per overlap indicator: the distance
                      (Close - value) / ATR and the differential slope
                      (value - value_prev) / ATR (the trend state and its drift).
    """

    _REALIZED_FAST_ = "RVFast"
    _REALIZED_SLOW_ = "RVSlow"
    _ATR_ = "ATR"
    _EFFICIENCY_ = "ER"

    def __init__(self, reference: Callable[[BarUpdateAPI], float], momentum_features: tuple, overlap_features: tuple, normalize_window: int, window: int, account: bool = True) -> None:
        """
        Stores the feature design and the sizer the exposure is measured against.

        Args:
            reference: Returns the volume of a full action, which scales the signed exposure feature.
            momentum_features: The names of the momentum indicators, one feature each.
            overlap_features: The names of the overlap indicators, two features each.
            normalize_window: The EWMA span of the normalizer.
            window: The number of frames stacked in an observation.
            account: Whether the account and open-trade features are included.
        """
        super().__init__(normalizer=DDPGNormalizationAPI(normalize_window), window=window)
        self._reference_ = reference
        self._account_state_ = account
        self._momentum_features_ = tuple(momentum_features)
        self._overlap_features_ = tuple(overlap_features)
        self._previous_close_: Union[float, None] = None
        self._position_uid_ = None
        self._position_bars_: int = 0

    def _reset_state_(self) -> None:
        """Forgets the previous close and the tracked position."""
        self._previous_close_ = None
        self._position_uid_ = None
        self._position_bars_ = 0

    def _memory_(self) -> dict:
        """
        Returns the encoder's own running state as plain values.

        Returns:
            The previous close, the tracked position and the bars it has been held.
        """
        return {"PreviousClose": self._previous_close_, "PositionUID": self._position_uid_, "PositionBars": self._position_bars_}

    def _recall_(self, memory: dict) -> None:
        """
        Restores the encoder's own running state.

        Args:
            memory: The snapshot taken by `memory`.
        """
        self._previous_close_ = memory["PreviousClose"]
        self._position_uid_ = memory["PositionUID"]
        self._position_bars_ = memory["PositionBars"]

    def _frame_size_(self) -> int:
        """
        Returns the number of features of one bar.

        Returns:
            The sum of the feature groups: timestamp, account (when enabled), position, market and indicator.
        """
        return 8 + (4 if self._account_state_ else 0) + (5 if self._account_state_ else 1) + 6 + 4 + len(self._momentum_features_) + 2 * len(self._overlap_features_)

    @staticmethod
    def _technical_(update: BarUpdateAPI, name: str):
        """
        Finds a technical indicator.

        Args:
            update: The bar update carrying the technicals.
            name: The indicator's name, or `Market.Name` for one of another market.

        Returns:
            The indicator, or None when it is absent.
        """
        market, _, inner = name.rpartition(".")
        return getattr(getattr(update.Technical, market) if market else update.Technical, inner, None)

    @classmethod
    def _indicator_(cls, update: BarUpdateAPI, name: str):
        """
        Reads the latest value of a technical indicator.

        Args:
            update: The bar update carrying the technicals.
            name: The indicator's name, as `_technical_` reads it.

        Returns:
            The latest result, or None when the indicator is absent.
        """
        indicator = cls._technical_(update, name)
        return indicator.Result.last() if indicator is not None else None

    @staticmethod
    def _open_position_(update: BarUpdateAPI):
        """
        Finds the open position the observation describes.

        Args:
            update: The bar update carrying the book.

        Returns:
            The first buy position, else the first sell position, else None.
        """
        buys = update.Book.BuyPositions
        if buys: return buys[0]
        sells = update.Book.SellPositions
        if sells: return sells[0]
        return None

    def _timestamp_features_(self, update: BarUpdateAPI, features: list) -> None:
        """
        Appends the calendar features.

        Args:
            update: The bar update.
            features: The feature list to extend with the sine and cosine of the month, weekday, hour and minute (none standardized).
        """
        moment = update.Bar.Timestamp.DateTime
        for value, period in ((moment.month - 1, 12), (moment.weekday(), 7), (moment.hour, 24), (moment.minute, 60)):
            angle = 2.0 * math.pi * value / period
            features.append((math.sin(angle), False))
            features.append((math.cos(angle), False))

    def _account_features_(self, update: BarUpdateAPI, features: list) -> None:
        """
        Appends the account features.

        Args:
            update: The bar update carrying the book.
            features: The feature list to extend with the balance and equity returns from the initial balance, the equity drawdown
                (bounded, not standardized) and the equity runup.
        """
        book = update.Book
        initial = book.InitialBalance or 0.0
        balance = book.Account.Balance if book.Account and book.Account.Balance is not None else 0.0
        features.append((balance / initial - 1.0 if initial else 0.0, True))
        features.append((book.Equity / initial - 1.0 if initial else 0.0, True))
        features.append((book.EquityDrawdown, False))
        features.append((book.EquityRunup, True))

    def _position_features_(self, update: BarUpdateAPI, features: list) -> None:
        """
        Appends the open-trade features and tracks how long the position has been held.

        Args:
            update: The bar update carrying the book.
            features: The feature list to extend with the signed exposure (bounded, not standardized) and, when the account features are on,
                the unrealized return, the maximum drawdown and runup as fractions of the entry balance and the log of the bars held.
        """
        position = self._open_position_(update)
        if position is None:
            self._position_uid_ = None
            self._position_bars_ = 0
            features.append((0.0, False))
            if not self._account_state_: return
            features.append((0.0, True))
            features.append((0.0, True))
            features.append((0.0, True))
            features.append((0.0, True))
            return
        if position.UID != self._position_uid_:
            self._position_uid_ = position.UID
            self._position_bars_ = 1
        else:
            self._position_bars_ += 1
        signed = position.Direction.value * position.Volume
        maximum = self._reference_(update)
        entry = position.EntryBalance or 0.0
        net = position.NetPnL.PnL if position.NetPnL and position.NetPnL.PnL is not None else 0.0
        drawdown = position.MaxEquityDrawdownPnL.PnL if position.MaxEquityDrawdownPnL and position.MaxEquityDrawdownPnL.PnL is not None else 0.0
        runup = position.MaxEquityRunupPnL.PnL if position.MaxEquityRunupPnL and position.MaxEquityRunupPnL.PnL is not None else 0.0
        features.append((max(-1.0, min(1.0, signed / maximum)) if maximum else 0.0, False))
        if not self._account_state_: return
        features.append((net / entry if entry else 0.0, True))
        features.append((drawdown / entry if entry else 0.0, True))
        features.append((runup / entry if entry else 0.0, True))
        features.append((math.log1p(self._position_bars_), True))

    def _market_features_(self, update: BarUpdateAPI, features: list) -> None:
        """
        Appends the bar geometry and microstructure features.

        Args:
            update: The bar update.
            features: The feature list to extend with the open, high, low and close log-moves against the previous close scaled by the fast
                realized volatility, the log volume and the relative spread of the close; the previous close is then updated.
        """
        bar = update.Bar
        close_price = bar.ClosePoint.Bid.Price
        realized = self._indicator_(update, self._REALIZED_FAST_)
        sigma = realized if realized and realized > 0.0 else 1.0
        previous = self._previous_close_
        if previous and previous > 0.0:
            features.append((math.log(bar.OpenPoint.Bid.Price / previous) / sigma, False))
            features.append((math.log(bar.HighPoint.Bid.Price / previous) / sigma, False))
            features.append((math.log(bar.LowPoint.Bid.Price / previous) / sigma, False))
            features.append((math.log(close_price / previous) / sigma, False))
        else:
            features.append((0.0, False))
            features.append((0.0, False))
            features.append((0.0, False))
            features.append((0.0, False))
        volume = bar.Volume
        features.append((math.log1p(volume) if volume and volume > 0.0 else 0.0, True))
        ask = getattr(bar.ClosePoint, "Ask", None)
        ask_price = ask.Price if ask is not None else None
        features.append(((ask_price - close_price) / close_price if ask_price and close_price and close_price > 0.0 else 0.0, True))
        self._previous_close_ = close_price

    def _indicator_features_(self, update: BarUpdateAPI, features: list) -> None:
        """
        Appends the dimensionless technical features.

        Args:
            update: The bar update carrying the technicals.
            features: The feature list to extend with ATR over close, the fast realized volatility, the log of the fast over slow volatility,
                the efficiency ratio, one feature per momentum indicator and two per overlap indicator; a missing value counts as 0.0.
        """
        close_price = update.Bar.ClosePoint.Bid.Price
        realized = self._indicator_(update, self._REALIZED_FAST_)
        realized_slow = self._indicator_(update, self._REALIZED_SLOW_)
        atr = self._indicator_(update, self._ATR_)
        sigma = realized if realized and realized > 0.0 else 1.0
        scale = atr if atr and atr > 0.0 else None
        features.append((scale / close_price if scale and close_price and close_price > 0.0 else 0.0, True))
        features.append((realized if realized and realized > 0.0 else 0.0, True))
        features.append((math.log(realized / realized_slow) if realized and realized > 0.0 and realized_slow and realized_slow > 0.0 else 0.0, False))
        efficiency = self._indicator_(update, self._EFFICIENCY_)
        features.append((efficiency if efficiency is not None else 0.0, False))
        for name in self._momentum_features_:
            indicator = self._technical_(update, name)
            momentum = indicator.Result.last() if indicator is not None else None
            span = (getattr(indicator, "Window", 1) or 1) if indicator is not None else 1
            features.append((momentum / (sigma * math.sqrt(span)) if momentum is not None and math.isfinite(momentum) else 0.0, False))
        for name in self._overlap_features_:
            indicator = self._technical_(update, name)
            average = indicator.Result.last() if indicator is not None else None
            previous = indicator.Result.last(1) if indicator is not None else None
            valid = average is not None and math.isfinite(average) and scale
            features.append(((close_price - average) / scale if valid else 0.0, True))
            features.append(((average - previous) / scale if valid and previous is not None and math.isfinite(previous) else 0.0, True))

    def _features_(self, update: BarUpdateAPI) -> list:
        """
        Extracts the features of one bar in the canonical order: timestamp, account, position, market, indicator.

        Args:
            update: The bar update.

        Returns:
            The `(value, standardize)` pairs.
        """
        features: list = []
        self._timestamp_features_(update, features)
        if self._account_state_: self._account_features_(update, features)
        self._position_features_(update, features)
        self._market_features_(update, features)
        self._indicator_features_(update, features)
        return features

    def layout(self) -> dict:
        """
        Describes the observation layout, to check the weights against the encoder that trained them.

        Returns:
            The account flag, the momentum and overlap indicator names and the base layout.
        """
        return {"Account": self._account_state_, "Momentum": list(self._momentum_features_), "Overlap": list(self._overlap_features_), **super().layout()}

class DDPGStrategyAPI(StrategyAPI):
    """
    Trades one security with a DDPG agent: each decision is a signed target exposure the strategy turns into open actions.

    An action in [-1, 1] scales the volume of a full action (the risk-sized volume of one ATR-scaled stop); the strategy trades the difference from its net exposure.
    In training it also rewards, memorizes and learns each step. `Defaults` holds the parameters of the realtime and learning runs; the class attributes
    configure an externally built agent, the weights folder and the learning loop. It sizes by itself, so it has no risk machine.
    """

    Extras: ClassVar[dict] = {
        "SignalManagement": ("Weights", "NeutralizeReward", "NeutralizeScale", "TurnoverCost", "SignalSmoothing", "DecisionInterval", "RewardScale", "RewardClip", "WarmupSteps")
    }
    Defaults: ClassVar[dict] = {
        "Realtime": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': {
                'ATRScale': [1.5],
                'RiskPercentage': [1.0],
            },
            'PortfolioManagement': {
                'PositionMode': ['Netting'],
            },
            'RiskManagement': None,
            'SentimentalManagement': None,
            'SignalManagement': {
                'ActorLearningRate': [0.0001],
                'ActorRegularization': [0.001],
                'BatchSize': [64],
                'CriticLearningRate': [0.001],
                'DirectionalEntryThreshold': None,
                'DirectionalExitThreshold': None,
                'DiscountFactor': [0.9995],
                'GradientClip': [1.0],
                'HiddenShape1': [64],
                'HiddenShape2': [32],
                'MemorySize': [1000000],
                'NormalizeWindow': [200],
                'ObservationWindow': [1],
                'SoftUpdate': [0.001],
                'VolumeEntryThreshold': None,
                'VolumeExitThreshold': None,
                'DecisionSchedule': ['D1'],
                'AccountFeatures': [False],
                'RebalanceThreshold': [0.2],
            },
            'TechnicalManagement': {
                'ATR': ['ATR', 14],
                'ER': ['ER', 120],
                'MAFast': ['SMA', 24],
                'MAMedium': ['SMA', 120],
                'MASlow': ['SMA', 480],
                'MOMFast': ['ROC', 24],
                'MOMMedium': ['ROC', 120],
                'MOMSlow': ['ROC', 480],
                'RVFast': ['RV', 16],
                'RVSlow': ['RV', 480],
                'MOMRegime': ['ROC', 1440],
                'MOMEpoch': ['ROC', 2880],
                'MARegime': ['SMA', 1440],
                'MAEpoch': ['SMA', 2880],
                'MACycle': ['SMA', 4320],
                'MAEra': ['SMA', 5040],
            },
        },
        "Learning": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': {
                'ATRScale': [1.5],
                'RiskPercentage': [1.0],
            },
            'PortfolioManagement': {
                'PositionMode': ['Netting'],
            },
            'RiskManagement': None,
            'SentimentalManagement': None,
            'SignalManagement': {
                'ActorLearningRate': [0.0001],
                'ActorRegularization': [0.001],
                'BatchSize': [64],
                'CriticLearningRate': [0.001],
                'DirectionalEntryThreshold': None,
                'DirectionalExitThreshold': None,
                'DiscountFactor': [0.9995],
                'GradientClip': [1.0],
                'HiddenShape1': [64],
                'HiddenShape2': [32],
                'MemorySize': [1000000],
                'NormalizeWindow': [200],
                'ObservationWindow': [1],
                'SoftUpdate': [0.001],
                'VolumeEntryThreshold': None,
                'VolumeExitThreshold': None,
                'DecisionSchedule': ['D1'],
                'AccountFeatures': [False],
                'RebalanceThreshold': [0.0],
                'WarmupSteps': [3000],
                'RewardScale': [1000.0],
                'RewardClip': [1.0],
            },
            'TechnicalManagement': {
                'ATR': ['ATR', 14],
                'ER': ['ER', 120],
                'MAFast': ['SMA', 24],
                'MAMedium': ['SMA', 120],
                'MASlow': ['SMA', 480],
                'MOMFast': ['ROC', 24],
                'MOMMedium': ['ROC', 120],
                'MOMSlow': ['ROC', 480],
                'RVFast': ['RV', 16],
                'RVSlow': ['RV', 480],
                'MOMRegime': ['ROC', 1440],
                'MOMEpoch': ['ROC', 2880],
                'MARegime': ['SMA', 1440],
                'MAEpoch': ['SMA', 2880],
                'MACycle': ['SMA', 4320],
                'MAEra': ['SMA', 5040],
            },
        },
    }

    Subscription = Stream.BarClosed | Stream.Position | Stream.Trade

    Agent: Union[AgentAPI, None] = None
    Weights: Union[Path, None] = None
    Training: bool = False
    Epochs: int = 1
    Seed: Union[int, None] = None
    Reward: RewardType = RewardType.LogReturn
    RewardScale: float = 1.0
    RewardClip: float = 1.0
    GradientFrequency: int = 1
    GradientSteps: int = 1

    LAYOUT: str = "Observation.json"

    _ACTION_SHAPE_: int = 1
    _DEFAULT_WEIGHTS_: Path = inspect_persistent("Models")

    def __init__(self,
                 money_management: Parameter,
                 risk_management: Parameter,
                 signal_management: Parameter,
                 technical_management: Parameter,
                 fundamental_management: Parameter,
                 sentimental_management: Parameter,
                 portfolio_management: Parameter,
                 market_management: Union[Parameter, None] = None) -> None:
        """
        Reads the agent, reward and observation settings and builds the agent, loading its weights when it only acts.

        Args:
            money_management: The money parameters (`RiskPercentage` and `ATRScale`).
            risk_management: The risk parameters.
            signal_management: The signal parameters: the agent's hyperparameters, the decision schedule, thresholds and reward options.
            technical_management: The technical indicator parameters; the momentum and overlap indicators become observation features.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters.
            market_management: The market declaration; None for the run's own security alone.
        """
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        self._risk_percentage_, = self.MoneyManagement.RiskPercentage
        self._atr_scale_, = self.MoneyManagement.ATRScale
        self._configured_weights_ = self.SignalManagement.first("Weights")
        self._neutralize_reward_ = bool(self.SignalManagement.first("NeutralizeReward", False))
        self._neutralize_scale_ = float(self.SignalManagement.first("NeutralizeScale", 1.0))
        self._turnover_cost_ = float(self.SignalManagement.first("TurnoverCost", 0.0))
        self._signal_smoothing_ = float(self.SignalManagement.first("SignalSmoothing", 0.0))
        self._decision_interval_ = max(1, int(self.SignalManagement.first("DecisionInterval", 1)))
        schedule = self.SignalManagement.first("DecisionSchedule")
        self._decision_schedule_ = str(schedule).upper() if schedule is not None else None
        self._rebalance_threshold_ = float(self.SignalManagement.first("RebalanceThreshold", 0.0))
        self._account_features_enabled_ = bool(self.SignalManagement.first("AccountFeatures", True))
        momentum, overlap = self._observation_features_()
        self._observation_ = DDPGObservationAPI(reference=self._reference_volume_, momentum_features=momentum, overlap_features=overlap, normalize_window=self.SignalManagement.NormalizeWindow[0], window=self.SignalManagement.ObservationWindow[0], account=self._account_features_enabled_)
        self._reward_ = RewardAPI(kind=self.Reward, scale=float(self.SignalManagement.first("RewardScale", self.RewardScale)), clip=float(self.SignalManagement.first("RewardClip", self.RewardClip)))
        self._agent_: AgentAPI = self.Agent if self.Agent is not None else self._create_agent_((self._observation_.shape(),), self._ACTION_SHAPE_)
        if self.Agent is None and not self.Training and (self.Weights is not None or self._configured_weights_ is not None):
            self.load()
        self._clear_()

    def _observation_features_(self) -> tuple:
        """
        Finds the momentum and overlap indicators among the technical parameters.

        Returns:
            The names of the momentum indicators and of the overlap and baseline indicators; one of a market after the first is named `Market.Name`.
        """
        data, momentum, overlap = self.TechnicalManagement.data, [], []
        nested = any(isinstance(section, dict) for section in data.values())
        first = next(iter(self.MarketManagement.data)) if self.MarketManagement else MarketsAPI.DEFAULT
        for market, section in (data.items() if nested else ((first, data),)):
            technical = IndicatorAPI.parse_technical(section)
            for name in section or ():
                indicator = getattr(technical, name, None)
                if indicator is None: continue
                label = name if market == first else f"{market}.{name}"
                if indicator.Type == TechnicalType.Momentum: momentum.append(label)
                elif indicator.Type in (TechnicalType.Overlap, TechnicalType.Baseline): overlap.append(label)
        return tuple(momentum), tuple(overlap)

    def _create_agent_(self, observation_shape: tuple, action_shape: int) -> AgentAPI:
        """
        Builds the DDPG agent from the signal parameters.

        Args:
            observation_shape: The shape of an observation.
            action_shape: The shape of an action.

        Returns:
            The agent, with its weights in the weights folder.
        """
        from Library.Model import DDPGAgentAPI
        return DDPGAgentAPI(
            path=self._weights_path_(),
            input_shape=observation_shape,
            action_shape=action_shape,
            alpha=self.SignalManagement.ActorLearningRate[0],
            beta=self.SignalManagement.CriticLearningRate[0],
            tau=self.SignalManagement.SoftUpdate[0],
            fc1_shape=self.SignalManagement.HiddenShape1[0],
            fc2_shape=self.SignalManagement.HiddenShape2[0],
            memory_size=self.SignalManagement.MemorySize[0],
            batch_size=self.SignalManagement.BatchSize[0],
            gamma=self.SignalManagement.DiscountFactor[0],
            grad_clip=self.SignalManagement.GradientClip[0],
            actor_regularization=self.SignalManagement.ActorRegularization[0],
            warmup=self.SignalManagement.first("WarmupSteps", 0),
            seed=self.Seed
        )

    def _weights_path_(self) -> Path:
        """
        Resolves the folder of the weights.

        Returns:
            The `Weights` attribute, else the configured `Weights` parameter, else the default models folder.
        """
        if self.Weights is not None: return self.Weights
        if self._configured_weights_ is not None: return Path(self._configured_weights_)
        return self._DEFAULT_WEIGHTS_

    def _layout_(self) -> Path:
        """
        Returns the file recording the observation layout the weights were trained with.

        Returns:
            The layout file in the weights folder.
        """
        return self._weights_path_() / self.LAYOUT

    @staticmethod
    def _render_(value: Any) -> str:
        """
        Renders a layout value for an error message.

        Args:
            value: A layout value.

        Returns:
            A list as space-separated items in brackets, anything else as text.
        """
        return f"[{' '.join(map(str, value))}]" if isinstance(value, list) else str(value)

    def _record_(self) -> None:
        """Writes the observation layout next to the weights."""
        write_json(self._layout_(), self._observation_.layout(), safe=False)

    def _verify_(self) -> None:
        """
        Checks the observation layout against the one recorded with the weights.

        A missing record is only warned about.

        Raises:
            ValueError: The layouts differ, naming each differing key.
        """
        path, built = self._layout_(), self._observation_.layout()
        if not path.is_file():
            self._log_.warning(lambda: f"Weights Load: Unverified · No observation layout recorded · {path.parent}")
            return
        recorded = read_json(path, safe=False)
        if recorded == built: return
        differences = " · ".join(f"{key} Recorded {self._render_(recorded.get(key))} · Built {self._render_(built.get(key))}" for key in sorted(recorded.keys() | built.keys()) if recorded.get(key) != built.get(key))
        raise ValueError(f"Observation layout differs from the one the weights were trained with · {path} · {differences}")

    def save(self) -> None:
        """Saves the agent's weights and the observation layout."""
        self._agent_.save()
        self._record_()

    def load(self) -> None:
        """Verifies the observation layout and loads the agent's weights."""
        self._verify_()
        self._agent_.load()

    def _reference_volume_(self, update: BarUpdateAPI) -> float:
        """
        Computes the volume of a full action: the volume a one-ATR-scaled stop risks the configured percentage on.

        Args:
            update: The bar update carrying the book, the ATR and the closing prices.

        Returns:
            The volume, or 0.0 when the ATR or the contract is unusable.
        """
        atr = update.Technical.ATR.Result.last()
        contract = update.Book.Security.Contract
        if not atr or atr <= 0.0 or not contract or not contract.PipSize: return 0.0
        return calculate_fixed_fractional_volume(self._risk_percentage_, self._atr_scale_ * atr / contract.PipSize, update.Book.Account, contract, calculate_conversion_rate(update.Bar.ClosePoint.BidTick.BidQuoteConversion))

    def _target_(self, update: BarUpdateAPI, action: float) -> Union[float, None]:
        """
        Converts an action into a target net volume.

        Args:
            update: The bar update.
            action: The agent's signal in [-1, 1].

        Returns:
            The reference volume times the clipped signal; None when the signal is inside the entry neutral band or there is no reference volume.
        """
        if self._neutral_(action, self.DirectionalEntryThreshold): return None
        reference = self._reference_volume_(update)
        if not reference: return None
        return reference * max(-1.0, min(1.0, action))

    def _control_(self, update: BarUpdateAPI, action: float) -> Union[list, None]:
        """
        Turns a signal into the order that moves the net exposure to its target.

        A signal inside the exit neutral band flattens an open exposure. A move smaller than the minimum volume, or than the rebalance threshold
        times the reference volume, is not traded.

        Args:
            update: The bar update.
            action: The signal in [-1, 1].

        Returns:
            The open action for the difference (a buy for an increase, a sell for a decrease), or None.
        """
        if self._neutral_(action, self.DirectionalExitThreshold) and self._net_exposure_(update): target = 0.0
        else: target = self._target_(update, action)
        if target is None: return None
        contract = update.Book.Security.Contract
        delta = target - self._net_exposure_(update)
        floor = contract.VolumeMin
        if self._rebalance_threshold_ > 0.0:
            reference = self._reference_volume_(update)
            if reference: floor = max(floor, self._rebalance_threshold_ * abs(reference))
        volume = calculate_normalized_volume(abs(delta), contract)
        if abs(delta) < floor or not volume: return None
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=volume, StopLoss=None, TakeProfit=None)] if delta > 0.0 else \
               [OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=volume, StopLoss=None, TakeProfit=None)]

    def risk_management(self) -> None:
        """
        Returns the risk machine.

        Returns:
            None: the strategy sizes and exits through its actions alone.
        """
        return None

    def _hedge_(self, update: BarUpdateAPI, close: float) -> float:
        """
        Computes the market return of the elapsed step to subtract from the reward.

        Args:
            update: The bar update.
            close: The step's closing price.

        Returns:
            The scaled held exposure times the log-return of the close, or 0.0 when the neutralization is off or a price is missing.
        """
        if not self._neutralize_reward_: return 0.0
        held = self._previous_exposure_
        previous_close = self._previous_bar_close_
        if not held or not previous_close or not close or previous_close <= 0.0 or close <= 0.0: return 0.0
        return self._neutralize_scale_ * held * math.log(close / previous_close)

    def _turnover_(self, update: BarUpdateAPI, close: float) -> float:
        """
        Computes the reward penalty for the change in held exposure.

        Args:
            update: The bar update.
            close: The step's closing price.

        Returns:
            The turnover cost times the absolute change in held exposure; 0.0 when the cost is off.
        """
        if self._turnover_cost_ <= 0.0: return 0.0
        return self._turnover_cost_ * abs(self._held_exposure_(update, close) - self._previous_exposure_)

    def _held_exposure_(self, update: BarUpdateAPI, close: float) -> float:
        """
        Measures the held exposure as a multiple of equity.

        Args:
            update: The bar update carrying the book.
            close: The step's closing price.

        Returns:
            The net volume at the close price over the equity; 0.0 without equity or price.
        """
        equity = update.Book.Equity
        if not equity or not close: return 0.0
        return self._net_exposure_(update) * close / equity

    def _bucket_(self, update: BarUpdateAPI) -> Union[tuple, None]:
        """
        Names the decision period a bar falls in.

        Args:
            update: The bar update.

        Returns:
            The ISO week for `W1`, the date for `D1`, the date and the hour block for `H4`, `H8` and `H12` and the date and hour otherwise;
            None when no schedule is set.
        """
        if not self._decision_schedule_: return None
        moment = update.Bar.Timestamp.DateTime
        if self._decision_schedule_ == "W1": return moment.isocalendar()[:2]
        if self._decision_schedule_ == "D1": return (moment.year, moment.month, moment.day)
        span = 4 if self._decision_schedule_ == "H4" else 8 if self._decision_schedule_ == "H8" else 12 if self._decision_schedule_ == "H12" else 1
        return (moment.year, moment.month, moment.day, moment.hour // span)

    def _step_(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Runs one decision step on a closed bar.

        It adds the step reward, and on a new decision period it memorizes the transition, learns (in training) and asks the agent for the next action;
        between decisions it holds the last action. The signal may be smoothed before it is turned into an order.

        Args:
            update: The bar update.

        Returns:
            The actions to run, or None.
        """
        observation = self._observation_.encode(update)
        equity = update.Book.Equity
        close = update.Bar.ClosePoint.Bid.Price
        # The reward of the elapsed step is only needed to train, and only once a previous observation exists
        if self.Training and self._previous_observation_ is not None:
            self._pending_reward_ += self._reward_.reward(equity, self._previous_equity_, self._hedge_(update, close) + self._turnover_(update, close))
        # A decision is taken once per schedule bucket, or every DecisionInterval bars without a schedule; the other bars hold the last action
        bucket = self._bucket_(update)
        decide = bucket != self._decision_bucket_ if bucket is not None else self._decision_index_ % self._decision_interval_ == 0
        if decide:
            self._decision_bucket_ = bucket
            if self.Training and self._previous_observation_ is not None:
                self._agent_.memorize(self._previous_observation_, self._previous_action_, self._pending_reward_, observation, False)
                self._step_index_ += 1
                if self._step_index_ % self.GradientFrequency == 0:
                    for _ in range(self.GradientSteps): self._agent_.learn()
            self._pending_reward_ = 0.0
            action = self._agent_.decide(observation, explore=self.Training)
            self._previous_observation_ = observation
            self._previous_action_ = action
            self._current_action_ = action
        else:
            action = self._current_action_
        self._decision_index_ += 1
        self._previous_equity_ = equity
        self._previous_bar_close_ = close
        self._previous_exposure_ = self._held_exposure_(update, close)
        signal = float(action[0])
        if self._signal_smoothing_ > 0.0:
            previous = self._smoothed_signal_
            signal = signal if previous is None else previous + self._signal_smoothing_ * (signal - previous)
            self._smoothed_signal_ = signal
        return self._emit_(update, self._control_(update, signal), signal)

    def _clear_(self) -> None:
        """Resets the step state: the previous observation, action, equity, close and exposure, the pending reward and the decision counters."""
        self._previous_observation_ = None
        self._previous_action_ = None
        self._previous_equity_: Union[float, None] = None
        self._previous_bar_close_: Union[float, None] = None
        self._previous_exposure_: float = 0.0
        self._smoothed_signal_: Union[float, None] = None
        self._current_action_ = None
        self._pending_reward_: float = 0.0
        self._decision_index_: int = 0
        self._decision_bucket_ = None
        self._step_index_: int = 0

    def _initialize_(self, _: Any) -> None:
        """
        Resets the agent, the encoder, the reward and the step state at the start of execution.

        Args:
            _: The execution update, unused.
        """
        self._agent_.reset()
        self._observation_.reset()
        self._reward_.reset()
        self._clear_()

    def memory(self) -> dict:
        """Returns the strategy's run state, its encoder's and its reward's, as plain values, so a live deployment can save them; the weights are files of their own."""
        bucket = self._decision_bucket_
        return {
            **super().memory(),
            "Observation": self._observation_.memory(),
            "Reward": self._reward_.memory(),
            "PreviousObservation": ObservationAPI.plain(self._previous_observation_),
            "PreviousAction": ObservationAPI.plain(self._previous_action_),
            "PreviousEquity": self._previous_equity_,
            "PreviousBarClose": self._previous_bar_close_,
            "PreviousExposure": self._previous_exposure_,
            "SmoothedSignal": self._smoothed_signal_,
            "CurrentAction": ObservationAPI.plain(self._current_action_),
            "PendingReward": self._pending_reward_,
            "DecisionIndex": self._decision_index_,
            "DecisionBucket": list(bucket) if bucket is not None else None,
            "StepIndex": self._step_index_
        }

    def recall(self, memory: dict) -> None:
        """Restores the run state saved by memory()."""
        super().recall(memory)
        self._observation_.recall(memory["Observation"])
        self._reward_.recall(memory["Reward"])
        self._previous_observation_ = ObservationAPI.array(memory["PreviousObservation"])
        self._previous_action_ = ObservationAPI.array(memory["PreviousAction"])
        self._previous_equity_ = memory["PreviousEquity"]
        self._previous_bar_close_ = memory["PreviousBarClose"]
        self._previous_exposure_ = memory["PreviousExposure"]
        self._smoothed_signal_ = memory["SmoothedSignal"]
        self._current_action_ = ObservationAPI.array(memory["CurrentAction"])
        self._pending_reward_ = memory["PendingReward"]
        self._decision_index_ = memory["DecisionIndex"]
        self._decision_bucket_ = tuple(memory["DecisionBucket"]) if memory["DecisionBucket"] is not None else None
        self._step_index_ = memory["StepIndex"]

    def signal_management(self) -> MachineAPI:
        """
        Builds the signal machine, which decides on every closed bar of the first market after the agent and encoder are reset.

        Returns:
            The signal machine.
        """
        signal_engine = self.machine("Signal Management")

        initialization = signal_engine.state(name="Initialization")
        waiting_signal = signal_engine.state(name="Waiting Signal")
        termination = signal_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, action=self._initialize_, to=waiting_signal, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        waiting_signal.on(event=UpdateID.BarClosed, market=next(iter(self.Markets), MISSING), action=self._step_)
        waiting_signal.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return signal_engine