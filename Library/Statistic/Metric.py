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
    if not value or value <= 0.0: return None
    return math.log(value)

def calculate_price_return(price: float, reference: float) -> Union[float, None]:
    if not reference: return None
    return (price / reference) - 1.0

def calculate_pnl_return(pnl: float, reference: float) -> Union[float, None]:
    if not reference: return None
    return pnl / reference

def calculate_log_return(ret: float) -> Union[float, None]:
    if ret is None or ret <= -1.0: return None
    return math.log1p(ret)

def calculate_percentage(ret: float) -> Union[float, None]:
    if ret is None: return None
    return ret * 100.0

def calculate_log_percentage(log_ret: float) -> Union[float, None]:
    if log_ret is None: return None
    return log_ret * 100.0

def calculate_duration_seconds(start: date, stop: date) -> float:
    if not start or not stop: return 0.0
    return (stop - start).total_seconds()

def calculate_years(start: date, stop: date, trading_days: int = 365) -> float:
    duration_seconds = calculate_duration_seconds(start, stop)
    return duration_seconds / (trading_days * 86400.0) if duration_seconds and duration_seconds > 0.0 else 0.0

def calculate_deviation(values: list, mean: float) -> float:
    count = len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (count - 1)) if count > 1 else 0.0

def calculate_drawdowns(values: list) -> tuple[float, float]:
    peak, maximum, total = values[0], 0.0, 0.0
    for value in values:
        if value > peak: peak = value
        drawdown = (peak - value) / peak if peak else 0.0
        if drawdown > maximum: maximum = drawdown
        total += drawdown
    return maximum, total / len(values)

def calculate_annualized_return(ret: float, duration_seconds: float, trading_days: int = 365, pct: bool = False) -> float:
    if not ret or not duration_seconds or duration_seconds <= 0.0: return 0.0
    ret = ret / 100.0 if pct else ret
    try: value = ((1.0 + ret) ** ((trading_days * 86400.0) / duration_seconds)) - 1.0 if ret > -1.0 else -1.0
    except OverflowError: value = math.inf
    return calculate_percentage(value) if pct else value

def calculate_annualized_log_return(log_ret: float, duration_seconds: float, trading_days: int = 365) -> float:
    if log_ret is None or not duration_seconds or duration_seconds <= 0.0: return 0.0
    return log_ret * ((trading_days * 86400.0) / duration_seconds)

def calculate_pnl_difference(current_price: float, entry_price: float, is_long: bool) -> float:
    return (current_price - entry_price) if is_long else (entry_price - current_price)

def calculate_gross_pnl(pnl_diff: float, volume: float, conversion: float = 1.0) -> float:
    return pnl_diff * volume * conversion

def calculate_net_pnl(gross_pnl: float, commission_pnl: float, swap_pnl: float) -> float:
    return gross_pnl + commission_pnl + swap_pnl

def calculate_rate_perc(nr_cases: int, nr_total: int) -> float:
    return (nr_cases / nr_total) * 100.0 if nr_total else 0.0

def calculate_average(net_value: float, nr_items: int) -> float:
    return net_value / nr_items if nr_items else 0.0

def calculate_expected(winning_perc: float, avg_win: float, losing_perc: float, avg_loss: float) -> float:
    return (winning_perc / 100.0 * avg_win) + (losing_perc / 100.0 * avg_loss)

def calculate_annualized_volatility(vol: float, nr_trades: int, duration_seconds: float, trading_days: int = 365, pct: bool = False) -> float:
    if not vol or not nr_trades or not duration_seconds or duration_seconds <= 0.0: return 0.0
    vol = vol / 100.0 if pct else vol
    value = vol * math.sqrt(nr_trades * (trading_days * 86400.0) / duration_seconds)
    return calculate_percentage(value) if pct else value

def calculate_risk_to_reward(avg_win: float, avg_loss: float) -> float:
    if avg_win: return abs(avg_loss) / avg_win
    return math.inf if avg_loss else 0.0

def calculate_profit_factor(win_pnl: float, loss_pnl: float) -> float:
    if loss_pnl: return win_pnl / abs(loss_pnl)
    return math.inf if win_pnl > 0 else 0.0

def align_series(spine: list, series: list) -> list:
    if not spine or not series: return []
    aligned, index, current = [], 0, None
    for stamp in spine:
        while index < len(series) and series[index][0] <= stamp:
            current = series[index][1]
            index += 1
        aligned.append(current)
    return aligned

def series_returns(values: list) -> list:
    return [(values[i] / values[i - 1] - 1.0) if values[i - 1] and values[i] is not None and values[i - 1] is not None else None for i in range(1, len(values))]

def standalone_metrics(values: list, start: date, stop: date, trading_days: int = 365, risk_free: float = 0.0) -> dict:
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
    closes = {}
    for stamp, value in zip(spine, values):
        if value is None: continue
        moment = getattr(stamp, "date", None)
        closes[moment() if callable(moment) else stamp] = value
    return [closes[key] for key in sorted(closes)]

def relative_metrics(strategy: list, benchmark: list, periods: float, risk_free: float = 0.0, annual: float = MISSING, reference: float = MISSING) -> dict:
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
    treynor = premium / beta if abs(beta) >= 0.1 else None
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