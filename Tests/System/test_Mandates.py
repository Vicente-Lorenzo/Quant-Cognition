"""Tests for mandates, the per-security machines of one run: event routing in the dispatcher, the shared account book and the exports of multi-security backtests."""
import re
from datetime import datetime
from types import SimpleNamespace

import pytest

from Library.Book.Account import AccountAPI
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import np, pl
from Library.Engine import MachineAPI
from Library.Market.Price import Direction
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Protocol.Action import CloseBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Rule.Test import TestStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.System.Dispatcher import DispatcherAPI
from Library.System.Main import SystemCommandAPI
from Library.System.System import SystemAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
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