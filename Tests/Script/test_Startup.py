"""Tests the startup check: the first run records, later runs report each new entry once, and versions do not count."""
from Library.Notification import NotificationAPI
from Script.Machine.Startup import StartupAPI

def test_the_first_run_records_and_later_runs_report_only_what_changed(tmp_path, monkeypatch):
    """Nothing is reported on the first run; an added entry is notified once, a removed one only counted."""
    sent = []
    monkeypatch.setattr(NotificationAPI, "notify", lambda self, audience, severity, text, source=None: sent.append((audience, severity.name, text)))
    check = StartupAPI(database="Tests", record=tmp_path / "Startup.json")
    assert check.check(["Task · A", "Task · B"]) == ([], []) and sent == []
    assert check.check(["Task · A", "Task · C"]) == (["Task · C"], ["Task · B"])
    assert sent == [("Operations", "Warning", "Startup Check: New Entries · Task · C")]
    assert check.check(["Task · A", "Task · C"]) == ([], []) and len(sent) == 1

def test_an_updater_version_in_a_name_is_not_a_new_entry():
    """Dotted version numbers collapse, so an updater that renames its task on each update stays the same entry."""
    assert StartupAPI._stable_("Updater 159.0.8140.6") == StartupAPI._stable_("Updater 160.0.8200.1") == "Updater #"
    assert StartupAPI._stable_("Task 2") == "Task 2"