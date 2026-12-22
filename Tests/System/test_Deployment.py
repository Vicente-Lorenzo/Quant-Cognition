"""Tests for `Library.System.Deployment`: parsing a deployment's settings from its task arguments and loading them from the task row."""
from types import SimpleNamespace

import pytest

from Library.System.Deployment import DeploymentAPI, Transport
from Library.System.Limit import LimitAPI

ARGUMENTS = '--strategy Test --ticker "EURUSD, GBPUSD;USDJPY" --timeframe Minute --account 123456 --parameters "C:/Parameters Folder/Test.yml" --catch-up Act --max-volume 2 --daily-loss 5 --zone Europe/Prague --paused --run "C:/Runs/abc" --user owner'

def test_a_deployment_reads_its_settings_from_its_task_arguments():
    """Task arguments parse into settings, tickers, limits and the default transport, timeout and handshake."""
    settings = DeploymentAPI.parse(ARGUMENTS)
    assert (settings.strategy, settings.account, settings.parameters, settings.catch_up, settings.paused, settings.run, settings.user) == ("Test", 123456, "C:/Parameters Folder/Test.yml", "Act", True, "C:/Runs/abc", "owner")
    assert DeploymentAPI.tickers(settings) == ["EURUSD", "GBPUSD", "USDJPY"]
    assert LimitAPI.collect(settings) == {"Volume": 2.0, "DailyLoss": 5.0, "Zone": "Europe/Prague"}
    assert (settings.transport, settings.timeout, settings.handshake, settings.commit) == (Transport.Command.name, 300, 180, None)

def test_missing_or_wrong_settings_are_refused():
    """Missing required arguments and an invalid catch-up mode exit with `SystemExit`."""
    with pytest.raises(SystemExit): DeploymentAPI.parse("--strategy Test --ticker EURUSD --timeframe Minute --parameters P.yml")
    with pytest.raises(SystemExit): DeploymentAPI.parse(ARGUMENTS + " --catch-up Sometimes")

def test_a_deployment_loads_from_its_task_row():
    """A deployment loads from its task row by UID, and an unknown UID raises `LookupError`."""
    rows = {"Trading.Drill": {"UID": "Trading.Drill", "Name": "Drill", "Arguments": ARGUMENTS}}
    db = SimpleNamespace(first=lambda **kwargs: rows.get(kwargs["parameters"]["uid"]))
    task, settings = DeploymentAPI.load(db, "Trading.Drill")
    assert task["Name"] == "Drill" and settings.max_volume == 2.0
    with pytest.raises(LookupError): DeploymentAPI.load(db, "Trading.Missing")