"""Tests of the portfolio strategies: catalog resolution, the portfolio machine, the `Exposure` and `Rotation` reviews and the system's holding of mandate proposals."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from Library.Book.Position import PositionAPI, PositionType
from Library.Database.Dataframe import pl
from Library.Market.Price import Direction
from Library.Protocol.Action import ActionID, CloseBuyPositionActionAPI, CompleteActionAPI, DecreaseBuyPositionVolumeActionAPI, IncreaseBuyPositionVolumeActionAPI, ModifyBuyPositionStopLossActionAPI, OpenBuyPositionActionAPI, OpenSellPositionActionAPI
from Library.Protocol.Update import ProposalAPI, ProposalsUpdateAPI, UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Markets import MarketsAPI
from Library.Strategy.Portfolio import ExposureAPI, PortfolioAPI, RotationAPI
from Library.System.Dispatcher import DispatcherAPI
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
    tick = SimpleNamespace(BidBaseConversion=1.0, BidQuoteConversion=1.0)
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
    return SimpleNamespace(Ticker=SimpleNamespace(BaseAsset=base, QuoteAsset=quote), Contract=SimpleNamespace(PipSize=0.0001, margin=lambda volume, rate, leverage: volume * rate / leverage))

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

def _update_(proposals: list, books: dict = MISSING, equity: float = 10_000.0, used: float = 0.0, event: UpdateID = UpdateID.BarClosed, closes: dict = MISSING) -> ProposalsUpdateAPI:
    """Builds a proposals update for the three `PAIRS` with an account, books, markets and securities.

    Args:
        proposals: The mandate proposals under review.
        books: The books by ticker; a ticker without one gets an empty book.
        equity: The account equity and balance.
        used: The margin in use.
        event: The event that triggered the review.
        closes: The close series by ticker; a ticker without one gets a single close of 1.0.

    Returns:
        The proposals update.
    """
    books, closes = books or {}, closes or {}
    return ProposalsUpdateAPI(Account=SimpleNamespace(MarginUsed=used, Leverage=30.0, Balance=equity), Security=None, Market=None, Technical=None, Fundamental=None, Sentimental=None, Book=SimpleNamespace(Equity=equity), Event=event, Proposals=proposals,
                              Books={ticker: books.get(ticker, _book_()) for ticker in PAIRS}, Markets={ticker: _market_(closes.get(ticker, (1.0,))) for ticker in PAIRS}, Securities={ticker: _security_(ticker) for ticker in PAIRS})

def _open_(mandate: int, ticker: str, direction: Direction = Direction.Buy, stop: float = 50.0, volume: float = 10_000.0, signal: float = 1.0) -> ProposalAPI:
    """Builds a proposal that opens a normal position.

    Args:
        mandate: The proposing mandate.
        ticker: The pair ticker.
        direction: The side to open.
        stop: The stop loss.
        volume: The volume to open.
        signal: The signal strength of the proposal.

    Returns:
        The proposal.
    """
    builder = OpenBuyPositionActionAPI if direction == Direction.Buy else OpenSellPositionActionAPI
    return ProposalAPI(Mandate=mandate, Ticker=ticker, Action=builder(PositionType=PositionType.Normal, Volume=volume, StopLoss=stop, TakeProfit=None, Security=ticker), Signal=signal)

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
    proposals = [_open_(1, "EURJPY", signal=0.2), _open_(2, "GBPUSD", signal=-0.9)]
    assert [action.Security for action in _exposure_(MaxPositions=2).review(_update_(proposals, held))] == ["EURJPY"]
    assert [action.Security for action in _exposure_(MaxPositions=2, Ranking="Signal").review(_update_(proposals, held))] == ["GBPUSD"]
    assert [action.Security for action in _exposure_(MaxPositions=2, Ranking="Risk").review(_update_([_open_(1, "EURJPY", stop=60.0), _open_(2, "GBPUSD", stop=40.0)], held))] == ["GBPUSD"]

def test_a_close_passes_and_frees_its_slot_in_the_same_review():
    """A close proposal always passes and frees its slot for an open in the same review."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0950))}
    close = ProposalAPI(Mandate=0, Ticker="EURUSD", Action=CloseBuyPositionActionAPI(PositionID=1, Security="EURUSD"))
    assert [action.ActionID for action in _exposure_(MaxPositions=1).review(_update_([close, _open_(2, "GBPUSD")], held))] == [ActionID.CloseBuyPosition, ActionID.OpenBuyPosition]

def test_the_currency_risk_adds_up_by_currency_and_side():
    """Currency risk sums over the positions of the same currency and side and rejects an open that would exceed the limit."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=1.0)
    assert exposure.review(_update_([_open_(1, "EURJPY", stop=50.0)], held)) == []
    assert [action.Security for action in exposure.review(_update_([_open_(2, "GBPUSD", direction=Direction.Sell, stop=50.0)], held))] == ["GBPUSD"]
    assert [action.Security for action in exposure.review(_update_([_open_(1, "EURJPY", stop=30.0)], held))] == ["EURJPY"]

def test_the_margin_usage_counts_what_the_open_would_hold():
    """An open is rejected when the margin in use plus the margin it would hold exceeds the limit."""
    exposure = _exposure_(MaxMarginUsage=50.0)
    assert exposure.review(_update_([_open_(0, "EURUSD", volume=45_000.0)], used=4_000.0)) == []
    assert len(exposure.review(_update_([_open_(0, "EURUSD", volume=15_000.0)], used=4_000.0))) == 1

def _change_(ticker: str, action) -> ProposalAPI:
    """Builds a proposal that changes an existing position.

    Args:
        ticker: The pair ticker.
        action: The change action.

    Returns:
        The proposal, on mandate 0 with a unit signal.
    """
    return ProposalAPI(Mandate=0, Ticker=ticker, Action=action, Signal=1.0)

def test_a_larger_volume_counts_in_the_currency_risk_and_a_smaller_one_passes():
    """A volume increase counts toward the currency risk and a volume decrease passes."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=1.0)
    assert exposure.review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=20_000.0, Security="EURUSD"))], held)) == []
    assert len(exposure.review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=15_000.0, Security="EURUSD"))], held))) == 1
    assert len(_exposure_(MaxCurrencyRisk=0.1).review(_update_([_change_("EURUSD", DecreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=5_000.0, Security="EURUSD"))], held))) == 1

def test_a_larger_volume_counts_in_the_margin_usage_but_not_in_the_position_count():
    """A volume increase counts toward the margin usage but takes no position slot."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    assert len(_exposure_(MaxMarginUsage=50.0, MaxPositions=1).review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=40_000.0, Security="EURUSD"))], held, used=4_000.0))) == 1
    assert _exposure_(MaxMarginUsage=50.0).review(_update_([_change_("EURUSD", IncreaseBuyPositionVolumeActionAPI(PositionID=1, Volume=45_000.0, Security="EURUSD"))], held, used=4_000.0)) == []

def test_a_wider_or_removed_stop_counts_in_the_currency_risk_and_a_tighter_one_passes():
    """A wider or removed stop counts toward the currency risk and a tighter one passes."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.0940))}
    exposure = _exposure_(MaxCurrencyRisk=1.0)
    assert exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=1.0890, Security="EURUSD"))], held)) == []
    assert exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=None, Security="EURUSD"))], held)) == []
    assert len(exposure.review(_update_([_change_("EURUSD", ModifyBuyPositionStopLossActionAPI(PositionID=1, StopLoss=1.0960, Security="EURUSD"))], held))) == 1

def test_a_stop_beyond_the_entry_risks_nothing():
    """A position whose stop is beyond its entry price adds no currency risk."""
    held = {"EURUSD": _book_(_position_(1, Direction.Buy, 1.1000, 1.1020))}
    assert [action.Security for action in _exposure_(MaxCurrencyRisk=0.6).review(_update_([_open_(1, "EURJPY", stop=50.0)], held))] == ["EURJPY"]

def test_a_rotation_holds_the_strongest_long_and_the_weakest_short_and_drops_the_mandates_opens():
    """`Rotation` opens the strongest and shorts the weakest instruments, closes the held ones outside them, ignores the mandates' own opens, and rebalances only on its period."""
    rotation = RotationAPI(Parameter({"Portfolio": ["Rotation"], "Lookback": [2], "Top": [1], "Volume": [20_000.0]}, "test.yml"))
    held = {"EURJPY": _book_(_position_(7, Direction.Buy, 150.0, 149.0))}
    closes = {"EURUSD": (1.00, 1.01, 1.05), "EURJPY": (150.0, 150.5, 150.1), "GBPUSD": (1.30, 1.28, 1.25)}
    actions = rotation.review(_update_([_open_(0, "EURUSD")], held, closes=closes))
    assert [(action.ActionID, action.Security) for action in actions] == [(ActionID.OpenBuyPosition, "EURUSD"), (ActionID.CloseBuyPosition, "EURJPY"), (ActionID.OpenSellPosition, "GBPUSD")]
    assert actions[0].Volume == 20_000.0 and rotation.review(_update_([_open_(0, "EURUSD")], held, event=UpdateID.Tick, closes=closes)) == []
    daily = RotationAPI(Parameter({"Portfolio": ["Rotation"], "Lookback": [2], "Period": [24]}, "test.yml"))
    update = _update_([], held, closes=closes)
    assert daily.review(update)
    update.Markets["EURUSD"].Bar.Timestamp.DateTime = datetime(2024, 1, 2, 5)
    assert daily.review(update) == []

@pytest.mark.parametrize("timeframe, refused", [("H1", False), ("T100", True), ("R10", True)])
def test_a_rotation_refuses_bars_that_last_no_fixed_time(timeframe, refused):
    """`Rotation` counts its period by the time of its bars, so it is refused on tick and Renko bars when the run starts."""
    rotation = RotationAPI(Parameter({"Portfolio": ["Rotation"]}, "test.yml"))
    rotation.Markets = {market.Name: market for market in MarketsAPI.declare(None, timeframe)}
    if refused:
        with pytest.raises(ValueError, match=f"Portfolio Rotation: Refused · .*{timeframe}"): rotation.portfolio_management()
    else: assert rotation.portfolio_management() is not None

def test_a_rotation_passes_the_mandates_protective_actions_unless_it_closes_their_position():
    """`Rotation` passes the mandates' protective actions between rebalances, except those on a position it closes, and drops volume increases and opens."""
    rotation = RotationAPI(Parameter({"Portfolio": ["Rotation"], "Lookback": [2], "Top": [1]}, "test.yml"))
    held = {"EURJPY": _book_(_position_(7, Direction.Buy, 150.0, 149.0))}
    closes = {"EURUSD": (1.00, 1.01, 1.05), "EURJPY": (150.0, 150.5, 150.1), "GBPUSD": (1.30, 1.28, 1.25)}
    tighten = _change_("EURJPY", ModifyBuyPositionStopLossActionAPI(PositionID=7, StopLoss=149.5, Security="EURJPY"))
    close = _change_("EURJPY", CloseBuyPositionActionAPI(PositionID=7, Security="EURJPY"))
    grow = _change_("EURJPY", IncreaseBuyPositionVolumeActionAPI(PositionID=7, Volume=20_000.0, Security="EURJPY"))
    assert [action.ActionID for action in rotation.review(_update_([tighten, close, grow, _open_(1, "GBPUSD")], held, event=UpdateID.Tick, closes=closes))] == [ActionID.ModifyBuyPositionStopLoss, ActionID.CloseBuyPosition]
    actions = rotation.review(_update_([tighten, close], held, closes=closes))
    assert [(action.ActionID, action.Security) for action in actions] == [(ActionID.OpenBuyPosition, "EURUSD"), (ActionID.CloseBuyPosition, "EURJPY"), (ActionID.OpenSellPosition, "GBPUSD")]

def test_the_system_holds_bar_proposals_until_every_active_mandate_has_closed_the_boundary():
    """The system holds closed-bar proposals until every active mandate has closed the boundary and releases proposals of other events at once."""
    from Library.System.Backtesting import BacktestingAPI
    system = object.__new__(BacktestingAPI)
    judged = []
    system._judge_ = lambda engine, actions, event: judged.append((list(actions), event)) or list(actions)
    system._markets_, system._timeframes_ = MarketsAPI.declare(None, "H1"), {"Default": TimeframeAPI(UID="H1")}
    system._proposed_, system._boundary_, system._released_, system._frontier_ = [], None, None, [None, None, None]
    first, second, third, fourth = (datetime(2024, 1, 1, hour) for hour in (10, 11, 12, 13))
    def exchange(mandate: int, stamp: datetime, actions: list) -> list:
        """Runs one mandate's closed bar through the system review and returns the proposals the system releases.

        Args:
            mandate: The mandate that closed the bar.
            stamp: The bar boundary.
            actions: The names of the actions that mandate proposes.

        Returns:
            The released actions.
        """
        system._closures_, system._event_ = [(mandate, stamp)], UpdateID.BarClosed
        return system._review_(None, [SimpleNamespace(ActionID=ActionID.OpenBuyPosition, Name=name) for name in actions])
    names = lambda actions: [action.Name for action in actions]
    assert exchange(0, first, ["a"]) == [] and exchange(1, first, ["b"]) == []
    assert names(exchange(2, first, ["c"])) == ["a", "b", "c"]
    assert exchange(0, second, ["d"]) == [] and exchange(1, second, ["e"]) == []
    assert names(exchange(2, second, ["f"])) == ["d", "e", "f"]
    assert exchange(0, third, ["g"]) == [] and exchange(1, third, ["h"]) == []
    assert names(exchange(0, fourth, ["i"])) == ["g", "h"]
    assert names(exchange(1, fourth, ["j"])) == ["i", "j"]
    system._closures_, system._event_ = [], UpdateID.StopLossBuyPosition
    assert names(system._review_(None, [SimpleNamespace(ActionID=ActionID.OpenBuyPosition, Name="f")])) == ["f"] and judged[-1][1] == UpdateID.StopLossBuyPosition

@pytest.mark.parametrize("timeframe", ["T100", "R10"])
def test_the_system_judges_at_once_the_proposals_of_bars_that_last_no_fixed_time(timeframe):
    """Tick and Renko bars of two securities never close together, so the portfolio answers each mandate's proposals as its bar closes and holds none back."""
    from Library.System.Backtesting import BacktestingAPI
    system = object.__new__(BacktestingAPI)
    judged = []
    system._judge_ = lambda engine, actions, event: judged.append((mandate, event)) or list(actions)
    system._markets_, system._timeframes_ = MarketsAPI.declare(None, timeframe), {"Default": TimeframeAPI(UID=timeframe)}
    system._proposed_, system._boundary_, system._released_, system._frontier_ = [], None, None, [None, None]
    for mandate, hour in ((0, 10), (0, 11), (1, 9), (0, 12)):
        system._closures_, system._event_ = [(mandate, datetime(2024, 1, 1, hour))], UpdateID.BarClosed
        assert [action.Name for action in system._review_(None, [SimpleNamespace(ActionID=ActionID.CloseBuyPosition, Name=hour)])] == [hour]
    assert judged == [(0, UpdateID.BarClosed), (0, UpdateID.BarClosed), (1, UpdateID.BarClosed), (0, UpdateID.BarClosed)]