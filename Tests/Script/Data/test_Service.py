"""Tests for `Script.Data.Service`: the lifecycle phases a service reports, the supervisor's resilience and backoff, and the single rotation of a refused token."""
from pathlib import Path
from types import SimpleNamespace

from Script.Data.Service import DataServiceAPI, SupervisorAPI
from Library.Utility.Progress import Phase, ProgressAPI

class FlakyAPI(SupervisorAPI):
    """A supervisor whose first round fails and whose second one stops it."""

    def __init__(self) -> None:
        """Builds the supervisor with a short interval and no calls."""
        super().__init__(script=Path("unused.py"), flag="--key", name="Probe", database="Tests", vault="Tests", interval=0.01)
        self.calls = 0

    def _supervise_(self) -> None:
        """Fails the first round, stops the service on the second."""
        self.calls += 1
        if self.calls == 1: raise ConnectionError("Database restarting")
        self.stop()

class ReadyAPI(DataServiceAPI):
    """A service that reports ready twice."""

    def work(self) -> None:
        """Reports ready twice."""
        self.ready("Caught Up")
        self.ready("Again")

class BrokenAPI(DataServiceAPI):
    """A service whose work fails."""

    def work(self) -> None:
        """Fails at once.

        Raises:
            LookupError: Always.
        """
        raise LookupError("Nothing to serve")

def phases(output: str) -> list:
    """Extracts the progress lines of an output.

    Args:
        output: The captured stdout.

    Returns:
        The JSON payload of each progress line.
    """
    return [line.split(ProgressAPI.SENTINEL, 1)[1] for line in output.splitlines() if ProgressAPI.SENTINEL in line]

def test_a_supervisor_survives_a_failed_round_and_supervises_again():
    """A failing supervision round is logged and the next one runs."""
    service = FlakyAPI()
    service.work()
    assert service.calls == 2

def test_a_service_reports_running_once_and_terminating_on_exit(capfd):
    """A service reports `Running` once however often it is ready, then `Terminating`."""
    assert ReadyAPI(database="Tests", vault="Tests").serve() == 0
    reported = phases(capfd.readouterr().out)
    assert reported == [f'{{"phase":"{Phase.Running.name}"}}', f'{{"phase":"{Phase.Terminating.name}"}}']

def test_a_failing_service_exits_one_and_still_reports_terminating(capfd):
    """A failing service exits with 1 and still reports `Terminating`, never `Running`."""
    assert BrokenAPI(database="Tests", vault="Tests").serve() == 1
    assert phases(capfd.readouterr().out) == [f'{{"phase":"{Phase.Terminating.name}"}}']

class IdleAPI(SupervisorAPI):
    """A supervisor with nothing to track."""

    def __init__(self) -> None:
        """Builds the supervisor with a short interval."""
        super().__init__(script=Path("unused.py"), flag="--key", name="Idle", database="Tests", vault="Tests", interval=0.01)

    def tracked(self) -> dict:
        """Tracks nothing."""
        return {}

def test_a_supervisor_with_nothing_to_track_is_running_at_once(capfd):
    """With nothing to track the supervisor is ready after its first pass."""
    service = IdleAPI()
    service._supervise_()
    assert service._ready_ and phases(capfd.readouterr().out) == [f'{{"phase":"{Phase.Running.name}"}}']

def test_a_refused_token_is_rotated_once_however_many_workers_ask(monkeypatch):
    """Two services that ask to renew the same refused token cause one rotation; the second finds the new token stored."""
    service = ReadyAPI(database="Tests", vault="Tests")
    stored, rotations = ["old"], []
    monkeypatch.setattr(service._vault_, "administrator", lambda: "admin")
    monkeypatch.setattr(service._vault_, "credentials", lambda service=None, by=None: [{"UID": "probe-renew", "Name": "cTrader ID"}])
    monkeypatch.setattr(service._vault_, "rotate", lambda uid: rotations.append(uid) or stored.append("new"))
    monkeypatch.setattr(service, "_values_", lambda: {"AccessToken": stored[-1]})
    assert service._renew_("old") == "new" and rotations == ["probe-renew"]
    other = ReadyAPI(database="Tests", vault="Tests")
    for name, value in (("administrator", service._vault_.administrator), ("credentials", service._vault_.credentials), ("rotate", service._vault_.rotate)): monkeypatch.setattr(other._vault_, name, value)
    monkeypatch.setattr(other, "_values_", lambda: {"AccessToken": stored[-1]})
    assert other._renew_("old") == "new" and rotations == ["probe-renew"]

def test_only_crashes_in_a_row_lengthen_a_workers_wait(monkeypatch):
    """A worker that keeps crashing waits longer each time; one that ran longer than the longest wait starts counting again."""
    class CrashingAPI(IdleAPI):
        """A supervisor whose single worker exits at once."""

        def tracked(self) -> dict:
            """Tracks one worker."""
            return {1: "One"}

        def _spawn_(self, key: int, label: str) -> None:
            """Registers a worker that has already exited with an error, stamped with the test clock."""
            self._workers_[key] = SimpleNamespace(poll=lambda: 1, returncode=1)
            self._spawned_[key] = clock[0]

    clock, service = [0.0], CrashingAPI()
    monkeypatch.setattr("Script.Data.Service.time.monotonic", lambda: clock[0])
    service._supervise_()
    for expected in (1, 2, 3):
        clock[0] += 1.0
        service._supervise_()
        assert service._crashes_[1][0] == expected and not service._workers_
        clock[0] += 60.0 * expected
        service._supervise_()
        assert service._workers_
    clock[0] += 1_000.0
    service._supervise_()
    assert service._crashes_[1][0] == 1