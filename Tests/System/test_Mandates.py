"""Tests for mandates, the per-security machines of one run: event routing in the dispatcher, the shared account book and the exports of multi-security backtests."""
import re
from datetime import datetime
from random import Random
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
from Library.Strategy.Rule.Script import ScriptStrategyAPI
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

def _scripted_(quant: tuple, mandates: dict, balance: float = 100_000.0, kind: str = "Hedged", **settings) -> BacktestingAPI:
    """Run one script per mandate over the first week of 2023 on an account in dollars.

    Args:
        quant: The securities and the timeframe.
        mandates: The `(ticker, steps)` of each mandate, by its name.
        balance: The account's balance.
        kind: The account's type.
        **settings: Further settings of the account, in their order after its type: its digits, the stop-out level and the margin mode.

    Returns:
        The finished engine.
    """
    securities, timeframe = {security.Ticker.UID: security for security in quant[0]}, quant[1]
    parameters = [Parameter({"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": ["Netting" if kind == "Netted" else "Native"]}}, "Script.yml") for _, steps in mandates.values()]
    system = BacktestingAPI(strategy=ScriptStrategyAPI, security=[securities[ticker] for ticker, _ in mandates.values()], timeframe=timeframe, resolution=MISSING, start="2023-01-02", stop="2023-01-06", names=list(mandates),
                            account=("USD", balance, 30.0, None, kind, settings.get("digits"), settings.get("stop"), settings.get("mode")), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING), swap=(SwapType.Accurate, MISSING, MISSING),
                            report=False, export=False, parameters=parameters)
    with system: system.run()
    return system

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
    assert (apart.account.MarginUsed, apart.portfolio.Book._used_margin_peak_) == (one.account.MarginUsed, one.portfolio.Book._used_margin_peak_) and apart.account.Balance == pytest.approx(one.account.Balance, abs=1e-6)

def test_a_netted_account_refuses_a_product_traded_twice(quant):
    """A netted account holds one position per product, which cannot belong to two mandates, so the run is refused by name."""
    with pytest.raises(ValueError, match="Mandates: Refused · A netted account holds one position of EURUSD · First · Second trade it"): _scripted_(quant, {"First": ("EURUSD", ()), "Second": ("EURUSD", ()), "Third": ("USDJPY", ())}, kind="Netted")

def test_a_name_used_twice_is_refused(quant):
    """Mandates are known by their name, so two of one name, or one security given twice without names, are refused."""
    with pytest.raises(ValueError, match="Mandates: Refused · EURUSD names two of them"):
        BacktestingAPI(strategy=ScriptStrategyAPI, security=[quant[0][0]] * 2, timeframe=quant[1], resolution=MISSING, start="2023-01-02", stop="2023-01-06", account=("USD", 10_000.0, 30.0), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                       swap=(SwapType.Accurate, MISSING, MISSING), parameters=Parameter({}, "Script.yml"))