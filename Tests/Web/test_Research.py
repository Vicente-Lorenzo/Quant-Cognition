"""Tests for the research result page's labels."""
from Library.Statistic.Label import GROSSPNLVALUE, NETRETURNPERC
from Library.Web.Research.Result import ResultPageAPI

def test_a_result_card_names_the_currency_of_a_money_metric_only():
    """Proves only a money metric's label gets the account currency, and only when there is one."""
    assert ResultPageAPI._denominated_(GROSSPNLVALUE, "Gross P/L", "CHF") == "Gross P/L (CHF)"
    assert ResultPageAPI._denominated_(NETRETURNPERC, NETRETURNPERC, "CHF") == NETRETURNPERC
    assert ResultPageAPI._denominated_(GROSSPNLVALUE, "Gross P/L", None) == "Gross P/L"