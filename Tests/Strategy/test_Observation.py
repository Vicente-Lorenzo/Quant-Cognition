"""Tests of the observation encoders: the DDPG feature layout and scaling, frame stacking, and the generic `ObservationAPI` base."""
import math
from datetime import datetime
from types import SimpleNamespace

from Library.Database.Dataframe import np
from Library.Market.Price import Direction
from Library.Strategy.Hybrid.DDPG import DDPGNormalizationAPI, DDPGObservationAPI
from Library.Strategy.Model.Normalizer import NormalizerAPI
from Library.Strategy.Model.Observation import ObservationAPI

def _reference_(volume=9000.0):
    """Builds a reference-volume function that always returns the same volume.

    Args:
        volume: The reference volume.

    Returns:
        A function taking an update and returning the volume.
    """
    return lambda update: volume

def _encoder_(reference=None, momentum_features=("MOMFast", "MOMMedium", "MOMSlow"), overlap_features=(), normalize_window=200, window=1):
    """Builds a DDPG observation encoder, defaulting to a constant reference volume.

    Args:
        reference: The reference-volume function, or `None` for the default one.
        momentum_features: The momentum indicator names.
        overlap_features: The overlap indicator names.
        normalize_window: The normalization window.
        window: The number of stacked frames.

    Returns:
        The encoder.
    """
    return DDPGObservationAPI(reference=reference if reference is not None else _reference_(), momentum_features=momentum_features, overlap_features=overlap_features, normalize_window=normalize_window, window=window)

def _indicator_(value, window=1, previous=None):
    """Builds an indicator stub whose last value is fixed.

    Args:
        value: The current value.
        window: The indicator window.
        previous: The value one bar back, or `None` to repeat the current value.

    Returns:
        A namespace shaped like an indicator.
    """
    return SimpleNamespace(Result=SimpleNamespace(last=lambda shift=0: value if shift == 0 or previous is None else previous), Window=window)

def _position_(volume, long, entry=10000.0, net=0.0, drawdown=0.0, runup=0.0, uid=1):
    """Builds a position stub with its volume, direction and PnL statistics.

    Args:
        volume: The position volume.
        long: True for a buy position and False for a sell.
        entry: The balance at entry.
        net: The net PnL.
        drawdown: The maximum equity drawdown PnL.
        runup: The maximum equity run-up PnL.
        uid: The position ID.

    Returns:
        A namespace shaped like a position.
    """
    return SimpleNamespace(Volume=volume, Direction=Direction.Buy if long else Direction.Sell, UID=uid, EntryBalance=entry, NetPnL=SimpleNamespace(PnL=net), MaxEquityDrawdownPnL=SimpleNamespace(PnL=drawdown), MaxEquityRunupPnL=SimpleNamespace(PnL=runup))

def _update_(open=1.10, high=1.13, low=1.09, close=1.11, volume=5000.0, atr=0.01, rv=0.008, buys=None, sells=None, balance=10000.0, initial=10000.0, equity=10000.0, drawdown=0.0, runup=0.0, when=datetime(2020, 6, 15, 13, 30, 0), extra=None):
    """Builds a bar update stub with a bar, ATR and fast realized-volatility indicators, a book with positions, and optional extra indicators.

    Args:
        open: The open bid price.
        high: The high bid price.
        low: The low bid price.
        close: The close bid price.
        volume: The bar volume.
        atr: The ATR value.
        rv: The fast realized-volatility value.
        buys: The open buy positions.
        sells: The open sell positions.
        balance: The account balance.
        initial: The initial balance.
        equity: The book equity.
        drawdown: The equity drawdown.
        runup: The equity run-up.
        when: The bar timestamp.
        extra: Extra indicators by name, each a value or a tuple of `_indicator_` arguments.

    Returns:
        A namespace shaped like the bar update that the encoder reads.
    """
    technical = SimpleNamespace(ATR=_indicator_(atr), RVFast=_indicator_(rv))
    if extra:
        for key, value in extra.items():
            setattr(technical, key, _indicator_(*value) if isinstance(value, tuple) else _indicator_(value))
    bar = SimpleNamespace(
        Timestamp=SimpleNamespace(DateTime=when),
        OpenPoint=SimpleNamespace(Bid=SimpleNamespace(Price=open)),
        HighPoint=SimpleNamespace(Bid=SimpleNamespace(Price=high)),
        LowPoint=SimpleNamespace(Bid=SimpleNamespace(Price=low)),
        ClosePoint=SimpleNamespace(Bid=SimpleNamespace(Price=close)),
        Volume=volume
    )
    book = SimpleNamespace(
        BuyPositions=buys or [],
        SellPositions=sells or [],
        Account=SimpleNamespace(Balance=balance),
        InitialBalance=initial,
        Equity=equity,
        EquityDrawdown=drawdown,
        EquityRunup=runup,
        Security=SimpleNamespace(Contract=SimpleNamespace(VolumeStep=1000.0, VolumeMin=1000.0, VolumeMax=100000.0))
    )
    return SimpleNamespace(Bar=bar, Technical=technical, Book=book)

def test_an_indicator_of_another_market_gives_the_features_it_would_give_on_the_first():
    """A momentum or an average named `Market.Name` is read from that market's indicators and gives the same features as one of the first market."""
    own, other = _update_(extra={"Pace": (0.02, 4), "Average": (1.10, 1, 1.09)}), _update_()
    other.Technical.Brick = SimpleNamespace(Pace=_indicator_(0.02, 4), Average=_indicator_(1.10, 1, 1.09))
    here = _encoder_(momentum_features=("Pace",), overlap_features=("Average",))._features_(own)
    there = _encoder_(momentum_features=("Brick.Pace",), overlap_features=("Brick.Average",))._features_(other)
    assert here == there and all(value != 0.0 for value, _ in there[-3:])

def test_shape_essential_and_with_moving_averages():
    """The frame size is 30 with the default features and grows with each overlap and momentum feature."""
    assert _encoder_().shape() == 30
    assert _encoder_(overlap_features=("MASlow", "MAMedium", "MAFast")).shape() == 36
    assert _encoder_(momentum_features=("MOMFast",)).shape() == 28

def test_layout_records_the_feature_order_and_composition():
    """The layout records the account flag, the momentum and overlap features, the shape and the window."""
    assert _encoder_().layout() == {"Account": True, "Momentum": ["MOMFast", "MOMMedium", "MOMSlow"], "Overlap": [], "Shape": 30, "Window": 1}
    stacked = DDPGObservationAPI(reference=_reference_(), momentum_features=("MOMSlow", "MOMFast"), overlap_features=("MASlow", "MAFast"), normalize_window=200, window=3, account=False)
    assert stacked.layout() == {"Account": False, "Momentum": ["MOMSlow", "MOMFast"], "Overlap": ["MASlow", "MAFast"], "Shape": 3 * (8 + 1 + 6 + 4 + 2 + 4), "Window": 3}

def test_encode_shape_and_dtype():
    """An encoded observation is a float32 vector of the encoder's shape."""
    observation = _encoder_(reference=_reference_()).encode(_update_())
    assert observation.shape == (30,)
    assert observation.dtype == np.float32

def test_window_stacks_frames_with_repeat_padding():
    """A windowed encoder stacks its frames oldest first, pads the first observation by repeating its frame and starts over after a reset."""
    encoder = _encoder_(reference=_reference_(), window=3)
    assert encoder.shape() == 90
    first = encoder.encode(_update_(close=1.11))
    assert first.shape == (90,) and first.dtype == np.float32
    assert np.array_equal(first[:30], first[30:60]) and np.array_equal(first[30:60], first[60:])
    second = encoder.encode(_update_(close=1.20))
    assert np.array_equal(second[:30], first[:30])
    assert np.array_equal(second[30:60], first[60:])
    assert not np.array_equal(second[60:], first[60:])
    encoder.reset()
    fresh = encoder.encode(_update_(close=1.11))
    assert np.array_equal(fresh[:30], fresh[60:])

def test_timestamp_is_raw_sin_cos():
    """The timestamp features are the raw sine and cosine of the month and weekday."""
    when = datetime(2020, 6, 15, 13, 30, 0)
    observation = _encoder_(reference=_reference_()).encode(_update_(when=when))
    assert abs(observation[0] - math.sin(2.0 * math.pi * (when.month - 1) / 12)) < 1e-6
    assert abs(observation[1] - math.cos(2.0 * math.pi * (when.month - 1) / 12)) < 1e-6
    assert abs(observation[2] - math.sin(2.0 * math.pi * when.weekday() / 7)) < 1e-6

def test_drawdown_and_exposure_are_raw():
    """The drawdown is encoded as is and the exposure as the position volume over the reference volume."""
    observation = _encoder_(reference=_reference_()).encode(_update_(drawdown=-0.05, buys=[_position_(5000.0, True)]))
    assert abs(observation[10] - (-0.05)) < 1e-6
    assert abs(observation[12] - 5000.0 / 9000.0) < 1e-6

def test_flagged_features_zero_on_first_encode():
    """Features that need a previous bar are zero on the first encode."""
    observation = _encoder_(reference=_reference_()).encode(_update_(volume=5000.0))
    assert observation[21] == 0.0
    assert observation[8] == 0.0

def test_market_features_are_vol_scaled_log_moves():
    """The close and open moves are log returns against the previous close, scaled by the realized volatility."""
    encoder = _encoder_(reference=_reference_())
    encoder.encode(_update_(close=1.10))
    observation = encoder.encode(_update_(open=1.105, close=1.11, rv=0.008))
    assert abs(observation[20] - math.log(1.11 / 1.10) / 0.008) < 1e-4
    assert abs(observation[17] - math.log(1.105 / 1.10) / 0.008) < 1e-4

def test_reset_clears_previous_close():
    """Resetting forgets the previous close, so the next move features are zero."""
    encoder = _encoder_(reference=_reference_())
    encoder.encode(_update_(close=1.10))
    encoder.reset()
    observation = encoder.encode(_update_(open=1.105, close=1.11))
    assert observation[17] == 0.0 and observation[20] == 0.0

def test_moving_average_extends_vector():
    """An overlap feature adds two finite values to the observation."""
    encoder = _encoder_(reference=_reference_(), overlap_features=("MA20",))
    observation = encoder.encode(_update_(close=1.11, atr=0.01, extra={"MA20": 1.09}))
    assert observation.shape == (32,)
    assert math.isfinite(float(observation[30])) and math.isfinite(float(observation[31]))

def test_overlap_pair_encodes_distance_and_slope():
    """An overlap feature encodes the close-to-indicator distance and the indicator slope, each scaled by the ATR."""
    encoder = _encoder_(reference=_reference_(), overlap_features=("MA20",))
    update = _update_(close=1.11, atr=0.01)
    update.Technical.MA20 = _indicator_(1.09, previous=1.085)
    features = []
    encoder._indicator_features_(update, features)
    assert abs(features[7][0] - (1.11 - 1.09) / 0.01) < 1e-12 and features[8][1] is True
    assert abs(features[8][0] - (1.09 - 1.085) / 0.01) < 1e-12 and features[8][1] is True

def test_overlap_slope_zero_without_history():
    """The overlap slope is zero when the indicator has no previous value."""
    encoder = _encoder_(reference=_reference_(), overlap_features=("MA20",))
    update = _update_(close=1.11, atr=0.01)
    update.Technical.MA20 = SimpleNamespace(Result=SimpleNamespace(last=lambda shift=0: 1.09 if shift == 0 else None), Window=1)
    features = []
    encoder._indicator_features_(update, features)
    assert features[7][0] > 0.0 and abs(features[8][0]) < 1e-12

def test_spread_is_relative_ask_bid_of_close_tick():
    """The spread feature is the close ask minus bid relative to the bid."""
    encoder = _encoder_(reference=_reference_())
    update = _update_(close=1.1000)
    update.Bar.ClosePoint.Ask = SimpleNamespace(Price=1.1002)
    features = []
    encoder._market_features_(update, features)
    value, standardized = features[5]
    assert abs(value - 0.0002 / 1.1000) < 1e-12 and standardized is True

def test_spread_zero_without_ask():
    """The spread feature is zero when the close has no ask."""
    encoder = _encoder_(reference=_reference_())
    features = []
    encoder._market_features_(_update_(), features)
    assert features[5] == (0.0, True)

def test_position_duration_counts_holds_and_resets():
    """The position duration counts consecutive bars of a held position and resets when the position changes or closes."""
    encoder = _encoder_(reference=_reference_())
    encoder.encode(_update_())
    assert encoder._position_bars_ == 0
    encoder.encode(_update_(buys=[_position_(5000.0, True, uid=1)]))
    encoder.encode(_update_(buys=[_position_(5000.0, True, uid=1)]))
    encoder.encode(_update_(buys=[_position_(5000.0, True, uid=1)]))
    assert encoder._position_bars_ == 3
    encoder.encode(_update_(sells=[_position_(5000.0, False, uid=2)]))
    assert encoder._position_bars_ == 1
    encoder.encode(_update_())
    assert encoder._position_bars_ == 0

def test_momentum_reads_roc_indicator_vol_scaled():
    """A momentum feature is the rate-of-change indicator scaled by the volatility over its window."""
    encoder = _encoder_(reference=_reference_(), momentum_features=("MOM2",))
    observation = encoder.encode(_update_(rv=0.008, extra={"MOM2": (0.016, 2)}))
    assert abs(observation[27] - 0.016 / (0.008 * math.sqrt(2))) < 1e-6

def test_momentum_zero_without_indicator():
    """A momentum feature is zero when its indicator is missing."""
    observation = _encoder_(reference=_reference_(), momentum_features=("MOM2",)).encode(_update_(rv=0.008))
    assert observation[26] == 0.0

def test_vol_regime_is_log_ratio_of_fast_to_slow():
    """The volatility regime is the log ratio of the fast to the slow realized volatility."""
    observation = _encoder_(reference=_reference_()).encode(_update_(rv=0.008, extra={"RVSlow": 0.004}))
    assert abs(observation[25] - math.log(2.0)) < 1e-6

def test_vol_regime_zero_without_slow_indicator():
    """The volatility regime is zero when the slow indicator is missing."""
    observation = _encoder_(reference=_reference_()).encode(_update_(rv=0.008))
    assert observation[25] == 0.0

def test_exposure_bounded_by_reference():
    """The exposure is clipped to the range from -1 to 1."""
    observation = _encoder_(reference=_reference_(9000.0)).encode(_update_(buys=[_position_(5000.0, True)]))
    assert abs(observation[12] - 5000.0 / 9000.0) < 1e-6
    clipped = _encoder_(reference=_reference_(2000.0)).encode(_update_(sells=[_position_(5000.0, False)]))
    assert clipped[12] == -1.0

def test_nan_indicators_encode_finite():
    """Non-finite inputs still encode to a finite observation."""
    observation = _encoder_(reference=_reference_(), overlap_features=("MA20",)).encode(_update_(volume=float("nan"), atr=float("nan"), rv=float("nan"), extra={"MA20": float("nan")}))
    assert np.isfinite(observation).all()

def test_ddpg_encoder_subclasses_generic_bases():
    """The DDPG encoder and normalizer extend the generic observation and normalizer bases."""
    assert issubclass(DDPGObservationAPI, ObservationAPI)
    assert issubclass(DDPGNormalizationAPI, NormalizerAPI)

class _IdentityNormalizer_(NormalizerAPI):
    """A normalizer that returns its input as float32."""

    def transform(self, values, mask):
        """Returns the values unchanged, cast to float32."""
        return values.astype(np.float32)

class _ConstantObservation_(ObservationAPI):
    """An observation encoder whose frame is the update value and its double, standing in for a domain encoder."""

    def _frame_size_(self):
        """Returns the number of features per frame."""
        return 2

    def _features_(self, update):
        """Returns the update value, flagged for standardization, and its double, not flagged."""
        return [(update, True), (update * 2.0, False)]

def test_generic_base_stacks_and_shapes_without_ddpg():
    """The generic base stacks frames, shapes the observation and resets without any DDPG code."""
    encoder = _ConstantObservation_(normalizer=_IdentityNormalizer_(), window=3)
    assert encoder.shape() == 6
    first = encoder.encode(1.0)
    assert first.shape == (6,) and first.dtype == np.float32
    assert np.array_equal(first, np.array([1.0, 2.0, 1.0, 2.0, 1.0, 2.0], dtype=np.float32))
    second = encoder.encode(5.0)
    assert np.array_equal(second[4:], np.array([5.0, 10.0], dtype=np.float32))
    assert np.array_equal(second[:2], np.array([1.0, 2.0], dtype=np.float32))
    encoder.reset()
    fresh = encoder.encode(9.0)
    assert np.array_equal(fresh, np.array([9.0, 18.0, 9.0, 18.0, 9.0, 18.0], dtype=np.float32))