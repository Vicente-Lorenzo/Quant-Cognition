"""Tests for `Script.Python.Upgrade`: building and validating the successor environment, the staleness gate, the one-time report of the launcher's outcome and the helpers that read the manager's output."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import Script.Python.Upgrade as Update

class _LogAPI:
    """A logger double that collects the rendered warnings and errors."""

    def __init__(self) -> None:
        """Starts with no messages."""
        self.warnings, self.errors = [], []

    def warning(self, content) -> None:
        """Collects a warning."""
        self.warnings.append(content())

    def error(self, content) -> None:
        """Collects an error."""
        self.errors.append(content())

def _stage_(monkeypatch, tmp_path, *, live: dict, fresh: dict, passes: bool = True, stale: bool = True) -> tuple:
    """Replaces the package manager's operations with doubles that record their calls.

    Args:
        monkeypatch: The pytest patcher.
        tmp_path: The temporary root.
        live: Name to version of the current environment.
        fresh: Name to version of the successor.
        passes: False to make the test run fail.
        stale: What the staleness gate answers.

    Returns:
        The list of recorded calls and the environment folder.
    """
    calls, environment = [], tmp_path / "envs" / "Quant"
    environment.mkdir(parents=True)
    def _build_(successor, manifest):
        """Records the build and creates the successor folder."""
        calls.append(("build", successor.name))
        successor.mkdir(exist_ok=True)
    def _verify_(successor):
        """Records the test run and fails it when asked to."""
        calls.append(("verify", successor.name))
        if not passes: raise RuntimeError("Tests failed on Quant.next · 1 failed")
        return "1833 passed"
    monkeypatch.setattr(Update, "find_environment", lambda: environment)
    monkeypatch.setattr(Update, "stale", lambda prefix, manifest: calls.append(("stale", prefix.name)) or stale)
    monkeypatch.setattr(Update, "discard", lambda prefix: calls.append(("discard", prefix.name)))
    monkeypatch.setattr(Update, "build", _build_)
    monkeypatch.setattr(Update, "listing", lambda prefix: [{"name": name, "version": version} for name, version in (fresh if prefix.name == "Quant.next" else live).items()])
    monkeypatch.setattr(Update, "verify", _verify_)
    return calls, environment

def _state_(environment: Path) -> dict:
    """Returns the upgrade record of an environment's successor."""
    return json.loads((environment.with_name("Quant.next") / "Upgrade.json").read_text(encoding="utf-8"))

def test_nothing_is_built_while_nothing_would_move(monkeypatch, tmp_path):
    """When the gate says current, nothing is built."""
    calls, environment = _stage_(monkeypatch, tmp_path, live={"numpy": "2.5.3"}, fresh={"numpy": "2.6.0"}, stale=False)
    assert Update.update_environment(_LogAPI()) == "Current"
    assert calls == [("stale", "Quant")]

def test_an_upgrade_is_built_beside_the_environment_and_validated_never_applied(monkeypatch, tmp_path):
    """A stale environment gets a rebuilt successor beside it, validated by the tests, recorded as validated with what moved and never applied."""
    (calls, environment), log = _stage_(monkeypatch, tmp_path, live={"numpy": "2.5.3"}, fresh={"numpy": "2.6.0", "polars": "1.45.0"}), _LogAPI()
    assert Update.update_environment(log) == "Validated · 2 Moved"
    assert calls == [("stale", "Quant"), ("discard", "Quant.next"), ("build", "Quant.next"), ("verify", "Quant.next")]
    state = _state_(environment)
    assert state["State"] == "Validated" and state["Moved"] == ["numpy 2.5.3 → 2.6.0", "polars - → 1.45.0"] and state["Summary"] == "1833 passed"
    assert log.warnings[-1] == "Environment Upgrade: Validated · 2 Moved · 1833 passed · Applied at the next logon"
    assert sorted(path.name for path in environment.parent.iterdir()) == ["Quant", "Quant.next"]

def test_a_failing_build_is_kept_for_inspection_and_never_marked_valid(monkeypatch, tmp_path):
    """A successor that fails its tests raises, is recorded as failed and is kept."""
    calls, environment = _stage_(monkeypatch, tmp_path, live={"numpy": "2.5.3"}, fresh={"numpy": "2.6.0"}, passes=False)
    with pytest.raises(RuntimeError, match="Tests failed on Quant.next"): Update.update_environment(_LogAPI())
    assert _state_(environment)["State"] == "Failed" and environment.with_name("Quant.next").is_dir()

def test_a_successor_equal_to_the_environment_is_current(monkeypatch, tmp_path):
    """A rebuilt successor that moves nothing is recorded as current and not tested."""
    calls, environment = _stage_(monkeypatch, tmp_path, live={"numpy": "2.6.0"}, fresh={"numpy": "2.6.0"})
    assert Update.update_environment(_LogAPI()) == "Current"
    assert _state_(environment)["State"] == "Current" and ("verify", "Quant.next") not in calls

def test_a_validated_successor_is_what_the_next_check_compares_against(monkeypatch, tmp_path):
    """With a validated successor the gate compares that one and nothing is rebuilt."""
    calls, environment = _stage_(monkeypatch, tmp_path, live={"numpy": "2.5.3"}, fresh={"numpy": "2.6.0"}, stale=False)
    successor = environment.with_name("Quant.next")
    successor.mkdir()
    (successor / "Upgrade.json").write_text(json.dumps({"State": "Validated", "Moved": ["numpy 2.5.3 → 2.6.0"]}), encoding="utf-8")
    assert Update.update_environment(_LogAPI()) == "Validated · Applied at the next logon"
    assert calls == [("stale", "Quant.next")]

def test_the_launchers_outcome_is_reported_once(monkeypatch, tmp_path):
    """A restored outcome is logged as an error once, not on the next check."""
    calls, environment = _stage_(monkeypatch, tmp_path, live={}, fresh={}, stale=False)
    successor = environment.with_name("Quant.next")
    successor.mkdir()
    (successor / "Upgrade.json").write_text(json.dumps({"State": "Restored", "Reason": "Previous environment restored · No module named numpy", "Reported": False}), encoding="utf-8")
    log = _LogAPI()
    Update.update_environment(log)
    Update.update_environment(log)
    assert log.errors == ["Environment Upgrade: Failed · Previous environment restored · No module named numpy"]

def test_the_state_line_names_current_next_and_previous(tmp_path):
    """The state line names the current environment, the successor's state and whether a previous copy is kept."""
    environment = tmp_path / "envs" / "Quant"
    environment.mkdir(parents=True)
    assert Update.describe(environment) == "Environment State: Current Quant · Next None · Previous None"
    environment.with_name("Quant.previous").mkdir()
    environment.with_name("Quant.next").mkdir()
    (environment.with_name("Quant.next") / "Upgrade.json").write_text(json.dumps({"State": "Validated", "Moved": ["a 1 → 2"]}), encoding="utf-8")
    assert Update.describe(environment) == "Environment State: Current Quant · Next Validated (1 Moved) · Previous Kept"

def test_the_manifest_declares_conda_names_without_versions_and_pip_without_options(tmp_path):
    """The declared conda names carry no version constraints and the pip list carries no options."""
    manifest = tmp_path / "Quant.yml"
    manifest.write_text("name: Quant\ndependencies:\n    - python=3.12\n    - typing-extensions\n    - numpy >=2\n    - pip:\n        - --extra-index-url https://example.org\n        - torch\n", encoding="utf-8")
    assert Update.declared(manifest) == (["python", "typing-extensions", "numpy"], ["torch"])

def _gate_(monkeypatch, *, live: list, link: list, pip: list) -> list:
    """Replaces the manifest, the listing, the conda dry run and the pip dry run with doubles that record which of the last two are asked.

    Args:
        monkeypatch: The pytest patcher.
        live: The names of the installed packages.
        link: What the conda dry run would link.
        pip: What the pip dry run would install.

    Returns:
        The list that collects `conda` and `pip` as they are asked.
    """
    calls = []
    monkeypatch.setattr(Update, "declared", lambda manifest: (["python", "numpy"], ["torch"]))
    monkeypatch.setattr(Update, "listing", lambda prefix: [{"name": name, "version": "1"} for name in live])
    monkeypatch.setattr(Update, "manage", lambda arguments: calls.append("conda") or SimpleNamespace(stdout=json.dumps({"actions": {"LINK": link}})))
    monkeypatch.setattr(Update, "execute", lambda command: calls.append("pip") or SimpleNamespace(stdout=json.dumps({"install": pip})))
    return calls

def test_the_gate_asks_the_cheapest_question_first(monkeypatch):
    """A missing package answers without any dry run; a conda change answers before the pip dry run; with nothing to change both are asked."""
    calls = _gate_(monkeypatch, live=["python"], link=[], pip=[])
    assert Update.stale(Path("Quant"), Path("Quant.yml")) and calls == []
    calls = _gate_(monkeypatch, live=["python", "numpy"], link=[{"name": "numpy"}], pip=[])
    assert Update.stale(Path("Quant"), Path("Quant.yml")) and calls == ["conda"]
    calls = _gate_(monkeypatch, live=["python", "numpy"], link=[], pip=[{"metadata": {"name": "torch"}}])
    assert Update.stale(Path("Quant"), Path("Quant.yml")) and calls == ["conda", "pip"]
    calls = _gate_(monkeypatch, live=["python", "numpy"], link=[], pip=[])
    assert not Update.stale(Path("Quant"), Path("Quant.yml")) and calls == ["conda", "pip"]

def test_the_summary_is_the_pytest_line_not_the_last_log_line():
    """The summary is the pytest result line, whatever follows it, and `No Summary` for empty output."""
    output = "....\n3 failed, 1813 passed, 2 warnings in 130.65s (0:02:10)\n2026-09-26 - Info - Disconnect Operation: Disconnected\n"
    assert Update.summary(output) == "3 failed, 1813 passed, 2 warnings in 130.65s (0:02:10)"
    assert Update.summary("") == "No Summary"

def test_a_refused_upgrade_names_the_failing_tests():
    """The short report's FAILED and ERROR lines give the test ids, the first five only."""
    output = "F.E\n=== short test summary info ===\nFAILED Tests/A/test_a.py::test_one - AssertionError: x\nERROR Tests/B/test_b.py::test_two - RuntimeError\n1 failed, 1 passed, 1 error in 2.00s\n"
    assert Update.failures(output) == ["Tests/A/test_a.py::test_one", "Tests/B/test_b.py::test_two"]
    assert Update.failures("\n".join(f"FAILED Tests/test_{index}.py::test" for index in range(8))) == [f"Tests/test_{index}.py::test" for index in range(5)]
    assert Update.failures("") == []

def test_a_failure_is_named_by_its_error_lines_not_the_managers_boilerplate():
    """A failed manager is summarized by its error line, and by the exit code when it printed nothing."""
    result = SimpleNamespace(returncode=1, stdout="Linking x\n", stderr="critical libmamba Package nothing-0.0.0 not found\nIf you continue to meet this problem\nplease report it\n")
    assert Update.tail(result) == "critical libmamba Package nothing-0.0.0 not found"
    assert Update.tail(SimpleNamespace(returncode=2, stdout="", stderr="")) == "Exit 2"

def test_moved_names_every_package_that_changed_appeared_or_left():
    """The moved list names each package whose version changed, appeared or left."""
    assert Update.moved({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "3", "d": "4"}) == ["b 2 → 3", "c 3 → -", "d - → 4"]