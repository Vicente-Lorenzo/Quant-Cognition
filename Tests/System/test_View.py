"""Tests for the view of the whole portfolio that every update carries: it adds up to the books, the hard limits measure with it, and it costs nothing until it is read."""
from random import Random
from types import SimpleNamespace

import pytest

from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.View import ViewAPI
from Library.Universe.Contract import CommissionType, ContractAPI, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Portfolio import BUSY, PassingAPI, _dealt_, quant

class LookingAPI(ScriptStrategyAPI):
    """A script that hands every bar to the test before it orders."""

    Look = None

    def run(self, update) -> list:
        """Hand the bar over, then take the script's steps.

        Args:
            update: The closed bar.
        """
        if LookingAPI.Look is not None: LookingAPI.Look(update)
        return super().run(update)

class LookingPortfolioAPI(PassingAPI):
    """A portfolio that hands every review to the test and lets everything through."""

    def _weigh_(self, update) -> list:
        """Hand the review over.

        Args:
            update: The proposals.
        """
        if LookingAPI.Look is not None: LookingAPI.Look(update)
        return super()._weigh_(update)

@pytest.fixture(autouse=True)
def looking(monkeypatch) -> None:
    """Make the portfolio of these tests known by name and nobody look."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (LookingPortfolioAPI,))
    monkeypatch.setattr(LookingAPI, "Look", None)

def _run_(quant: dict, mandates: dict, look=None, portfolio: bool = False, limits: dict = MISSING) -> BacktestingAPI:
    """Run scripts over the first week of 2023, on an account in euros.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, timeframe, steps)` of each mandate, by its name.
        look: What to do with the engine and each update.
        portfolio: Whether a portfolio reviews the orders.
        limits: The hard limits of the account.

    Returns:
        The finished engine.
    """
    pick = lambda values: values[0] if len(mandates) == 1 else values
    parameters = [Parameter({"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"]}}, "Mandate.yml") for *_, steps in mandates.values()]
    system = BacktestingAPI(strategy=LookingAPI, security=pick([quant[ticker] for ticker, *_ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, _ in mandates.values()]), resolution=MISSING,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("EUR", 100_000.0, 30.0, None, "Hedged"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=pick(parameters), limits=limits or None, portfolio=Parameter({"Portfolio": ["LookingPortfolio"]}, "Portfolio.yml") if portfolio else MISSING)
    if look is not None: LookingAPI.Look = lambda update: look(system, update)
    with system: system.run()
    return system

def _steps_(seed: int) -> tuple:
    """Draw a script that holds longs, shorts and waiting orders at once, some of them without a stop.

    Args:
        seed: What the draw starts from.
    """
    source = Random(seed)
    verbs = ("Buy {} Stop 40", "Sell {} Stop 40", "Buy {}", "Sell {}", "BuyLimit {} 60 Stop 20", "SellStop {} 60 Stop 20")
    return tuple(f"{hour} {source.choice(verbs).format(source.randrange(1, 9) * 1000)}" for hour in range(2, 90, 3))

def _added_(system: BacktestingAPI) -> tuple:
    """Add up by hand what every book holds, longs and shorts apart, in the account's currency.

    Args:
        system: The engine.

    Returns:
        By product and by currency, the value and the loss at the stop of the longs, then of the shorts.
    """
    products, currencies = {}, {}
    for mandate in system.mandates:
        if mandate.Market.Bar is None: continue
        ticker, tick = mandate.Security.Ticker, mandate.Market.Bar.ClosePoint.BidTick
        base, quote = tick.BidBaseConversion.Price, tick.BidQuoteConversion.Price
        for long, items in ((True, (*mandate.Book.BuyPositions, *mandate.Book.BuyOrders)), (False, (*mandate.Book.SellPositions, *mandate.Book.SellOrders))):
            for item in items:
                entry = item.EntryPrice if hasattr(item, "EntryPrice") else item.StopPrice or item.LimitPrice
                lost = mandate.Security.Contract.margin(item.Volume, base, 30.0) if item.StopLossPrice is None else max(0.0, (entry.Price - item.StopLossPrice.Price) * (1 if long else -1)) * item.Volume * quote
                for held, key, side in ((products, ticker.UID, long), (currencies, ticker.BaseAsset, long), (currencies, ticker.QuoteAsset, not long)):
                    amounts = held.setdefault(key, [0.0, 0.0, 0.0, 0.0])
                    amounts[0 if side else 2] += item.Volume * base
                    amounts[1 if side else 3] += lost
    return products, currencies

def _shown_(amounts: dict) -> dict:
    """Return what a view shows as plain numbers, without what holds nothing.

    Args:
        amounts: The amounts by product or by currency.
    """
    found = {key: [each.Long, each.LongRisk, each.Short, each.ShortRisk] for key, each in amounts.items()}
    return {key: pytest.approx(values, rel=1e-9) for key, values in found.items() if any(values)}

@pytest.mark.parametrize("portfolio", [False, True], ids=["alone", "reviewed"])
@pytest.mark.parametrize("seed", range(3))
def test_the_view_adds_up_to_the_books(quant, seed, portfolio):
    """At every bar and every review, whoever is told sees the total of all the books, each mandate's own, and what is held per product and per currency."""
    seen = []
    def look(system, update) -> None:
        """Compare the view with a sum by hand."""
        view, (products, currencies) = update.Portfolio, _added_(system)
        assert products == _shown_(view.Products) and currencies == _shown_(view.Currencies)
        assert view.Book is system.portfolio.Book and {name: each.Book for name, each in view.Mandates.items()} == {mandate.Name: mandate.Book for mandate in system.mandates}
        seen.append(len(products))
    _run_(quant, {"First": ("EURUSD", "H1", _steps_(seed)), "Second": ("USDJPY", "H1", _steps_(seed + 10)), "Third": ("GBPUSD", "M30", _steps_(seed + 20)), "Fourth": ("EURUSD", "M15", _steps_(seed + 30))}, look, portfolio)
    assert len(seen) > 500 and max(seen) == 3

def test_a_view_is_only_read(quant):
    """Nothing of the view can be replaced by whoever is told."""
    tried = []
    def look(system, update) -> None:
        """Try to change it."""
        for target, name in ((update.Portfolio, "Book"), (update.Portfolio, "Mandates"), (update.Portfolio.Mandates["First"], "Book")):
            with pytest.raises(AttributeError): setattr(target, name, None)
        update.Portfolio.Mandates.clear()
        tried.append(len(update.Portfolio.Mandates))
    _run_(quant, {"First": ("EURUSD", "H1", ("5 Buy 10000",))}, look)
    assert tried and set(tried) == {1}

def test_a_view_costs_nothing_unread(quant, monkeypatch):
    """A run whose strategies never look works nothing out, and trades the same."""
    mandates = {"First": ("EURUSD", "H1", BUSY), "Second": ("USDJPY", "M30", BUSY)}
    plain = _dealt_(_run_(quant, mandates))
    def refuse(view) -> None:
        """Fail as soon as anything is worked out."""
        raise AssertionError("Worked out unread")
    for name in ("Mandates", "Products", "Currencies"): monkeypatch.setattr(ViewAPI, name, property(refuse))
    assert _dealt_(_run_(quant, mandates)) == plain and all(len(deals) > 10 for deals in plain)

def test_the_limits_and_the_view_agree(quant, monkeypatch):
    """What a hard limit counts against each currency is what the view shows of it, longs and shorts added."""
    measured, standing = [], BacktestingAPI._standing_
    def compared(system, equity):
        """Compare what the limits count with the view, while no order is on its way."""
        found = standing(system, equity)
        if not system._underway_:
            _, currencies = _added_(system)
            assert found.Exposure == {asset: pytest.approx(values[0] + values[2], rel=1e-9) for asset, values in currencies.items()}
            measured.append(len(currencies))
        return found
    monkeypatch.setattr(BacktestingAPI, "_standing_", compared)
    def look(system, update) -> None:
        """Compare the view with the same sum."""
        assert _shown_(update.Portfolio.Currencies) == _added_(system)[1]
    _run_(quant, {"First": ("EURUSD", "H1", _steps_(7)), "Second": ("USDJPY", "H1", _steps_(8))}, look, limits={"Exposure": 100_000.0})
    assert len(measured) > 40 and max(measured) == 3

def test_the_margin_of_a_further_volume_goes_on_from_what_the_account_holds(monkeypatch):
    """A volume is measured in the tiers beyond the larger side the account holds of its product, whichever mandate holds it; another product's positions do not count."""
    book = lambda *held: SimpleNamespace(BuyPositions=[SimpleNamespace(Volume=volume) for volume in held if volume > 0], SellPositions=[SimpleNamespace(Volume=-volume) for volume in held if volume < 0])
    security = SimpleNamespace(Contract=ContractAPI(Leverage="1000000:500|5000000:200|10000000:100"))
    mandates = [SimpleNamespace(Name=name, Ticker=ticker, Security=security, Book=held) for name, ticker, held in
                (("Fast", "EURUSD", book(3e6)), ("Slow", "EURUSD", book(3e6, -1e6)), ("Other", "USDJPY", book(-2e6)))]
    monkeypatch.setattr(ViewAPI, "_rates_", lambda self, name: (1.0, 1.0))
    view = ViewAPI(mandates, SimpleNamespace(Account=SimpleNamespace(Leverage=1000.0)))
    assert view.margin("Fast", 1e6) == view.margin("Slow", 1e6) == pytest.approx(10_000.0)
    assert view.margin("Other", 1e6) == pytest.approx(5_000.0)