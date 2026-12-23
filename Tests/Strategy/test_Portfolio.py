"""Tests of the portfolio strategies: catalog resolution, the portfolio machine, the `Exposure` review and what `Rotation` holds and when it rotates."""
from datetime import datetime
from itertools import permutations
from random import Random
from types import SimpleNamespace

import pytest

from Library.Book.Position import PositionAPI, PositionType
from Library.Database.Dataframe import pl
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID, CloseBuyPositionActionAPI, CloseSellLimitOrderActionAPI, CloseSellPositionActionAPI, CompleteActionAPI, DecreaseBuyPositionVolumeActionAPI, IncreaseBuyPositionVolumeActionAPI, ModifyBuyPositionStopLossActionAPI, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI, UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import ExposureAPI, PortfolioAPI, RotationAPI
from Library.Strategy.Portfolio.Exposure import TallyAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.System.View import ViewAPI
from Library.Universe.Contract import ContractAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

class _Weekly_(PortfolioAPI):
    """A portfolio strategy whose machine completes on every closed bar."""

    def portfolio_management(self):
        """Builds the portfolio machine, which answers a closed bar with a complete action.

        Returns:
            The portfolio machine.
        """
        machine = self.machine("Portfolio Management")
        watching = machine.state(name="Watching")
        watching.on(event=UpdateID.BarClosed, action=lambda update: [CompleteActionAPI()])
        watching.on(event=UpdateID.Shutdown, to=machine.state(name="Termination", end=True))
        return machine

def test_a_run_without_a_portfolio_strategy_takes_the_base_one_which_adds_no_machine():
    """Without a portfolio setting the catalog returns the base strategy, which adds no machine to the dispatcher."""
    assert CatalogAPI.portfolio(None) is PortfolioAPI
    assert CatalogAPI.portfolio(Parameter({"PositionMode": ["Netting"]}, "test.yml")) is PortfolioAPI
    assert PortfolioAPI().portfolio_management() is None
    assert len(DispatcherAPI(portfolio_machine=None)._machines_) == 4

def test_an_unknown_portfolio_strategy_is_refused_by_name_and_the_known_ones_resolve():
    """An unknown portfolio name raises a `ValueError` listing the known ones, and the known names resolve to their classes."""
    with pytest.raises(ValueError, match="Portfolio Momentum: Refused · Unknown · Known Exposure · Rotation"):
        CatalogAPI.portfolio(Parameter({"Portfolio": ["Momentum"]}, "test.yml"))
    with pytest.raises(ValueError, match="Portfolio Limits: Refused · Unknown · Known Exposure · Rotation"):
        CatalogAPI.portfolio(Parameter({"Portfolio": ["Limits"]}, "test.yml"))
    assert CatalogAPI.portfolio(Parameter({"Portfolio": ["Exposure"]}, "test.yml")) is ExposureAPI
    assert CatalogAPI.portfolio(Parameter({"Portfolio": ["Rotation"]}, "test.yml")) is RotationAPI

def test_a_portfolio_strategy_with_a_machine_runs_beside_the_mandates(monkeypatch):
    """A portfolio strategy with a machine adds a fifth machine to the dispatcher, and that machine answers a bar update."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (_Weekly_,))
    portfolio = CatalogAPI.portfolio(Parameter({"Portfolio": ["_Weekly_"]}, "test.yml"))
    assert portfolio is _Weekly_
    engine = DispatcherAPI(portfolio_machine=portfolio().portfolio_management())
    assert len(engine._machines_) == 5 and len(engine.perform(UpdateID.BarClosed, None)) == 1

PAIRS = {"EURUSD": ("EUR", "USD"), "EURJPY": ("EUR", "JPY"), "GBPUSD": ("GBP", "USD")}

def _market_(closes: tuple = (1.0,)):
    """Builds a market stub with a closing bar, a timestamp, an hourly timeframe and a series of closes.

    Args:
        closes: The close prices, oldest first.

    Returns:
        A namespace shaped like a market.
    """
    tick = SimpleNamespace(BidBaseConversion=1.0, BidQuoteConversion=1.0, Timestamp=SimpleNamespace(DateTime=datetime(2024, 1, 2, 1)))
    bar = SimpleNamespace(ClosePoint=SimpleNamespace(BidTick=tick), Timestamp=SimpleNamespace(DateTime=datetime(2024, 1, 2)), Timeframe=SimpleNamespace(Minutes=60.0))
    return SimpleNamespace(Bar=bar, ClosePoints=SimpleNamespace(Price=SimpleNamespace(tail=lambda n, closes=closes: pl.Series(list(closes)[-n:]))))

def _security_(ticker: str):
    """Builds a security stub for one of the `PAIRS` with a pip size and a margin calculation.

    Args:
        ticker: The pair ticker.

    Returns:
        A namespace shaped like a security.
    """
    base, quote = PAIRS[ticker]
    return SimpleNamespace(Ticker=SimpleNamespace(UID=ticker, BaseAsset=base, QuoteAsset=quote), Contract=SimpleNamespace(PipSize=0.0001, margin=lambda volume, rate, leverage, held=0.0: volume * rate / leverage))

def _position_(uid: int, direction: Direction, entry: float, stop: float, volume: float = 10_000.0) -> PositionAPI:
    """Builds a position.

    Args:
        uid: The position ID.
        direction: The position direction.
        entry: The entry price.
        stop: The stop-loss price.
        volume: The position volume.

    Returns:
        The position.
    """
    return PositionAPI(UID=uid, Direction=direction, EntryPrice=entry, StopLossPrice=stop, Volume=volume)

def _book_(*positions):
    """Builds a book stub holding the given positions split by direction and no orders.

    Args:
        *positions: The open positions.

    Returns:
        A namespace shaped like a book.
    """
    return SimpleNamespace(BuyPositions=[p for p in positions if p.Direction == Direction.Buy], SellPositions=[p for p in positions if p.Direction == Direction.Sell], BuyOrders=[], SellOrders=[])

def _update_(proposals: list, books: dict = MISSING, equity: float = 10_000.0, weights: dict = MISSING, event: UpdateID = UpdateID.BarClosed, closes: dict = MISSING, traded: tuple = tuple(PAIRS), hour: int = 0) -> ProposalsUpdateAPI:
    """Builds a proposals update with an account, and a mandate with its book, market and security for each pair traded.

    Args:
        proposals: The mandate proposals under review.
        books: The books by ticker; a ticker without one gets an empty book.
        equity: The account equity and balance.
        weights: The weights by ticker; a ticker without one gets a weight of one.
        event: The event that triggered the review.
        closes: The close series by ticker; a ticker without one gets a single close of 1.0.
        traded: The pairs of the run.
        hour: The hour of the bar every market closed last.

    Returns:
        The proposals update.
    """
    books, closes, weights, account = books or {}, closes or {}, weights or {}, SimpleNamespace(Leverage=30.0, Balance=equity)
    total = SimpleNamespace(Equity=equity, Account=account)
    mandates = [SimpleNamespace(Name=ticker, Ticker=ticker, Security=_security_(ticker), Markets={"Main": _market_(closes.get(ticker, (1.0,)))}, Reads={}, Tick=None, Book=books.get(ticker, _book_()), Weight=weights.get(ticker, 1.0), Halt=None) for ticker in traded]
    for each in mandates: each.Markets["Main"].Bar.Timestamp.DateTime = datetime(2024, 1, 2, hour)
    return ProposalsUpdateAPI(Account=account, Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=total, Portfolio=ViewAPI(mandates, total), Event=event, Proposals=proposals,
                              Books={each.Name: each.Book for each in mandates}, Markets={each.Name: each.Markets["Main"] for each in mandates}, Securities={each.Name: each.Security for each in mandates})

def _open_(ticker: str, direction: Direction = Direction.Buy, stop: float = 50.0, volume: float = 10_000.0, signal: float = 1.0) -> ProposalAPI:
    """Builds a proposal that opens a normal position.

    Args:
        ticker: The pair ticker.
        direction: The side to open.
        stop: The stop loss.
        volume: The volume to open.
        signal: The signal strength of the proposal.

    Returns:
        The proposal.
    """
    builder = OpenBuyPositionActionAPI if direction == Direction.Buy else OpenSellPositionActionAPI
    return ProposalAPI(Mandate=ticker, Action=builder(PositionType=PositionType.Normal, Volume=volume, StopLoss=stop, TakeProfit=None, Security=ticker), Signal=signal)

def _exposure_(**settings) -> ExposureAPI:
    """Builds an `Exposure` portfolio from the given settings.

    Args:
        **settings: The limit settings by name, each given as a single value.

    Returns:
        The portfolio strategy.
    """
    return ExposureAPI(Parameter({"Portfolio": ["Exposure"], **{key: [value] for key, value in settings.items()}}, "test.yml"))

def test_exposure_caps_the_open_positions_and_ranks_the_proposals_that_compete_for_a_slot():
    """`Exposure` caps the number of positions and ranks the competing proposals by order, signal or risk."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0950))}
    proposals = [_open_("EURJPY", signal=0.2), _open_("GBPUSD", signal=-0.9)]
    assert [action.Security for action in _exposure_(MaxPositions=2).review(_update_(proposals, held))] == ["EURJPY"]
    assert [action.Security for action in _exposure_(MaxPositions=2, Ranking="Signal").review(_update_(proposals, held))] == ["GBPUSD"]
    assert [action.Security for action in _exposure_(MaxPositions=2, Ranking="Risk").review(_update_([_open_("EURJPY", stop=60.0), _open_("GBPUSD", stop=40.0)], held))] == ["GBPUSD"]

def test_a_close_passes_and_frees_its_slot_in_the_same_review():
    """A close proposal always passes and frees its slot for an open in the same review."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0950))}
    close = ProposalAPI(Mandate="EURUSD", Action=CloseBuyPositionActionAPI(PositionID=1, Security="EURUSD"))
    assert [action.ActionID for action in _exposure_(MaxPositions=1).review(_update_([close, _open_("GBPUSD")], held))] == [ActionID.CloseBuyPosition, ActionID.OpenBuyPosition]

def _asked_(exposure: ExposureAPI, update: ProposalsUpdateAPI) -> list:
    """Reviews an update and returns, for each proposal, True when it was let through, otherwise the reason.

    Args:
        exposure: The portfolio.
        update: The proposals update.
    """
    approved = exposure.review(update)
    return [True if any(action is proposal.Action for action in approved) else proposal.Reason for proposal in update.Proposals]

def test_the_currency_risk_is_shared_by_the_mandates_that_trade_the_currency():
    """Two of three pairs trade the euro, so each has half of its cap, a side at a time, whatever the other holds; the yen is traded by one, which has it all."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=2.0)
    assert _asked_(exposure, _update_([_open_("EURUSD", stop=50.0)], held)) == ["MaxCurrencyRisk 2% on Long EUR · Share 1%"]
    assert _asked_(exposure, _update_([_open_("EURUSD", stop=40.0)], held)) == [True]
    assert _asked_(exposure, _update_([_open_("EURUSD", direction=Direction.Sell, stop=90.0)], held)) == [True]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=100.0)], held)) == [True]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=150.0)], held)) == ["MaxCurrencyRisk 2% on Long EUR · Share 1%"]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=150.0)], held, traded=("EURJPY", "GBPUSD"))) == [True]

def test_a_share_follows_the_weight():
    """A mandate with three times the weight of another has three times its share of what both can use."""
    exposure, weights = _exposure_(MaxCurrencyRisk=2.0), {"EURUSD": 3.0, "GBPUSD": 9.0}
    assert _asked_(exposure, _update_([_open_("EURUSD", stop=50.0)], weights=weights)) == [True]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=50.0)], weights=weights)) == [True]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=51.0)], weights=weights)) == ["MaxCurrencyRisk 2% on Long EUR · Share 0.5%"]

def test_what_one_holds_above_its_share_is_taken_from_the_others():
    """Once weights move, a mandate may hold more than its new share; the others then divide what is left, so the whole cap still holds."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0850))}
    exposure = _exposure_(MaxCurrencyRisk=2.0)
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=50.0)], held)) == [True]
    assert _asked_(exposure, _update_([_open_("EURJPY", stop=51.0)], held)) == ["MaxCurrencyRisk 2% on Long EUR · Share 0.5%"]

def test_the_margin_usage_is_shared_by_every_mandate():
    """Half of the equity is 5,000 for three mandates, so a third of it each, and what a mandate holds and has waiting counts."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940, volume=30_000.0))}
    exposure = _exposure_(MaxMarginUsage=50.0)
    assert _asked_(exposure, _update_([_open_("EURUSD", volume=21_000.0)], held)) == ["MaxMarginUsage 50% · Share 16.7%"]
    assert _asked_(exposure, _update_([_open_("EURUSD", volume=20_000.0), _open_("GBPUSD", volume=50_000.0), _open_("GBPUSD", volume=1_000.0)], held)) == [True, True, "MaxMarginUsage 50% · Share 16.7%"]
    assert _asked_(exposure, _update_([_open_("EURUSD", volume=120_000.0)], held, traded=("EURUSD",))) == [True]

@pytest.mark.parametrize("seed", range(40))
def test_a_share_is_the_same_whoever_asks_first(seed):
    """Random orders, weights and holdings, some above their share, get the same answers in every order of the mandates, and no cap is passed that was not passed before."""
    source = Random(seed)
    side = lambda: source.choice((Direction.Buy, Direction.Sell))
    held, uid = {}, 0
    for ticker in PAIRS:
        positions = []
        for _ in range(source.randrange(3)):
            uid, direction = uid + 1, side()
            positions.append(_position_(uid, direction, 1.1, 1.1 - (0.0001 if direction is Direction.Buy else -0.0001) * source.randrange(5, 90), volume=source.randrange(1, 30) * 1_000.0))
        held[ticker] = _book_(*positions)
    weights = {ticker: source.choice((0.25, 0.5, 1.0, 2.0)) for ticker in PAIRS}
    orders = {ticker: [(side(), float(source.randrange(5, 90)), source.randrange(1, 40) * 1_000.0) for _ in range(source.randrange(1, 4))] for ticker in PAIRS}
    exposure, answers = _exposure_(MaxCurrencyRisk=2.0, MaxMarginUsage=40.0), []
    for asking in permutations(PAIRS):
        update = _update_([_open_(ticker, direction, stop, volume) for ticker in asking for direction, stop, volume in orders[ticker]], held, weights=weights)
        told = _asked_(exposure, update)
        answers.append(sorted((proposal.Mandate, place, str(answer)) for ticker in PAIRS for place, (proposal, answer) in enumerate(each for each in zip(update.Proposals, told) if each[0].Mandate == ticker)))
        before, after = {}, {}
        for name, book in held.items():
            for item in (*book.BuyPositions, *book.SellPositions):
                for key in update.Portfolio.sides(name, item.Direction): before[key] = before.get(key, 0.0) + update.Portfolio.risk(name, item.Direction, *update.Portfolio.levels(item), item.Volume)
        after = dict(before)
        for proposal, answer in zip(update.Proposals, told):
            if answer is not True: continue
            for key in update.Portfolio.sides(proposal.Mandate, proposal.Action.Direction): after[key] = after.get(key, 0.0) + proposal.Action.StopLoss * 0.0001 * proposal.Action.Volume
        assert all(risk <= max(200.0, before.get(key, 0.0)) + 1e-6 for key, risk in after.items())
    assert all(each == answers[0] for each in answers)

def _closing_(ticker: str, uid: int, direction: Direction = Direction.Buy) -> ProposalAPI:
    """Builds a proposal that closes a position.

    Args:
        ticker: The pair ticker.
        uid: The position.
        direction: Its side.
    """
    return ProposalAPI(Mandate=ticker, Action=(CloseBuyPositionActionAPI if direction is Direction.Buy else CloseSellPositionActionAPI)(PositionID=uid, Security=ticker))

HEDGED = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0900)), "EURJPY": _book_(_position_(2, Direction.Sell, 1.1000, 1.1100))}

def test_a_close_that_uncovers_a_hedge_is_refused():
    """A euro bought by one mandate and sold by another cancel out, so neither may leave the other alone past the cap; without that cap, or on a wider one, a close always goes."""
    for ticker, uid, direction, left in (("EURUSD", 1, Direction.Buy, "Short EUR"), ("EURJPY", 2, Direction.Sell, "Long EUR")):
        assert _asked_(_exposure_(MaxNetCurrencyRisk=0.7), _update_([_closing_(ticker, uid, direction)], HEDGED)) == [f"MaxNetCurrencyRisk 0.7% on {left}"]
        assert _asked_(_exposure_(MaxNetCurrencyRisk=1.0), _update_([_closing_(ticker, uid, direction)], HEDGED)) == [True]
        assert _asked_(_exposure_(MaxCurrencyRisk=0.1), _update_([_closing_(ticker, uid, direction)], HEDGED)) == [True]
    smaller = lambda volume: _change_("EURUSD", DecreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=volume, Security="EURUSD"))
    assert _asked_(_exposure_(MaxNetCurrencyRisk=0.7), _update_([smaller(3_000.0)], HEDGED)) == [True]
    assert _asked_(_exposure_(MaxNetCurrencyRisk=0.7), _update_([smaller(2_000.0)], HEDGED)) == ["MaxNetCurrencyRisk 0.7% on Short EUR"]

def test_both_sides_of_a_hedge_leave_together():
    """Two mandates that both want out are let out at once, though neither may leave alone, also when the second asks after the first was refused; that wish ends with the next bar of its mandate."""
    first, second = lambda: _closing_("EURUSD", 1), lambda: _closing_("EURJPY", 2, Direction.Sell)
    assert _asked_(_exposure_(MaxNetCurrencyRisk=0.7), _update_([first(), second()], HEDGED)) == [True, True]
    exposure, wish = _exposure_(MaxNetCurrencyRisk=0.7), first()
    assert exposure.review(_update_([wish], HEDGED)) == [] and exposure.review(_update_([_open_("GBPUSD", Direction.Sell, stop=10.0)], HEDGED)) != []
    assert {id(wish.Action)} < {id(action) for action in exposure.review(_update_([second()], HEDGED))}
    late = _exposure_(MaxNetCurrencyRisk=0.7)
    assert late.review(_update_([first()], HEDGED)) == [] and late.review(_update_([second()], HEDGED, hour=1)) == []

def test_a_close_held_back_for_a_mandate_that_has_left_is_forgotten():
    """Its position was closed by its stop and the mandate left the file; what the portfolio remembers of it after the restart keeps nobody else's order from being judged."""
    exposure, after = _exposure_(MaxNetCurrencyRisk=0.7), _exposure_(MaxNetCurrencyRisk=0.7)
    assert exposure.review(_update_([_closing_("EURUSD", 1)], HEDGED)) == []
    after.recall(exposure.memory())
    update = _update_([_open_("GBPUSD", stop=10.0)], {})
    for part in (update.Books, update.Markets, update.Securities): part.pop("EURUSD")
    assert _asked_(after, update) == [True] and not after.memory()["Leaving"]

def test_an_order_that_waits_covers_nothing_yet():
    """A waiting order counts where it would add once filled and not where it would cover, so what stands uncovered today is never hidden by it and it can always be cancelled."""
    order = SimpleNamespace(UID=9, Direction=Direction.Sell, Volume=10_000.0, StopPrice=None, LimitPrice=SimpleNamespace(Price=1.1000), StopLossPrice=SimpleNamespace(Price=1.1100))
    book = _book_()
    book.SellOrders = [order]
    exposure, held = _exposure_(MaxNetCurrencyRisk=0.7), {"EURJPY": book}
    assert _asked_(exposure, _update_([_open_("EURUSD", stop=80.0)], held)) == ["MaxNetCurrencyRisk 0.7% on Long EUR"]
    assert _asked_(exposure, _update_([_open_("EURUSD", stop=60.0)], held)) == [True]
    cancel = ProposalAPI(Mandate="EURJPY", Action=CloseSellLimitOrderActionAPI(OrderID=9, Security="EURJPY"))
    assert _asked_(exposure, _update_([cancel], {**held, "EURUSD": HEDGED["EURUSD"]})) == [True]

def test_a_close_never_waits_for_a_rate():
    """What cannot be measured for want of a rate is refused when it opens and let go when it closes."""
    def blind(proposals: list) -> ProposalsUpdateAPI:
        """Builds an update whose markets know no rate to the account's currency."""
        update = _update_(proposals, HEDGED)
        for market in update.Markets.values(): market.Bar.ClosePoint.BidTick.BidBaseConversion = market.Bar.ClosePoint.BidTick.BidQuoteConversion = None
        return update
    assert _asked_(_exposure_(MaxNetCurrencyRisk=0.7), blind([_closing_("EURUSD", 1), _open_("EURUSD", stop=1.0)])) == [True, "MaxNetCurrencyRisk 0.7% on Long EUR"]

def _change_(ticker: str, action) -> ProposalAPI:
    """Builds a proposal that changes an existing position.

    Args:
        ticker: The pair ticker.
        action: The change action.

    Returns:
        The proposal, with a unit signal.
    """
    return ProposalAPI(Mandate=ticker, Action=action, Signal=1.0)

def test_a_larger_volume_counts_in_the_currency_risk_and_a_smaller_one_passes():
    """A volume increase counts toward the currency risk and a volume decrease passes."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=1.0)
    assert exposure.review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=20_000.0, Security="EURUSD"))], held, traded=("EURUSD",))) == []
    assert len(exposure.review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=15_000.0, Security="EURUSD"))], held, traded=("EURUSD",)))) == 1
    assert len(_exposure_(MaxCurrencyRisk=0.1).review(_update_([_change_("EURUSD", DecreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=5_000.0, Security="EURUSD"))], held))) == 1

def test_a_larger_volume_counts_in_the_margin_usage_but_not_in_the_position_count():
    """A volume increase counts toward the margin usage but takes no position slot."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    assert len(_exposure_(MaxMarginUsage=50.0, MaxPositions=1).review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=150_000.0, Security="EURUSD"))], held, traded=("EURUSD",)))) == 1
    assert _exposure_(MaxMarginUsage=50.0).review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=151_000.0, Security="EURUSD"))], held, traded=("EURUSD",))) == []

def _tiered_(update: ProposalsUpdateAPI, tiers: str) -> ProposalsUpdateAPI:
    """Gives every product of an update leverage tiers.

    Args:
        update: The proposals update.
        tiers: The tiers.

    Returns:
        The update.
    """
    for mandate in update.Portfolio._mandates_.values(): mandate.Security.Contract = ContractAPI(PipSize=0.0001, Leverage=tiers)
    return update

def test_the_margin_usage_counts_each_tier_once():
    """What is held is measured in its own tiers and not beyond them, and each order of a review goes on where the one before it ended."""
    tiers, held = "10000:30|1000000:3", {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    review = lambda usage, held, *volumes: _asked_(_exposure_(MaxMarginUsage=usage), _tiered_(_update_([_open_("EURUSD", volume=volume) for volume in volumes], held, traded=("EURUSD",)), tiers))
    assert review(5.0, held, 100.0) == [True] and review(5.0, held, 600.0) == ["MaxMarginUsage 5% · Share 5%"]
    assert review(40.0, None, 10_000.0, 10_000.0, 10_000.0) == [True, True, "MaxMarginUsage 40% · Share 40%"]

def test_two_mandates_on_one_product_share_its_tiers_by_volume():
    """The margin of a side belongs to its holders by what each holds, whoever came first, and adds up to what the account holds; one that leaves takes nothing of the other's."""
    security = SimpleNamespace(Contract=ContractAPI(Leverage="1000000:500|5000000:200|10000000:100"), Ticker=SimpleNamespace(BaseAsset="EUR", QuoteAsset="USD"))
    mandates = [SimpleNamespace(Name=name, Ticker="EURUSD", Security=security, Book=_book_(), Weight=1.0, Halt=None, Markets={"Main": _market_()}, Reads={}, Tick=None) for name in ("Fast", "Slow")]
    tally = TallyAPI(ViewAPI(mandates, SimpleNamespace(Account=SimpleNamespace(Leverage=1_000.0))))
    for name in ("Fast", "Slow"): tally.add(name, Direction.Buy, 0.0, 1e6, 1)
    assert tally.Margins == {"Fast": pytest.approx(3_500.0), "Slow": pytest.approx(3_500.0)}
    assert tally.after([("Fast", Direction.Buy, 0.0, -1e6, -1)]).Margins == {"Fast": 0.0, "Slow": pytest.approx(2_000.0)}

def test_a_wider_or_removed_stop_counts_in_the_currency_risk_and_a_tighter_one_passes():
    """A wider or removed stop counts toward the currency risk and a tighter one passes."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=1.0)
    assert exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=1.0890, Security="EURUSD"))], held, traded=("EURUSD",))) == []
    assert exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=None, Security="EURUSD"))], held, traded=("EURUSD",))) == []
    assert len(exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=1.0960, Security="EURUSD"))], held, traded=("EURUSD",)))) == 1

def test_a_stop_beyond_the_entry_risks_nothing():
    """A position whose stop is beyond its entry price adds no currency risk."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.1020))}
    assert [action.Security for action in _exposure_(MaxCurrencyRisk=0.6).review(_update_([_open_("EURUSD", stop=50.0)], held, traded=("EURUSD",)))] == ["EURUSD"]

def _rotation_(books: dict = MISSING, stamp: datetime = datetime(2024, 1, 2), **settings) -> tuple:
    """Builds a running `Rotation` over the three `PAIRS`, of which EURUSD is the strongest and GBPUSD the weakest.

    Args:
        books: The books by ticker; a ticker without one gets an empty book.
        stamp: The time of the bar each mandate closed last.
        **settings: What it is given beside a lookback of two bars.

    Returns:
        The portfolio, its machine and its mandates by ticker.
    """
    rotation = RotationAPI(Parameter({"Portfolio": ["Rotation"], "Lookback": [2], **settings}, "test.yml"))
    closes = {"EURUSD": (1.00, 1.01, 1.05), "EURJPY": (150.0, 150.5, 150.1), "GBPUSD": (1.30, 1.28, 1.25)}
    mandates = {ticker: SimpleNamespace(Name=f"Mandate {ticker}", Ticker=ticker, Market=_market_(closes[ticker]), Book=(books or {}).get(ticker, _book_()), Timeframes={"Main": TimeframeAPI(UID="H1")}) for ticker in PAIRS}
    for mandate in mandates.values(): mandate.Market.Bar.Timestamp.DateTime = stamp
    rotation.Mandates = list(mandates.values())
    machine = rotation.portfolio_management()
    machine.perform(UpdateID.Execution, None)
    return rotation, machine, mandates

def test_a_rotation_holds_the_strongest_long_and_the_weakest_short_and_refuses_the_mandates_opens():
    """`Rotation` opens the strongest and shorts the weakest instruments, closes the held ones outside them and refuses the mandates' own opens."""
    rotation, machine, _ = _rotation_({"EURJPY": _book_(_position_(7, Direction.Buy, 150.0, 149.0))}, Volume=[20_000.0])
    actions = machine.perform(UpdateID.BarClosed, None)
    assert [(action.ActionID, action.Security, action.Mandate) for action in actions] == [(ActionID.OpenBuyPosition, "EURUSD", "Mandate EURUSD"), (ActionID.CloseBuyPosition, "EURJPY", "Mandate EURJPY"), (ActionID.OpenSellPosition, "GBPUSD", "Mandate GBPUSD")]
    opening = _open_("EURUSD")
    assert actions[0].Volume == 20_000.0 and rotation.review(_update_([opening])) == [] and opening.Reason == "Held by Rotation"

@pytest.mark.parametrize("timeframes, refusal", [(("H1", "H1"), None), (("T100",), "T100"), (("H1", "R10"), "H1 · R10"), (("H4", "M30", "H4"), "H4 · M30")])
def test_a_rotation_refuses_mandates_that_share_no_bar_of_fixed_time(timeframes, refusal):
    """`Rotation` counts its period by the time of the bar all its mandates close together, so tick and Renko bars and mandates of several timeframes are refused when the run starts."""
    rotation = RotationAPI(Parameter({"Portfolio": ["Rotation"]}, "test.yml"))
    rotation.Mandates = [SimpleNamespace(Timeframes={"Main": TimeframeAPI(UID=timeframe), "Filter": TimeframeAPI(UID="D1")}) for timeframe in timeframes]
    if refusal:
        with pytest.raises(ValueError, match=f"Portfolio Rotation: Refused · .* {refusal}$"): rotation.portfolio_management()
    else: assert rotation.portfolio_management() is not None

def test_a_rotation_passes_the_mandates_protective_actions_unless_it_closes_their_position():
    """`Rotation` passes the mandates' protective actions, except those on a position it closes, and refuses volume increases and opens."""
    held = {"EURJPY": _book_(_position_(7, Direction.Buy, 150.0, 149.0))}
    rotation, machine, _ = _rotation_(held)
    def proposals() -> list:
        """Builds what the mandate asks for on its position, and an open."""
        return [_change_("EURJPY", ModifyBuyPositionStopLossActionAPI(PositionID=7, StopLoss=149.5, Security="EURJPY")), _change_("EURJPY", CloseBuyPositionActionAPI(PositionID=7, Security="EURJPY")),
                _change_("EURJPY", IncreaseBuyPositionVolumeActionAPI(PositionID=7, Volume=20_000.0, Security="EURJPY")), _open_("GBPUSD")]
    asked = proposals()
    assert [action.ActionID for action in rotation.review(_update_(asked, held))] == [ActionID.ModifyBuyPositionStopLoss, ActionID.CloseBuyPosition]
    assert [proposal.Reason for proposal in asked] == [None, None, "Held by Rotation", "Held by Rotation"]
    machine.perform(UpdateID.BarClosed, None)
    asked = proposals()
    assert rotation.review(_update_(asked, held)) == [] and [proposal.Reason for proposal in asked] == ["Closed by Rotation", "Closed by Rotation", "Held by Rotation", "Held by Rotation"]

def test_a_rotation_waits_for_every_mandate_but_a_silent_one():
    """A rotation is due on the bars its period names and comes once every mandate has closed that bar; one that already let the bar before pass is not waited for, and a later bar ends the wait."""
    _, machine, mandates = _rotation_(stamp=datetime(2024, 1, 1, 22), Period=[24])
    def closed(ticker: str, day: int, hour: int) -> bool:
        """Closes a bar of one mandate and tells whether the portfolio rotated."""
        mandates[ticker].Market.Bar.Timestamp.DateTime = datetime(2024, 1, day, hour)
        return bool(machine.perform(UpdateID.BarClosed, None))
    # Every mandate closes the bar before, then the due one, and the last to close it brings the rotation
    assert [closed(ticker, 1, 23) for ticker in PAIRS] == [False, False, False]
    assert [closed(ticker, 2, 0) for ticker in PAIRS] == [False, False, True]
    assert [closed(ticker, 2, hour) for hour in range(1, 24) for ticker in PAIRS] == [False] * 69
    # The third one closed the bar before, so it is awaited until a later bar shows that it had none
    assert [closed("EURUSD", 3, 0), closed("EURJPY", 3, 0), closed("EURUSD", 3, 1), closed("EURJPY", 3, 1)] == [False, False, True, False]
    assert not any([closed(ticker, 3, hour) for hour in range(2, 24) for ticker in ("EURUSD", "EURJPY")])
    # By now it has been silent for a day, so nobody waits for it
    assert [closed("EURUSD", 4, 0), closed("EURJPY", 4, 0), closed("GBPUSD", 4, 0)] == [False, True, False]