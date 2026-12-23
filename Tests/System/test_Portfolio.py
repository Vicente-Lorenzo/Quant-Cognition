"""Tests for the markets of a portfolio's own: its machine hears their closed bars, on every product of the run, before it reviews any order."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from Library.Book.Position import PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Engine import MachineAPI
from Library.Protocol.Action import ActionID, OpenBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import PortfolioAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Learning import LearningAPI
from Library.System.Realtime import RealtimeAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Reads import _closings_

# One order at almost every hour, so there is something to review whenever a day of the broker ends
BUSY = tuple(f"{hour} {'Buy' if hour % 2 else 'Sell'} 10000 Stop 15 Target 25" for hour in range(2, 95))
# A position held through a week that falls, recovers and falls again, with small orders after it
HOLDING = "2 Buy 30000", *(f"{hour} Buy 1000 Stop 5 Target 5" for hour in range(4, 95, 2))

@pytest.fixture(scope="module")
def quant() -> dict:
    """Load three securities by ticker, or skip without the `Quant` tape."""
    try:
        with PostgresDatabaseAPI(database="Quant") as db: return {ticker: SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD", "USDJPY")}
    except Exception as error: pytest.skip(f"The Quant tape is unavailable · {error}")

class PassingAPI(PortfolioAPI):
    """A portfolio that lets every order through and reads no market of its own."""

    def _weigh_(self, update) -> list:
        """Lets the proposals through.

        Args:
            update: The proposals.
        """
        return [proposal.Action for proposal in update.Proposals]

    def portfolio_management(self) -> MachineAPI:
        """Builds a machine that reviews."""
        machine = self.machine("Portfolio Management")
        watching = machine.state(name="Watching")
        watching.on(event=UpdateID.Proposals, action=self._weigh_)
        watching.on(event=UpdateID.Shutdown, to=machine.state(name="Termination", end=True))
        return machine

class WatchingAPI(PassingAPI):
    """A portfolio that lets every order through and notes, in order, the bars it is told of and what it knew at each review."""

    Defaults = {"MarketManagement": {"Daily": ["D1"]}}
    Told: list = []

    def _hear_(self, update) -> None:
        """Notes a closed bar.

        Args:
            update: The bar's update.
        """
        assert update.Market is self.Products[update.Security.Ticker.UID].Markets[update.Market.Name] and update.Market.Bar is update.Bar
        self.Told.append(("Bar", update.Security.Ticker.UID, update.Market.Name, update.Bar.Timestamp.DateTime))

    def _weigh_(self, update) -> list:
        """Notes the last bar of each mandate and of each market of its own.

        Args:
            update: The proposals.
        """
        self.Told.append(("Review", {name: market.Bar.Timestamp.DateTime for name, market in update.Markets.items() if market.Bar is not None},
                          {(ticker, name): market.Bar.Timestamp.DateTime for ticker, product in self.Products.items() for name, market in product.Markets.items() if market.Bar is not None}))
        return super()._weigh_(update)

    def portfolio_management(self) -> MachineAPI:
        """Builds a machine that reviews and hears every market of the portfolio's own."""
        machine = self.machine("Portfolio Management")
        watching = machine.state(name="Watching")
        watching.on(event=UpdateID.BarClosed, market=list(self.Markets) or MISSING, action=self._hear_)
        watching.on(event=UpdateID.Proposals, action=self._weigh_)
        watching.on(event=UpdateID.Shutdown, to=machine.state(name="Termination", end=True))
        return machine

class CarefulAPI(PassingAPI):
    """A portfolio that refuses every opening while the account, looked at as each day ends, is more than `Fall` percent below where it started."""

    Defaults = {"MarketManagement": {"Daily": ["D1"]}}
    Days: list = []

    def __init__(self, portfolio_management=None) -> None:
        """Reads the fall.

        Args:
            portfolio_management: The portfolio's parameters.
        """
        super().__init__(portfolio_management)
        self.Fall: float = float(self._setting_("Fall", 0.05))

    def _fallen_(self, update) -> bool:
        """Tells whether the account is below.

        Args:
            update: The closed day.
        """
        return update.Book.Equity < update.Book.InitialBalance * (1.0 - self.Fall / 100.0)

    def _refuse_(self, update) -> list:
        """Lets only what opens nothing through.

        Args:
            update: The proposals.
        """
        return [proposal.Action for proposal in update.Proposals if not self._opening_(proposal.Action)]

    def _remember_(self, name: str):
        """Builds an action that notes the state a day leaves the portfolio in.

        Args:
            name: The state.
        """
        return lambda update: self.Days.append((update.Security.Ticker.UID, update.Bar.Timestamp.DateTime, update.Book.Equity, name))

    def portfolio_management(self) -> MachineAPI:
        """Builds a machine of two states, which the closed day moves between."""
        machine = self.machine("Portfolio Management")
        normal, careful, ended = machine.state(name="Normal"), machine.state(name="Careful"), machine.state(name="Termination", end=True)
        normal.on(event=UpdateID.BarClosed, market="Daily", trigger=self._fallen_, action=self._remember_("Careful"), to=careful, reason="Drawdown")
        normal.on(event=UpdateID.BarClosed, market="Daily", action=self._remember_("Normal"))
        careful.on(event=UpdateID.BarClosed, market="Daily", trigger=self._fallen_, action=self._remember_("Careful"))
        careful.on(event=UpdateID.BarClosed, market="Daily", action=self._remember_("Normal"), to=normal, reason="Recovered")
        normal.on(event=UpdateID.Proposals, action=self._weigh_)
        careful.on(event=UpdateID.Proposals, action=self._refuse_)
        for state in (normal, careful): state.on(event=UpdateID.Shutdown, to=ended)
        return machine

@pytest.fixture(autouse=True)
def portfolios(monkeypatch) -> None:
    """Make the portfolios of these tests known by name and empty what they noted."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, WatchingAPI, CarefulAPI))
    WatchingAPI.Told, CarefulAPI.Days = [], []

def _run_(quant: dict, portfolio: str, mandates: dict, resolution=MISSING, **sections) -> BacktestingAPI:
    """Run scripts under a portfolio over the first week of 2023, on an account in dollars.

    Args:
        quant: The securities by ticker.
        portfolio: The portfolio's name.
        mandates: The `(ticker, timeframe, steps)` of each mandate, by its name.
        resolution: What the run is walked on.
        **sections: What the portfolio is given beside its name.

    Returns:
        The finished engine.
    """
    parameters = [Parameter({"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"]}}, "Mandate.yml") for _, _, steps in mandates.values()]
    pick = lambda values: values[0] if len(mandates) == 1 else values
    system = BacktestingAPI(strategy=ScriptStrategyAPI, security=pick([quant[ticker] for ticker, _, _ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, _ in mandates.values()]), resolution=resolution,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, "Hedged"), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=pick(parameters), portfolio=Parameter({"Portfolio": [portfolio], **sections}, "Portfolio.yml"))
    with system: system.run()
    return system

def _dealt_(system: BacktestingAPI) -> list:
    """Return the trades of each mandate."""
    return [[(trade.Direction, trade.Volume, trade.EntryTimestamp.DateTime, trade.ExitTimestamp.DateTime, trade.EntryPrice.Price, trade.ExitPrice.Price, trade.NetPnL.PnL) for trade in mandate.Book.closed()] for mandate in system.mandates]

def test_the_portfolio_hears_its_daily_bar_before_it_reviews(quant):
    """At every review the portfolio already knows each day that had ended by that very tick, on each product of the run, and none that had not."""
    timeframes = {"First": ("EURUSD", "H1"), "Second": ("GBPUSD", "H1"), "Third": ("EURUSD", "M30")}
    _run_(quant, "Watching", {name: (*each, BUSY) for name, each in timeframes.items()})
    begin = datetime_to_epoch(datetime(2023, 1, 2))
    days = {ticker: [(moment, opened) for moment, opened in _closings_(quant[ticker], "D1") if moment > begin] for ticker in ("EURUSD", "GBPUSD")}
    moments = {name: {opened: moment for moment, opened in _closings_(quant[ticker], timeframe)} for name, (ticker, timeframe) in timeframes.items()}
    reviews = [told for told in WatchingAPI.Told if told[0] == "Review"]
    assert len(reviews) > 100
    late = 0
    for _, bars, known in reviews:
        # The latest bar any mandate was told of says when the review took place
        moment = max(moments[name][datetime_to_epoch(stamp)] for name, stamp in bars.items())
        ended = {ticker: [opened for closed, opened in bars if closed <= moment] for ticker, bars in days.items()}
        assert {ticker: datetime_to_epoch(stamp) for (ticker, _), stamp in known.items()} == {ticker: opened[-1] for ticker, opened in ended.items() if opened}
        late += any(closed == moment for bars in days.values() for closed, _ in bars)
    # Some reviews fall on the very tick that ended a day
    assert late >= 4

def test_each_bar_is_told_once_and_in_the_order_it_became_known(quant):
    """The machine is told of every bar of its markets that ended in the run, each once, in the order of the ticks that ended them, on products nobody trades too."""
    markets = {"Daily": ["D1"], "Cross": [["USDJPY"], ["H4"]]}
    _run_(quant, "Watching", {"First": ("EURUSD", "H1", BUSY), "Second": ("GBPUSD", "H1", BUSY)}, MarketManagement=markets)
    begin, stop = datetime_to_epoch(datetime(2023, 1, 2)), datetime_to_epoch(datetime(2023, 1, 7))
    due = sorted((moment, ticker, name, opened) for ticker, name, timeframe in (("EURUSD", "Daily", "D1"), ("GBPUSD", "Daily", "D1"), ("USDJPY", "Cross", "H4")) for moment, opened in _closings_(quant[ticker], timeframe) if begin < moment < stop)
    heard = [(ticker, name, datetime_to_epoch(stamp)) for kind, ticker, name, stamp in (told for told in WatchingAPI.Told if told[0] == "Bar")]
    assert heard == [(ticker, name, opened) for _, ticker, name, opened in due] and {name for _, name, _ in heard} == {"Daily", "Cross"}

def test_a_portfolio_in_drawdown_changes_state(quant):
    """A portfolio that finds the account down as a day ends refuses the orders that follow, and lets them through again once a day ends with it recovered."""
    mandates = {"First": ("EURUSD", "H1", HOLDING), "Second": ("GBPUSD", "H1", HOLDING[1:])}
    free, careful = _run_(quant, "Passing", mandates), _run_(quant, "Careful", mandates, Fall=[0.4])
    days, closings = CarefulAPI.Days, {ticker: {opened: moment for moment, opened in _closings_(quant[ticker], "D1")} for ticker in ("EURUSD", "GBPUSD")}
    assert [name for ticker, _, _, name in days if ticker == "EURUSD"] == ["Normal", "Careful", "Normal", "Careful"] and all((name == "Careful") == (equity < 99_600.0) for _, _, equity, name in days)
    spans = [(closings[ticker][datetime_to_epoch(stamp)], name) for ticker, stamp, _, name in days]
    entries = lambda system: [datetime_to_epoch(trade[2]) for trades in _dealt_(system) for trade in trades]
    state = lambda moment: next((name for since, name in reversed(spans) if since <= moment), "Normal")
    assert entries(careful) == [moment for moment in entries(free) if state(moment) == "Normal"] and 20 < len(entries(careful)) < len(entries(free)) - 20

@pytest.mark.parametrize("resolution", [MISSING, "M1", "H1"], ids=["ticks", "minutes", "bars"])
@pytest.mark.parametrize("mandates", [1, 3])
def test_a_portfolio_that_only_watches_changes_nothing(quant, mandates, resolution):
    """Reading markets of its own changes no trade and no balance, for one mandate and for several, however the run is walked."""
    asked = dict(list({"First": ("EURUSD", "H1", BUSY), "Second": ("GBPUSD", "H1", BUSY), "Third": ("EURUSD", "H1", HOLDING)}.items())[:mandates])
    plain, watching = _run_(quant, "Passing", asked, resolution), _run_(quant, "Watching", asked, resolution, MarketManagement={"Daily": ["D1"], "Cross": [["USDJPY"], ["H4"]]})
    assert _dealt_(watching) == _dealt_(plain) and watching.account.Balance == plain.account.Balance and all(len(trades) > 10 for trades in _dealt_(plain))
    assert any(told[0] == "Bar" for told in WatchingAPI.Told)

def test_the_indicators_of_a_portfolio_are_read_per_product_with_their_warmup(quant, monkeypatch):
    """An average on the portfolio's own market is, for each product, that of the product's own closes, those before the run's start included."""
    seen = {}

    class AveragingAPI(WatchingAPI):
        """Notes the average of each product at each day."""

        def _hear_(self, update) -> None:
            """Notes the average.

            Args:
                update: The closed bar's update.
            """
            assert self.Products[update.Security.Ticker.UID].Technical.Daily is update.Technical
            seen[update.Security.Ticker.UID, update.Bar.Timestamp.DateTime] = (update.Technical.Slow.Result.last(), update.Market.ClosePoints.Price.tail(5).to_list())

    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (AveragingAPI,))
    _run_(quant, "Averaging", {"First": ("EURUSD", "H1", BUSY), "Second": ("GBPUSD", "H1", BUSY)}, TechnicalManagement={"Daily": {"Slow": ["SMA", 5]}})
    assert {ticker for ticker, _ in seen} == {"EURUSD", "GBPUSD"} and len(seen) >= 8
    for average, closes in seen.values(): assert len(closes) == 5 and average == pytest.approx(sum(closes) / 5, abs=1e-9)

@pytest.mark.parametrize("section", ["TechnicalManagement", "FundamentalManagement", "SentimentalManagement"])
def test_indicators_of_a_portfolio_without_a_market_are_refused(quant, section):
    """Indicators are computed on the portfolio's own markets, so without one they would be left out in silence."""
    with pytest.raises(ValueError, match=f"Portfolio {section}: Refused"): _run_(quant, "Passing", {"First": ("EURUSD", "H1", BUSY)}, **{section: {"Daily": {"Slow": ["SMA", 5]}}})

def test_workers_share_the_tapes_of_the_portfolio(quant):
    """The tapes that a run publishes for its workers include those only its portfolio reads."""
    system = _run_(quant, "Watching", {"First": ("EURUSD", "H1", BUSY)}, MarketManagement={"Cross": [["USDJPY"], ["H4"]]})
    share = system._share_(datetime(2023, 1, 2), datetime(2023, 1, 7))
    try: assert set(share.tapes()) == {quant[ticker].UID for ticker in ("EURUSD", "USDJPY")}
    finally: share.close()

class EagerAPI(WatchingAPI):
    """A portfolio that opens a position for the mandate its setting `For` names as the first hour of the first mandate's product closes."""

    Defaults = {"MarketManagement": {"Clock": ["H1"]}}

    def _hear_(self, update) -> list:
        """Orders on the first bar.

        Args:
            update: The bar's update.
        """
        super()._hear_(update)
        first = self.Mandates[0].Ticker
        return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=None, TakeProfit=None, Mandate=self._setting_("For", "Late"))] if [each[1] for each in self.Told].count(first) == 1 and update.Security.Ticker.UID == first else []

@pytest.mark.parametrize("mandates", [{"Late": ("EURUSD", "D1", ())}, {"Late": ("GBPUSD", "D1", ()), "Early": ("EURUSD", "M30", ())}, {"Early": ("EURUSD", "M30", ()), "Late": ("GBPUSD", "D1", ())}], ids=["alone", "first", "second"])
def test_an_order_of_the_portfolio_for_a_mandate_that_has_not_begun_is_refused(quant, monkeypatch, mandates):
    """A portfolio on hourly bars that orders for a daily mandate before its first day is told there is no price yet, wherever the mandate stands in the run."""
    denied = []
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (EagerAPI,))
    monkeypatch.setattr(BacktestingAPI, "_deny_", lambda self, action, reason, deny=BacktestingAPI._deny_: (denied.append((action.ActionID, reason)), deny(self, action, reason))[1])
    EagerAPI.Told = []
    system = _run_(quant, "Eager", mandates)
    assert denied == [(ActionID.OpenBuyPosition, "NotBegun")] and len(EagerAPI.Told) > 80 and not any(_dealt_(system)[0])

def test_the_portfolio_orders_for_a_mandate_that_has_begun_before_the_first_one_has(quant, monkeypatch):
    """While the first mandate of a run still waits for its first day, an order of the portfolio for another one fills at that instant's price."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (EagerAPI,))
    EagerAPI.Told = []
    system = _run_(quant, "Eager", {"Late": ("GBPUSD", "D1", ()), "Early": ("EURUSD", "M30", ())}, For=["Early"])
    late, early = (mandate.Book for mandate in system.mandates)
    assert not late.BuyPositions and len(early.BuyPositions) == 1 and early.BuyPositions[0].EntryTimestamp.DateTime < datetime(2023, 1, 2, 2)

class OpeningAPI(WatchingAPI):
    """A portfolio that waits for a bar to open."""

    def portfolio_management(self) -> MachineAPI:
        """Builds a machine that waits for the opening of a day."""
        machine = super().portfolio_management()
        machine.state(name="Watching").on(event=UpdateID.BarOpened, market="Daily", action=self._hear_)
        return machine

class SilentAPI(PortfolioAPI):
    """A portfolio with a market and no machine."""

    Defaults = {"MarketManagement": {"Daily": ["D1"]}}

@pytest.mark.parametrize("portfolio, refusal", [
    (OpeningAPI, "Portfolio Management waits for a bar to open · A portfolio is told only of the closed bars of its own markets"),
    (SilentAPI, "Market Daily: Refused · The portfolio has no machine to hear it")])
def test_a_portfolio_that_would_never_hear_its_market_is_refused(quant, monkeypatch, portfolio, refusal):
    """A portfolio that waits for what it is never told, or that declares a market nobody hears, stops the run by name."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (portfolio,))
    with pytest.raises(ValueError, match=refusal): _run_(quant, portfolio.key(), {"First": ("EURUSD", "H1", BUSY)})

def test_mirrored_training_data_refuses_the_markets_of_a_portfolio(quant):
    """Training on mirrored prices is refused by name under a portfolio that reads markets of its own, whose bars stay as they were."""
    system = _run_(quant, "Watching", {"First": ("EURUSD", "H1", BUSY)})
    with pytest.raises(ValueError, match="Mirror: Refused · The markets of a portfolio's own are not mirrored"): LearningAPI._mirror_dataset_(system, system.extract())

def test_a_product_the_provider_does_not_have_is_refused_by_name(quant):
    """A portfolio's market on an unknown product stops the run, naming the market and the product."""
    with pytest.raises(ValueError, match="Market Cross: Refused · NOTHING is not a product of Spotware"): _run_(quant, "Watching", {"First": ("EURUSD", "H1", BUSY)}, MarketManagement={"Cross": [["NOTHING"], ["H4"]]})

def test_a_live_run_refuses_a_portfolio_with_markets_of_its_own():
    """A live run whose portfolio reads markets of its own is refused by name, as the cBot sends no bars for them."""
    system = object.__new__(RealtimeAPI)
    system.portfolio, system.mandates, system._timeframe_ = WatchingAPI(), [SimpleNamespace(Ticker="EURUSD")], TimeframeAPI(UID="H1")
    system.strategy = SimpleNamespace(Pricing=ScriptStrategyAPI.Pricing)
    with pytest.raises(ValueError, match="Market Daily: Refused · A portfolio reads markets of its own offline only for now"): system._products_()