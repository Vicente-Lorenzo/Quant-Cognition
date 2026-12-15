"""The historical price formula, downloaded from Yahoo Finance."""
import yfinance as yf
from datetime import timedelta

from Library.Formulas import formula

@formula
def historical_price(tickers, start_date, stop_date, series, adjust):
    """
    Downloads historical prices.

    Args:
        tickers: The ticker or tickers to download.
        start_date: The first date.
        stop_date: The end date; the day after the start date when empty.
        series: The column to return (for example `Close`); the whole table when empty.
        adjust: Whether to adjust the prices for splits and dividends.

    Returns:
        The prices, or None when nothing was downloaded.
    """
    stop_date = stop_date or start_date+timedelta(days=1)
    data = yf.download(tickers=tickers, start=start_date, end=stop_date, auto_adjust=adjust)
    if data.empty:
        return None
    return data[series] if series else data