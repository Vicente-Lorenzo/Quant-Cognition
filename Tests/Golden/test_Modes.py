"""Tests of the simulation options of the backtester (spread, commission, swap, resolution, margin, stop out, bridge, outputs) and of the optimization and learning choices, checked against the tape and the contract."""
import re
import sys
import json
import filecmp
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from Library.Database import PostgresDatabaseAPI
from Library.Database.Dataframe import pl
from Library.Market.Tape import TapeAPI
from Library.Universe.Security import SecurityAPI
from Library.Utility.Datetime import datetime_to_epoch
from Library.Utility.IO import read_yaml, write_yaml
from Library.Utility.Math import quantize
from Library.Utility.Path import traceback_root
from Library.Utility.Runtime import split_arguments

ROOT = traceback_root()
START, STOP = datetime(2023, 1, 9), datetime(2023, 1, 21)
ROUND_TRIPS = ["2 Buy 10000", "4 Close P1", "5 Sell 23000", "8 Close P2", "10 Buy 7000", "40 Close P3", "12 Sell 15000", "70 Close P4"]
EXPORTS = ("Trades", "Positions", "Orders", "Deals", "Net")

def _run_(folder: Path, *arguments: str, steps: list = ROUND_TRIPS, strategy: str = "Script", system: str = "Backtesting", ticker: str = "EURUSD", timeframe: str = "H1", asset: str = "USD", start: datetime = START, stop: datetime = STOP, mode: str = "Native", ok: bool = True) -> subprocess.CompletedProcess:
    """Run a system command in a subprocess on a scripted strategy.

    Args:
        folder: Run folder.
        arguments: Extra command line arguments.
        steps: Script steps of the Script strategy.
        mode: Position mode written to the parameters file.
        ok: Assert that the process succeeds.

    Returns:
        The finished process.
    """
    pin = folder.parent / f"{folder.name}.yml"
    write_yaml(pin, {"PortfolioManagement": {"PositionMode": [mode]}, "SignalManagement": {"Script": steps}} if strategy == "Script" else {}, safe=False)
    command = [system, "--strategy", strategy, "--ticker", ticker, "--timeframe", timeframe, "--start", f"{start:%Y-%m-%d %H:%M:%S}", "--stop", f"{stop:%Y-%m-%d %H:%M:%S}", "--account-asset", asset,
               "--console", "Warning", "--file", "Debug" if system == "Backtesting" else "Warning", "--export", "--parameters", str(pin), "--run", str(folder), *arguments]
    process = subprocess.run([sys.executable, "-m", "Library.System.Main", *command], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if ok: assert process.returncode == 0, process.stderr[-2000:]
    return process

def _plain_(frame: pl.DataFrame) -> pl.DataFrame:
    """Return the frame with the unit suffix removed from every column name, such as " (USD)"."""
    return frame.rename({column: re.sub(r" \([^)]*\)$", "", column) for column in frame.columns})

def _trades_(folder: Path) -> pl.DataFrame:
    """Read the trades export of a run."""
    return _plain_(pl.read_csv(folder / "Output" / "Export" / "Trades.csv", try_parse_dates=True))

def _contract_(folder: Path) -> dict:
    """Read the contract a run used."""
    return read_yaml(folder / "Input" / "Contract.yml", safe=False)

def _same_(first: Path, second: Path) -> list:
    """Return the names of the exports that differ between two runs."""
    return [name for name in EXPORTS if not filecmp.cmp(first / "Output" / "Export" / f"{name}.csv", second / "Output" / "Export" / f"{name}.csv", shallow=False)]

def _sides_(row: dict) -> list:
    """Return the two fills of a trade as (timestamp, price, buys at the ask)."""
    buy = row["Direction"] == "Buy"
    return [(row["EntryTimestamp"], row["EntryPrice"], buy), (row["ExitTimestamp"], row["ExitPrice"], not buy)]

def _opened_(folder: Path) -> list:
    """Return (time, price, is a buy) of every position opened, read from the run log."""
    pattern = re.compile(r"Position Operation: Opened(Buy|Sell)Position \(\S+ · -?\d+ · Entry (\S+ \S+) at ([\d.]+)")
    return [(datetime.fromisoformat(match.group(2)), float(match.group(3)), match.group(1) == "Buy") for match in pattern.finditer((folder / "Run.log").read_text(encoding="utf-8"))]

def _margins_(folder: Path) -> list:
    """Return the margin of every position opened, read from the run log."""
    return [float(value) for value in re.findall(r"Position Operation: Opened\w+ \(.* · Margin ([\d.]+)\)", (folder / "Run.log").read_text(encoding="utf-8"))]

def _rolls_(contract: dict, entry: datetime, exit: datetime) -> list:
    """Return the swap charges between an entry and an exit as (time, number of nights).

    A charge falls at the contract's swap time on weekdays (and weekends when the contract charges them) and counts three nights on the extra day.
    """
    weekdays = {"Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}
    extra, rolls, day = weekdays.get(contract.get("SwapExtraDay")), [], entry.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    while day <= exit:
        moment = day + timedelta(minutes=int(contract["SwapTime"]))
        if entry < moment <= exit and (moment.weekday() < 5 or contract.get("SwapWeekends")): rolls.append((moment, 3 if moment.weekday() == extra else 1))
        day += timedelta(days=1)
    return rolls

@pytest.fixture(scope="module")
def ticks() -> dict:
    """Provide the EURUSD ticks around the test window as {epoch: (ask, bid)}."""
    with PostgresDatabaseAPI(database="Quant") as db:
        security = SecurityAPI(Provider="Spotware(cTrader)", Ticker="EURUSD", db=db, autoload=True)
        tape = TapeAPI.read(db, security.UID, START - timedelta(days=8), STOP + timedelta(days=12))
    return {int(stamp): (float(ask), float(bid)) for stamp, ask, bid in zip(tape.Stamps, tape.Asks, tape.Bids)}

@pytest.fixture(scope="module")
def accurate(tmp_path_factory) -> Path:
    """Run the script with the accurate spread, commission and swap and return its run folder."""
    run = tmp_path_factory.mktemp("Modes") / "Accurate"
    _run_(run, "--spread-type", "Accurate", "--commission-type", "Accurate", "--swap-type", "Accurate")
    return run

def test_the_accurate_costs_fill_on_the_tape_and_are_the_default(accurate, ticks, tmp_path):
    """Accurate fills are at the tape ask or bid and are the default, while the Auto and Approximate spread types are rejected."""
    for row in _trades_(accurate).iter_rows(named=True):
        for stamp, price, buying in _sides_(row):
            ask, bid = ticks[datetime_to_epoch(stamp)]
            assert price == pytest.approx(ask if buying else bid, abs=1e-9), (stamp, price)
    _run_(tmp_path / "Default")
    assert _same_(accurate, tmp_path / "Default") == []
    assert _run_(tmp_path / "Auto", "--spread-type", "Auto", ok=False).returncode != 0
    assert _run_(tmp_path / "Approximate", "--spread-type", "Approximate", ok=False).returncode != 0

@pytest.mark.parametrize("mode, value", [("Points", 12.0), ("Percentage", 0.01)])
def test_a_fixed_spread_is_added_to_the_bid_on_every_fill_that_pays_the_ask(tmp_path, ticks, mode, value):
    """A fixed spread in points or percent is added to the bid on fills that pay the ask."""
    _run_(tmp_path / mode, "--spread-type", mode, "--spread-value", f"{value:g}")
    contract = _contract_(tmp_path / mode)
    trades = _trades_(tmp_path / mode)
    assert trades.height == 4
    for row in trades.iter_rows(named=True):
        for stamp, price, buying in _sides_(row):
            _, bid = ticks[datetime_to_epoch(stamp)]
            spread = value * contract["PointSize"] if mode == "Points" else value / 100.0 * bid
            assert price == pytest.approx(round(bid + spread, contract["Digits"]) if buying else bid, abs=1e-9), (stamp, price)

def test_off_charges_no_cost_and_fills_both_sides_at_the_bid(tmp_path, ticks):
    """With costs off every fill is at the bid and spread, commission and swap are zero."""
    _run_(tmp_path / "Off", "--spread-type", "Off", "--commission-type", "Off", "--swap-type", "Off")
    contract, trades = _contract_(tmp_path / "Off"), _trades_(tmp_path / "Off")
    assert trades.height == 4 and sum(bool(_rolls_(contract, row["EntryTimestamp"], row["ExitTimestamp"])) for row in trades.iter_rows(named=True)) >= 2
    for row in trades.iter_rows(named=True):
        assert row["SpreadPnL"] == 0.0 and row["CommissionPnL"] == 0.0 and row["SwapPnL"] == 0.0 and row["NetPnL"] == pytest.approx(row["GrossPnL"], abs=1e-9), row
        for stamp, price, _ in _sides_(row):
            assert price == pytest.approx(ticks[datetime_to_epoch(stamp)][1], abs=1e-9), (stamp, price)

def test_a_markup_widens_the_real_spread_by_its_points_on_every_fill_that_pays_the_ask(tmp_path, ticks):
    """A markup adds its points to the real ask on fills that pay the ask."""
    _run_(tmp_path / "Markup", "--spread-type", "Markup", "--spread-value", "12")
    contract, trades = _contract_(tmp_path / "Markup"), _trades_(tmp_path / "Markup")
    assert trades.height == 4
    for row in trades.iter_rows(named=True):
        for stamp, price, buying in _sides_(row):
            ask, bid = ticks[datetime_to_epoch(stamp)]
            assert price == pytest.approx(round(ask + 12 * contract["PointSize"], contract["Digits"]) if buying else bid, abs=1e-9), (stamp, price)

def test_a_random_spread_stays_within_its_bound_and_repeats_with_its_seed(tmp_path, ticks):
    """A random spread stays within its bound, repeats for the same seed and changes with another."""
    for name, seed in (("First", "7"), ("Again", "7"), ("Other", "8")): _run_(tmp_path / name, "--spread-type", "Random", "--spread-value", "20", "--spread-seed", seed)
    assert _same_(tmp_path / "First", tmp_path / "Again") == [] and _same_(tmp_path / "First", tmp_path / "Other") != []
    point = _contract_(tmp_path / "First")["PointSize"]
    for row in _trades_(tmp_path / "First").iter_rows(named=True):
        for stamp, price, buying in _sides_(row):
            _, bid = ticks[datetime_to_epoch(stamp)]
            assert (-1e-9 <= price - bid <= 20 * point + 1e-9) if buying else price == pytest.approx(bid, abs=1e-9)

@pytest.mark.parametrize("mode, value", [("Points", 3.5), ("Percentage", 0.002), ("Amount", 2.0), ("Units", 0.0001), ("Lots", 7.0)])
def test_every_commission_mode_charges_each_side_by_its_formula_rounded_to_the_cent(tmp_path, ticks, mode, value):
    """Each commission mode charges every side by its formula, rounded to the cent."""
    _run_(tmp_path / mode, "--commission-type", mode, "--commission-value", f"{value:g}")
    contract = _contract_(tmp_path / mode)
    formulas = {"Points": lambda volume, ask, bid: -volume * value * contract["PointSize"], "Percentage": lambda volume, ask, bid: -value / 100.0 * volume * (ask + bid) / 2.0,
                "Amount": lambda volume, ask, bid: -value, "Units": lambda volume, ask, bid: -value * volume, "Lots": lambda volume, ask, bid: -value * volume / contract["LotSize"]}
    for row in _trades_(tmp_path / mode).iter_rows(named=True):
        sides = [ticks[datetime_to_epoch(stamp)] for stamp, _, _ in _sides_(row)]
        assert row["CommissionPnL"] == pytest.approx(sum(quantize(formulas[mode](row["Volume"], ask, bid)) for ask, bid in sides), abs=1e-9), row

def test_the_accurate_commission_is_the_contracts_per_million_on_the_base_rounded_per_side(accurate, ticks):
    """The accurate commission is the contract's rate per million of base volume, rounded per side and never below the minimum commission."""
    contract = _contract_(accurate)
    assert contract["CommissionMode"] == "BaseAssetPerMillionVolume"
    for row in _trades_(accurate).iter_rows(named=True):
        sides = [ticks[datetime_to_epoch(stamp)] for stamp, _, _ in _sides_(row)]
        expected = sum(min(quantize(-row["Volume"] * contract["Commission"] / 1e6 * bid), -(contract.get("MinCommission") or 0.0)) for _, bid in sides)
        assert row["CommissionPnL"] == pytest.approx(expected, abs=1e-9), row

@pytest.mark.parametrize("mode, long, short", [("Points", -3.0, 1.5), ("Amount", -1.25, 0.75), ("Lots", -2.0, 1.0)])
def test_every_fixed_swap_mode_charges_each_night_by_its_formula(tmp_path, mode, long, short):
    """Each fixed swap mode charges every night held by its formula, for buys and sells."""
    _run_(tmp_path / mode, "--swap-type", mode, "--swap-buy", f"{long:g}", "--swap-sell", f"{short:g}")
    contract = _contract_(tmp_path / mode)
    held = 0
    for row in _trades_(tmp_path / mode).iter_rows(named=True):
        rate = long if row["Direction"] == "Buy" else short
        nights = _rolls_(contract, row["EntryTimestamp"], row["ExitTimestamp"])
        held += bool(nights)
        night = {"Points": lambda days: row["Volume"] * rate * contract["PointSize"] * days, "Amount": lambda days: rate * days, "Lots": lambda days: rate * row["Volume"] / contract["LotSize"] * days}[mode]
        assert row["SwapPnL"] == pytest.approx(sum(quantize(night(days)) for _, days in nights), abs=1e-9), row
    assert held >= 2

def test_a_percentage_swap_charges_each_night_on_the_price_of_that_night(tmp_path, ticks):
    """A percentage swap charges each night on the volume at the bid of that night."""
    _run_(tmp_path / "Percentage", "--swap-type", "Percentage", "--swap-buy", "-50", "--swap-sell", "40")
    contract, stamps = _contract_(tmp_path / "Percentage"), sorted(ticks)
    for row in _trades_(tmp_path / "Percentage").iter_rows(named=True):
        rate = -50.0 if row["Direction"] == "Buy" else 40.0
        expected = 0.0
        for moment, days in _rolls_(contract, row["EntryTimestamp"], row["ExitTimestamp"]):
            stamp = max(stamp for stamp in stamps if stamp <= datetime_to_epoch(moment))
            expected += row["Volume"] * ticks[stamp][1] * rate / 100.0 * days / 365.0
        assert row["SwapPnL"] == pytest.approx(expected, abs=0.02 * (1 + abs(expected))), row

def test_the_accurate_swap_is_the_contracts_and_charges_the_held_nights(accurate):
    """The accurate swap is charged exactly on the trades that were held over a swap time."""
    contract = _contract_(accurate)
    for row in _trades_(accurate).iter_rows(named=True):
        nights = _rolls_(contract, row["EntryTimestamp"], row["ExitTimestamp"])
        assert (row["SwapPnL"] != 0.0) == bool(nights), row

@pytest.mark.parametrize("resolution", ["T10", "M1", "M5", "H1"])
def test_every_resolution_enters_on_a_real_tick_and_auto_is_the_tick_walk(tmp_path, ticks, resolution):
    """Every resolution opens positions at the ask or bid of a real tick, and Auto equals the T1 tick walk."""
    common = dict(strategy="Test", start=datetime(2023, 1, 2), stop=datetime(2023, 2, 1))
    _run_(tmp_path / resolution, "--resolution", resolution, **common)
    if resolution == "T10":
        _run_(tmp_path / "Auto", "--resolution", "Auto", **common)
        _run_(tmp_path / "T1", "--resolution", "T1", **common)
        assert _same_(tmp_path / "Auto", tmp_path / "T1") == []
    assert _trades_(tmp_path / resolution).height > 10
    opened = _opened_(tmp_path / resolution)
    assert len(opened) > 10
    for stamp, price, buying in opened:
        ask, bid = ticks[datetime_to_epoch(stamp)]
        assert price == pytest.approx(ask if buying else bid, abs=1e-9), (stamp, price)

def test_the_account_leverage_decides_what_the_balance_can_hold(tmp_path):
    """A position that the balance can hold at 100 leverage is denied for lack of money at 30."""
    steps = ["2 Buy 50000", "5 Close P1"]
    _run_(tmp_path / "Hundred", "--account-balance", "1000", "--account-leverage", "100", steps=steps)
    _run_(tmp_path / "Thirty", "--account-balance", "1000", "--account-leverage", "30", steps=steps)
    assert _trades_(tmp_path / "Hundred").height == 1 and _trades_(tmp_path / "Thirty").height == 0
    assert "Denied (OpenBuyPosition · NoMoney)" in (tmp_path / "Thirty" / "Run.log").read_text(encoding="utf-8")

@pytest.mark.parametrize("margin, held", [("Max", 2), ("Net", 2), ("Sum", 1)])
def test_the_margin_mode_decides_whether_a_hedge_needs_more_margin(tmp_path, margin, held):
    """The margin mode decides how many of two opposite positions the balance can hold: Max and Net hold both, Sum holds one."""
    _run_(tmp_path / margin, "--account-balance", "1000", "--account-leverage", "100", "--account-margin-mode", margin, steps=["2 Buy 50000", "3 Sell 50000", "6 Close P1", "6 Close P2"])
    assert _trades_(tmp_path / margin).height == held

def test_a_higher_stop_out_level_closes_the_same_position_sooner(tmp_path):
    """A higher stop out level closes the position of Golden 29 earlier."""
    golden = ROOT / "Tests" / "Golden" / "Offline" / "Golden 29"
    arguments = split_arguments(json.loads((golden / "Run.json").read_text(encoding="utf-8"))["Command"].split(" --run ", 1)[0])
    exits = {}
    for level in ("30", "60"):
        process = subprocess.run([sys.executable, "-m", "Library.System.Main", *arguments, "--account-stop-out-level", level, "--run", str(tmp_path / level)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert process.returncode == 0, process.stderr[-2000:]
        exits[level] = _trades_(tmp_path / level)["ExitTimestamp"].to_list()
    assert exits["30"] == [datetime(2023, 1, 9, 15, 37, 42, 395000)] and len(exits["60"]) == 1 and exits["60"][0] < exits["30"][0]

def _margin_figures_(folder: Path) -> dict:
    """Return the margin metrics of a run as {metric: value}."""
    frame = pl.read_csv(folder / "Output" / "Export" / "Margin.csv", infer_schema=False)
    return {label: float(value) for label, value in zip(frame["Statistical Metrics"].to_list(), frame["Margin Metrics"].to_list()) if value is not None}

def test_every_stop_out_mode_liquidates_as_it_says_and_the_margin_calls_fire_on_the_way_down(tmp_path):
    """Fair, Loss and All close the whole position in one stop out while Smart closes it in several lots, and every mode raises at least two margin calls."""
    golden = ROOT / "Tests" / "Golden" / "Offline" / "Golden 29"
    arguments = split_arguments(json.loads((golden / "Run.json").read_text(encoding="utf-8"))["Command"].split(" --run ", 1)[0])
    arguments[arguments.index("--stop") + 1] = "2023-01-13"
    runs = {}
    for mode in ("Fair", "Smart", "Loss", "All"):
        process = subprocess.run([sys.executable, "-m", "Library.System.Main", *arguments, "--account-stop-out-mode", mode, "--account-margin-call", "100", "60", "--run", str(tmp_path / mode)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert process.returncode == 0, process.stderr[-2000:]
        runs[mode] = (_trades_(tmp_path / mode), _margin_figures_(tmp_path / mode))
    for mode in ("Fair", "Loss", "All"):
        trades, figures = runs[mode]
        assert trades["Volume"].to_list() == [90000.0] and trades["ExitTimestamp"].to_list() == [datetime(2023, 1, 9, 15, 37, 42, 395000)] and figures["Stop-Out Closes"] == 1.0
    trades, figures = runs["Smart"]
    assert trades["ExitTimestamp"][0] == datetime(2023, 1, 9, 15, 37, 42, 395000) and all(volume % 1000.0 == 0.0 and volume < 90000.0 for volume in trades["Volume"].to_list()) and figures["Stop-Out Closes"] == trades.height > 1
    assert all(figures["Margin Calls"] >= 2.0 for _, figures in runs.values())

def test_the_account_digits_and_currency_reach_every_money_column(tmp_path):
    """The account digits and currency apply to the header and to the values of every money column."""
    _run_(tmp_path / "Yen", "--account-digits", "0", asset="JPY")
    header = (tmp_path / "Yen" / "Output" / "Export" / "Trades.csv").read_text(encoding="utf-8").splitlines()[0]
    assert "NetPnL (JPY)" in header
    for row in _trades_(tmp_path / "Yen").iter_rows(named=True):
        assert all(float(row[column]).is_integer() for column in ("GrossPnL", "CommissionPnL", "SwapPnL", "NetPnL")), row

def test_the_position_mode_must_suit_the_account_type_and_a_netted_account_nets(tmp_path):
    """A hedging position mode on a netted account is refused, and a netted account nets opposite orders into one position."""
    refused = _run_(tmp_path / "Refused", "--account-type", "Netted", mode="Hedging", ok=False)
    assert refused.returncode != 0
    _run_(tmp_path / "Netted", "--account-type", "Netted", steps=["2 Buy 10000", "4 Sell 4000", "6 Close P1"])
    trades = _trades_(tmp_path / "Netted")
    assert trades["Volume"].to_list() == [4000.0, 6000.0] and set(trades["Direction"]) == {"Buy"}

def test_a_bridge_forces_its_chain_where_no_pair_exists_and_a_bridge_without_one_is_refused(tmp_path):
    """A bridge asset gives margins close to the server conversion, and a bridge with no pair is refused naming the asset."""
    steps = ["2 Buy 0.1", "4 Close P1", "5 Sell 0.2", "8 Close P2"]
    _run_(tmp_path / "Server", ticker="BTCUSD", asset="GBP", steps=steps)
    _run_(tmp_path / "Bridged", "--bridge", "USD", ticker="BTCUSD", asset="GBP", steps=steps)
    assert _trades_(tmp_path / "Bridged").height == _trades_(tmp_path / "Server").height == 2
    server, bridged = _margins_(tmp_path / "Server"), _margins_(tmp_path / "Bridged")
    assert len(server) == len(bridged) == 2 and server != bridged and all(abs(a / b - 1.0) < 0.01 for a, b in zip(server, bridged))
    refused = _run_(tmp_path / "Nowhere", "--bridge", "XAU", ticker="BTCUSD", asset="GBP", steps=steps, ok=False)
    assert refused.returncode != 0 and "XAU" in refused.stdout + refused.stderr

def test_every_output_flag_writes_what_it_names(tmp_path):
    """Each output flag writes its file (plot, result, benchmark, profile) and the manifest records the description and command."""
    _run_(tmp_path / "Output", "--report", "--plot", "--profile", "--risk-free", "0.03", "--benchmark", "GBPUSD", "--description", "Modes", "--user", "Tester")
    output = tmp_path / "Output" / "Output"
    assert (output / "Plot.html").is_file() and (output / "Result.json").is_file() and (output / "Export" / "Benchmark.csv").is_file()
    assert any(output.glob("Profile-*.pstats"))
    manifest = json.loads((tmp_path / "Output" / "Run.json").read_text(encoding="utf-8"))
    assert manifest["Description"] == "Modes" and "--risk-free 0.03" in manifest["Command"]

SEARCH = dict(strategy="Trend", system="Optimization", timeframe="Daily", start=datetime(2023, 1, 1), stop=datetime(2024, 1, 1))

@pytest.mark.parametrize("argument, value", [("--fitness", "AnnualizedReturn"), ("--fitness", "SharpeRatio"), ("--fitness", "SortinoRatio"), ("--fitness", "CalmarRatio"), ("--fitness", "SterlingRatio"), ("--fitness", "AccountReturn"),
                                             ("--selection", "Worst"), ("--selection", "Plateau"), ("--selection", "Mean"), ("--selection", "Median"), ("--selection", "Best"),
                                             ("--election", "First"), ("--election", "Worst"), ("--election", "Frequency"), ("--election", "Mean"), ("--election", "Median"), ("--election", "Best"), ("--election", "Last")])
def test_every_optimization_choice_runs_and_delivers_what_a_backtest_of_its_parameters_produces(tmp_path, argument, value):
    """Each fitness, selection and election choice runs, and a backtest of the parameters it delivers reproduces its exports."""
    _run_(tmp_path / "Search", argument, value, "--validation", "3", "--testing", "3", "--workers", "2", **SEARCH)
    replay = ["Backtesting", "--strategy", "Trend", "--ticker", "EURUSD", "--timeframe", "Daily", "--start", "2023-01-01 00:00:00", "--stop", "2024-01-01 00:00:00", "--account-asset", "USD", "--console", "Warning", "--file", "Warning", "--export",
              "--parameters", str(tmp_path / "Search" / "Output" / "Parameters.yml"), "--contract", str(tmp_path / "Search" / "Input" / "Contract.yml"), "--run", str(tmp_path / "Replay")]
    assert subprocess.run([sys.executable, "-m", "Library.System.Main", *replay], cwd=ROOT, capture_output=True).returncode == 0
    assert _same_(tmp_path / "Search", tmp_path / "Replay") == []

@pytest.mark.parametrize("arguments", [["--training", "4", "--validation", "2", "--testing", "2"], ["--validation", "2", "--rolling"], ["--validation", "2", "--continuous"], ["--validation", "2", "--purge", "5", "--embargo", "5"], ["--workers", "1"]])
def test_every_optimization_fold_layout_runs(tmp_path, arguments):
    """Each fold layout of an optimization runs and writes its parameters."""
    _run_(tmp_path / "Search", *arguments, **SEARCH)
    assert (tmp_path / "Search" / "Output" / "Parameters.yml").is_file()

LEARN = dict(strategy="DDPG", system="Learning", timeframe="H1", start=datetime(2023, 1, 2), stop=datetime(2023, 2, 1), mode="Netting")

@pytest.mark.parametrize("arguments", [["--reward", "LogReturn"], ["--reward", "DifferentialSharpe"], ["--reward", "DifferentialSortino"], ["--mirror", "--mirror-ratio", "0.5"], ["--final"],
                                       ["--epochs", "2", "--gradient-frequency", "2", "--gradient-steps", "2"], ["--validation", "1", "--testing", "1", "--patience", "1"], ["--validation", "1", "--rolling", "--continuous", "--purge", "5", "--embargo", "5"],
                                       ["--activity", "1", "--balance", "1", "--ratio", "0.1"], ["--seeds", "2", "--workers", "2", "--threads", "1"]])
def test_every_learning_choice_runs_and_exports_its_weights(tmp_path, arguments):
    """Each learning choice runs and writes its result."""
    _run_(tmp_path / "Learn", "--account-type", "Netted", "--episodes", "1", "--seed", "7", *arguments, **LEARN)
    assert (tmp_path / "Learn" / "Output" / "Result.json").is_file()

def test_a_seeded_learning_run_repeats_itself(tmp_path):
    """Two learning runs with the same seed export identical files."""
    for name in ("First", "Again"): _run_(tmp_path / name, "--account-type", "Netted", "--episodes", "1", "--seed", "7", **LEARN)
    assert _same_(tmp_path / "First", tmp_path / "Again") == []