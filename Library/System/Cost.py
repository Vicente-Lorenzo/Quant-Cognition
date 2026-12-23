"""The costs a backtest charges: `SpreadAPI`, `SlippageAPI`, `CommissionAPI` and `SwapAPI`, one class for each.

Each computes its cost by the type the run chose, from the contract it is given. A new model is a subclass that gives its own `amount`
(a spread its `bounds` too, which decide the ticks worth walking), handed to the engine in place of the type and its numbers.
"""
import math

from random import Random
from typing import Union

from Library.Database.Dataframe import np
from Library.Universe.Contract import CommissionMode, CommissionType, ContractAPI, SlippageType, SpreadType, SwapType
from Library.Utility.Typing import MISSING, Missing

class SpreadAPI:
    """The spread of a run. The bid of a quote always stays and the ask moves, unless the spread is `Accurate`, which leaves both."""

    def __init__(self, type: SpreadType = SpreadType.Accurate, value: Union[float, Missing, None] = MISSING, seed: Union[int, Missing, None] = None) -> None:
        """Keeps the type and its numbers.

        Args:
            type: How the spread is modeled.
            value: The points, the percentage or the markup of the type.
            seed: The seed of a random spread; without one every run draws differently.
        """
        self._type_, self._value_ = type, value or 0.0
        self._seed_: int = seed if isinstance(seed, int) else Random().getrandbits(63)

    @property
    def Accurate(self) -> bool:
        """True when a quote keeps the spread it was stored with; never for a model of one's own."""
        return self._type_ == SpreadType.Accurate and type(self).amount is SpreadAPI.amount

    def amount(self, contract: ContractAPI, ask: float, bid: float, stamp: int) -> float:
        """Computes the spread of a quote, in price.

        Args:
            contract: The contract's terms.
            ask: The stored ask.
            bid: The stored bid.
            stamp: The quote's moment. With the seed it decides a random spread, so a quote has one, however often and by whomever it is looked at.
        """
        match self._type_:
            case SpreadType.Points: return self._value_ * contract.PointSize
            case SpreadType.Percentage: return self._value_ / 100.0 * bid
            case SpreadType.Random: return Random(hash((self._seed_, stamp))).random() * self._value_ * contract.PointSize
            case SpreadType.Markup: return ask - bid + self._value_ * contract.PointSize
            case SpreadType.Off: return 0.0
            case _: return ask - bid

    def bounds(self, contract: ContractAPI, ask: Union[float, np.ndarray], bid: Union[float, np.ndarray]) -> tuple:
        """Bounds the prices of quotes whatever their moments, to tell which ticks can matter.

        Args:
            contract: The contract's terms.
            ask: The stored ask, or an array of them.
            bid: The stored bid, or an array of them.

        Returns:
            The bid, the lowest the ask can be and the highest it can be.
        """
        match self._type_:
            case SpreadType.Points: highest = lowest = bid + self._value_ * contract.PointSize
            case SpreadType.Percentage: highest = lowest = bid + self._value_ / 100.0 * bid
            case SpreadType.Random: lowest, highest = bid, bid + self._value_ * contract.PointSize
            case SpreadType.Markup: highest = lowest = ask + self._value_ * contract.PointSize
            case SpreadType.Off: highest = lowest = bid
            case _: highest = lowest = ask
        return bid, lowest, highest

class SlippageAPI:
    """The slippage of a run: how much worse than its quote a deal is priced. It always costs."""

    def __init__(self, type: SlippageType = SlippageType.Off, value: Union[float, Missing, None] = MISSING, seed: Union[int, Missing, None] = None) -> None:
        """Keeps the type and its numbers.

        Args:
            type: How the slippage is modeled.
            value: The points or the percentage of the type; for `Impact`, the points one lot costs, which grow with the square root of the lots.
            seed: The seed of a random slippage; without one every run draws differently.

        Raises:
            ValueError: If the type has no number, the number no type, or the number is negative.
        """
        if type != SlippageType.Off and (value is MISSING or value is None): raise ValueError(f"Slippage {type.name}: Refused · No value")
        self._type_, self._value_ = type, value or 0.0
        if self._value_ < 0.0: raise ValueError(f"Slippage {self._value_:g}: Refused · It always costs")
        if type == SlippageType.Off and self._value_: raise ValueError(f"Slippage {self._value_:g}: Refused · No type")
        self._seed_: int = seed if isinstance(seed, int) else Random().getrandbits(63)

    @property
    def Off(self) -> bool:
        """True when a deal gets the price of its quote; never for a model of one's own."""
        return self._type_ == SlippageType.Off and type(self).amount is SlippageAPI.amount

    def amount(self, contract: ContractAPI, volume: float, price: float, stamp: int) -> float:
        """Computes the slippage of a deal, in price.

        Args:
            contract: The contract's terms.
            volume: The deal's volume in units.
            price: The price of the quote.
            stamp: The deal's moment, which with the seed and the volume decides a random slippage.
        """
        match self._type_:
            case SlippageType.Points: return self._value_ * contract.PointSize
            case SlippageType.Percentage: return self._value_ / 100.0 * price
            case SlippageType.Random: return Random(hash((self._seed_, stamp, volume))).random() * self._value_ * contract.PointSize
            case SlippageType.Impact: return self._value_ * math.sqrt(contract.lots(volume)) * contract.PointSize
            case _: return 0.0

class CommissionAPI:
    """The commission of a run, charged on every deal."""

    def __init__(self, type: CommissionType = CommissionType.Accurate, value: Union[float, Missing, None] = MISSING) -> None:
        """Keeps the type and its number.

        Args:
            type: How the commission is modeled.
            value: The points, the percentage or the amount of the type.
        """
        self._type_, self._value_ = type, value or 0.0

    @property
    def Accurate(self) -> bool:
        """True when the contract's own terms are charged, its minimum included; never for a model of one's own."""
        return self._type_ == CommissionType.Accurate and type(self).amount is CommissionAPI.amount

    def amount(self, contract: ContractAPI, volume: float, price: float, base: float, quote: float, minimum: float = 0.0) -> float:
        """Computes the commission of a deal in the account's asset.

        Args:
            contract: The contract's terms.
            volume: The deal's volume in units.
            price: The deal's price.
            base: The base asset's rate.
            quote: The quote asset's rate.
            minimum: The least the contract charges.

        Returns:
            The commission, negative; under `Accurate`, by the contract's mode and never smaller in size than the minimum.
        """
        match self._type_:
            case CommissionType.Points: return volume * (-self._value_ * contract.PointSize) * quote
            case CommissionType.Percentage: return -self._value_ / 100.0 * volume * price * quote
            case CommissionType.Amount: return -self._value_
            case CommissionType.Units: return -self._value_ * volume
            case CommissionType.Lots: return -self._value_ * contract.lots(volume)
            case CommissionType.Off: return 0.0
        rate, amount = contract.Commission or 0.0, 0.0
        if rate:
            match contract.CommissionMode:
                case CommissionMode.BaseAssetPerMillionVolume: amount = volume * (-rate / 1_000_000) * base
                case CommissionMode.BaseAssetPerOneLot: amount = contract.lots(volume) * -rate * base
                case CommissionMode.PercentageOfVolume: amount = -rate / 100.0 * volume * price * quote
                case CommissionMode.QuoteAssetPerOneLot: amount = contract.lots(volume) * -rate * quote
        return min(amount, -minimum)

class SwapAPI:
    """The swap of a run, charged on what is held at each roll of the contract."""

    def __init__(self, type: SwapType = SwapType.Accurate, long: Union[float, Missing, None] = MISSING, short: Union[float, Missing, None] = MISSING) -> None:
        """Keeps the type and its numbers.

        Args:
            type: How the swap is modeled.
            long: The number of the type for a buy.
            short: The number for a sell.
        """
        self._type_, self._long_, self._short_ = type, long or 0.0, short or 0.0

    def amount(self, contract: ContractAPI, long: bool, volume: float, price: float, days: int, quote: float) -> float:
        """Computes the swap of one roll for a position, in the account's asset.

        Args:
            contract: The contract's terms.
            long: Whether the position is a buy.
            volume: The position's volume in units.
            price: The price the percentage applies to.
            days: The days the roll charges.
            quote: The quote asset's rate.
        """
        rate = self._long_ if long else self._short_
        match self._type_:
            case SwapType.Points: return volume * rate * contract.PointSize * days * quote
            case SwapType.Percentage: return volume * price * (rate / 100.0) * (days / 365.0) * quote
            case SwapType.Amount: return rate * days
            case SwapType.Lots: return rate * contract.lots(volume) * days
            case SwapType.Off: return 0.0
            case _: return contract.swap(long, volume, price, days) * quote