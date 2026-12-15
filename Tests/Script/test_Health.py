"""Tests the health check: each check reports only a real problem, and problems go out as one notification."""
import os
import time
from types import SimpleNamespace

from Library.Notification import NotificationAPI
from Script.Machine import Health
from Script.Machine.Health import HealthAPI

class _ServicesAPI_:
    """A database stand-in holding two enabled services and their latest runs."""

    def records(self, **select):
        """Returns the enabled services."""
        return [{"UID": "Data.Market", "Name": "Market Service"}, {"UID": "App.Server", "Name": "Application Server"}]

    def first(self, **select):
        """Returns each service's latest run: the market service runs, the server failed."""
        return {"Status": "Running"} if select["parameters"]["tid"] == "Data.Market" else {"Status": "Failure"}

def test_a_disk_is_reported_once_and_only_below_its_free_share(monkeypatch, tmp_path):
    """Two folders on one disk give one line; a disk with room gives none."""
    monkeypatch.setattr(Health.shutil, "disk_usage", lambda path: SimpleNamespace(total=100, free=5))
    assert len(HealthAPI(disk=0.10).disks([tmp_path, tmp_path / "Other"])) == 1
    monkeypatch.setattr(Health.shutil, "disk_usage", lambda path: SimpleNamespace(total=100, free=50))
    assert HealthAPI(disk=0.10).disks([tmp_path]) == []

def test_memory_is_reported_below_its_available_share(monkeypatch):
    """Low available memory is one line; enough is none."""
    monkeypatch.setattr(Health.psutil, "virtual_memory", lambda: SimpleNamespace(total=100, available=5))
    assert len(HealthAPI(memory=0.10).ram()) == 1
    monkeypatch.setattr(Health.psutil, "virtual_memory", lambda: SimpleNamespace(total=100, available=50))
    assert HealthAPI(memory=0.10).ram() == []

def test_only_a_service_that_is_not_running_is_reported():
    """The running service passes; the failed one is named with its status."""
    assert HealthAPI().services(_ServicesAPI_()) == ["Service Application Server · Failure"]

def test_a_missing_or_stale_backup_is_reported(tmp_path):
    """No copy and an old copy are problems; a fresh copy is not; other databases' copies do not count."""
    check = HealthAPI(database="Main", backups=tmp_path, age=36)
    (tmp_path / "Other 2026-12-14 040000.backup").write_bytes(b"x")
    assert check.backup() == [f"Backup · None in {tmp_path}"]
    copy = tmp_path / "Main 2026-12-01 040000.backup"
    copy.write_bytes(b"x")
    os.utime(copy, (time.time() - 48 * 3600,) * 2)
    assert check.backup() == ["Backup · Newest Main 2026-12-01 040000.backup is 48h Old"]
    os.utime(copy, None)
    assert check.backup() == []

def test_problems_go_out_as_one_notification_and_a_clean_check_sends_none(monkeypatch):
    """Every problem is named in one message to Operations; with none, nothing is sent."""
    sent = []
    monkeypatch.setattr(NotificationAPI, "notify", lambda self, audience, severity, text, source=None: sent.append((audience, text)))
    monkeypatch.setattr(HealthAPI, "check", lambda self: ["Disk C:\\\\ · Low", "Memory · Low"])
    assert HealthAPI().run().startswith("2 Problems") and sent == [("Operations", "Health Check: Problems · Disk C:\\\\ · Low · Memory · Low")]
    monkeypatch.setattr(HealthAPI, "check", lambda self: [])
    assert HealthAPI().run() == "0 Problems" and len(sent) == 1