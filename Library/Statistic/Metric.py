"""Pure trading calculations: returns, annualization, P&L arithmetic, trade ratios and the standalone and benchmark-relative equity metrics.

Every function is stateless and imports only labels and generic helpers, so the module sits below every consumer. The two metric builders, `standalone_metrics` and `relative_metrics`, return dictionaries keyed by the names in `Library.Statistic.Label`.
"""
import math
from datetime import date
from typing import Union

from Library.Statistic.Label import (
    BENCHMARK_ALPHA,
    BENCHMARK_ALPHASIGNIFICANCE,
    BENCHMARK_ANNUALIZEDRETURN,
    BENCHMARK_BETA,
    BENCHMARK_CORRELATION,
    BENCHMARK_DOWNSIDECAPTURE,
    BENCHMARK_INFORMATIONRATIO,
    BENCHMARK_MAXDRAWDOWN,
    BENCHMARK_TOTALRETURN,
    BENCHMARK_TRACKINGERROR,
    BENCHMARK_TREYNORRATIO,
    BENCHMARK_UPSIDECAPTURE,
    BENCHMARK_VOLATILITY,
    CALMARRATIOANN,
    SHARPERATIOANN,
    SORTINORATIOANN,
    STERLINGRATIOANN
)
from Library.Utility.Math import EPSILON
from Library.Utility.Typing import MISSING

def calculate_log_value(value: float) -> Union[float, None]:
    """Takes the natural logarithm of a value.

    Returns:
        The logarithm, or None when the value is zero, missing or negative.
    """
    if not value or value <= 0.0: return None
    return math.log(value)

def calculate_price_return(price: float, reference: float) -> Union[float, None]:
    """Computes the simple return of a price against a reference price.

    Returns:
        `price / reference - 1`, or None when the reference is zero.
    """
    if not reference: return None
    return (price / reference) - 1.0

def calculate_pnl_return(pnl: float, reference: float) -> Union[float, None]:
    """Computes a P&L as a fraction of a reference amount.

    Returns:
        `pnl / reference`, or None when the reference is zero.
    """
    if not reference: return None
    return pnl / reference

def calculate_log_return(ret: float) -> Union[float, None]:
    """Converts a simple return to a log return.

    Returns:
        `log(1 + ret)`, or None when the return is missing or at or below -100%.
    """
    if ret is None or ret <= -1.0: return None
    return math.log1p(ret)

def calculate_percentage(ret: float) -> Union[float, None]:
    """Converts a fraction to a percentage.

    Returns:
        The fraction times 100, or None when it is missing.
    """
    if ret is None: return None
    return ret * 100.0

def calculate_log_percentage(log_ret: float) -> Union[float, None]:
    """Converts a log return to a percentage.

    Returns:
        The log return times 100, or None when it is missing.
    """
    if log_ret is None: return None
    return log_ret * 100.0

def calculate_duration_seconds(start: date, stop: date) -> float:
    """Measures the time between two moments.

    Returns:
        The seconds from `start` to `stop`, or 0 when either is missing.
    """
    if not start or not stop: return 0.0
    return (stop - start).total_seconds()

def calculate_years(start: date, stop: date, trading_days: int = 365) -> float:
    """Converts the time between two moments to years.

    Args:
        start: The first moment.
        stop: The last moment.
        trading_days: The days in a year.

    Returns:
        The years, or 0 when the span is empty or negative.
    """
    duration_seconds = calculate_duration_seconds(start, stop)
    return duration_seconds / (trading_days * 86400.0) if duration_seconds and duration_seconds > 0.0 else 0.0

def calculate_deviation(values: list, mean: float) -> float:
    """Computes the sample standard deviation (n - 1 denominator) around a given mean.

    Args:
        values: The observations.
        mean: The mean the deviations are taken from.

    Returns:
        The deviation, or 0 with fewer than two values.
    """
    count = len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (count - 1)) if count > 1 else 0.0

def calculate_drawdowns(values: list) -> tuple[float, float]:
    """Computes the relative drawdowns of a value series against its running peak.

    Args:
        values: The series, not empty; its first value seeds the peak.

    Returns:
        The maximum and the mean relative drawdown, as fractions.
    """
    peak, maximum, total = values[0], 0.0, 0.0
    for value in values:
        if value > peak: peak = value
        drawdown = (peak - value) / peak if peak else 0.0
        if drawdown > maximum: maximum = drawdown
        total += drawdown
    return maximum, total / len(values)

def calculate_annualized_return(ret: float, duration_seconds: float, trading_days: int = 365, pct: bool = False) -> float:
    """Compounds a return over the span to a yearly rate.

    Args:
        ret: The total return over the span, a fraction or a percentage.
        duration_seconds: The length of the span.
        trading_days: The days in a year.
        pct: True when the return is given and returned in percent.

    Returns:
        The annualized return in the same unit as the input; 0 for no return or span, -100% at or below a total loss and infinity when the power overflows.
    """
    if not ret or not duration_seconds or duration_seconds <= 0.0: return 0.0
    ret = ret / 100.0 if pct else ret
    try: value = ((1.0 + ret) ** ((trading_days * 86400.0) / duration_seconds)) - 1.0 if ret > -1.0 else -1.0
    except OverflowError: value = math.inf
    return calculate_percentage(value) if pct else value

def calculate_annualized_log_return(log_ret: float, duration_seconds: float, trading_days: int = 365) -> float:
    """Scales a log return over the span to a yearly log return.

    Args:
        log_ret: The log return over the span.
        duration_seconds: The length of the span.
        trading_days: The days in a year.

    Returns:
        The annualized log return, or 0 when it or the span is missing.
    """
    if log_ret is None or not duration_seconds or duration_seconds <= 0.0: return 0.0
    return log_ret * ((trading_days * 86400.0) / duration_seconds)

def calculate_pnl_difference(current_price: float, entry_price: float, is_long: bool) -> float:
    """Computes the signed price move of a position.

    Args:
        current_price: The price now.
        entry_price: The price at entry.
        is_long: True for a long position.

    Returns:
        The gain per unit: current minus entry when long, entry minus current when short.
    """
    return (current_price - entry_price) if is_long else (entry_price - current_price)

def calculate_gross_pnl(pnl_diff: float, volume: float, conversion: float = 1.0) -> float:
    """Converts a per-unit price move to the gross P&L of a position.

    Args:
        pnl_diff: The gain per unit.
        volume: The position size in units.
        conversion: The rate from the quote currency to the account currency.

    Returns:
        The gross P&L in the account currency.
    """
    return pnl_diff * volume * conversion

def calculate_net_pnl(gross_pnl: float, commission_pnl: float, swap_pnl: float) -> float:
    """Adds the commission and swap results to a gross P&L.

    Returns:
        The net P&L.
    """
    return gross_pnl + commission_pnl + swap_pnl

def calculate_rate_perc(nr_cases: int, nr_total: int) -> float:
    """Computes a share of cases as a percentage.

    Returns:
        `nr_cases / nr_total * 100`, or 0 when there is no total.
    """
    return (nr_cases / nr_total) * 100.0 if nr_total else 0.0

def calculate_average(net_value: float, nr_items: int) -> float:
    """Averages a value over a number of items.

    Returns:
        `net_value / nr_items`, or 0 when there are no items.
    """
    return net_value / nr_items if nr_items else 0.0

def calculate_expected(winning_perc: float, avg_win: float, losing_perc: float, avg_loss: float) -> float:
    """Computes the expectancy of a win and loss profile.

    Args:
        winning_perc: The share of winning trades, in percent.
        avg_win: The average win.
        losing_perc: The share of losing trades, in percent.
        avg_loss: The average loss, negative.

    Returns:
        The expected P&L per trade.
    """
    return (winning_perc / 100.0 * avg_win) + (losing_perc / 100.0 * avg_loss)

def calculate_annualized_volatility(vol: float, nr_trades: int, duration_seconds: float, trading_days: int = 365, pct: bool = False) -> float:
    """Scales a per-trade volatility to a yearly one by the square root of the trade frequency.

    Args:
        vol: The per-trade volatility, a fraction or a percentage.
        nr_trades: The number of trades over the span.
        duration_seconds: The length of the span.
        trading_days: The days in a year.
        pct: True when the volatility is given and returned in percent.

    Returns:
        The annualized volatility in the same unit as the input, or 0 when any input is missing.
    """
    if not vol or not nr_trades or not duration_seconds or duration_seconds <= 0.0: return 0.0
    vol = vol / 100.0 if pct else vol
    value = vol * math.sqrt(nr_trades * (trading_days * 86400.0) / duration_seconds)
    return calculate_percentage(value) if pct else value

def calculate_risk_to_reward(avg_win: float, avg_loss: float) -> float:
    """Computes the average loss per unit of average win.

    Returns:
        `|avg_loss| / avg_win`; infinity when there are losses but no wins and 0 when there are neither.
    """
    if avg_win: return abs(avg_loss) / avg_win
    return math.inf if avg_loss else 0.0

def calculate_profit_factor(win_pnl: float, loss_pnl: float) -> float:
    """Computes the winning P&L per unit of losing P&L.

    Returns:
        `win_pnl / |loss_pnl|`; infinity when there are wins but no losses and 0 when there are neither.
    """
    if loss_pnl: return win_pnl / abs(loss_pnl)
    return math.inf if win_pnl > 0 else 0.0

def align_series(spine: list, series: list) -> list:
    """Samples a time-stamped series on a spine of timestamps, holding the last known value.

    Both inputs must be sorted by time; the sampling is a single forward pass.

    Args:
        spine: The timestamps to sample on.
        series: Pairs of timestamp and value.

    Returns:
        One value per spine timestamp: the latest value stamped at or before it, or None before the first.
    """
    if not spine or not series: return []
    aligned, index, current = [], 0, None
    for stamp in spine:
        while index < len(series) and series[index][0] <= stamp:
            current = series[index][1]
            index += 1
        aligned.append(current)
    return aligned

def series_returns(values: list) -> list:
    """Computes the period-to-period simple returns of a value series.

    Returns:
        One return per consecutive pair, None where either value is missing or the earlier one is zero.
    """
    return [(values[i] / values[i - 1] - 1.0) if values[i - 1] and values[i] is not None and values[i - 1] is not None else None for i in range(1, len(values))]

def standalone_metrics(values: list, start: date, stop: date, trading_days: int = 365, risk_free: float = 0.0) -> dict:
    """Computes the return, risk and risk-adjusted metrics of one equity series.

    Args:
        values: The equity per period; missing and zero values are ignored for the totals and the drawdowns.
        start: The first moment of the span.
        stop: The last moment of the span.
        trading_days: The days in a year.
        risk_free: The annual risk-free rate, as a fraction.

    Returns:
        The metrics keyed by their benchmark labels, plus the private `_periods_` (periods per year) and `_total_` (total return) that `relative_metrics` reuses; an empty dictionary with fewer than two values.
    """
    clean = [value for value in values if value]
    if len(clean) < 2: return {}
    returns = [value for value in series_returns(values) if value is not None]
    count = len(returns)
    years = calculate_years(start, stop, trading_days)
    periods = count / years if years > 0.0 else 0.0
    mean = sum(returns) / count if count else 0.0
    deviation = calculate_deviation(returns, mean)
    total_return = clean[-1] / clean[0] - 1.0 if clean[0] else 0.0
    annualized = calculate_annualized_return(total_return, calculate_duration_seconds(start, stop), trading_days)
    drawdown_max, drawdown_mean = calculate_drawdowns(clean)
    downside = math.sqrt(sum(value ** 2 for value in returns if value < 0.0) / count) if count else 0.0
    annualize = math.sqrt(periods) if periods > 0.0 else 0.0
    rate = ((1.0 + risk_free) ** (1.0 / periods) - 1.0) if periods > 0.0 and risk_free else 0.0
    # Ratios fall back to 0 instead of dividing by a degenerate deviation or drawdown
    sharpe = ((mean - rate) / deviation) * annualize if deviation > EPSILON and periods > 0.0 else 0.0
    sortino = ((mean - rate) / downside) * annualize if downside > EPSILON and periods > 0.0 else 0.0
    calmar = (annualized - risk_free) / drawdown_max if drawdown_max > EPSILON else 0.0
    sterling = (annualized - risk_free) / drawdown_mean if drawdown_mean > EPSILON else 0.0
    return {
        BENCHMARK_TOTALRETURN: total_return * 100.0, BENCHMARK_ANNUALIZEDRETURN: annualized * 100.0,
        BENCHMARK_VOLATILITY: deviation * annualize * 100.0 if periods > 0.0 else 0.0,
        BENCHMARK_MAXDRAWDOWN: drawdown_max * 100.0,
        SHARPERATIOANN: sharpe, SORTINORATIOANN: sortino, CALMARRATIOANN: calmar, STERLINGRATIOANN: sterling,
        "_periods_": periods, "_total_": total_return
    }

def daily_series(spine: list, values: list) -> list:
    """Reduces an intraday series to its last value of each day.

    Args:
        spine: The timestamps; entries without a `date()` method are used as they are.
        values: One value per timestamp; None values are skipped.

    Returns:
        The last value of each day, in day order.
    """
    closes = {}
    for stamp, value in zip(spine, values):
        if value is None: continue
        moment = getattr(stamp, "date", None)
        closes[moment() if callable(moment) else stamp] = value
    return [closes[key] for key in sorted(closes)]

def relative_metrics(strategy: list, benchmark: list, periods: float, risk_free: float = 0.0, annual: float = MISSING, reference: float = MISSING) -> dict:
    """Computes the metrics of a strategy against a benchmark from their aligned equity series.

    Args:
        strategy: The strategy equity per period.
        benchmark: The benchmark equity per period, aligned with the strategy.
        periods: The number of periods in a year.
        risk_free: The annual risk-free rate, as a fraction.
        annual: The strategy's annualized return; with `reference` it gives a CAPM alpha on annual figures, otherwise the alpha comes from the mean excess return.
        reference: The benchmark's annualized return.

    Returns:
        The correlation, beta, alpha, alpha t-statistic, tracking error, information ratio, Treynor ratio and the upside and downside capture, keyed by their benchmark labels; an empty dictionary with fewer than two paired returns.
    """
    pairs = [(first, second) for first, second in zip(series_returns(strategy), series_returns(benchmark)) if first is not None and second is not None]
    count = len(pairs)
    if count < 2: return {}
    rate = ((1.0 + risk_free) ** (1.0 / periods) - 1.0) if periods > 0.0 and risk_free else 0.0
    strategy_returns = [first for first, _ in pairs]
    benchmark_returns = [second for _, second in pairs]
    strategy_mean = sum(strategy_returns) / count
    benchmark_mean = sum(benchmark_returns) / count
    covariance = sum((first - strategy_mean) * (second - benchmark_mean) for first, second in pairs) / (count - 1)
    strategy_variance = sum((value - strategy_mean) ** 2 for value in strategy_returns) / (count - 1)
    benchmark_variance = sum((value - benchmark_mean) ** 2 for value in benchmark_returns) / (count - 1)
    deviation = math.sqrt(strategy_variance * benchmark_variance)
    correlation = covariance / deviation if deviation > EPSILON else 0.0
    beta = covariance / benchmark_variance if benchmark_variance > EPSILON else 0.0
    excess = (strategy_mean - rate) - beta * (benchmark_mean - rate)
    alpha = (annual - (risk_free + beta * (reference - risk_free))) if annual is not MISSING and reference is not MISSING else excess * periods
    premium = (annual - risk_free) if annual is not MISSING else (strategy_mean - rate) * periods
    # A beta near zero would blow the Treynor ratio up, so it is left undefined below 0.1
    treynor = premium / beta if abs(beta) >= 0.1 else None
    # The residuals of the market-model regression give the standard error of the alpha t-statistic
    residuals = [(first - rate) - excess - beta * (second - rate) for first, second in pairs]
    residual_mean = sum(residuals) / count
    residual_deviation = calculate_deviation(residuals, residual_mean)
    significance = excess / (residual_deviation / math.sqrt(count)) if residual_deviation > EPSILON else 0.0
    differences = [first - second for first, second in pairs]
    difference_mean = sum(differences) / count
    difference_deviation = calculate_deviation(differences, difference_mean)
    tracking = difference_deviation * math.sqrt(periods) if periods > 0.0 else 0.0
    information = (difference_mean / difference_deviation) * math.sqrt(periods) if difference_deviation > EPSILON and periods > 0.0 else 0.0
    upside = [(first, second) for first, second in pairs if second > 0.0]
    downside = [(first, second) for first, second in pairs if second < 0.0]
    def capture(sample: list) -> Union[float, None]:
        """Computes the capture ratio of the strategy over a sample of paired returns.

        Args:
            sample: Pairs of strategy and benchmark returns.

        Returns:
            The mean strategy return per unit of mean benchmark return, in percent; None for an empty sample or a benchmark mean of zero.
        """
        if not sample: return None
        reference = sum(second for _, second in sample) / len(sample)
        return (sum(first for first, _ in sample) / len(sample)) / reference * 100.0 if abs(reference) > EPSILON else None
    return {
        BENCHMARK_CORRELATION: correlation, BENCHMARK_BETA: beta, BENCHMARK_ALPHA: alpha * 100.0,
        BENCHMARK_ALPHASIGNIFICANCE: significance,
        BENCHMARK_TRACKINGERROR: tracking * 100.0, BENCHMARK_INFORMATIONRATIO: information, BENCHMARK_TREYNORRATIO: treynor,
        BENCHMARK_UPSIDECAPTURE: capture(upside), BENCHMARK_DOWNSIDECAPTURE: capture(downside)
    }

__all__ = ["calculate_log_value", "calculate_price_return", "calculate_pnl_return", "calculate_log_return", "calculate_percentage", "calculate_log_percentage", "calculate_duration_seconds", "calculate_years", "calculate_deviation", "calculate_drawdowns", "calculate_annualized_return", "calculate_annualized_log_return", "calculate_pnl_difference", "calculate_gross_pnl", "calculate_net_pnl", "calculate_rate_perc", "calculate_average", "calculate_expected", "calculate_annualized_volatility", "calculate_risk_to_reward", "calculate_profit_factor", "align_series", "series_returns", "standalone_metrics", "daily_series", "relative_metrics"]