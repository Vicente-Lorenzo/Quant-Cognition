"""The spot price formula, read from Yahoo Finance."""
import yfinance as yf

from Library.Formulas import formula

@formula
def spot_price(ticker):
    """
    Reads the latest market price of a ticker.

    Args:
        ticker: The ticker.

    Returns:
        The regular market price, or None when Yahoo Finance gives none.
    """
    data = yf.Ticker(ticker=ticker)
    price = data.info.get("regularMarketPrice")
    return price