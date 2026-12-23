"""Incremental equity-curve statistics.

`CurveAPI` follows two feeds of the same account: a stamped track (`record`) that gives the returns, volatilities and ratios, and a stream of raw equity points (`observe`) that gives the drawdowns and run-ups along the path. Every figure is computed lazily from what was fed, folding in only the points added since the last read.
"""
import math
from array import array
from bisect import bisect_left, bisect_right
from datetime import datetime
from typing import Union

from Library.Database.Dataframe import np
from Library.Statistic.Label import (
    CALMARRATIO,
    CALMARRATIOANN,
    DOWNSIDEVOLATILITYANNPERC,
    DOWNSIDEVOLATILITYPERC,
    MAXEQUITYDRAWDOWNPERC,
    MAXEQUITYDRAWDOWNVALUE,
    MAXEQUITYRUNUPPERC,
    MAXEQUITYRUNUPVALUE,
    MEANEQUITYDRAWDOWNPERC,
    MEANEQUITYDRAWDOWNVALUE,
    MEANEQUITYRUNUPPERC,
    MEANEQUITYRUNUPVALUE,
    NETVOLATILITYANNPERC,
    NETVOLATILITYPERC,
    RISKFREERATEPERC,
    SHARPERATIO,
    SHARPERATIOANN,
    SORTINORATIO,
    SORTINORATIOANN,
    STERLINGRATIO,
    STERLINGRATIOANN,
    UPSIDEVOLATILITYANNPERC,
    UPSIDEVOLATILITYPERC
)
from Library.Statistic.Metric import calculate_annualized_return, calculate_annualized_volatility, calculate_duration_seconds
from Library.Utility.Math import EPSILON
from Library.Utility.Typing import MISSING

class CurveAPI:
    """Accumulates an equity curve and reports its return, drawdown, run-up, volatility and risk-adjusted ratios.

    Returns come from the stamped track (`record`), whose last value may still be replaced; drawdowns and run-ups come from the point stream (`observe`). Both are folded in incrementally, with NumPy for large batches and plain loops for small ones, so reading a property after every new point stays cheap.

    Args:
        risk_free: The annual risk-free rate, as a fraction.
    """

    _YEAR_ = 365 * 86400.0
    _BATCH_ = 64

    def __init__(self, risk_free: float = 0.0) -> None:
        """Creates an empty curve.

        Args:
            risk_free: The annual risk-free rate, as a fraction.
        """
        self._risk_free_: float = risk_free
        self._stamps_: list = []
        self._values_: array = array("d")
        self._points_: array = array("d")
        self._observed_: int = 0
        self._counted_: int = 0
        self._peak_: Union[float, None] = None
        self._trough_: Union[float, None] = None
        self._max_drawdown_: float = 0.0
        self._max_drawdown_value_: float = 0.0
        self._max_runup_: float = 0.0
        self._max_runup_value_: float = 0.0
        self._drawdown_sum_: float = 0.0
        self._drawdown_value_sum_: float = 0.0
        self._runup_sum_: float = 0.0
        self._runup_value_sum_: float = 0.0
        self._settled_: int = 0
        self._sum_: float = 0.0
        self._squares_: float = 0.0
        self._gains_: float = 0.0
        self._losses_: float = 0.0

    @staticmethod
    def _largest_(current: float, values) -> float:
        """Returns the larger of a running maximum and the maximum of a batch."""
        largest = float(values.max())
        return largest if largest > current else current

    @staticmethod
    def _summed_(current: float, values) -> float:
        """Adds a batch to a running sum in order (a cumulative add, so the result matches a point-by-point loop)."""
        return float(np.add.accumulate(np.concatenate(((current,), values)))[-1])

    @staticmethod
    def _ratio_(numerator: float, denominator: float) -> float:
        """Divides, returning 0 when the denominator is not above `EPSILON`."""
        return numerator / denominator if denominator > EPSILON else 0.0

    def _accumulate_(self, value: float) -> None:
        """Folds one equity point into the peak, trough, drawdown and run-up state.

        Non-finite points are ignored.
        """
        if not math.isfinite(value): return
        self._counted_ += 1
        if self._peak_ is None or value > self._peak_: self._peak_ = value
        if self._trough_ is None or value < self._trough_: self._trough_ = value
        drawdown_value = self._peak_ - value
        runup_value = value - self._trough_
        drawdown = drawdown_value / self._peak_ if self._peak_ else 0.0
        runup = runup_value / self._trough_ if self._trough_ else 0.0
        if drawdown > self._max_drawdown_: self._max_drawdown_ = drawdown
        if drawdown_value > self._max_drawdown_value_: self._max_drawdown_value_ = drawdown_value
        if runup > self._max_runup_: self._max_runup_ = runup
        if runup_value > self._max_runup_value_: self._max_runup_value_ = runup_value
        self._drawdown_sum_ += drawdown
        self._drawdown_value_sum_ += drawdown_value
        self._runup_sum_ += runup
        self._runup_value_sum_ += runup_value

    def _vectorize_(self, count: int) -> None:
        """Folds the unobserved points up to a count into the peak, trough, drawdown and run-up state in one NumPy pass.

        Gives the same state as `_accumulate_` applied point by point.

        Args:
            count: The number of points to have folded in afterwards.
        """
        points = np.frombuffer(self._points_[self._observed_:count], dtype=np.float64)
        points = points[np.isfinite(points)]
        if not points.size: return
        self._counted_ += points.size
        peaks, troughs = np.maximum.accumulate(points), np.minimum.accumulate(points)
        if self._peak_ is not None:
            np.maximum(peaks, self._peak_, out=peaks)
            np.minimum(troughs, self._trough_, out=troughs)
        drawdown_values, runup_values = peaks - points, points - troughs
        drawdowns = np.divide(drawdown_values, peaks, out=np.zeros_like(points), where=peaks != 0.0)
        runups = np.divide(runup_values, troughs, out=np.zeros_like(points), where=troughs != 0.0)
        self._peak_, self._trough_ = float(peaks[-1]), float(troughs[-1])
        self._max_drawdown_ = self._largest_(self._max_drawdown_, drawdowns)
        self._max_drawdown_value_ = self._largest_(self._max_drawdown_value_, drawdown_values)
        self._max_runup_ = self._largest_(self._max_runup_, runups)
        self._max_runup_value_ = self._largest_(self._max_runup_value_, runup_values)
        self._drawdown_sum_ = self._summed_(self._drawdown_sum_, drawdowns)
        self._drawdown_value_sum_ = self._summed_(self._drawdown_value_sum_, drawdown_values)
        self._runup_sum_ = self._summed_(self._runup_sum_, runups)
        self._runup_value_sum_ = self._summed_(self._runup_value_sum_, runup_values)

    def _excurse_(self) -> None:
        """Brings the drawdown and run-up state up to date with the observed points, choosing the vectorized pass for a large backlog."""
        count = len(self._points_)
        if count == self._observed_: return
        # Small backlogs use the plain loop, whose overhead is below NumPy's per-call cost
        if count - self._observed_ > self._BATCH_: self._vectorize_(count)
        else:
            for index in range(self._observed_, count): self._accumulate_(self._points_[index])
        self._observed_ = count

    def _return_(self, index: int) -> float:
        """Computes the return of the track value at an index over the one before it, 0 when that is zero."""
        previous = self._values_[index - 1]
        return self._values_[index] / previous - 1.0 if previous else 0.0

    def _commit_(self, value: float) -> None:
        """Adds one return to the running sums.

        Args:
            value: The return; its square also feeds the upside or the downside sum by sign.
        """
        self._sum_ += value
        self._squares_ += value * value
        if value > 0.0: self._gains_ += value * value
        elif value < 0.0: self._losses_ += value * value

    def _settle_(self) -> None:
        """Folds the returns of the track into the running sums, up to but not including the newest one.

        The newest return is left out because `record` can still replace the last value; `_dispersion_` adds it on the fly.
        """
        # The newest return stays unsettled because the last track value can still be replaced
        target = len(self._values_) - 2
        if target <= self._settled_: return
        if target - self._settled_ > self._BATCH_:
            values = np.frombuffer(self._values_[self._settled_:target + 1], dtype=np.float64)
            previous, current = values[:-1], values[1:]
            returns = np.divide(current, previous, out=np.ones_like(current), where=previous != 0.0) - 1.0
            squares = returns * returns
            self._sum_ = self._summed_(self._sum_, returns)
            self._squares_ = self._summed_(self._squares_, squares)
            self._gains_ = self._summed_(self._gains_, np.where(returns > 0.0, squares, 0.0))
            self._losses_ = self._summed_(self._losses_, np.where(returns < 0.0, squares, 0.0))
        else:
            for index in range(self._settled_ + 1, target + 1): self._commit_(self._return_(index))
        self._settled_ = target

    def _dispersion_(self) -> tuple[int, float, float, float, float]:
        """Computes the dispersion of the track's returns.

        Returns:
            The number of returns, their mean, their sample deviation, the upside semideviation and the downside semideviation (the latter two are root-mean-squares over all returns); zeros when there is no return.
        """
        self._settle_()
        count, total, squares, gains, losses = self._settled_, self._sum_, self._squares_, self._gains_, self._losses_
        if len(self._values_) - 1 > count:
            value = self._return_(len(self._values_) - 1)
            count, total, squares = count + 1, total + value, squares + value * value
            if value > 0.0: gains += value * value
            elif value < 0.0: losses += value * value
        if not count: return 0, 0.0, 0.0, 0.0, 0.0
        mean = total / count
        variance = (squares - total * mean) / (count - 1) if count > 1 else 0.0
        return count, mean, math.sqrt(variance) if variance > 0.0 else 0.0, math.sqrt(gains / count), math.sqrt(losses / count)

    def _periods_(self, count: int, duration: float) -> float:
        """Computes the number of return periods per year.

        Args:
            count: The number of returns.
            duration: The span in seconds.

        Returns:
            The periods per year, 0 for an empty span.
        """
        return count * self._YEAR_ / duration if duration > 0.0 else 0.0

    def _rate_(self, periods: float) -> float:
        """Converts the annual risk-free rate to the rate of one period.

        Args:
            periods: The number of periods per year.
        """
        return (1.0 + self._risk_free_) ** (1.0 / periods) - 1.0 if periods > 0.0 and self._risk_free_ else 0.0

    def _excess_(self, duration: float, annualized: bool) -> float:
        """Computes the return in excess of the risk-free rate.

        Args:
            duration: The span in seconds.
            annualized: True to annualize the return first.

        Returns:
            The total return minus the risk-free growth over the span, or the annualized return minus the annual rate.
        """
        if annualized: return calculate_annualized_return(self.Return, duration) - self._risk_free_
        growth = (1.0 + self._risk_free_) ** (duration / self._YEAR_) - 1.0 if duration > 0.0 and self._risk_free_ else 0.0
        return self.Return - growth

    def _sharpe_(self, duration: float, annualized: bool) -> float:
        """Computes the Sharpe ratio.

        Args:
            duration: The span in seconds.
            annualized: True to scale by the square root of the periods per year.
        """
        count, mean, volatility, _, _ = self._dispersion_()
        periods = self._periods_(count, duration)
        return self._ratio_(mean - self._rate_(periods), volatility) * (math.sqrt(periods) if annualized else 1.0)

    def _sortino_(self, duration: float, annualized: bool) -> float:
        """Computes the Sortino ratio, the excess mean return over the downside semideviation.

        Args:
            duration: The span in seconds.
            annualized: True to scale by the square root of the periods per year.
        """
        count, mean, _, _, downside = self._dispersion_()
        periods = self._periods_(count, duration)
        return self._ratio_(mean - self._rate_(periods), downside) * (math.sqrt(periods) if annualized else 1.0)

    def _calmar_(self, duration: float, annualized: bool) -> float:
        """Computes the Calmar ratio, the excess return over the maximum drawdown.

        Args:
            duration: The span in seconds.
            annualized: True to use the annualized return.
        """
        return self._ratio_(self._excess_(duration, annualized), self.MaxDrawdown)

    def _sterling_(self, duration: float, annualized: bool) -> float:
        """Computes the Sterling ratio, the excess return over the mean drawdown.

        Args:
            duration: The span in seconds.
            annualized: True to use the annualized return.
        """
        return self._ratio_(self._excess_(duration, annualized), self.MeanDrawdown)

    @property
    def RiskFree(self) -> float:
        """The annual risk-free rate, as a fraction."""
        return self._risk_free_
    @RiskFree.setter
    def RiskFree(self, value: float) -> None:
        """Sets the annual risk-free rate; a missing value means zero."""
        self._risk_free_ = value or 0.0

    @property
    def Count(self) -> int:
        """The number of returns on the track (one less than its values)."""
        return max(len(self._values_) - 1, 0)

    @property
    def Stamps(self) -> list:
        """The timestamps of the track."""
        return list(self._stamps_)

    @property
    def Values(self) -> list:
        """The equity values of the track."""
        return self._values_.tolist()

    @property
    def Track(self) -> list:
        """The track as pairs of timestamp and equity."""
        return list(zip(self._stamps_, self._values_))

    @property
    def Start(self) -> Union[datetime, None]:
        """The first timestamp, None when the track is empty."""
        return self._stamps_[0] if self._stamps_ else None

    @property
    def Stop(self) -> Union[datetime, None]:
        """The last timestamp, None when the track is empty."""
        return self._stamps_[-1] if self._stamps_ else None

    @property
    def Duration(self) -> float:
        """The span of the track in seconds, 0 with fewer than two stamps."""
        return calculate_duration_seconds(self._stamps_[0], self._stamps_[-1]) if len(self._stamps_) > 1 else 0.0

    @property
    def Origin(self) -> Union[float, None]:
        """The first equity value, None when the track is empty."""
        return self._values_[0] if self._values_ else None

    @property
    def Value(self) -> Union[float, None]:
        """The latest equity value, None when the track is empty."""
        return self._values_[-1] if self._values_ else None

    @property
    def Return(self) -> float:
        """The total return of the track, 0 when it is empty or starts at zero."""
        return self._values_[-1] / self._values_[0] - 1.0 if self._values_ and self._values_[0] else 0.0

    @property
    def AnnualizedReturn(self) -> float:
        """The total return compounded to a year."""
        return calculate_annualized_return(self.Return, self.Duration)

    @property
    def Peak(self) -> Union[float, None]:
        """The highest observed equity point, None before any."""
        self._excurse_()
        return self._peak_

    @property
    def Trough(self) -> Union[float, None]:
        """The lowest observed equity point, None before any."""
        self._excurse_()
        return self._trough_

    @property
    def Drawdown(self) -> float:
        """The current drawdown of the latest track value from the observed peak, as a fraction."""
        peak, value = self.Peak, self.Value
        return (peak - value) / peak if peak and value is not None and value < peak else 0.0

    @property
    def Runup(self) -> float:
        """The current run-up of the latest track value from the observed trough, as a fraction."""
        trough, value = self.Trough, self.Value
        return (value - trough) / trough if trough and value is not None and value > trough else 0.0

    @property
    def MaxDrawdown(self) -> float:
        """The largest relative drawdown observed, as a fraction."""
        self._excurse_()
        return self._max_drawdown_

    @property
    def MaxDrawdownValue(self) -> float:
        """The largest absolute drawdown observed, in equity units."""
        self._excurse_()
        return self._max_drawdown_value_

    @property
    def MeanDrawdown(self) -> float:
        """The mean relative drawdown over the observed points, as a fraction."""
        self._excurse_()
        return self._drawdown_sum_ / self._counted_ if self._counted_ else 0.0

    @property
    def MeanDrawdownValue(self) -> float:
        """The mean absolute drawdown over the observed points, in equity units."""
        self._excurse_()
        return self._drawdown_value_sum_ / self._counted_ if self._counted_ else 0.0

    @property
    def MaxRunup(self) -> float:
        """The largest relative run-up observed, as a fraction."""
        self._excurse_()
        return self._max_runup_

    @property
    def MaxRunupValue(self) -> float:
        """The largest absolute run-up observed, in equity units."""
        self._excurse_()
        return self._max_runup_value_

    @property
    def MeanRunup(self) -> float:
        """The mean relative run-up over the observed points, as a fraction."""
        self._excurse_()
        return self._runup_sum_ / self._counted_ if self._counted_ else 0.0

    @property
    def MeanRunupValue(self) -> float:
        """The mean absolute run-up over the observed points, in equity units."""
        self._excurse_()
        return self._runup_value_sum_ / self._counted_ if self._counted_ else 0.0

    @property
    def Periods(self) -> float:
        """The number of return periods per year implied by the track."""
        return self._periods_(self.Count, self.Duration)

    @property
    def Mean(self) -> float:
        """The mean return per period."""
        return self._dispersion_()[1]

    @property
    def Volatility(self) -> float:
        """The sample standard deviation of the returns per period."""
        return self._dispersion_()[2]

    @property
    def UpsideVolatility(self) -> float:
        """The upside semideviation of the returns per period."""
        return self._dispersion_()[3]

    @property
    def DownsideVolatility(self) -> float:
        """The downside semideviation of the returns per period."""
        return self._dispersion_()[4]

    @property
    def AnnualizedVolatility(self) -> float:
        """The volatility scaled to a year."""
        return calculate_annualized_volatility(self.Volatility, self.Count, self.Duration)

    @property
    def AnnualizedUpsideVolatility(self) -> float:
        """The upside semideviation scaled to a year."""
        return calculate_annualized_volatility(self.UpsideVolatility, self.Count, self.Duration)

    @property
    def AnnualizedDownsideVolatility(self) -> float:
        """The downside semideviation scaled to a year."""
        return calculate_annualized_volatility(self.DownsideVolatility, self.Count, self.Duration)

    @property
    def SharpeRatio(self) -> float:
        """The Sharpe ratio per period."""
        return self._sharpe_(self.Duration, False)

    @property
    def SharpeRatioAnnualized(self) -> float:
        """The Sharpe ratio scaled to a year."""
        return self._sharpe_(self.Duration, True)

    @property
    def SortinoRatio(self) -> float:
        """The Sortino ratio per period."""
        return self._sortino_(self.Duration, False)

    @property
    def SortinoRatioAnnualized(self) -> float:
        """The Sortino ratio scaled to a year."""
        return self._sortino_(self.Duration, True)

    @property
    def CalmarRatio(self) -> float:
        """The Calmar ratio on the total return."""
        return self._calmar_(self.Duration, False)

    @property
    def CalmarRatioAnnualized(self) -> float:
        """The Calmar ratio on the annualized return."""
        return self._calmar_(self.Duration, True)

    @property
    def SterlingRatio(self) -> float:
        """The Sterling ratio on the total return."""
        return self._sterling_(self.Duration, False)

    @property
    def SterlingRatioAnnualized(self) -> float:
        """The Sterling ratio on the annualized return."""
        return self._sterling_(self.Duration, True)

    @property
    def Last(self) -> Union[float, None]:
        """The equity of the last point, or `None` before the first."""
        return self._values_[-1] if self._values_ else None

    def record(self, stamp: datetime, value: float) -> None:
        """Adds a stamped equity value to the track.

        A value at the stamp of the last one replaces it, so a bar can be updated while it forms.

        Args:
            stamp: The timestamp.
            value: The equity.
        """
        if self._stamps_ and self._stamps_[-1] == stamp: self._values_[-1] = value
        else:
            self._stamps_.append(stamp)
            self._values_.append(value)

    def at(self, stamp: datetime) -> Union[float, None]:
        """Returns the equity in force at a time, or `None` before the first point.

        Args:
            stamp: The timestamp.
        """
        index = bisect_right(self._stamps_, stamp)
        return self._values_[index - 1] if index else None

    def since(self, stamp: datetime) -> list:
        """Lists the timestamps of the track from one on.

        Args:
            stamp: The timestamp.
        """
        return self._stamps_[bisect_left(self._stamps_, stamp):]

    def amend(self, stamp: datetime, value: float) -> None:
        """Replaces the equity of any point of the track; returns already summed from it are summed again when next read.

        Args:
            stamp: The timestamp of the point.
            value: The equity.
        """
        index = bisect_left(self._stamps_, stamp)
        self._values_[index] = value
        if index <= self._settled_: self._settled_, self._sum_, self._squares_, self._gains_, self._losses_ = 0, 0.0, 0.0, 0.0, 0.0

    def observe(self, *values: float) -> None:
        """Adds raw equity points to the path used for the drawdowns and run-ups.

        Args:
            *values: The equity points, in time order.
        """
        self._points_.extend(values)

    def metrics(self, start: datetime = MISSING, stop: datetime = MISSING) -> dict:
        """Builds the curve's report rows.

        Args:
            start: The window start; with `stop` it replaces the track's own span when scaling to a year.
            stop: The window end.

        Returns:
            The volatilities, drawdowns, run-ups, risk-free rate and ratios, keyed by their labels, in percent where the label says so.
        """
        duration = calculate_duration_seconds(start, stop) if start and stop else self.Duration
        count, _, volatility, upside, downside = self._dispersion_()
        scale = math.sqrt(self._periods_(count, duration))
        return {
            UPSIDEVOLATILITYPERC: upside * 100.0,
            UPSIDEVOLATILITYANNPERC: upside * scale * 100.0,
            DOWNSIDEVOLATILITYPERC: downside * 100.0,
            DOWNSIDEVOLATILITYANNPERC: downside * scale * 100.0,
            NETVOLATILITYPERC: volatility * 100.0,
            NETVOLATILITYANNPERC: volatility * scale * 100.0,
            MAXEQUITYDRAWDOWNVALUE: self.MaxDrawdownValue,
            MAXEQUITYDRAWDOWNPERC: self.MaxDrawdown * 100.0,
            MEANEQUITYDRAWDOWNVALUE: self.MeanDrawdownValue,
            MEANEQUITYDRAWDOWNPERC: self.MeanDrawdown * 100.0,
            MAXEQUITYRUNUPVALUE: self.MaxRunupValue,
            MAXEQUITYRUNUPPERC: self.MaxRunup * 100.0,
            MEANEQUITYRUNUPVALUE: self.MeanRunupValue,
            MEANEQUITYRUNUPPERC: self.MeanRunup * 100.0,
            RISKFREERATEPERC: self._risk_free_ * 100.0,
            SHARPERATIO: self._sharpe_(duration, False),
            SHARPERATIOANN: self._sharpe_(duration, True),
            SORTINORATIO: self._sortino_(duration, False),
            SORTINORATIOANN: self._sortino_(duration, True),
            CALMARRATIO: self._calmar_(duration, False),
            CALMARRATIOANN: self._calmar_(duration, True),
            STERLINGRATIO: self._sterling_(duration, False),
            STERLINGRATIOANN: self._sterling_(duration, True)
        }

__all__ = ["CurveAPI"]