"""Tests for `SystemCommandAPI` in `Library.System.Main`: system construction, command-line parsing, run manifests, ticker resolution and end-to-end offline runs."""
import ast
import inspect
import json
from pathlib import Path

import pytest

from Library.Logging import LoggingAPI
from Library.System import Main
from Library.System.System import SystemAPI

SOURCE = Path(inspect.getfile(Main))

def constructed() -> dict:
    """Collect the keyword arguments that `Main._system_` passes to each system class.

    Returns:
        The keyword names per class name.
    """
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    builder = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_system_")
    calls = {}
    for node in ast.walk(builder):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name): continue
        if not node.func.id.endswith("API"): continue
        calls[node.func.id] = {keyword.arg for keyword in node.keywords if keyword.arg is not None}
    return calls

def resolve(name: str):
    """Look up a system class in `Main`.

    Args:
        name: Class name.

    Returns:
        The class, or `None` when `Main` has no class of that name.
    """
    target = getattr(Main, name, None)
    return target if inspect.isclass(target) else None

def accepted(system) -> set:
    """Return the names a constructor takes; one that hands its other settings on takes those of its base too.

    Args:
        system: The system's class.
    """
    names = set()
    for each in system.__mro__:
        if "__init__" not in vars(each): continue
        parameters = inspect.signature(each.__init__).parameters
        names |= {name for name, parameter in parameters.items() if parameter.kind is not parameter.VAR_KEYWORD}
        if not any(parameter.kind is parameter.VAR_KEYWORD for parameter in parameters.values()): break
    return names - {"self"}

def test_main_builds_every_system():
    """`_system_` constructs at least one system."""
    assert constructed(), "no system constructors found in _system_"

@pytest.mark.parametrize("name", sorted(constructed()))
def test_every_argument_is_accepted(name):
    """Every keyword `_system_` passes is a parameter of that system's constructor.

    Args:
        name: System class name.
    """
    system = resolve(name)
    if system is None: pytest.skip(f"{name} is not importable from Main")
    passed = constructed()[name]
    assert not (passed - accepted(system)), f"{name} is handed {sorted(passed - accepted(system))} by SystemCommandAPI._system_ but does not accept it"

@pytest.mark.parametrize("name", sorted(constructed()))
def test_every_system_forwards_the_shared_surface(name):
    """Every system forwards each shared parameter of `SystemAPI` it accepts to the base constructor.

    Args:
        name: System class name.
    """
    system = resolve(name)
    if system is None: pytest.skip(f"{name} is not importable from Main")
    if system is SystemAPI: pytest.skip("SystemAPI is the base itself")
    shared = set(inspect.signature(SystemAPI.__init__).parameters) - {"self"}
    accepted = set(inspect.signature(system.__init__).parameters) - {"self"}
    body = inspect.getsource(system.__init__)
    forwarded = body.split("super().__init__", 1)[-1]
    for parameter in sorted(shared & accepted):
        assert f"{parameter}=" in forwarded, f"{name} accepts {parameter} but never forwards it to SystemAPI"

@pytest.mark.parametrize("name", ["BacktestingAPI", "OptimizationAPI", "LearningAPI"])
def test_every_offline_system_takes_the_risk_free_rate_and_the_benchmark(name):
    """Every offline system is built with the risk-free rate and the benchmark.

    Args:
        name: System class name.
    """
    assert {"risk_free", "benchmark"} <= constructed()[name]

class _Rung_:
    """Stub ladder rung that holds a UID."""

    def __init__(self, uid: str) -> None:
        """Create the rung.

        Args:
            uid: Identifier of the rung.
        """
        self.UID = uid

@pytest.mark.parametrize("spelling", ["Hour", "HOUR", "hourly", "H", "1H", "H1", "60"])
def test_every_spelling_of_a_timeframe_lands_on_one_ladder_scope(spelling):
    """Every accepted spelling of the hourly timeframe resolves to the `H1` ladder scope.

    Args:
        spelling: Timeframe spelling.
    """
    scope = Main.SystemCommandAPI._scope_
    rungs = scope(_Rung_("Spotware(cTrader)"), _Rung_("Forex(Major)"), _Rung_("EURUSD"), _Rung_(spelling))
    assert rungs == ("Spotware(cTrader)", "Forex(Major)", "EURUSD", "H1")

def test_distinct_timeframes_get_distinct_scopes():
    """Different timeframes resolve to different ladder scopes."""
    scope = Main.SystemCommandAPI._scope_
    made = {scope(_Rung_("P"), _Rung_("C"), _Rung_("T"), _Rung_(uid))[-1] for uid in ("Hour", "Daily", "H4", "M15", "Monthly")}
    assert made == {"H1", "D1", "H4", "M15", "MN1"}

class _Args_:
    """Stub of the parsed command-line arguments, with defaults for a simulation."""

    def __init__(self, **fields):
        """Create the arguments with defaults and overrides.

        Args:
            **fields: Argument values that replace the defaults.
        """
        self.system, self.strategy, self.provider = "Simulation", "Trend", "Spotware"
        self.ticker, self.timeframe, self.description, self.user = "EURUSD", "Hour", None, None
        for name, value in fields.items(): setattr(self, name, value)

def test_snapshot_writes_the_manifest_without_a_period(tmp_path):
    """The run manifest omits the period and user when none is given."""
    snapshot = Main.SystemCommandAPI._snapshot_
    snapshot(tmp_path, _Args_(description="Golden 1"), None, LoggingAPI())
    manifest = json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))
    assert manifest["System"] == "Simulation"
    assert manifest["Description"] == "Golden 1"
    assert "Start" not in manifest and "Stop" not in manifest and "User" not in manifest

def test_snapshot_records_who_the_run_acts_as(tmp_path):
    """The run manifest records the user the run acts as."""
    snapshot = Main.SystemCommandAPI._snapshot_
    snapshot(tmp_path, _Args_(user="owner@test.com"), None, LoggingAPI())
    assert json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))["User"] == "owner@test.com"

def test_snapshot_keeps_the_period_when_one_is_supplied(tmp_path):
    """The run manifest keeps the start and stop of an offline run."""
    snapshot = Main.SystemCommandAPI._snapshot_
    snapshot(tmp_path, _Args_(system="Backtesting", start="2023-01-01", stop="2024-01-01"), None, LoggingAPI())
    manifest = json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))
    assert manifest["Start"] == "2023-01-01" and manifest["Stop"] == "2024-01-01"

@pytest.mark.parametrize("system", ["Backtesting", "Optimization", "Learning"])
def test_every_offline_system_accepts_pinned_parameters(system, monkeypatch):
    """Every offline system accepts a pinned parameters file.

    Args:
        system: System name.
        monkeypatch: Pytest fixture that sets the command line.
    """
    monkeypatch.setattr("sys.argv", ["Main.py", system, "--start", "2020-01-01", "--stop", "2021-01-01", "--parameters", "Pinned.yml"])
    assert Main.SystemCommandAPI().parse().parameters == "Pinned.yml"

@pytest.mark.parametrize("system", ["Backtesting", "Optimization", "Learning"])
def test_every_offline_system_takes_the_slippage_and_the_delay(system, monkeypatch):
    """Every offline system reads both from the command line, has none when they are not given, and hands them to its engine.

    Args:
        system: System name.
        monkeypatch: Pytest fixture that sets the command line.
    """
    period = ["Main.py", system, "--start", "2020-01-01", "--stop", "2021-01-01"]
    monkeypatch.setattr("sys.argv", period)
    args = Main.SystemCommandAPI().parse()
    assert (args.slippage_type, args.slippage_value, args.slippage_seed, args.delay) == ("Off", Main.MISSING, None, 0)
    monkeypatch.setattr("sys.argv", [*period, "--slippage-type", "Impact", "--slippage-value", "0.54", "--delay", "300"])
    args = Main.SystemCommandAPI().parse()
    assert (args.slippage_type, args.slippage_value, args.delay) == ("Impact", 0.54, 300)
    assert {"slippage", "delay"} <= constructed()[f"{system}API"]

def test_a_realtime_system_takes_the_parameters_file_the_connector_passes_and_the_ladder_without_one(monkeypatch):
    """A realtime system takes the parameters file it is given, and uses the ladder when it is given none."""
    monkeypatch.setattr("sys.argv", ["Main.py", "Simulation", "--parameters", "Pinned.yml"])
    args = Main.SystemCommandAPI().parse()
    assert args.parameters == "Pinned.yml" and Main.SystemCommandAPI._kind_(args) == ("Realtime", "Pinned.yml")
    monkeypatch.setattr("sys.argv", ["Main.py", "Live"])
    args = Main.SystemCommandAPI().parse()
    assert Main.SystemCommandAPI._kind_(args) == ("Realtime", Main.MISSING)

def test_parameters_default_to_the_ladder_when_nothing_is_pinned(monkeypatch):
    """Without a pinned file the parameters default to `MISSING`, which selects the ladder."""
    monkeypatch.setattr("sys.argv", ["Main.py", "Backtesting", "--start", "2020-01-01", "--stop", "2021-01-01"])
    assert Main.SystemCommandAPI().parse().parameters is Main.MISSING

class _Ladder_:
    """Stub parameter ladder that returns fixed trails."""

    def parameterize(self, strategy, kind, *rungs):
        """Resolve the parameters from the ladder.

        Args:
            strategy: Strategy name.
            kind: System kind.
            *rungs: Ladder rungs.

        Returns:
            A fixed parameters value and trail.
        """
        return "Ladder", ["Defaults"]

    def pin(self, strategy, kind, source, target):
        """Pin a parameters file to the run folder.

        Args:
            strategy: Strategy name.
            kind: System kind.
            source: Pinned file.
            target: Destination path in the run folder.

        Returns:
            The pinned value and its trail.
        """
        return ("Pinned", source, target), ["Defaults", source]

def test_a_pinned_path_bypasses_the_ladder_and_targets_the_run_folder(tmp_path):
    """A pinned parameters path bypasses the ladder and targets the run folder's `Input/Parameters.yml`."""
    trails = {}
    pinned = Main.SystemCommandAPI._parameters_(_Ladder_(), None, (), trails, tmp_path, "Backtesting", "Pinned.yml")
    assert pinned == ("Pinned", "Pinned.yml", tmp_path / "Input" / "Parameters.yml")
    assert trails["Backtesting"] == ["Defaults", "Pinned.yml"]
    assert Main.SystemCommandAPI._parameters_(_Ladder_(), None, (), trails, tmp_path, "Optimization") == "Ladder"

@pytest.mark.parametrize("system", ["Backtesting", "Optimization", "Learning"])
@pytest.mark.parametrize("given", [[], ["--start", "2020-01-01"], ["--stop", "2021-01-01"]])
def test_every_offline_system_requires_both_ends_of_the_period(system, given, monkeypatch):
    """Every offline system exits with `SystemExit` unless both start and stop are given.

    Args:
        system: System name.
        given: Period arguments that are supplied.
        monkeypatch: Pytest fixture that sets the command line.
    """
    monkeypatch.setattr("sys.argv", ["Main.py", system, *given])
    with pytest.raises(SystemExit):
        Main.SystemCommandAPI().parse()

def test_snapshot_records_a_command_that_splits_back_into_the_same_arguments(tmp_path, monkeypatch):
    """The manifest's command splits back into the original arguments, including those with spaces."""
    snapshot = Main.SystemCommandAPI._snapshot_
    from Library.Utility.Runtime import split_arguments
    arguments = ["Backtesting", "--description", "Golden with spaces", "--run", str(tmp_path / "Offline Golden 1")]
    monkeypatch.setattr("sys.argv", ["Main.py", *arguments])
    snapshot(tmp_path, _Args_(system="Backtesting"), None, LoggingAPI())
    assert split_arguments(json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))["Command"]) == arguments

@pytest.mark.parametrize("system", ["Backtesting", "Optimization", "Learning"])
def test_every_offline_system_accepts_a_pinned_contract(system, monkeypatch):
    """Every offline system accepts a pinned contract file.

    Args:
        system: System name.
        monkeypatch: Pytest fixture that sets the command line.
    """
    monkeypatch.setattr("sys.argv", ["Main.py", system, "--start", "2020-01-01", "--stop", "2021-01-01", "--contract", "Contract.yml"])
    assert Main.SystemCommandAPI().parse().contract == "Contract.yml"

def test_realtime_systems_take_their_contract_from_the_wire(monkeypatch):
    """A realtime system rejects a pinned contract, since it takes the contract from the wire."""
    monkeypatch.setattr("sys.argv", ["Main.py", "Simulation", "--contract", "Contract.yml"])
    with pytest.raises(SystemExit):
        Main.SystemCommandAPI().parse()

def test_a_pinned_contract_replaces_the_stored_terms_in_memory(tmp_path):
    """A pinned contract replaces the stored terms in memory and clears the contract's database handle."""
    from types import SimpleNamespace
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    from Library.Utility.IO import write_yaml
    stored = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-2.445)).Contract
    pinned = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-9.0)).Contract
    write_yaml(tmp_path / "Contract.yml", pinned.snapshot(), safe=False)
    security = SimpleNamespace(Contract=stored, Ticker=SimpleNamespace(UID="EURUSD"))
    Main.SystemCommandAPI._contract_(security, Main.MISSING)
    assert stored.SwapLong == -2.445
    Main.SystemCommandAPI._contract_(security, str(tmp_path / "Contract.yml"))
    assert stored.SwapLong == -9.0 and stored._db_ is None

def test_snapshot_records_where_the_contract_came_from(tmp_path):
    """The manifest records the pinned contract path of an offline run and none for a realtime one."""
    snapshot = Main.SystemCommandAPI._snapshot_
    snapshot(tmp_path, _Args_(system="Backtesting", contract="Pinned/Contract.yml"), None, LoggingAPI())
    assert json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))["Contract"] == "Pinned/Contract.yml"
    snapshot(tmp_path, _Args_(system="Simulation"), None, LoggingAPI())
    assert "Contract" not in json.loads((tmp_path / "Run.json").read_text(encoding="utf-8"))

def test_a_run_refuses_a_security_nobody_tracks():
    """An untracked security raises `ValueError`, and a tracked one is returned as is."""
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    untracked = SecurityAPI(Ticker="XAUUSD", Provider="Spotware(cTrader)", Type=ContractType.CFD, Tracked=False)
    with pytest.raises(ValueError, match="Not tracked"): Main.SystemCommandAPI._tracked_(untracked)
    tracked = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Tracked=True)
    assert Main.SystemCommandAPI._tracked_(tracked) is tracked

def test_a_strategy_declares_its_default_tickers_in_its_portfolio_management():
    """A strategy's default tickers come from its `PortfolioManagement` section, as a list or a single name."""
    from Library.Utility.Parameter import Parameter
    defaults = Main.SystemCommandAPI._defaults_
    assert defaults(Parameter({"PortfolioManagement": {"Tickers": ["EURUSD", "GBPUSD", "USDJPY"]}}, ".")) == ["EURUSD", "GBPUSD", "USDJPY"]
    assert defaults(Parameter({"PortfolioManagement": {"Tickers": "EURUSD"}}, ".")) == ["EURUSD"]
    assert defaults(Parameter({"PortfolioManagement": {"PositionMode": ["Native"]}}, ".")) == []
    assert defaults(Parameter({"PortfolioManagement": None}, ".")) == []

def test_a_run_counts_the_timeframes_of_its_markets():
    """The number of timeframes is the number of declared markets, or one without any."""
    from Library.Universe.Timeframe import TimeframeAPI
    from Library.Utility.Parameter import Parameter
    frames = Main.SystemCommandAPI._frames_
    assert frames(Parameter({"MarketManagement": None}, "."), TimeframeAPI(UID="H1")) == 1
    assert frames(Parameter({"MarketManagement": {"Signal": "H1", "Daily": "D1", "Minute": "M1"}}, "."), TimeframeAPI(UID="M1")) == 3

def _pinned_tickers_(tmp_path, tickers) -> Path:
    """Write a copy of the Golden 1 parameters with the given portfolio tickers.

    Args:
        tmp_path: Folder that receives the file.
        tickers: Tickers of the portfolio, or empty for none.

    Returns:
        The path of the written file.
    """
    from Library.Strategy.Syntax import SweepAPI
    from Library.Utility.IO import read_yaml, write_yaml
    from Library.Utility.Path import traceback_root
    data = read_yaml(traceback_root() / "Tests" / "Golden" / "Offline" / "Golden 1" / "Parameters.yml", safe=False, sets=SweepAPI)
    data["PortfolioManagement"] = {"Tickers": tickers} if tickers else None
    write_yaml(tmp_path / "Pinned.yml", data, safe=False, sets=SweepAPI)
    return tmp_path / "Pinned.yml"

def _backtest_(tmp_path, *arguments) -> list:
    """Build the arguments of a short hourly backtest of the `Test` strategy.

    Args:
        tmp_path: Folder that holds the run folder.
        *arguments: Extra command-line arguments.

    Returns:
        The argument list.
    """
    return ["Backtesting", "--strategy", "Test", "--timeframe", "Hour", "--start", "2023-01-02", "--stop", "2023-01-04", "--account-asset", "EUR", "--console", "Warning", "--file", "Warning", "--run", str(tmp_path / "Run"), *arguments]

def test_a_run_trades_the_chart_then_the_strategy_tickers_then_the_given_ones_once_each(tmp_path):
    """A run trades the chart first, then the strategy's tickers, then the given ones, each once."""
    pinned = _pinned_tickers_(tmp_path, ["EURUSD", "GBPUSD"])
    assert Main.SystemCommandAPI().main(_backtest_(tmp_path, "--chart", "USDJPY", "--ticker", "GBPUSD; AUDUSD,USDJPY", "--parameters", str(pinned))) == 0
    manifest = json.loads((tmp_path / "Run" / "Run.json").read_text(encoding="utf-8"))
    assert (manifest["Ticker"], manifest["Chart"]) == ("USDJPY,EURUSD,GBPUSD,AUDUSD", "USDJPY")
    assert LoggingAPI._shared_tags_ == ("Spotware", "USDJPY (Multi)", "Hour (Single)")

def test_the_tickers_keep_the_cbot_spelling_and_appear_once_whatever_the_spelling():
    """Tickers keep the cBot's spelling and appear once however they are spelled."""
    assert Main.SystemCommandAPI._tickers_("US 500", ["US500", "GBPUSD"], ["GERMANY 40", "GBPUSD", "US 500"]) == ["US 500", "GBPUSD", "GERMANY 40"]
    assert Main.SystemCommandAPI._tickers_("EURUSD", [], []) == ["EURUSD"]

def test_the_chart_is_always_traded(tmp_path):
    """The chart is traded even when no ticker is given."""
    assert Main.SystemCommandAPI().main(_backtest_(tmp_path, "--chart", "EURUSD", "--ticker", "")) == 0
    manifest = json.loads((tmp_path / "Run" / "Run.json").read_text(encoding="utf-8"))
    assert (manifest["Ticker"], manifest["Chart"]) == ("EURUSD", "EURUSD")
    assert LoggingAPI._shared_tags_ == ("Spotware", "EURUSD (Single)", "Hour (Single)")

def test_a_run_of_several_tickers_ends_its_report_with_the_account_totals_and_benchmarks(tmp_path):
    """A multi-ticker run exports one set of files per mandate plus the account's net, margin, benchmark and equity, in that order in the report."""
    from Library.Database.Dataframe import pl
    from Library.Statistic.Label import BENCHMARK_LABEL
    assert Main.SystemCommandAPI().main(_backtest_(tmp_path, "--ticker", "EURUSD,USDJPY", "--benchmark", "GBPUSD", "--export")) == 0
    benchmark = pl.read_csv(tmp_path / "Run" / "Output" / "Export" / "Account" / "Benchmark.csv")
    assert [label.split(" · ")[0] for label in benchmark[BENCHMARK_LABEL]] == ["Strategy", "EURUSD", "USDJPY", "GBPUSD"]
    result = json.loads((tmp_path / "Run" / "Output" / "Result.json").read_text(encoding="utf-8"))
    names = [sheet["name"] for sheet in result["sheets"]]
    assert names.index("Account/Net") > names.index("USDJPY/Net") and names.index("Account/Margin") == names.index("Account/Net") + 1 and names.index(f"Account/{BENCHMARK_LABEL}") == names.index("Account/Net") + 2
    excursion = next(sheet for sheet in result["sheets"] if sheet["name"] == "Excursion")
    assert excursion["columns"][0]["name"] == "Security" and {row[0] for row in excursion["rows"]} == {"EURUSD", "USDJPY"}
    export = tmp_path / "Run" / "Output" / "Export"
    mandates = [f"{ticker}/{name}.csv" for ticker in ("EURUSD", "USDJPY") for name in ("Orders", "Positions", "Trades", "Deals", "Net", "Equity", "Prices", "Signals")]
    assert sorted(path.relative_to(export).as_posix() for path in export.rglob("*.csv")) == sorted([*mandates, "Account/Mandates.csv", "Account/Net.csv", "Account/Margin.csv", "Account/Benchmark.csv", "Account/Equity.csv", "Account/Decisions.csv"])

def test_a_run_of_several_timeframes_exports_the_bars_of_each_market(tmp_path):
    """A run with several markets exports one prices file per market."""
    arguments = ["Backtesting", "--strategy", "Context", "--ticker", "EURUSD", "--timeframe", "M1", "--start", "2024-01-02", "--stop", "2024-01-04", "--account-asset", "USD", "--console", "Warning", "--file", "Warning", "--export", "--run", str(tmp_path / "Run")]
    assert Main.SystemCommandAPI().main(arguments) == 0
    export = tmp_path / "Run" / "Output" / "Export"
    assert sorted(path.name for path in (export / "Prices").iterdir()) == ["Daily.csv", "Minute.csv", "Signal.csv"] and not (export / "Prices.csv").exists()

def test_a_run_with_no_chart_and_no_ticker_is_refused_by_name(tmp_path):
    """A run with neither chart nor ticker raises `ValueError`."""
    with pytest.raises(ValueError, match="Security Lookup: Refused · No chart and no ticker"):
        Main.SystemCommandAPI().main(_backtest_(tmp_path, "--ticker", ""))

def test_a_netted_account_refuses_a_strategy_that_hedges_before_reading_the_tape(tmp_path):
    """A netted account refuses a hedging strategy before any data is read."""
    with pytest.raises(ValueError, match="Position Mode Hedging: Refused · Needs a Hedged account · Got Netted"):
        Main.SystemCommandAPI().main(["Backtesting", "--strategy", "Trend", "--ticker", "EURUSD", "--timeframe", "Daily", "--start", "2023-01-01", "--stop", "2023-02-01", "--account-type", "Netted", "--console", "Warning", "--file", "Warning", "--run", str(tmp_path)])

def test_a_backtest_takes_the_limits_of_a_deployment_from_the_command_line(tmp_path, monkeypatch):
    """`Backtesting` accepts the flags a deployment takes and hands the engine the limits they give."""
    given = {}

    class Recorder(Main.BacktestingAPI):
        """Backtest that keeps the limits it was built with."""

        def __init__(self, **kwargs) -> None:
            """Keep the limits.

            Args:
                **kwargs: The engine's arguments.
            """
            given.update(kwargs["limits"])
            super().__init__(**kwargs)

    monkeypatch.setattr(Main, "BacktestingAPI", Recorder)
    assert Main.SystemCommandAPI().main(_backtest_(tmp_path, "--chart", "EURUSD", "--max-positions", "1", "--daily-loss", "3", "--zone", "Europe/Lisbon")) == 0
    assert given == {"Positions": 1, "DailyLoss": 3.0, "Zone": "Europe/Lisbon"}