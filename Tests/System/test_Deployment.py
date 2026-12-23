"""Tests for `Library.System.Deployment`: parsing a deployment's settings from its task arguments and loading them from the task row."""
from types import SimpleNamespace

import pytest

from Library.System.Deployment import DeploymentAPI, Transport
from Library.System.Limit import LimitAPI
from Library.Utility.Typing import MISSING

ARGUMENTS = '--strategy Test --ticker "EURUSD, GBPUSD;USDJPY" --timeframe Minute --account 123456 --parameters "C:/Parameters Folder/Test.yml" --catch-up Act --max-volume 2 --daily-loss 5 --zone Europe/Prague --paused --run "C:/Runs/abc" --user owner'

def test_a_deployment_reads_its_settings_from_its_task_arguments():
    """Task arguments parse into settings, tickers, limits and the default transport, timeout and handshake."""
    settings = DeploymentAPI.parse(ARGUMENTS)
    assert (settings.strategy, settings.account, settings.parameters, settings.catch_up, settings.paused, settings.run, settings.user) == ("Test", 123456, "C:/Parameters Folder/Test.yml", "Act", True, "C:/Runs/abc", "owner")
    assert DeploymentAPI.tickers(settings) == ["EURUSD", "GBPUSD", "USDJPY"]
    assert LimitAPI.collect(settings) == {"Volume": 2.0, "DailyLoss": 5.0, "Zone": "Europe/Prague"}
    assert (settings.transport, settings.timeout, settings.handshake, settings.commit) == (Transport.Command.name, 300, 180, None)

def test_a_person_names_the_mandates_that_are_suspended():
    """The mandates a person suspends are listed by name, as the tickers are; none when nothing is said."""
    assert DeploymentAPI.suspended(DeploymentAPI.parse(f'{ARGUMENTS} --suspended "Fast EURUSD, Slow EURUSD;"')) == ["Fast EURUSD", "Slow EURUSD"]
    assert DeploymentAPI.suspended(DeploymentAPI.parse(ARGUMENTS)) == []

def test_a_mandate_leaves_only_with_empty_hands_and_a_persons_word():
    """What a mandate that left the file still holds or has sent is named, or else that nobody suspended it; those still in the file are not looked at."""
    record = lambda name, positions=0, orders=0: {"Mandate": name, "Ticker": "EURUSD", "Positions": [{}] * positions, "Orders": [{}] * orders}
    state = {"Mandates": [record("Here", 3), record("Holding", 1, 2), record("Sending"), record("Free"), record("Gone")], "Stopped": ["Holding", "Sending", "Gone"]}
    assert DeploymentAPI.misfits(state, [{"Mandate": "Sending"}, {"Mandate": "Here"}], {"Here": "EURUSD", "New": "GBPUSD"}) == [
        "Holding left the file and still has 1 position and 2 orders", "Sending left the file and still has 1 unanswered action", "Free left the file and was not suspended before"]
    assert DeploymentAPI.misfits({"Mandates": [record("Old")]}, [], {"Here": "EURUSD"}) == ["Old left the file and was not suspended before"]

@pytest.mark.parametrize("before, now, reasons", [
    ({"A": "1", "B": "2"}, {"A": "1", "B": "2"}, []), ({"A": "1", "B": "2"}, {"A": "1", "B": "3"}, ["B has other states or memory than the saved ones"]),
    ({"A": "1", "B": "2"}, {"A": "1", "B": "2", "Portfolio": "4"}, ["Portfolio has other states or memory than the saved ones"]),
    ({"A": "1", "B": "2", "Portfolio": "4"}, {"A": "3", "B": "2"}, ["A · Portfolio have other states or memory than the saved ones"]),
    ({}, {"A": "1", "B": "2"}, ["The snapshot was written by older code and fits only the very same run"]), ({}, MISSING, [])
])
def test_a_snapshot_fits_a_run_whose_parts_are_built_the_same(before, now, reasons):
    """Each mandate and the portfolio must have the states and the memory it was saved with; a mandate on another product never fits."""
    state = {"Mandates": [{"Mandate": name, "Ticker": "EURUSD", "Positions": [], "Orders": []} for name in "AB"], "Layouts": before}
    assert DeploymentAPI.misfits(state, [], {"A": "EURUSD", "B": "EURUSD"}, now) == reasons
    assert DeploymentAPI.misfits(state, [], {"A": "EURUSD", "B": "GBPUSD"}, now)[0] == "B traded EURUSD and trades GBPUSD now"

def test_a_mandate_that_joined_or_left_is_no_other_layout():
    """What only one side names is not compared, or no mandate could ever join."""
    state = {"Mandates": [{"Mandate": "Old", "Ticker": "EURUSD", "Positions": [], "Orders": []}], "Stopped": ["Old"], "Layouts": {"Old": "1"}}
    assert DeploymentAPI.misfits(state, [], {"New": "EURUSD"}, {"New": "2"}) == []

def test_missing_or_wrong_settings_are_refused():
    """Missing required arguments and an invalid catch-up mode exit with `SystemExit`."""
    with pytest.raises(SystemExit): DeploymentAPI.parse("--strategy Test --ticker EURUSD --timeframe Minute --parameters P.yml")
    with pytest.raises(SystemExit): DeploymentAPI.parse(ARGUMENTS + " --catch-up Sometimes")

FLOOR = """
Mandates:
  Fast: {Strategy: Test, Products: [EURUSD, USDJPY], Timeframe: M30, MarketManagement: {Signal: M5, Yen: [USDJPY, M1]}}
  Slow: {Strategy: Trend, Products: [EURUSD], Timeframe: H1}
"""

@pytest.fixture
def floor(tmp_path):
    """A file of several strategies and the folder of their parameters, as a run leaves them."""
    (tmp_path / "Parameters").mkdir()
    (tmp_path / "Portfolio.yml").write_text(FLOOR, encoding="utf-8")
    for name in ("Fast EURUSD", "Fast USDJPY", "Slow EURUSD"): (tmp_path / "Parameters" / f"{name}.yml").write_text("MarketManagement: {Signal: H4, Daily: D1}", encoding="utf-8")
    return f'--portfolio "{(tmp_path / "Portfolio.yml").as_posix()}" --parameters "{(tmp_path / "Parameters").as_posix()}" --account 123456'

def test_a_deployment_takes_the_file_of_several_strategies(floor):
    """The strategies and the products come from the file, each product once, and the chart is the first of them unless another is asked for."""
    settings = DeploymentAPI.parse(floor)
    assert DeploymentAPI.tickers(settings) == ["EURUSD", "USDJPY"] and DeploymentAPI.chart(settings) == ("EURUSD", "M1")
    assert DeploymentAPI.chart(DeploymentAPI.parse(f"{floor} --chart USDJPY --timeframe Hour")) == ("USDJPY", "H1")
    assert DeploymentAPI.chart(DeploymentAPI.parse(ARGUMENTS)) == ("EURUSD", "M1")

@pytest.mark.parametrize("beside", ["--strategy Test", "--ticker EURUSD"])
def test_what_the_file_names_is_not_given_beside_it(floor, beside):
    """The mandates name their strategy and their product, so a flag that names one is refused; without a file all three are needed."""
    with pytest.raises(SystemExit): DeploymentAPI.parse(f"{floor} {beside}")
    for flag in ("--strategy Test ", "--timeframe Minute "):
        with pytest.raises(SystemExit): DeploymentAPI.parse(ARGUMENTS.replace(flag, ""))

def test_the_finest_timeframe_each_mandate_acts_on(floor, tmp_path):
    """Each mandate acts on the finest market of its own product, as the file or its parameters declare it, else on its timeframe; a product only read does not count."""
    assert [(ticker, timeframe.UID) for ticker, timeframe in DeploymentAPI.finest(DeploymentAPI.parse(floor))] == [("EURUSD", "M5"), ("USDJPY", "M1"), ("EURUSD", "H4")]
    (tmp_path / "Single.yml").write_text("MoneyManagement: {RiskPercentage: 1}", encoding="utf-8")
    single = DeploymentAPI.parse(f'--strategy Test --ticker EURUSD,USDJPY --timeframe Hour --account 123456 --parameters "{(tmp_path / "Single.yml").as_posix()}"')
    assert [(ticker, timeframe.UID) for ticker, timeframe in DeploymentAPI.finest(single)] == [("EURUSD", "H1"), ("USDJPY", "H1")]

def test_a_deployment_loads_from_its_task_row():
    """A deployment loads from its task row by UID, and an unknown UID raises `LookupError`."""
    rows = {"Trading.Drill": {"UID": "Trading.Drill", "Name": "Drill", "Arguments": ARGUMENTS}}
    db = SimpleNamespace(first=lambda **kwargs: rows.get(kwargs["parameters"]["uid"]))
    task, settings = DeploymentAPI.load(db, "Trading.Drill")
    assert task["Name"] == "Drill" and settings.max_volume == 2.0
    with pytest.raises(LookupError): DeploymentAPI.load(db, "Trading.Missing")