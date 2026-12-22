"""Tests for mandates, the per-security machines of one run: event routing in the lifecycle, the shared account book and the exports of multi-security backtests."""
import re
from datetime import datetime
from types import SimpleNamespace

import pytest

from Library.Book.Account import AccountAPI
from Library.Book.Book import BookAPI
from Library.Book.Ledger import LedgerAPI
from Library.Book.Position import PositionAPI
from Library.Database.Dataframe import pl
from Library.Engine import MachineAPI
from Library.Market.Price import Direction
from Library.Protocol.Action import CloseBuyPositionActionAPI
from Library.Protocol.Update import UpdateID
from Library.System.Lifecycle import LifecycleAPI
from Library.System.Main import SystemCommandAPI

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
    """A focused mandate's event runs the system, that mandate's machines and the portfolio, and the returned actions carry the mandate's security."""
    acted = []
    engine = LifecycleAPI(system_machine=_machine_("System", acted), strategy_machine=_machine_("Strategy 0", acted), signal_machine=_machine_("Signal 0", acted, (CloseBuyPositionActionAPI(PositionID=1),)), risk_machine=_machine_("Risk 0", acted),
                          portfolio_machine=_machine_("Portfolio", acted), mandates=[(_machine_("Strategy 1", acted), _machine_("Signal 1", acted, (CloseBuyPositionActionAPI(PositionID=2),)), _machine_("Risk 1", acted))], tags=["EURUSD", "USDJPY"])
    engine.focus(1)
    actions = engine.perform(UpdateID.BarClosed, "bar")
    assert [name for name, _ in acted] == ["System", "Strategy 1", "Signal 1", "Risk 1", "Portfolio"]
    assert [(action.PositionID, action.Security) for action in actions] == [(2, "USDJPY")]

def test_an_account_wide_event_reaches_every_mandate_once_with_its_own_update():
    """A broadcast runs every mandate once with its own update, and a shutdown terminates the lifecycle."""
    acted = []
    engine = LifecycleAPI(system_machine=_machine_("System", acted), strategy_machine=_machine_("Strategy 0", acted), signal_machine=_machine_("Signal 0", acted), risk_machine=_machine_("Risk 0", acted),
                          mandates=[(_machine_("Strategy 1", acted), _machine_("Signal 1", acted), _machine_("Risk 1", acted))], tags=["EURUSD", "USDJPY"])
    engine.broadcast(UpdateID.Execution, ["mandate 0", "mandate 1"])
    assert acted == [("System", "mandate 0"), ("Strategy 0", "mandate 0"), ("Signal 0", "mandate 0"), ("Risk 0", "mandate 0"), ("Strategy 1", "mandate 1"), ("Signal 1", "mandate 1"), ("Risk 1", "mandate 1")]
    assert not engine.IsTerminated
    engine.broadcast(UpdateID.Shutdown, ["mandate 0", "mandate 1"])
    assert engine.IsTerminated

def test_the_account_book_adds_every_mandates_unrealized_pnl_to_the_one_balance():
    """The ledger's equity is the shared balance plus the unrealized PnL of every mandate's book."""
    account = AccountAPI(Balance=10000.0)
    ledger, eurusd, usdjpy = LedgerAPI(), BookAPI(), BookAPI()
    ledger.join("EURUSD", eurusd)
    ledger.join("USDJPY", usdjpy)
    for book in (ledger, eurusd, usdjpy): book.Account = account
    eurusd.open_position(None, PositionAPI(UID=1, Direction=Direction.Buy, Volume=1000.0, EntryTimestamp=datetime(2024, 1, 2), EntryPrice=1.1, NetPnL=12.0))
    usdjpy.open_position(None, PositionAPI(UID=2, Direction=Direction.Sell, Volume=1000.0, EntryTimestamp=datetime(2024, 1, 2), EntryPrice=140.0, NetPnL=-5.0))
    assert ledger.UnrealizedPnL == 7.0 and ledger.Equity == 10007.0
    assert eurusd.Equity == 10012.0 and usdjpy.Equity == 9995.0
    assert sorted(ledger.Positions["Ticker"].to_list()) == ["EURUSD", "USDJPY"]

def test_an_action_for_a_security_outside_the_run_is_refused_by_name():
    """A lookup for a security outside the run raises `ValueError` naming it and the securities of the run."""
    from Library.System.System import SystemAPI
    system = SimpleNamespace(mandates=[SimpleNamespace(Ticker="EURUSD"), SimpleNamespace(Ticker="USDJPY")])
    with pytest.raises(ValueError, match="GBPUSD is not one of the run's securities · EURUSD · USDJPY"): SystemAPI._mandate_at_(system, "GBPUSD")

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