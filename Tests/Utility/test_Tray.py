"""Tests for `TrayAPI.main`: which logger the tray uses, the headless fallback, and the arguments forwarded to a subclass.

No icon is ever shown: `pystray.Icon` is replaced, and `run` only records the tray that would have started.
"""
from types import SimpleNamespace

import pytest

# Pillow and pystray are optional extras: without either the module skips instead of failing
pytest.importorskip("PIL")
pytest.importorskip("pystray")

from Library.Utility.Tray import TrayAPI

class _SinkAPI:
    """A log sink stand-in that records the levels it is set to."""

    def __init__(self) -> None:
        """Starts with no level recorded."""
        self.levels = []

    def set_level(self, level) -> None:
        """Records the level."""
        self.levels.append(level)

class _LogAPI:
    """A logger stand-in with the two sinks `main` configures and the error channel it reports on."""

    def __init__(self) -> None:
        """Creates the console and file sinks, with no error recorded."""
        self.console = _SinkAPI()
        self.file = _SinkAPI()
        self.errors = []

    def error(self, content) -> None:
        """Records an error message, rendering the lazy message it is given."""
        self.errors.append(content())

class _OwnedTrayAPI(TrayAPI):
    """A tray that binds its own logger instead of taking the caller's."""

    OWN = _LogAPI()

    def __init__(self) -> None:
        """Binds the class's own logger."""
        super().__init__(self.OWN)

class _ConfiguredTrayAPI(TrayAPI):
    """A tray whose constructor requires an argument of its own."""

    def __init__(self, database: str) -> None:
        """
        Args:
            database: Any value; the test checks that it arrives.
        """
        super().__init__()
        self.database = database

@pytest.fixture
def ran(monkeypatch):
    """Replaces the system tray icon and `run`, and returns the list of trays `main` would have run."""
    import pystray
    trays = []
    monkeypatch.setattr(pystray, "Icon", lambda *args, **kwargs: SimpleNamespace(run=lambda: None, stop=lambda: None, update_menu=lambda: None))
    monkeypatch.setattr(TrayAPI, "run", lambda self: trays.append(self))
    return trays

def test_main_builds_the_base_tray_and_binds_the_callers_log(ran):
    """The tray uses the caller's logger, whose console and file levels `main` has set, and the headless fallback stays unused."""
    log = _LogAPI()
    TrayAPI.main(log, lambda: pytest.fail("Headless"))
    assert ran[0]._log_ is log
    assert log.console.levels and log.file.levels

def test_main_keeps_the_log_a_subclass_bound_itself(ran):
    """A logger the subclass bound in its constructor is not replaced by the caller's."""
    _OwnedTrayAPI.main(_LogAPI(), lambda: pytest.fail("Headless"))
    assert ran[0]._log_ is _OwnedTrayAPI.OWN

def test_main_runs_headless_when_the_tray_cannot_start(monkeypatch):
    """When the icon cannot be created, `main` calls the headless fallback once and logs the cause."""
    import pystray
    def _unavailable_(*args, **kwargs):
        """Simulates a machine without a display."""
        raise RuntimeError("No Display")
    monkeypatch.setattr(pystray, "Icon", _unavailable_)
    log, headless = _LogAPI(), []
    TrayAPI.main(log, lambda: headless.append(True))
    assert headless == [True]
    assert "No Display" in log.errors[0]

def test_main_forwards_constructor_arguments_to_the_subclass(ran):
    """Extra keyword arguments of `main` reach the subclass's constructor."""
    _ConfiguredTrayAPI.main(_LogAPI(), lambda: pytest.fail("Headless"), database="Tests")
    assert ran[0].database == "Tests"

def test_restart_starts_this_same_program_again_by_default(ran, monkeypatch):
    """Without an override Restart launches the running program anew, with its interpreter and arguments, then closes the tray."""
    import Library.Utility.Tray as tray
    launched = []
    monkeypatch.setattr(tray.subprocess, "Popen", lambda command, **kwargs: launched.append(command))
    TrayAPI.main(_LogAPI(), lambda: pytest.fail("Headless"))
    ran[0]._restart_()
    assert launched == [[tray.sys.executable, *tray.sys.orig_argv[1:]]]