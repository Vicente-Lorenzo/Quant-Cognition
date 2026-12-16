"""Tests for the web server's tray: who starts the process that replaces it on Restart."""
from types import SimpleNamespace

import pytest

import Library.Utility.Tray as Base
import Library.Web.Service.Tray as Web

class TestRelaunch:
    """Restart starts one replacement, never two."""

    @pytest.mark.parametrize("parents, launched", [
        ([["python", "-m", "Library.Scheduler.Runner", "App.Server"], ["python", "Scheduler.py"]], 0),
        ([["cmd.exe"], ["explorer.exe"]], 1)
    ])
    def test_the_scheduler_replaces_its_own_service(self, monkeypatch, parents, launched):
        """Under a Scheduler run no process is started, since the Scheduler starts the service again; started by hand, the tray replaces itself."""
        started = []
        chain = [SimpleNamespace(cmdline=lambda line=line: line) for line in parents]
        monkeypatch.setattr(Web.psutil, "Process", lambda: SimpleNamespace(parents=lambda: chain))
        monkeypatch.setattr(Base.subprocess, "Popen", lambda command, **kwargs: started.append(command))
        Web.TrayAPI._relaunch_(Web.TrayAPI.__new__(Web.TrayAPI))
        assert len(started) == launched