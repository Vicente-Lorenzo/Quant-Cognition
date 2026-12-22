"""Tests of `MarketsAPI`: declaring and selecting markets, and routing of a market machine by market."""
import pytest

from Library.Protocol.Update import UpdateID
from Library.Strategy.Machine import MarketMachineAPI
from Library.Strategy.Markets import MarketsAPI, MarketSpecAPI
from Library.Universe.Timeframe import Timeframe

DECLARED = {"Signal": "H1", "Daily": ["EURUSD", "Daily"], "Context": ["EURUSD", ["H4", "D1"]], "Basket": [["EURUSD", "GBPUSD"], "H1"]}

def _specs_() -> dict:
    """Declares the markets of `DECLARED` on the H1 run timeframe, keyed by name.

    Returns:
        The market specs by name.
    """
    return {spec.Name: spec for spec in MarketsAPI.declare(DECLARED, "H1")}

def test_no_declaration_is_one_default_market_on_the_runs_timeframe():
    """Without a declaration there is one default market on the run's timeframe."""
    assert MarketsAPI.declare(None, "Hour") == (MarketSpecAPI(Name="Default", Securities=(), Timeframes=(Timeframe.H1,)),)

def test_every_form_of_a_declaration_reads_as_securities_and_timeframes():
    """Each declaration form reads as a tuple of securities and a tuple of timeframes, in declaration order."""
    specs = _specs_()
    assert specs["Signal"] == MarketSpecAPI(Name="Signal", Securities=(), Timeframes=(Timeframe.H1,))
    assert specs["Daily"] == MarketSpecAPI(Name="Daily", Securities=("EURUSD",), Timeframes=(Timeframe.D1,))
    assert specs["Context"].Timeframes == (Timeframe.H4, Timeframe.D1) and specs["Basket"].Securities == ("EURUSD", "GBPUSD")
    assert list(specs) == ["Signal", "Daily", "Context", "Basket"]

@pytest.mark.parametrize("declared, refusal", [({"Signal": "H5"}, "not one of cTrader's timeframes"), ({"1H": "H1"}, "must read as an attribute"),
                                               ({"Signal": ["EURUSD", "H1", "D1"]}, "Expected"), ({"Signal": [["EURUSD", 7], "H1"]}, "tickers or categories")])
def test_a_malformed_declaration_is_refused_by_name(declared, refusal):
    """A malformed declaration raises a `ValueError` stating the reason."""
    with pytest.raises(ValueError, match=refusal):
        MarketsAPI.declare(declared, "H1")

@pytest.mark.parametrize("selector, chosen", [("Daily", ("Daily",)), (Timeframe.D1, ("Daily", "Context")), ("H4", ("Context",)),
                                              (["Signal", Timeframe.D1], ("Signal", "Daily", "Context")), ("Hour", ("Signal", "Basket"))])
def test_a_selector_is_a_name_a_timeframe_or_a_list_of_them(selector, chosen):
    """A selector is a market name, a timeframe or a list of them, and selects the matching markets in declaration order."""
    assert MarketsAPI.select(_specs_(), selector) == chosen

def test_a_selector_matching_no_market_is_refused_naming_the_markets():
    """A selector that matches no market raises a `ValueError` listing the declared markets."""
    with pytest.raises(ValueError, match="No market matches 'Weekly' · Markets Signal · Daily · Context · Basket"):
        MarketsAPI.select(_specs_(), "Weekly")

def test_a_timeframe_in_a_list_of_its_own_reads_as_the_timeframe():
    """A market written as every other parameter is, a list with one value, reads as that timeframe; a search writes it so."""
    assert MarketsAPI.declare({"Signal": ["R10"], "Slow": ["M30"]}, "H1") == MarketsAPI.declare({"Signal": "R10", "Slow": "M30"}, "H1")

def test_a_strategy_machine_routes_by_market_and_falls_back_to_every_market():
    """A market machine runs the handlers registered for the source market and falls back to the any-market handler otherwise."""
    machine = MarketMachineAPI(Name="Signal Management", Events=len(UpdateID), Markets=_specs_())
    waiting = machine.state(name="Waiting")
    waiting.on(event=UpdateID.Shutdown, to=machine.state(name="Termination", end=True))
    seen = []
    waiting.on(event=UpdateID.BarClosed, action=lambda update: seen.append(("Any", update)))
    waiting.on(market=Timeframe.D1, event=UpdateID.BarClosed, action=lambda update: seen.append(("Daily", update)))
    waiting.on(market=["Signal"], event=UpdateID.BarClosed, action=lambda update: seen.append(("Signal", update)))
    for source in ("Signal", "Daily", "Context", "Basket"): machine.perform(UpdateID.BarClosed, source, source)
    assert seen == [("Signal", "Signal"), ("Daily", "Daily"), ("Daily", "Context"), ("Any", "Basket")]