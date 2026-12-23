"""Tests for mandates, the per-security machines of one run: event routing in the dispatcher, the shared account book and the exports of multi-security backtests."""
import re
from datetime import datetime
from random import Random
from types import SimpleNamespace

import pytest

from Library.Book.Account import AccountAPI
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI, PositionType
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np, pl
from Library.Engine import MachineAPI
from Library.Market.Price import Direction
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Protocol.Action import ActionID, CloseBuyPositionActionAPI, OpenBuyPositionActionAPI, Stream
from Library.Protocol.Update import UpdateID
from Library.Strategy.Portfolio.Exposure import ExposureAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.Strategy.Rule.Test import TestStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.System.Main import SystemCommandAPI
from Library.System.System import SystemAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

COLUMNS = ["Direction", "Volume", "EntryTimestamp", "ExitTimestamp", "EntryPrice", "ExitPrice", "GrossPnL", "CommissionPnL", "SwapPnL", "NetPnL"]

def _machine_(name: str, acted: list, actions: tuple = ()) -> MachineAPI:
    """Build a machine that records every update it acts on and answers with fixed actions.

    Args:
        name: Name of the machine, also recorded with each update.
        acted: List that receives `(name, update)` for every update acted on.
        actions: Actions the machine returns for each update.

    Returns:
        The machine, which ends on a shutdown.
    """
    machine = MachineAPI(Name=name, Events=len(UpdateID))
    state = machine.state(name="Execution")
    end = machine.state(name="Termination", end=True)
    state.on(event=UpdateID.Execution, action=lambda update: (acted.append((name, update)), list(actions))[1])
    state.on(event=UpdateID.BarClosed, action=lambda update: (acted.append((name, update)), list(actions))[1])
    state.on(event=UpdateID.Shutdown, to=end)
    return machine

def test_a_mandate_event_reaches_the_system_its_mandate_and_the_portfolio_and_its_actions_name_the_mandate():
    """A focused mandate's event runs the system, that mandate's machines and the portfolio, and the returned actions carry the mandate's name and security."""
    acted = []
    engine = DispatcherAPI(system_machine=_machine_("System", acted), strategy_machine=_machine_("Strategy 0", acted), signal_machine=_machine_("Signal 0", acted, (CloseBuyPositionActionAPI(PositionID=1),)), risk_machine=_machine_("Risk 0", acted),
                          portfolio_machine=_machine_("Portfolio", acted), mandates=[(_machine_("Strategy 1", acted), _machine_("Signal 1", acted, (CloseBuyPositionActionAPI(PositionID=2),)), _machine_("Risk 1", acted))], tags=[("Trend EURUSD", "EURUSD"), ("Carry EURUSD", "EURUSD")])
    engine.focus(1)
    actions = engine.perform(UpdateID.BarClosed, "bar")
    assert [name for name, _ in acted] == ["System", "Strategy 1", "Signal 1", "Risk 1", "Portfolio"]
    assert [(action.PositionID, action.Mandate, action.Security) for action in actions] == [(2, "Carry EURUSD", "EURUSD")]

def test_an_account_wide_event_reaches_every_mandate_once_with_its_own_update():
    """A broadcast runs every mandate once with its own update, and a shutdown terminates the dispatcher."""
    acted = []
    engine = DispatcherAPI(system_machine=_machine_("System", acted), strategy_machine=_machine_("Strategy 0", acted), signal_machine=_machine_("Signal 0", acted), risk_machine=_machine_("Risk 0", acted),
                          mandates=[(_machine_("Strategy 1", acted), _machine_("Signal 1", acted), _machine_("Risk 1", acted))], tags=[("EURUSD", "EURUSD"), ("USDJPY", "USDJPY")])
    engine.broadcast(UpdateID.Execution, ["mandate 0", "mandate 1"])
    assert acted == [("System", "mandate 0"), ("Strategy 0", "mandate 0"), ("Signal 0", "mandate 0"), ("Risk 0", "mandate 0"), ("Strategy 1", "mandate 1"), ("Signal 1", "mandate 1"), ("Risk 1", "mandate 1")]
    assert not engine.IsTerminated
    engine.broadcast(UpdateID.Shutdown, ["mandate 0", "mandate 1"])
    assert engine.IsTerminated

def test_the_account_book_adds_every_mandates_unrealized_pnl_to_the_one_balance():
    """The total's equity is the shared balance plus the unrealized PnL of every mandate's book."""
    account = AccountAPI(Balance=10000.0)
    total, eurusd, usdjpy = BookAPI(), BookAPI(), BookAPI()
    total.join("EURUSD", eurusd)
    total.join("USDJPY", usdjpy)
    for book in (total, eurusd, usdjpy): book.Account = account
    eurusd.open_position(None, PositionAPI(UID=1, Direction=Direction.Buy, Volume=1000.0, EntryTimestamp=datetime(2024, 1, 2), EntryPrice=1.1, NetPnL=12.0))
    usdjpy.open_position(None, PositionAPI(UID=2, Direction=Direction.Sell, Volume=1000.0, EntryTimestamp=datetime(2024, 1, 2), EntryPrice=140.0, NetPnL=-5.0))
    assert total.UnrealizedPnL == 7.0 and total.Equity == 10007.0
    assert eurusd.Equity == 10012.0 and usdjpy.Equity == 9995.0
    assert sorted(total.Positions["Ticker"].to_list()) == ["EURUSD", "USDJPY"]

def _routed_(action: CloseBuyPositionActionAPI, *mandates: tuple) -> str:
    """Return the name of the mandate an action goes to.

    Args:
        action: The action.
        *mandates: The `(name, ticker)` of every mandate of the run.
    """
    system = SimpleNamespace(_several_=len(mandates) > 1, mandates=[SimpleNamespace(Name=name, Ticker=ticker) for name, ticker in mandates])
    return SystemAPI._mandate_at_(system, action).Name

def test_an_action_for_a_security_outside_the_run_is_refused_by_name():
    """An action for a security outside the run raises `ValueError` naming it and the securities of the run."""
    with pytest.raises(ValueError, match="GBPUSD is not one of the run's securities · EURUSD · USDJPY"): _routed_(CloseBuyPositionActionAPI(PositionID=1, Security="GBPUSD"), ("EURUSD", "EURUSD"), ("USDJPY", "USDJPY"))

def test_an_action_reaches_the_mandate_it_names():
    """An action goes to the mandate it names, else to the only one that trades the security it names; a run of one mandate takes every action."""
    mandates = ("Trend EURUSD", "EURUSD"), ("Carry EURUSD", "EURUSD"), ("Trend USDJPY", "USDJPY")
    assert _routed_(CloseBuyPositionActionAPI(PositionID=1, Mandate="Carry EURUSD"), *mandates) == "Carry EURUSD"
    assert _routed_(CloseBuyPositionActionAPI(PositionID=1, Mandate="Carry EURUSD", Security="EURUSD"), *mandates) == "Carry EURUSD"
    assert _routed_(CloseBuyPositionActionAPI(PositionID=1, Security="USDJPY"), *mandates) == "Trend USDJPY"
    assert _routed_(CloseBuyPositionActionAPI(PositionID=1), mandates[0]) == "Trend EURUSD"
    with pytest.raises(ValueError, match="Carry USDJPY is not one of the run's mandates · Trend EURUSD · Carry EURUSD · Trend USDJPY"): _routed_(CloseBuyPositionActionAPI(PositionID=1, Mandate="Carry USDJPY"), *mandates)

def test_a_security_traded_twice_must_name_its_mandate():
    """An action that names only a security several mandates trade raises `ValueError` naming them, since nothing says whose it is."""
    with pytest.raises(ValueError, match="EURUSD is traded by several mandates · Trend EURUSD · Carry EURUSD"):
        _routed_(CloseBuyPositionActionAPI(PositionID=1, Security="EURUSD"), ("Trend EURUSD", "EURUSD"), ("Carry EURUSD", "EURUSD"), ("Trend USDJPY", "USDJPY"))

def _run_(tmp_path, name: str, tickers: str, parameters: str = "") -> int:
    """Run an hourly backtest of the `Test` strategy through the command line.

    Args:
        tmp_path: Folder that holds the run folders.
        name: Name of the run folder.
        tickers: Comma-separated securities of the run.
        parameters: Path of a parameters file, or empty for the defaults.

    Returns:
        The exit code of the command.
    """
    arguments = ["Backtesting", "--strategy", "Test", "--ticker", tickers, "--timeframe", "Hour", "--start", "2023-01-01", "--stop", "2023-02-15", "--account-asset", "EUR", "--console", "Warning", "--file", "Warning", "--export", "--run", str(tmp_path / name)]
    if parameters: arguments += ["--parameters", parameters]
    return SystemCommandAPI().main(arguments)

def _trades_(path) -> pl.DataFrame:
    """Read an exported trades or deals file with the units dropped from its headers.

    Args:
        path: CSV file to read.

    Returns:
        The comparable columns as text.
    """
    frame = pl.read_csv(path, infer_schema=False)
    return frame.rename({column: re.sub(r" \([^)]*\)$", "", column) for column in frame.columns}).select(COLUMNS)

@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Run the shared backtests once per module: each security alone, both together, and the two risk-sized variants.

    Returns:
        The folder that holds the run folders.
    """
    folder = tmp_path_factory.mktemp("Mandates")
    sizing = folder / "Volume.yml"
    sizing.write_text("MoneyManagement:\n  SizingMode:\n  - Volume\n", encoding="utf-8")
    for name, tickers, parameters in (("EURUSD", "EURUSD", str(sizing)), ("USDJPY", "USDJPY", str(sizing)), ("Both", "EURUSD,USDJPY", str(sizing)), ("Risk", "EURUSD,USDJPY", ""), ("Risk EURUSD", "EURUSD", "")):
        assert _run_(folder, name, tickers, parameters) == 0
    return folder

def test_mandates_that_do_not_interact_trade_as_their_single_security_runs(runs):
    """With fixed sizing, each mandate of a two-security run exports the same trades and deals as that security run alone."""
    for ticker in ("EURUSD", "USDJPY"):
        for export in ("Trades", "Deals"):
            alone, mandate = _trades_(runs / ticker / "Output" / "Export" / f"{export}.csv"), _trades_(runs / "Both" / "Output" / "Export" / ticker / f"{export}.csv")
            assert alone.height > 0 and alone.equals(mandate), f"{ticker} {export}"

def _metric_(path, label: str) -> float:
    """Read one statistic from an exported metrics file.

    Args:
        path: CSV file to read.
        label: Statistic named in the `Statistical Metrics` column.

    Returns:
        The value of the statistic.
    """
    return float(pl.read_csv(path, infer_schema=False).filter(pl.col("Statistical Metrics") == label).row(0)[4])

def test_the_account_holds_every_mandates_trades_and_their_net(runs):
    """The account's trade count and net return are the sums of the mandates', and its equity and margin exports are consistent with them."""
    export = runs / "Both" / "Output" / "Export"
    mandates = [export / ticker / "Net.csv" for ticker in ("EURUSD", "USDJPY")]
    assert _metric_(export / "Account" / "Net.csv", "Total Trades") == sum(_metric_(path, "Total Trades") for path in mandates)
    assert _metric_(export / "Account" / "Net.csv", "Net Return") == pytest.approx(sum(_metric_(path, "Net Return") for path in mandates), abs=1e-9)
    equity = pl.read_csv(export / "Account" / "Equity.csv")
    assert equity.columns == ["Timestamp", "Equity (EUR)", "Used Margin (EUR)", "Free Margin (EUR)", "Margin Level"]
    assert equity["Equity (EUR)"][0] == 10000.0 and equity["Equity (EUR)"][-1] == pytest.approx(10000.0 * (1.0 + _metric_(export / "Account" / "Net.csv", "Net Return") / 100.0), abs=1e-6)
    margin = pl.read_csv(export / "Account" / "Margin.csv", infer_schema=False)
    assert float(margin.filter(pl.col("Statistical Metrics") == "Max. Used Margin")["Margin Metrics"][0]) >= equity["Used Margin (EUR)"].max() > 0.0

def test_mandates_sized_from_the_shared_balance_open_as_their_single_runs(runs):
    """With sizing from the balance, a mandate opens on the same bars and sides as its single-security run."""
    alone, mandate = _trades_(runs / "Risk EURUSD" / "Output" / "Export" / "Deals.csv"), _trades_(runs / "Risk" / "Output" / "Export" / "EURUSD" / "Deals.csv")
    assert alone.select("Direction", "EntryTimestamp").equals(mandate.select("Direction", "EntryTimestamp"))

def test_a_run_of_several_securities_records_one_parameter_and_contract_file_each(runs):
    """A multi-security run records one parameters file and one contract file per security."""
    entry = runs / "Both" / "Input"
    assert {path.name for path in (entry / "Parameters").iterdir()} == {"EURUSD.yml", "USDJPY.yml"}
    assert {path.name for path in (entry / "Contract").iterdir()} == {"EURUSD.yml", "USDJPY.yml"}

@pytest.mark.parametrize("system", ["Optimization", "Learning"])
def test_optimization_and_learning_refuse_several_securities_by_name(tmp_path, system):
    """Optimization and Learning refuse several securities with a `ValueError` that names the system."""
    arguments = [system, "--strategy", "Test" if system == "Optimization" else "DDPG", "--ticker", "EURUSD,USDJPY", "--timeframe", "Hour", "--start", "2023-01-01", "--stop", "2023-02-01", "--console", "Error", "--file", "Error", "--run", str(tmp_path / "Run")]
    with pytest.raises(ValueError, match=f"{system}: Refused · Several securities"): SystemCommandAPI().main(arguments)

@pytest.fixture(scope="module")
def quant() -> tuple:
    """Load three securities and the hourly timeframe, or skip without the `Quant` tape.

    Returns:
        The securities and the timeframe.
    """
    try:
        with PostgresDatabaseAPI(database="Quant") as db: return [SecurityAPI(Provider="Spotware", Ticker=ticker, db=db, autoload=True) for ticker in ("EURUSD", "GBPUSD", "USDJPY")], TimeframeAPI(UID="H1", db=db, autoload=True)
    except Exception as error: pytest.skip(f"The Quant tape is unavailable · {error}")

def _engine_(quant: tuple, resolution=MISSING) -> BacktestingAPI:
    """Run the `Test` strategy on the three securities over two weeks of an account in euros, which converts through three more pairs.

    Args:
        quant: The securities and the timeframe.
        resolution: The resolution of the walk.

    Returns:
        The finished engine.
    """
    securities, timeframe = quant
    system = BacktestingAPI(strategy=TestStrategyAPI, security=securities, timeframe=timeframe, resolution=resolution, start="2023-01-02", stop="2023-01-13", account=("EUR", 10000.0, 30.0, None),
                            spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=False, parameters=Parameter(TestStrategyAPI.defaults("Backtesting"), "."))
    with system: system.run()
    return system

def test_without_a_file_a_mandate_is_its_ticker(quant):
    """Without a portfolio file each mandate is named after the security it trades, and so are its strategy and what it is sent."""
    system = _engine_(quant)
    tickers = ["EURUSD", "GBPUSD", "USDJPY"]
    assert [mandate.Name for mandate in system.mandates] == [mandate.Ticker for mandate in system.mandates] == [mandate.Strategy.Mandate for mandate in system.mandates] == tickers

def _dealt_(system: BacktestingAPI) -> list:
    """Return what each trade of a run was, mandate by mandate."""
    return [[(trade.Direction, trade.Volume, trade.EntryTimestamp.DateTime, trade.ExitTimestamp.DateTime, trade.EntryPrice.Price, trade.ExitPrice.Price, trade.NetPnL.PnL) for trade in mandate.Book.BuyTrades + mandate.Book.SellTrades] for mandate in system.mandates]

def test_a_run_reads_each_tape_once_and_trades_the_same(quant, monkeypatch):
    """The traded pairs and the conversion pairs come in one read, each once over the widest window, warmup included; no trade depends on it."""
    reads, parts = [], TapeAPI._parts_.__func__
    monkeypatch.setattr(TapeAPI, "_parts_", classmethod(lambda cls, db, spans, workers: (reads.append(spans), parts(cls, db, spans, workers))[1]))
    together = _dealt_(_engine_(quant))
    assert len(reads) == 1 and len({span[0] >> TickAPI.bits() for span in reads[0]}) == 5
    monkeypatch.setattr(BacktestingAPI, "_gather_", lambda self: {})
    assert _dealt_(_engine_(quant)) == together and all(together) and len(reads) > 5

def test_the_pairs_that_convert_a_product_only_read_are_read_once(quant, monkeypatch):
    """A product a mandate only reads takes its conversion pairs from the prices the run already holds."""
    reads, parts = [], TapeAPI._parts_.__func__
    monkeypatch.setattr(TapeAPI, "_parts_", classmethod(lambda cls, db, spans, workers: (reads.append({span[0] >> TickAPI.bits() for span in spans}), parts(cls, db, spans, workers))[1]))
    script = {"SignalManagement": {"Script": []}, "PortfolioManagement": {"PositionMode": ["Native"]}}
    _mixed_(quant, {"Plain": ("GBPUSD", ScriptStrategyAPI, "H1", script), "Reader": ("GBPUSD", ScriptStrategyAPI, "H1", {**script, "MarketManagement": {"Main": "H1", "Cross": ["EURJPY", "H1"]}})})
    assert len(reads) == 1 and len(reads[0]) >= 3

def test_a_coarse_run_of_several_securities_keeps_one_tape_at_a_time(quant, monkeypatch):
    """A run that walks minutes lets go of every tape once its bars are built, so it never holds all of them together."""
    gathered = []
    monkeypatch.setattr(BacktestingAPI, "_gather_", lambda self, gather=BacktestingAPI._gather_: gathered.append(gather(self)) or gathered[-1])
    _engine_(quant, "M1")
    assert gathered == [{}]

def test_tapes_read_together_equal_their_single_reads(quant):
    """One read of several securities over windows of their own gives each the ticks, prices and volumes of its own read."""
    windows = {security.UID: (datetime(2023, 1, 2 + index), datetime(2023, 2, 10 - index)) for index, security in enumerate(reversed(quant[0]))}
    with PostgresDatabaseAPI(database="Quant") as db:
        together, single = TapeAPI.gather(db, windows), {uid: TapeAPI.read(db, uid, *window) for uid, window in windows.items()}
    assert set(together) == set(windows)
    for uid, tape in together.items():
        assert tape.Security == uid and tape.Bounds == single[uid].Bounds and tape.Stamps.size > 100_000
        for name in ("Stamps", "Asks", "Bids", "Volumes"): assert np.array_equal(getattr(tape, name), getattr(single[uid], name))

def _mixed_(quant: tuple, mandates: dict, balance: float = 100_000.0, kind: str = "Hedged", until: str = "2023-01-06", **settings) -> BacktestingAPI:
    """Run mandates that each have a strategy, a timeframe and parameters of their own from 2 January 2023, on an account in dollars.

    Args:
        quant: The securities and the timeframe.
        mandates: The `(ticker, strategy, timeframe, parameters)` of each mandate, by its name.
        balance: The account's balance.
        kind: The account's type.
        until: The last day.
        **settings: Further settings of the account, in their order after its type: its digits, the stop-out level and the margin mode; its `limits`, the `own` ones of each mandate, the name of the `portfolio`, and the `spread`, `swap`, `slippage`, `delay` and `resolution` of the run.

    Returns:
        The finished engine.
    """
    securities = {security.Ticker.UID: security for security in quant[0]}
    tickers, strategies, timeframes, parameters = zip(*mandates.values())
    system = BacktestingAPI(strategy=list(strategies), security=[securities[ticker] for ticker in tickers], timeframe=[TimeframeAPI(UID=uid) for uid in timeframes], resolution=settings.get("resolution", MISSING), start="2023-01-02", stop=until, names=list(mandates),
                            account=("USD", balance, 30.0, None, kind, settings.get("digits"), settings.get("stop"), settings.get("mode")), spread=settings.get("spread", (SpreadType.Accurate, MISSING)), commission=(CommissionType.Accurate, MISSING), swap=settings.get("swap", (SwapType.Accurate, MISSING, MISSING)), slippage=settings.get("slippage", MISSING), delay=settings.get("delay", 0),
                            report=False, export=False, parameters=[Parameter(each, "Mandate.yml") for each in parameters], limits=settings.get("limits"), mandate_limits=settings.get("own", MISSING),
                            portfolio=Parameter({"Portfolio": [settings["portfolio"]]}, "Portfolio.yml") if settings.get("portfolio") else MISSING)
    with system: system.run()
    return system

def _scripted_(quant: tuple, mandates: dict, balance: float = 100_000.0, kind: str = "Hedged", **settings) -> BacktestingAPI:
    """Run one hourly script per mandate over the first week of 2023.

    Args:
        quant: The securities and the timeframe.
        mandates: The `(ticker, steps)` of each mandate, by its name.
        balance: The opening balance.
        kind: The account's type.
        **settings: Further settings of `_mixed_`.

    Returns:
        The finished engine.
    """
    mode = ["Netting" if kind == "Netted" else "Native"]
    return _mixed_(quant, {name: (ticker, ScriptStrategyAPI, "H1", {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": mode}}) for name, (ticker, steps) in mandates.items()}, balance, kind, **settings)

FIRST = "2 Buy 10000 Stop 30 Target 60", "12 Sell 20000", "30 Close P2", "40 SellStop 10000 10 Stop 20 Target 40", "55 Buy 30000 Stop 10"
SECOND = "2 Sell 20000 Stop 25", "12 Buy 10000 Target 15", "33 BuyLimit 20000 5 Stop 20", "55 Sell 10000 Stop 10 Trail"

def test_two_mandates_that_never_meet_equal_their_single_runs(quant):
    """Two strategies on one product with room to spare trade exactly what each trades alone, and each position belongs to the one that opened it."""
    together = _scripted_(quant, {"First": ("EURUSD", FIRST), "Second": ("EURUSD", SECOND)})
    alone = [_scripted_(quant, {name: ("EURUSD", steps)}) for name, steps in (("First", FIRST), ("Second", SECOND))]
    assert [mandate.Name for mandate in together.mandates] == ["First", "Second"]
    assert _dealt_(together) == [deals for system in alone for deals in _dealt_(system)] and all(len(deals) >= 2 for deals in _dealt_(together))
    earned = [system.account.Balance - 100_000.0 for system in alone]
    assert together.account.Balance == pytest.approx(100_000.0 + sum(earned), abs=1e-6)

def test_a_random_spread_is_the_same_for_every_mandate_of_a_product(quant):
    """A quote has one random spread, so a mandate trades at the prices it would have alone, whoever trades beside it."""
    spread = {"spread": (SpreadType.Random, 20.0, 5)}
    together = _scripted_(quant, {"First": ("EURUSD", FIRST), "Second": ("EURUSD", SECOND)}, **spread)
    alone = [_scripted_(quant, {name: ("EURUSD", steps)}, **spread) for name, steps in (("First", FIRST), ("Second", SECOND))]
    assert _dealt_(together) == [deals for system in alone for deals in _dealt_(system)] and _dealt_(together) != _dealt_(_scripted_(quant, {"First": ("EURUSD", FIRST), "Second": ("EURUSD", SECOND)}))

BUSY = "2 Buy 30000", "3 Buy 10000", "3 Sell 10000", "3 StopLoss P1 40", "4 SellStop 10000 12 Stop 20", "20 Close P2", "30 Sell 40000", "50 Buy 20000", "75 Sell 30000", "80 BuyLimit 10000 4"

@pytest.mark.parametrize("limits", [{"Volume": 10_000.0}, {"Positions": 2}, {"Requests": 2}, {"DailyLoss": 0.01}, {"DailyLoss": [0.03, "Close"], "Zone": "Europe/Prague"}, {"TotalLoss": 0.05}, {"TotalLoss": [0.05, "Close"]}], ids=lambda limits: " ".join(map(str, limits)) + (" Close" if any(isinstance(value, list) for value in limits.values()) else ""))
def test_a_limit_of_a_mandate_holds_it_as_the_accounts_would_alone(quant, limits):
    """A mandate under limits of its own trades what it would alone on an account with those limits, and the mandate beside it trades as if there were none."""
    zone = {"Zone": limits["Zone"]} if "Zone" in limits else {}
    together = _scripted_(quant, {"First": ("EURUSD", BUSY), "Second": ("EURUSD", SECOND)}, limits=zone, own=[{key: value for key, value in limits.items() if key != "Zone"}, {}])
    limited, second, free = _scripted_(quant, {"First": ("EURUSD", BUSY)}, limits=limits), _scripted_(quant, {"Second": ("EURUSD", SECOND)}), _scripted_(quant, {"First": ("EURUSD", BUSY)})
    held = lambda system, place=0: [(position.Direction, position.Volume, position.EntryTimestamp.DateTime) for position in (*system.mandates[place].Book.BuyPositions, *system.mandates[place].Book.SellPositions)]
    assert _dealt_(together) == _dealt_(limited) + _dealt_(second) and [held(together, 0), held(together, 1)] == [held(limited), held(second)]
    assert (_dealt_(limited), held(limited)) != (_dealt_(free), held(free))

def test_a_mandates_loss_closes_only_its_own_positions(quant):
    """A mandate that loses its share of the starting balance closes what it holds at the first tick that takes it there, whatever the mandate beside it holds or earns."""
    steps = "2 Buy 30000", "3 SellLimit 10000 90"
    system = _scripted_(quant, {"First": ("EURUSD", steps), "Second": ("EURUSD", ("2 Sell 30000", "4 Buy 10000"))}, own=[{"TotalLoss": [0.1, "Close"]}, {}])
    first, second = (mandate.Book for mandate in system.mandates)
    trade, = first.closed()
    assert not (first.BuyPositions or first.SellPositions or first.SellOrders) and len(second.SellPositions) == len(second.BuyPositions) == 1 and not second.closed()
    ticks = system._executors_[0]._dataset_.Ticks
    entry, exited = (np.searchsorted(ticks.Stamps, datetime_to_epoch(moment.DateTime)) for moment in (trade.EntryTimestamp, trade.ExitTimestamp))
    # What the position is worth at every bid since it opened, its opening fee paid; the fee of the close is not owed yet
    fee = trade.CommissionPnL.PnL / 2.0
    worth = (ticks.Bids[entry:exited + 1] - trade.EntryPrice.Price) * trade.Volume + fee
    assert worth[-1] <= -100.0 < worth[:-1].min() and trade.ExitPrice.Price == ticks.Bids[exited]
    assert trade.NetPnL.PnL == pytest.approx(worth[-1] + fee, abs=0.02)

@pytest.mark.parametrize("mode, used", [("Max", 30_000.0), ("Net", 20_000.0), ("Sum", 40_000.0)])
def test_opposite_mandates_share_their_margin(quant, mode, used):
    """The margin of a product is worked out over every mandate that trades it, by the account's margin mode, and another product's adds to it."""
    system = _scripted_(quant, {"Long": ("EURUSD", ("2 Buy 30000",)), "Short": ("EURUSD", ("3 Sell 10000",)), "Other": ("USDJPY", ("4 Buy 10000",))}, mode=mode)
    long, short, other = (mandate.Book for mandate in system.mandates)
    # The second mandate's order prices its own side only, so each side is worth what its last change made it
    rates = [position.UsedMargin / position.Volume for position in (long.BuyPositions[0], short.SellPositions[0])]
    sides = 30_000.0 * rates[0], 10_000.0 * rates[1]
    expected = {"Max": max(sides), "Net": sides[0] - sides[1], "Sum": sum(sides)}[mode]
    assert system.account.MarginUsed == pytest.approx(expected + other.BuyPositions[0].UsedMargin, abs=0.03) and expected == pytest.approx(used * rates[0], rel=0.01)

def test_a_mandate_opens_against_another_without_free_margin(quant):
    """An order that takes no more margin than the product already holds is afforded even when the other mandate holds all of it."""
    held = {"Long": ("EURUSD", ("2 Buy 28000",)), "Short": ("EURUSD", ("3 Sell 28000",))}
    assert [len(mandate.Book.closed()) + len(mandate.Book.BuyPositions) + len(mandate.Book.SellPositions) for mandate in _scripted_(quant, held, balance=1_010.0, mode="Max").mandates] == [1, 1]
    assert [len(mandate.Book.closed()) + len(mandate.Book.BuyPositions) + len(mandate.Book.SellPositions) for mandate in _scripted_(quant, held, balance=1_010.0, mode="Sum").mandates] == [1, 0]

def test_a_stop_out_closes_the_position_with_the_most_margin_whichever_mandate_holds_it(quant):
    """The stop-out looks at the positions of every mandate of the account, and closes the largest first."""
    system = _scripted_(quant, {"Small": ("EURUSD", ("2 Buy 2000",)), "Large": ("EURUSD", ("2 Buy 26000",))}, balance=1_010.0, stop=95.0)
    small, large = (mandate.Book for mandate in system.mandates)
    assert len(large.closed()) == 1 and not large.BuyPositions and len(small.BuyPositions) == 1 and not small.closed()

def _pair_(seed: int) -> tuple[list, list, dict]:
    """Draw two random scripts and an account too small for both.

    Args:
        seed: What decides them.

    Returns:
        The `(bar, step)` list of each script and the account's settings.
    """
    chance, scripts = Random(seed), []
    for _ in range(2):
        steps = []
        for bar in sorted(chance.sample(range(2, 90), chance.randint(3, 8))):
            side, volume, kind = chance.choice(("Buy", "Sell")), 1000 * chance.randint(3, 25), chance.random()
            guard = "".join(f" {name} {chance.randint(5, 60)}" for name in ("Stop", "Target") if chance.random() < 0.6)
            steps.append((bar, f"{side} {volume}{guard}" if kind < 0.6 else f"{side}{chance.choice(('Limit', 'Stop'))} {volume} {chance.randint(2, 25)}{guard}"))
        scripts.append(steps)
    return *scripts, {"balance": chance.choice((600.0, 900.0, 1500.0, 5000.0)), "stop": chance.choice((30.0, 50.0, 90.0)), "mode": chance.choice(("Max", "Net", "Sum"))}

@pytest.mark.parametrize("seed", [11113, 11124, 11138, 12023, 12029, 12045, 12099, 13002, 13024, 13061, 14068, 14100, 1, 2, 3, 4])
def test_two_mandates_of_one_product_trade_like_one_that_holds_both(quant, seed):
    """On an account too small for both, two strategies on one product are filled, refused and stopped out exactly as one strategy with both scripts, at the same prices and margin."""
    first, second, settings = _pair_(seed)
    lines = lambda steps: tuple(f"{bar} {step}" for bar, step in steps)
    apart = _scripted_(quant, {"First": ("EURUSD", lines(first)), "Second": ("EURUSD", lines(second))}, **settings)
    one = _scripted_(quant, {"Both": ("EURUSD", lines(sorted([*first, *second], key=lambda pair: pair[0])))}, **settings)
    dealt = [sorted((str(each[0]), *each[1:]) for deals in _dealt_(system) for each in deals) for system in (apart, one)]
    held = [sorted((str(position.Direction), position.Volume, position.EntryTimestamp.DateTime, position.EntryPrice.Price, position.UsedMargin) for mandate in system.mandates for position in mandate.Book.BuyPositions + mandate.Book.SellPositions) for system in (apart, one)]
    assert dealt[0] == dealt[1] and held[0] == held[1]
    worth = [[(point[0], round(point[1], 6)) for point in system.portfolio.Book._equity_curve_.Track] for system in (apart, one)]
    assert worth[0] == worth[1]
    assert (apart.account.MarginUsed, apart.portfolio.Book._used_margin_peak_) == (one.account.MarginUsed, one.portfolio.Book._used_margin_peak_) and apart.account.Balance == pytest.approx(one.account.Balance, abs=1e-6)

@pytest.fixture
def freed(monkeypatch) -> list:
    """Collect the `(instant, free margin)` found at every order of the runs of a test."""
    found, affords = [], BacktestingAPI._affords_
    def noted(self, *args, **kwargs):
        """Note the free margin an order meets, then decide on it as usual."""
        found.append((self._tick_.Timestamp.DateTime, round(self._free_(), 2)))
        return affords(self, *args, **kwargs)
    monkeypatch.setattr(BacktestingAPI, "_affords_", noted)
    return found

SMALL, LARGE = tuple(f"{bar} Buy 1000" for bar in range(3, 95)), ("2 Buy 500000",)

@pytest.mark.parametrize("names", [("Small", "Large"), ("Large", "Small")])
def test_a_position_of_another_mandate_is_priced_by_the_tick_of_the_instant(quant, freed, names):
    """An order at a bar's end meets the same free margin beside another mandate's large position as beside its own, whichever mandate is heard first."""
    steps = {"Small": SMALL, "Large": LARGE}
    _scripted_(quant, {"Both": ("EURUSD", (*LARGE, *SMALL))}, balance=1_000_000.0)
    alone = freed[:]
    freed.clear()
    _scripted_(quant, {name: ("EURUSD", steps[name]) for name in names}, balance=1_000_000.0)
    assert len(alone) == 93 and freed == alone

def test_the_swap_of_another_mandate_counts_from_its_roll(quant, freed):
    """The free margin an order meets just after the day's roll holds the swap of every mandate, whichever is heard first."""
    each = {"Small": ("GBPUSD", SMALL), "Large": ("EURUSD", LARGE)}
    _scripted_(quant, each, balance=1_000_000.0)
    first = freed[:]
    freed.clear()
    _scripted_(quant, dict(reversed(each.items())), balance=1_000_000.0)
    assert len(first) == 93 and sorted(freed) == sorted(first)

@pytest.mark.parametrize("percent", [0.16, 0.2, 0.27])
def test_a_loss_limit_closes_every_mandate_at_the_tick_that_breaches_it(quant, percent):
    """Two mandates on one product are closed by the account's loss limit at the time and prices of one strategy that holds both, the first tick after a weekend included."""
    settings = {"limits": {"TotalLoss": [percent, "Close"]}, "until": "2023-01-11"}
    one = _scripted_(quant, {"Both": ("EURUSD", ("115 Buy 400000", "115 Sell 50000"))}, **settings)
    for names in (("First", "Second"), ("Second", "First")):
        steps = {"First": ("EURUSD", ("115 Buy 400000",)), "Second": ("EURUSD", ("115 Sell 50000",))}
        apart = _scripted_(quant, {name: steps[name] for name in names}, **settings)
        assert sorted(str(each) for deals in _dealt_(apart) for each in deals) == sorted(str(each) for deals in _dealt_(one) for each in deals)
    assert len(_dealt_(one)[0]) == 2

def _floor_(*, volume: float = 10_000.0) -> dict:
    """Return four mandates of three strategies, two of them on one product, each on a timeframe of its own.

    Args:
        volume: The volume of each trade.
    """
    fixed = {"SizingMode": ["Volume"], "MaxVolume": [volume]}
    test = {**TestStrategyAPI.defaults("Backtesting"), "PortfolioManagement": {"PositionMode": ["Native"]}}
    test["MoneyManagement"] = {**(test.get("MoneyManagement") or {}), **fixed}
    script = lambda *steps: {"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Native"]}}
    return {"Trend EURUSD": ("EURUSD", TestStrategyAPI, "M30", test), "Trend USDJPY": ("USDJPY", TestStrategyAPI, "H4", test),
            "Script EURUSD": ("EURUSD", ScriptStrategyAPI, "H1", script("3 Buy 10000 Stop 25 Target 40", "20 SellLimit 20000 15 Stop 30", "40 Buy 10000 Trail Stop 20", "70 Close P1")), "Script GBPUSD": ("GBPUSD", ScriptStrategyAPI, "D1", script("2 Sell 10000", "4 Buy 20000 Stop 60"))}

def test_strategies_on_timeframes_of_their_own_equal_their_single_runs(quant):
    """Three strategies on four timeframes and three products in one run trade exactly what each trades alone on its own timeframe."""
    mandates = _floor_()
    together = _mixed_(quant, mandates, until="2023-01-20")
    alone = [deals for name, each in mandates.items() for deals in _dealt_(_mixed_(quant, {name: each}, until="2023-01-20"))]
    assert together._timeframe_.UID == "M30" and [list(mandate.Timeframes.values())[0].UID for mandate in together.mandates] == ["M30", "H4", "H1", "D1"]
    assert _dealt_(together) == alone and all(len(deals) >= 1 for deals in alone)

@pytest.mark.parametrize("portfolio", [MISSING, "Exposure"], ids=["free", "reviewed"])
def test_the_equity_curve_of_the_account_adds_up_to_the_cent(quant, portfolio):
    """At every bar of the run the account is worth its balance plus what each mandate has made by then, whichever was heard first, wherever each began and however long a portfolio held its orders."""
    mandates = _floor_()
    # Two mandates on each of two timeframes, so the portfolio holds the orders of one until the other has closed its bar
    mandates |= {"Trend GBPUSD": ("GBPUSD", *mandates["Trend EURUSD"][1:]), "Script USDJPY": ("USDJPY", *mandates["Script EURUSD"][1:])}
    system = _mixed_(quant, mandates, until="2023-01-20", portfolio=portfolio)
    account, *owned = [dict(book.EquityCurve.Track) for book in [system.portfolio.Book, *(mandate.Book for mandate in system.mandates)]]
    assert len(account) > 600 and all(set(each) <= set(account) for each in owned)
    latest = [100_000.0] * len(owned)
    for stamp, value in account.items():
        latest = [each.get(stamp, last) for each, last in zip(owned, latest)]
        assert value - 100_000.0 == pytest.approx(sum(each - 100_000.0 for each in latest), abs=0.005)
    assert value == pytest.approx(system.portfolio.Book.Equity, abs=0.005)

def test_the_margin_of_a_fill_inside_a_bar_belongs_to_that_bar(quant):
    """The account's margin over time is the same with a mandate that does nothing beside the one that trades as without it."""
    steps = "2 SellStop 514000 5", "30 Close P1"
    tracks = [_scripted_(quant, mandates).portfolio.Book.MarginTrack for mandates in ({"Busy": ("EURUSD", steps)}, {"Busy": ("EURUSD", steps), "Idle": ("GBPUSD", ())}, {"Idle": ("GBPUSD", ()), "Busy": ("EURUSD", steps)})]
    assert tracks[0] == tracks[1] == tracks[2] and max(used for _, used in tracks[0]) > 15_000.0

def test_a_portfolio_judges_each_mandate_at_its_own_bar_and_lets_it_trade_as_without_one(quant):
    """Under a portfolio with nothing to refuse every mandate is judged alone as its own bar closes, whatever the timeframes beside it, so it trades to the cent as without one."""
    judged, mandates = [], _floor_()
    mandates["Script USDJPY"] = ("USDJPY", *mandates["Script EURUSD"][1:])
    asked = {name: (ticker, strategy, timeframe, {**parameters, "PortfolioManagement": {"PositionMode": ["Native"], "Portfolio": ["Exposure"]}}) for name, (ticker, strategy, timeframe, parameters) in mandates.items()}
    review = ExposureAPI.review
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ExposureAPI, "review", lambda self, update: (judged.append({proposal.Mandate for proposal in update.Proposals}), review(self, update))[1])
        together = _dealt_(_mixed_(quant, asked, until="2023-01-20"))
    assert {name for names in judged for name in names} == set(mandates) and all(len(names) == 1 for names in judged)
    assert together == _dealt_(_mixed_(quant, mandates, until="2023-01-20")) and all(together)

@pytest.mark.parametrize("given, refusal", [({"strategy": [ScriptStrategyAPI]}, "2 securities but 1 strategies"), ({"timeframe": [TimeframeAPI(UID="H1")] * 3}, "2 securities but 3 timeframes"), ({"parameters": []}, "2 securities but 0 parameter sets")], ids=["strategies", "timeframes", "parameters"])
def test_a_list_that_does_not_hold_one_for_each_mandate_is_refused(quant, given, refusal):
    """A strategy, a timeframe or parameters given as a list hold one for each mandate; any other count is refused with both numbers.

    Args:
        given: The list, by its argument.
        refusal: Text the error must match.
    """
    settings = {"strategy": ScriptStrategyAPI, "timeframe": quant[1], "parameters": Parameter({}, "Script.yml"), **given}
    with pytest.raises(ValueError, match=f"Mandates: Refused · {refusal}"):
        BacktestingAPI(security=quant[0][:2], resolution=MISSING, start="2023-01-02", stop="2023-01-06", account=("USD", 10_000.0, 30.0), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                       swap=(SwapType.Accurate, MISSING, MISSING), **settings)

def test_an_order_for_a_mandate_that_has_not_begun_is_refused(quant):
    """A mandate on daily bars begins after its first day, and an order placed on its behalf before that is denied instead of priced at nothing."""
    denied = []
    class Meddler(ScriptStrategyAPI):
        """Script that orders for the daily mandate at its own first bar."""
        def run(self, update):
            """Order for the other mandate once.

            Args:
                update: The bar update.
            """
            super().run(update)
            return [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=1000.0, StopLoss=None, TakeProfit=None, Mandate="Late")] if self._count_ == 1 else None
    class Late(ScriptStrategyAPI):
        """Script that notes what it is denied."""
        def _log_denied_(self, update):
            """Note the refusal.

            Args:
                update: The denied update.
            """
            denied.append((update.ActionID, update.Reason))
    script = {"SignalManagement": {"Script": []}, "PortfolioManagement": {"PositionMode": ["Native"]}}
    system = _mixed_(quant, {"Early": ("EURUSD", Meddler, "H1", script), "Late": ("GBPUSD", Late, "D1", script)})
    assert denied == [(ActionID.OpenBuyPosition, "NotBegun")] and not any(_dealt_(system))

def test_an_order_for_a_product_without_ticks_is_refused(quant):
    """An order for a mandate whose product has no price in the whole run is denied, and the others trade on."""
    with PostgresDatabaseAPI(database="Quant") as db: empty = SecurityAPI(Provider="Spotware", Ticker="USDSGD", db=db, autoload=True)
    system = _scripted_(([*quant[0], empty], quant[1]), {"Busy": ("EURUSD", ("3 Buy 1000 On USDSGD", "5 Buy 1000", "9 Close P1")), "Empty": ("USDSGD", ())})
    assert [len(deals) for deals in _dealt_(system)] == [1, 0]

@pytest.mark.parametrize("names", [("Quiet", "Loud"), ("Loud", "Quiet")])
def test_each_strategy_is_held_to_the_updates_it_asks_for_itself(quant, names):
    """A strategy that waits for ticks and asks for them runs beside one that leaves them out, in either order; one that waits without asking is refused by its own name."""
    class Quiet(ScriptStrategyAPI):
        """Script that leaves the ticks out."""
        Subscription = Stream.All & ~Stream.Tick
    class Loud(ScriptStrategyAPI):
        """Script that waits for ticks."""
        def signal_management(self):
            """Build the script's machine and have it wait for ticks."""
            machine = super().signal_management()
            machine.state(name="Running").on(event=UpdateID.Tick, action=lambda update: None)
            return machine
    class Deaf(Loud):
        """Script that waits for ticks it never asked for."""
        Subscription = Quiet.Subscription
    script = {"SignalManagement": {"Script": ["3 Buy 1000", "5 Close P1"]}, "PortfolioManagement": {"PositionMode": ["Native"]}}
    each = {"Quiet": ("EURUSD", Quiet, "H1", script), "Loud": ("GBPUSD", Loud, "H1", script)}
    assert [len(deals) for deals in _dealt_(_mixed_(quant, {name: each[name] for name in names}, until="2023-01-03"))] == [1, 1]
    each["Loud"] = ("GBPUSD", Deaf, "H1", script)
    with pytest.raises(ValueError, match="waits for Tick .*Subscription of Deaf"): _mixed_(quant, {name: each[name] for name in names}, until="2023-01-03")

def test_a_netted_account_refuses_a_product_traded_twice(quant):
    """A netted account holds one position per product, which cannot belong to two mandates, so the run is refused by name."""
    with pytest.raises(ValueError, match="Mandates: Refused · A netted account holds one position of EURUSD · First · Second trade it"): _scripted_(quant, {"First": ("EURUSD", ()), "Second": ("EURUSD", ()), "Third": ("USDJPY", ())}, kind="Netted")

def test_a_name_used_twice_is_refused(quant):
    """Mandates are known by their name, so two of one name, or one security given twice without names, are refused."""
    with pytest.raises(ValueError, match="Mandates: Refused · EURUSD names two of them"):
        BacktestingAPI(strategy=ScriptStrategyAPI, security=[quant[0][0]] * 2, timeframe=quant[1], resolution=MISSING, start="2023-01-02", stop="2023-01-06", account=("USD", 10_000.0, 30.0), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                       swap=(SwapType.Accurate, MISSING, MISSING), parameters=Parameter({}, "Script.yml"))