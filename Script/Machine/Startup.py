"""
Machine.Startup: reports what was added to the programs that start with the machine, and removes nothing.

`StartupAPI` lists the startup entries (on Windows the `Run` and `RunOnce` registry keys, the Startup folders and the
enabled scheduled tasks with a logon or boot trigger; elsewhere the XDG autostart files), compares them with the list
kept from the last run, and sends `Operations` one notification naming each entry that appeared since. The first run
only records the list.
"""
import os
import re
import sys
import json
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI, Severity
from Library.Utility.IO import read_json, write_json
from Library.Utility.Path import inspect_persistent
from Library.Utility.Runtime import is_windows, windowless
from Library.Utility.Typing import MISSING, Missing
from Script.Task import attempt

class StartupAPI:
    """The machine's startup entries, compared night by night."""

    def __init__(self, *, database: str = "Quant", record: Path | Missing = MISSING) -> None:
        """
        Prepares the check.

        Args:
            database: The database whose notifications carry the report.
            record: The file keeping the last list; by default `Machine/Startup.json` in the persistent tier.
        """
        self._database_ = database
        self._record_ = record if record is not MISSING else inspect_persistent("Machine", "Startup.json")

    @staticmethod
    def _stable_(name: str) -> str:
        """Drops the version numbers updaters put in their task names, so an update is not a new entry."""
        return re.sub(r"\d+(?:\.\d+){2,}", "#", name)

    @staticmethod
    def _registry_() -> list[str]:
        """Lists the values of the `Run` and `RunOnce` keys, the user's and the machine's (both registry views)."""
        import winreg
        found = []
        keys = (("HKCU", winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion"),
                ("HKLM", winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion"),
                ("HKLM", winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion"))
        for hive, root, base in keys:
            for leaf in ("Run", "RunOnce"):
                try: key = winreg.OpenKey(root, f"{base}\\{leaf}")
                except OSError: continue
                with key:
                    index = 0
                    while True:
                        try: name, value, _ = winreg.EnumValue(key, index)
                        except OSError: break
                        found.append(f"Registry · {hive}\\{leaf} · {name} · {value}")
                        index += 1
        return found

    @staticmethod
    def _folders_() -> list[str]:
        """Lists the shortcuts in the user's and the machine's Startup folders, found through their standard variables."""
        roots = [Path(os.environ[name]) for name in ("APPDATA", "PROGRAMDATA") if os.environ.get(name)]
        folders = [root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" for root in roots]
        return [f"Folder · {path}" for folder in folders if folder.is_dir() for path in sorted(folder.iterdir()) if path.name.lower() != "desktop.ini"]

    @staticmethod
    def _tasks_() -> list[str]:
        """Lists the enabled scheduled tasks that a logon or the boot starts."""
        script = ("Get-ScheduledTask | Where-Object { $_.State -ne 'Disabled' -and ($_.Triggers | Where-Object { $_.CimClass.CimClassName -in "
                  "'MSFT_TaskLogonTrigger','MSFT_TaskBootTrigger' }) } | ForEach-Object { $_.TaskPath + $_.TaskName } | ConvertTo-Json")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True, capture_output=True, text=True, encoding="utf-8", **windowless())
        names = json.loads(result.stdout or "[]")
        return [f"Task · {name}" for name in ([names] if isinstance(names, str) else names)]

    @staticmethod
    def _autostart_() -> list[str]:
        """Lists the XDG autostart entries, the user's and the system's."""
        folders = (Path.home() / ".config" / "autostart", Path("/etc/xdg/autostart"))
        return [f"Autostart · {path}" for folder in folders if folder.is_dir() for path in sorted(folder.glob("*.desktop"))]

    def entries(self) -> list[str]:
        """Returns every startup entry of this machine, version numbers dropped, sorted."""
        found = self._registry_() + self._folders_() + self._tasks_() if is_windows() else self._autostart_()
        return sorted({self._stable_(entry) for entry in found})

    def check(self, current: list[str] | Missing = MISSING) -> tuple[list[str], list[str]]:
        """
        Compares the entries with the last list, keeps the new list and reports the additions.

        Args:
            current: The entries now; by default read from the machine.

        Returns:
            The entries added and removed since the last run; both empty on the first run, which only records.
        """
        current = current if current is not MISSING else self.entries()
        previous = read_json(self._record_).get("Entries") if self._record_.is_file() else None
        self._record_.parent.mkdir(parents=True, exist_ok=True)
        write_json(self._record_, {"Entries": current}, safe=False)
        if previous is None: return [], []
        added, removed = sorted(set(current) - set(previous)), sorted(set(previous) - set(current))
        if added: NotificationAPI(database=self._database_).notify("Operations", Severity.Warning, "Startup Check: New Entries · " + " · ".join(added), source="Machine.Startup")
        return added, removed

    def run(self) -> str:
        """Runs the check and returns the task's outcome."""
        added, removed = self.check()
        return f"{len(added)} Added · {len(removed)} Removed · Nothing Removed From The Machine"

def main(database: str = "Quant") -> int:
    """Runs the check and returns the task's exit code."""
    with LoggingAPI() as log: return attempt(log, "Startup", lambda: StartupAPI(database=database).run(), operation="Check")

if __name__ == "__main__":
    raise SystemExit(main())