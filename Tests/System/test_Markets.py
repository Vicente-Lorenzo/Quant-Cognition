"""Tests for named markets in a realtime system: their declaration, validation, bar delivery order and indicator window sizing."""
from unittest.mock import MagicMock

import pytest

from Library.Utility.Parameter import Parameter
from Library.Protocol.Action import Stream
from Library.Protocol.Update import UpdateID
from Library.Strategy.Strategy import StrategyAPI
from Library.System.Realtime import RealtimeAPI
from Library.System.System import SystemAPI, SystemType
from Library.Universe.Timeframe import Timeframe, TimeframeAPI

class _Stub_(StrategyAPI):
    """Strategy with one signal state that waits for a closed bar on the `Signal` market and no risk management."""

    def risk_management(self) -> None:
        """Declare no risk management.

        Returns:
            `None`.
        """
        return None

    def signal_management(self):
        """Build the signal machine that waits for a bar closed on the `Signal` market.

        Returns:
            The machine.
        """
        machine = self.machine("Signal Management")
        machine.state(name="Waiting").on(market="Signal", event=UpdateID.BarClosed, action=lambda update: None)
        return machine

def _system_(sections: dict, timeframe: str = "H1") -> RealtimeAPI:
    """Build a live realtime system over mocked transport and database, without assembling it.

    Args:
        sections: Parameter sections of the run.
        timeframe: Timeframe of the run's security.

    Returns:
        The system.
    """
    security = MagicMock()
    security.Ticker.UID = "EURUSD"
    system = RealtimeAPI(system=SystemType.Live, strategy=_Stub_, security=security, timeframe=TimeframeAPI(UID=timeframe), parameters=Parameter(sections, "test.yml"), iid="12345", database="Quant")
    system._transport_, system._db_ = MagicMock(), MagicMock()
    return system

def _connected_(sections: dict, timeframe: str = "H1") -> RealtimeAPI:
    """Build a realtime system and run its assembly and connection.

    Args:
        sections: Parameter sections of the run.
        timeframe: Timeframe of the run's security.

    Returns:
        The connected system.
    """
    system = _system_(sections, timeframe)
    system._assemble_()
    SystemAPI._connect_(system)
    return system

def test_a_strategy_without_markets_runs_on_one_market_named_default():
    """A strategy that declares no markets runs on a single market named `Default`."""
    system = _connected_({"TechnicalManagement": {"ATR": ["ATR", 14]}})
    assert system.market.Name == "Default" and system.market.Default is system.market
    assert system.technical.Default is system.technical and system.technical.ATR.Name == "ATR"
    assert list(system.strategy.Markets) == ["Default"] and system.strategy.Markets["Default"].Timeframes == (Timeframe.H1,)

def test_a_declared_market_names_the_update_and_wires_its_transitions():
    """A declared market names the update's source, and a transition bound to it fires only for that market."""
    system = _connected_({"MarketManagement": {"Signal": "H1"}, "TechnicalManagement": {"Signal": {"ATR": ["ATR", 14]}}})
    assert system.market.Signal is system.market and system.technical.Signal.ATR is system.technical.ATR
    machine = system.strategy.signal_management()
    assert machine.handles(UpdateID.BarClosed, "Signal") and not machine.handles(UpdateID.BarClosed, "Default")

def test_an_unknown_market_name_is_still_an_attribute_error():
    """An unknown market name raises `AttributeError`."""
    system = _connected_({})
    with pytest.raises(AttributeError, match="no attribute or market 'Daily'"):
        system.market.Daily

def test_securities_of_a_live_run_declare_the_same_markets():
    """The Connector feeds every security of a live run the same markets, so a run whose securities declare others is refused."""
    securities = [MagicMock(), MagicMock()]
    for security, ticker in zip(securities, ("EURUSD", "USDJPY")): security.Ticker.UID = ticker
    parameters = [Parameter({"MarketManagement": {"Signal": "H1", "Daily": timeframe}}, "test.yml") for timeframe in ("D1", "H4")]
    system = RealtimeAPI(system=SystemType.Live, strategy=_Stub_, security=securities, timeframe=TimeframeAPI(UID="H1"), parameters=parameters, iid="12345", database="Quant")
    with pytest.raises(ValueError, match="Every security of a live run declares the same markets"): system._declare_()

@pytest.mark.parametrize("sections, refusal", [({"MarketManagement": {"Signal": "H1", "Pair": [["EURUSD", "GBPUSD"], "H1"]}}, "One market on several securities"),
                                               ({"MarketManagement": {"Signal": "D1"}}, "must be the finest declared · D1"),
                                               ({"MarketManagement": {"Signal": "H1", "Daily": "D1"}, "TechnicalManagement": {"ATR": ["ATR", 14]}}, "every indicator nests under its market"),
                                               ({"MarketManagement": {"Signal": "M45", "Hour": "H1"}}, "must be the finest declared · M45"),
                                               ({"MarketManagement": {"Signal": "H1", "Ticks": "T10"}}, "must be the finest declared · T10"),
                                               ({"MarketManagement": {"Context": ["EURUSD", ["H1", "D1"]]}}, "One market on several timeframes"),
                                               ({"MarketManagement": {"Signal": ["GBPUSD", "H1"]}}, "Market Signal: Refused · The first market must be of the security traded, EURUSD"),
                                               ({"MarketManagement": {"Signal": "H1"}, "TechnicalManagement": {"Daily": {"ATR": ["ATR", 14]}}}, "Daily names no market"),
                                               ({"MarketManagement": {"Signal": "H1"}, "TechnicalManagement": {"Signal": {"ATR": ["ATR", 14]}, "SMA": ["SMA", 20]}}, "SMA names no market")])
def test_what_one_market_cannot_hold_yet_is_refused_by_name(sections, refusal):
    """Unsupported market declarations are refused with a `ValueError` that names the reason.

    Args:
        sections: Parameter sections that declare the market.
        refusal: Text the error must match.
    """
    with pytest.raises(ValueError, match=refusal):
        _system_(sections)._assemble_()

def test_a_market_named_like_an_indicator_is_refused():
    """A market whose name collides with an indicator raises `ValueError` on connection."""
    system = _system_({"MarketManagement": {"ATR": "H1"}, "TechnicalManagement": {"ATR": {"ATR": ["ATR", 14]}}})
    system._assemble_()
    with pytest.raises(ValueError, match="already has an attribute or indicator named ATR"):
        SystemAPI._connect_(system)

def test_a_closed_bar_becomes_the_markets_last_bar_and_names_its_source():
    """A closed bar becomes its market's last bar and the event is performed with that market as source."""
    system = _connected_({"MarketManagement": {"Signal": "H1"}})
    bar, seen = MagicMock(), []
    system.receive_update_id = MagicMock(side_effect=[UpdateID.BarClosed, UpdateID.Complete])
    system._receive_update_market_bar_ = lambda: ("Signal", bar)
    engine = MagicMock()
    engine.perform.side_effect = lambda event, update, source=None: seen.append((event, source)) or []
    system._process_updates_(engine)
    assert system.market.Bar is bar and seen[0] == (UpdateID.BarClosed, "Signal")

def test_several_timeframes_on_the_runs_security_get_a_market_and_indicators_each():
    """Several timeframes of the run's security each get a market and indicators, with an indicator window sized per market."""
    system = _connected_({"MarketManagement": {"Daily": "D1", "Signal": "H1", "Hour": "H4"}, "TechnicalManagement": {"Signal": {"ATR": ["ATR", 14]}, "Daily": {"Trend": ["SMA", 20]}}})
    assert list(system.markets) == ["Daily", "Signal", "Hour"] and system.market is system.markets["Daily"]
    assert system.markets["Signal"].Daily is system.markets["Daily"] and system.indicators["Signal"].Technical.Daily.Trend.Name == "Trend"
    assert system._indicator_window_() == system._measure_(system.indicators["Signal"]) == 14
    assert system._indicator_window_("D1") == system._measure_(system.indicators["Daily"]) > 14
    assert system._settling_ == {"Signal": 0, "Hour": 1, "Daily": 2} and system._deciding_ == {"Daily": 0, "Signal": 1, "Hour": 2}

def test_the_system_initializes_every_markets_data_and_indicators():
    """Initialization loads the data of the markets that have a frame and initializes every market's indicators."""
    system = _connected_({"MarketManagement": {"Signal": "H1", "Daily": "D1"}})
    for name in system.markets:
        system.markets[name] = MagicMock()
        system.indicators[name] = MagicMock()
    frame = MagicMock(height=3)
    system._initialize_({"Signal": frame})
    system.markets["Signal"].init_data.assert_called_once_with(frame)
    system.markets["Daily"].init_data.assert_not_called()
    for name in system.markets: system.indicators[name].Technical.init_data.assert_called_once_with(system.markets[name])

def test_bars_closing_together_settle_finest_first_and_decide_in_declaration_order():
    """Bars that close together settle from the finest market and then decide in declaration order."""
    system = _connected_({"MarketManagement": {"Daily": "D1", "Signal": "H1"}})
    queue = [("Daily", "daily bar"), ("Signal", "hourly bar")]
    system.receive_update_id = MagicMock(side_effect=[UpdateID.BarClosed, UpdateID.BarClosed, UpdateID.Complete])
    system._receive_update_market_bar_ = lambda: queue.pop(0)
    calls = []
    engine = MagicMock()
    engine.settle.side_effect = lambda event, update, source: calls.append(("settle", source)) or []
    engine.decide.side_effect = lambda event, update, source: calls.append(("decide", source)) or []
    engine.perform.side_effect = lambda event, update, source=None: []
    system._process_updates_(engine)
    assert calls == [("settle", "Signal"), ("settle", "Daily"), ("decide", "Daily"), ("decide", "Signal")]
    assert system.markets["Daily"].Bar == "daily bar" and system.markets["Signal"].Bar == "hourly bar"

def test_a_gap_of_several_bricks_gives_one_decision():
    """Bricks of one market that a single tick completed are all settled in order, then decided on once, on the last."""
    system = _connected_({"MarketManagement": {"Signal": "H1", "Daily": "D1"}})
    queue = [("Signal", "first brick"), ("Signal", "second brick"), ("Daily", "daily bar"), ("Signal", "third brick")]
    system.receive_update_id = MagicMock(side_effect=[*[UpdateID.BarClosed] * 4, UpdateID.Complete])
    system._receive_update_market_bar_ = lambda: queue.pop(0)
    calls, engine = [], MagicMock()
    engine.settle.side_effect = lambda event, update, source: calls.append(("settle", update.Bar)) or []
    engine.decide.side_effect = lambda event, update, source: calls.append(("decide", update.Bar)) or []
    engine.perform.side_effect = lambda event, update, source=None: []
    system._process_updates_(engine)
    assert calls == [("settle", "first brick"), ("settle", "second brick"), ("settle", "third brick"), ("settle", "daily bar"), ("decide", "third brick"), ("decide", "daily bar")]
    assert system.markets["Signal"].Bar == "third brick"

def test_a_timeframe_that_would_close_inside_the_finest_is_refused():
    """A timeframe that does not nest in the finest raises `ValueError`."""
    with pytest.raises(ValueError, match="M45 does not nest in M30"):
        _system_({"MarketManagement": {"Fast": "M30", "Slow": "M45"}}, "M30")._assemble_()

def test_a_strategy_whose_machine_never_ends_is_refused_before_the_run_starts():
    """A machine without an end state is refused when the strategy is deployed, before any update is read."""
    system = _connected_({"MarketManagement": {"Signal": "H1"}})
    system.receive_update_id = MagicMock(return_value=UpdateID.Shutdown)
    machine = system.strategy.machine("Signal Management")
    machine.state(name="Watching")
    system.strategy.signal_management = lambda: machine
    system._process_actions_ = MagicMock()
    with pytest.raises(ValueError, match="Machine Signal Management: Refused.*no end state"):
        system.deploy()
    system.receive_update_id.assert_not_called()

@pytest.mark.parametrize("owner", ["Signal", "Portfolio"])
@pytest.mark.parametrize("event, stream", [(UpdateID.Tick, Stream.Tick), (UpdateID.BarOpened, Stream.BarOpened), (UpdateID.BarClosed, Stream.BarClosed), (UpdateID.FilledBuyLimitOrder, Stream.Order), (UpdateID.OpenedBuyPosition, Stream.Position), (UpdateID.ClosedSellPosition, Stream.Trade)])
def test_a_machine_that_waits_for_an_update_its_strategy_does_not_subscribe_to_is_refused(event, stream, owner):
    """An update outside the subscription never arrives live, so a machine of the strategy or of the portfolio waiting for it is refused before the run starts, and accepted once subscribed."""
    system = _connected_({"MarketManagement": {"Signal": "H1"}})
    system.receive_update_id = MagicMock(return_value=UpdateID.Shutdown)
    system._process_actions_ = MagicMock()
    def management():
        """Builds a machine that waits for the event."""
        machine = system.strategy.machine(f"{owner} Management")
        watching = machine.state(name="Watching")
        watching.on(event=event, action=lambda update: None)
        watching.on(event=UpdateID.Shutdown, to=machine.state(name="Termination", end=True))
        return machine
    system.strategy.signal_management = lambda: None
    setattr(system.strategy if owner == "Signal" else system.portfolio, f"{owner.lower()}_management", management)
    system.strategy.Subscription = Stream.All & ~stream
    with pytest.raises(ValueError, match=f"Strategy Wiring: Refused · {owner} Management waits for {event.name}"): system.deploy()
    system.receive_update_id.assert_not_called()
    system.strategy.Subscription = Stream.All
    system._wire_(system._dispatcher_(system.system_management()))