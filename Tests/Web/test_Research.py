from Library.Statistic.Label import GROSSPNLVALUE, NETRETURNPERC
from Library.Web.Research.Result import ResultPageAPI

def test_a_result_card_names_the_currency_of_a_money_metric_only():
    assert ResultPageAPI._denominated_(GROSSPNLVALUE, "Gross P/L", "CHF") == "Gross P/L (CHF)"
    assert ResultPageAPI._denominated_(NETRETURNPERC, NETRETURNPERC, "CHF") == NETRETURNPERC
    assert ResultPageAPI._denominated_(GROSSPNLVALUE, "Gross P/L", None) == "Gross P/L"