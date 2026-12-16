"""A profit or loss with what it is measured against: `PnLAPI` derives returns, percentages and annualized figures from a P&L, a reference balance and a duration."""
from typing import Union
from dataclasses import dataclass, field

from Library.Database.Dataclass import DataclassAPI
from Library.Market.Price import Direction
from Library.Statistic.Metric import (
    calculate_annualized_log_return,
    calculate_annualized_return,
    calculate_log_percentage,
    calculate_log_return,
    calculate_log_value,
    calculate_percentage,
    calculate_pnl_return
)
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class PnLAPI(DataclassAPI):
    """
    A P&L with its reference balance and the seconds it took.

    Attributes:
        PnL: The profit or loss.
        Reference: The balance the return is measured against.
        Duration: The time the P&L took, in seconds.
    """

    PnL: float = field(init=True, repr=True)
    Reference: Union[float, None] = field(default=None, init=True, repr=True)
    Duration: Union[float, None] = field(default=None, init=True, repr=True)

    @property
    def UID(self) -> float:
        """Returns the P&L, so the record has the key a datapoint has."""
        return self.PnL
    @UID.setter
    def UID(self, value) -> None:
        """Sets the P&L; MISSING is ignored."""
        if value is not MISSING: self.PnL = value

    @property
    def LogPnL(self) -> Union[float, None]:
        """Returns the log of the P&L."""
        return calculate_log_value(self.PnL)

    @property
    def Direction(self) -> Direction:
        """Returns the direction of the P&L."""
        return Direction.calculate(self.PnL)

    @property
    def Return(self) -> Union[float, None]:
        """Returns the P&L over the reference."""
        return calculate_pnl_return(self.PnL, self.Reference)

    @property
    def LogReturn(self) -> Union[float, None]:
        """Returns the log return."""
        return calculate_log_return(self.Return)

    @property
    def Percentage(self) -> Union[float, None]:
        """Returns the return in percent."""
        return calculate_percentage(self.Return)

    @property
    def LogPercentage(self) -> Union[float, None]:
        """Returns the log return in percent."""
        return calculate_log_percentage(self.LogReturn)

    @property
    def AnnualizedReturn(self) -> Union[float, None]:
        """Returns the return annualized over the duration, None without a positive duration."""
        ret = self.Return
        if ret is None or not self.Duration or self.Duration <= 0.0: return None
        return calculate_annualized_return(ret, self.Duration)

    @property
    def AnnualizedLogReturn(self) -> Union[float, None]:
        """Returns the log return annualized over the duration, None without a positive duration."""
        log_ret = self.LogReturn
        if log_ret is None or not self.Duration or self.Duration <= 0.0: return None
        return calculate_annualized_log_return(log_ret, self.Duration)

    @property
    def AnnualizedPercentage(self) -> Union[float, None]:
        """Returns the annualized return in percent."""
        return calculate_percentage(self.AnnualizedReturn)

    @property
    def AnnualizedLogPercentage(self) -> Union[float, None]:
        """Returns the annualized log return in percent."""
        return calculate_log_percentage(self.AnnualizedLogReturn)