"""
Position sizing: `SizingMode` and the `calculate_*_volume` functions that turn a risk rule into a volume.

Each function takes the rate from its own currency to the account's and returns a volume within the contract's
limits, 0 when an input makes the rule undefined.
"""
from __future__ import annotations

import math
from typing import Any, Callable, TYPE_CHECKING

from Library.Utility.Enumeration import EnumerationAPI

if TYPE_CHECKING:
    from Library.Universe.Contract import ContractAPI
    from Library.Book.Account import AccountAPI

class SizingMode(EnumerationAPI):
    """How an order's volume is chosen: given directly, as a share of the balance or from a risk."""

    Volume = 0
    Balance = 1
    Risk = 2

def calculate_conversion_rate(conversion: Any) -> float:
    """
    Reads a conversion rate from a price or a number.

    Args:
        conversion: A price object with a `Price`, or the rate itself.

    Returns:
        The rate.

    Raises:
        ValueError: The rate is missing or not positive.
    """
    rate = getattr(conversion, "Price", conversion)
    if rate is None or not rate > 0.0: raise ValueError(f"Conversion Rate: Failed · Due to no rate ({rate})")
    return float(rate)

def calculate_normalized_volume(volume: float, contract: ContractAPI, apply: Callable[[float], int] = math.floor) -> float:
    """
    Rounds a volume to the contract's step and limits.

    Args:
        volume: The volume.
        contract: The contract; the volume is returned as it is without step and limits.
        apply: The rounding of the number of steps, down by default.
    """
    if not contract or not contract.VolumeStep or not contract.VolumeMin or not contract.VolumeMax: return volume
    normalized = apply(volume / contract.VolumeStep) * contract.VolumeStep
    return max(contract.VolumeMin, min(normalized, contract.VolumeMax))

def calculate_fixed_amount_volume(amount: float, sl_pips: float, contract: ContractAPI, quote_conversion: float = 1.0) -> float:
    """
    Sizes a position so that hitting the stop loss costs a fixed amount.

    Args:
        amount: The amount at risk, in the account currency.
        sl_pips: The distance to the stop loss in pips.
        contract: The contract.
        quote_conversion: The rate from the quote currency to the account's.
    """
    if not contract or not sl_pips or not contract.PipSize or not quote_conversion: return 0.0
    return amount / (sl_pips * contract.PipSize * quote_conversion)

def calculate_fixed_fractional_volume(risk_percentage: float, sl_pips: float, account: AccountAPI, contract: ContractAPI, quote_conversion: float = 1.0) -> float:
    """
    Sizes a position so that hitting the stop loss costs a share of the balance.

    Args:
        risk_percentage: The share of the balance at risk, in percent.
        sl_pips: The distance to the stop loss in pips.
        account: The account.
        contract: The contract.
        quote_conversion: The rate from the quote currency to the account's.
    """
    if not account or not account.Balance: return 0.0
    amount = account.Balance * (risk_percentage / 100.0)
    volume = calculate_fixed_amount_volume(amount, sl_pips, contract, quote_conversion)
    return calculate_normalized_volume(volume, contract)

def calculate_notional_volume(percentage: float, account: AccountAPI, contract: ContractAPI, base_conversion: float = 1.0) -> float:
    """
    Sizes a position as a share of the balance.

    Args:
        percentage: The share of the balance, in percent.
        account: The account.
        contract: The contract.
        base_conversion: The rate from the base currency to the account's.
    """
    if not account or not account.Balance or not base_conversion: return 0.0
    return calculate_normalized_volume(account.Balance * (percentage / 100.0) / base_conversion, contract)

def calculate_kelly_criterion_volume(win_rate_perc: float, payoff_ratio: float, account: AccountAPI, contract: ContractAPI, sl_pips: float, fractional_kelly: float = 1.0, quote_conversion: float = 1.0) -> float:
    """
    Sizes a position by the Kelly criterion, scaled by a fraction.

    Args:
        win_rate_perc: The win rate in percent.
        payoff_ratio: The average win over the average loss.
        account: The account.
        contract: The contract.
        sl_pips: The distance to the stop loss in pips.
        fractional_kelly: The fraction of the full Kelly stake to risk.
        quote_conversion: The rate from the quote currency to the account's.

    Returns:
        The volume; 0 when the criterion is not positive.
    """
    if not account or not account.Balance or payoff_ratio <= 0.0: return 0.0
    win_rate = win_rate_perc / 100.0
    kelly_perc = win_rate - ((1.0 - win_rate) / payoff_ratio)
    if kelly_perc <= 0.0: return 0.0
    applied_kelly_perc = (kelly_perc * fractional_kelly) * 100.0
    return calculate_fixed_fractional_volume(applied_kelly_perc, sl_pips, account, contract, quote_conversion)

def calculate_volatility_target_volume(target_volatility_perc: float, current_volatility_perc: float, account: AccountAPI, contract: ContractAPI, base_conversion: float) -> float:
    """
    Sizes a position to bring its volatility to a target.

    Args:
        target_volatility_perc: The volatility wanted.
        current_volatility_perc: The volatility of the instrument.
        account: The account.
        contract: The contract.
        base_conversion: The rate from the base currency to the account's.
    """
    if not account or not account.Balance or not current_volatility_perc or not base_conversion or not contract or not contract.LotSize: return 0.0
    target_exposure = account.Balance * (target_volatility_perc / current_volatility_perc)
    return calculate_normalized_volume(target_exposure / base_conversion, contract)

def calculate_risk_parity_volume(inverse_variance: float, total_inverse_variance: float, total_risk_budget_perc: float, account: AccountAPI, contract: ContractAPI, base_conversion: float) -> float:
    """
    Sizes a position by its weight of the inverse variances in a risk budget.

    Args:
        inverse_variance: The inverse variance of the instrument.
        total_inverse_variance: The sum over the instruments.
        total_risk_budget_perc: The share of the balance to allocate, in percent.
        account: The account.
        contract: The contract.
        base_conversion: The rate from the base currency to the account's.
    """
    if not account or not account.Balance or not total_inverse_variance or not base_conversion or not contract or not contract.LotSize: return 0.0
    weight = inverse_variance / total_inverse_variance
    allocated_capital = account.Balance * (total_risk_budget_perc / 100.0) * weight
    return calculate_normalized_volume(allocated_capital / base_conversion, contract)