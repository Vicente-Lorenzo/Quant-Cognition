"""Entry point and launcher of the Scheduler daemon, run at logon.

It needs only the standard library, since it runs before the Quant environment is known to work. Started from the Quant environment, it relaunches itself from the conda base, so the environment can be replaced. From the base, it applies a validated successor environment (`Quant.next`) when nothing else runs from the environment, then starts the daemon (`--daemon`) from the environment unless one already runs.
"""
import os
import sys
import json
import math
import time
import shutil
import subprocess
import importlib.metadata as metadata
from pathlib import Path
from typing import Callable
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent

def find_base() -> Path:
    """Returns the conda root: the nearest folder above the interpreter that holds `condabin`."""
    interpreter = Path(sys.executable).resolve()
    return next((folder for folder in (interpreter.parent, *interpreter.parents) if (folder / "condabin").is_dir()), interpreter.parent)

def find_environment(base: Path) -> Path:
    """Returns the folder of the Quant environment."""
    return base / "envs" / "Quant"

def sibling(environment: Path, suffix: str) -> Path:
    """Returns a folder beside an environment, named by a suffix.

    Args:
        environment: The environment folder.
        suffix: The suffix, such as `next` or `previous`.
    """
    return environment.with_name(f"{environment.name}.{suffix}")

def stamp() -> str:
    """Returns the current UTC time as `YYYY-MM-DD HH:MM:SS`."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def local() -> Path:
    """Returns the platform's per-user application data folder, as `Library.Utility.Path.inspect_local` does, which the launcher cannot import before the environment is ready."""
    if os.name == "nt": return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if sys.platform == "darwin": return Path.home() / "Library" / "Application Support"
    return Path.home() / ".local" / "share"

def journal(message: str) -> None:
    """Appends a line to the launcher's own log.

    The framework's logger is not importable before the environment is ready.

    Args:
        message: The line to write, after a UTC stamp.
    """
    path = local() / ROOT.name / "Temp" / "Logs" / "Launcher.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle: handle.write(f"{stamp()} - {message}\n")

def windowless() -> dict:
    """Returns the `subprocess` arguments that keep a console window from opening on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}

def detach(command: list) -> subprocess.Popen:
    """Starts a process that outlives the launcher.

    On Windows it breaks away from the launcher's job when the job allows it, so the daemon is not killed with the logon task.

    Args:
        command: The command and its arguments.

    Returns:
        The started process.
    """
    if os.name != "nt": return subprocess.Popen(command, cwd=str(ROOT))
    try: return subprocess.Popen(command, cwd=str(ROOT), creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    except OSError: return subprocess.Popen(command, cwd=str(ROOT), creationflags=subprocess.CREATE_NO_WINDOW)

def execute(command: list, **kwargs) -> subprocess.CompletedProcess:
    """Runs a command and captures its output.

    Args:
        command: The command and its arguments.
        **kwargs: Forwarded to `subprocess.run`.

    Returns:
        The completed process.

    Raises:
        RuntimeError: When the command fails; the message holds the last error lines of its output.
    """
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", **windowless(), **kwargs)
    if result.returncode:
        lines = [line.strip() for line in f"{result.stdout or ''}\n{result.stderr or ''}".splitlines() if line.strip()]
        errors = [line for line in lines if any(word in line.lower() for word in ("error", "critical", "failed"))]
        raise RuntimeError(" · ".join((errors or lines)[-3:]) or f"Exit {result.returncode}")
    return result

def manage(base: Path, arguments: list) -> subprocess.CompletedProcess:
    """Runs mamba or conda from the conda root.

    Args:
        base: The conda root.
        arguments: The manager's arguments.

    Returns:
        The completed process.

    Raises:
        FileNotFoundError: When neither executable exists.
        RuntimeError: When the manager fails.
    """
    manager = next((path for path in (base / "Library" / "bin" / "mamba.exe", base / "Scripts" / "conda.exe") if path.is_file()), None)
    if manager is None: raise FileNotFoundError("Mamba or Conda executable not found")
    return execute([str(manager), *arguments], env={**os.environ, "CONDA_PREFIX": str(base), "MAMBA_ROOT_PREFIX": str(base)})

def processes() -> list:
    """Lists the running processes through PowerShell.

    Returns:
        One dict per process with `ProcessId`, `Name`, `ExecutablePath` and `CommandLine`.
    """
    command = "Get-CimInstance Win32_Process | Select-Object ProcessId, Name, ExecutablePath, CommandLine | ConvertTo-Json -Compress"
    rows = json.loads(execute(["powershell", "-NoProfile", "-NonInteractive", "-Command", command]).stdout or "[]")
    return rows if isinstance(rows, list) else [rows]

def occupants(environment: Path) -> list:
    """Lists the processes that run from an environment.

    Args:
        environment: The environment folder.

    Returns:
        A `name pid` label per process.
    """
    return [f"{row['Name']} {row['ProcessId']}" for row in processes() if row.get("ExecutablePath") and Path(row["ExecutablePath"]).is_relative_to(environment)]

def daemons(environment: Path) -> list:
    """Lists the Scheduler daemons that run from an environment.

    Args:
        environment: The environment folder.

    Returns:
        A `name pid` label per daemon.
    """
    return [f"{row['Name']} {row['ProcessId']}" for row in processes() if row.get("ExecutablePath") and Path(row["ExecutablePath"]).is_relative_to(environment) and "Scheduler.py" in (row.get("CommandLine") or "") and "--daemon" in (row.get("CommandLine") or "")]

def settle(probe: Callable, patience: float) -> list:
    """Waits for the processes a probe finds to end, for at most the patience in seconds, and returns the ones still running."""
    deadline = time.monotonic() + patience
    # Asked again after each wait: a process that ended may have left another behind
    while (busy := probe()) and (left := deadline - time.monotonic()) > 0:
        execute(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"Wait-Process -Id {','.join(entry.rsplit(' ', 1)[1] for entry in busy)} -Timeout {math.ceil(left)} -ErrorAction SilentlyContinue; exit 0"])
    return busy

def remove(path: Path) -> bool:
    """Deletes a folder, clearing read-only attributes on the way.

    Args:
        path: The folder.

    Returns:
        True when the folder is gone.
    """
    def _writable_(function, target, error):
        """Makes an entry that refused deletion writable and deletes it again."""
        os.chmod(target, 0o700)
        function(target)
    if path.exists(): shutil.rmtree(path, onerror=_writable_)
    return not path.exists()

def locked(base: Path, successor: Path) -> Path:
    """Writes the explicit package list of the successor.

    Pip packages are left out, as they are reinstalled by `pinned`.

    Args:
        base: The conda root.
        successor: The successor environment folder.

    Returns:
        The path of the specification file.
    """
    rows = json.loads(manage(base, ["list", "--prefix", str(successor), "--json"]).stdout)
    path = successor / "Upgrade.txt"
    path.write_text("@EXPLICIT\n" + "".join(f"{row['url']}#{row['md5']}\n" for row in rows if row["channel"] != "pypi"), encoding="utf-8")
    return path

def pinned(successor: Path) -> list:
    """Lists the packages the successor got from pip as `name==version`.

    Args:
        successor: The successor environment folder.
    """
    return sorted(f"{dist.metadata['Name']}=={dist.version}" for dist in metadata.distributions(path=[str(successor / "Lib" / "site-packages")]) if dist.metadata.get("Name") and (dist.read_text("INSTALLER") or "").strip() == "pip")

def restore(environment: Path, previous: Path) -> None:
    """Puts the previous environment back; a current one that cannot be deleted is renamed aside.

    Args:
        environment: The Quant environment folder.
        previous: The folder holding the environment that was swapped out.
    """
    if environment.exists() and not remove(environment): os.rename(environment, sibling(environment, f"failed {stamp().replace(':', '-')}"))
    os.rename(previous, environment)

def swap(base: Path, environment: Path, successor: Path) -> None:
    """Replaces the environment with the successor.

    The current environment is renamed `previous`, then rebuilt from the successor's exact package list plus its pip pins, and smoke-tested by importing the framework's main packages; on any failure the previous one is restored.

    Args:
        base: The conda root.
        environment: The Quant environment folder.
        successor: The validated successor folder.

    Raises:
        RuntimeError: When the new environment failed and the previous one was restored.
    """
    specification, pins = locked(base, successor), pinned(successor)
    previous, retired = sibling(environment, "previous"), sibling(environment, f"retired {stamp().replace(':', '-')}")
    if previous.exists(): os.rename(previous, retired)
    try:
        # The old environment is kept whole as `previous` until the new one passes its smoke test
        os.rename(environment, previous)
        try:
            manage(base, ["create", "--prefix", str(environment), "--file", str(specification), "--yes"])
            if pins: execute([str(environment / "python.exe"), "-m", "pip", "install", "--no-deps", "--quiet", *pins])
            execute([str(environment / "python.exe"), "-c", "import Library.Scheduler.Tray, Library.Spotware, Library.System.Main, Library.Web.App"], cwd=ROOT)
        except Exception as error:
            restore(environment, previous)
            raise RuntimeError(f"Previous environment restored · {error}") from error
    except Exception:
        if retired.exists() and not previous.exists(): os.rename(retired, previous)
        raise
    remove(retired)

def read(marker: Path) -> dict:
    """Reads the upgrade record.

    Args:
        marker: The record's path.

    Returns:
        Its fields, or an empty dict when it is missing or unreadable.
    """
    try: return json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}

def write(marker: Path, state: dict) -> None:
    """Writes the upgrade record.

    Args:
        marker: The record's path.
        state: The fields to store.
    """
    marker.write_text(json.dumps(state, indent=4), encoding="utf-8")

def upgrade(base: Path, environment: Path, patience: float = 60.0) -> str:
    """Applies the validated successor environment, if any.

    Args:
        base: The conda root.
        environment: The Quant environment folder.
        patience: Seconds to wait for the processes running from the environment to end.

    Returns:
        `Current` when nothing is validated, `Deferred` when processes still run, `Applied`, or `Restored` when the swap failed and the previous environment came back.
    """
    marker = sibling(environment, "next") / "Upgrade.json"
    state = read(marker)
    if state.get("State") != "Validated": return "Current"
    busy = settle(lambda: occupants(environment), patience)
    if busy:
        journal(f"Environment Upgrade: Deferred · {len(busy)} Processes run from the environment · {' · '.join(busy)}")
        return "Deferred"
    clock = time.monotonic()
    try:
        swap(base, environment, marker.parent)
        write(marker, {**state, "State": "Applied", "Applied": stamp(), "Reported": False})
        journal(f"Environment Upgrade: Applied · {len(state.get('Moved', []))} Moved · {time.monotonic() - clock:.0f}s")
        return "Applied"
    except Exception as error:
        write(marker, {**state, "State": "Restored", "Reason": str(error), "Applied": stamp(), "Reported": False})
        journal(f"Environment Upgrade: Failed · {error}")
        return "Restored"

def daemon() -> int:
    """Runs the Scheduler under the tray icon.

    Returns:
        The exit code of the tray.
    """
    sys.path.insert(0, str(ROOT))
    from Library.Logging import LoggingAPI
    from Library.Scheduler.Tray import TrayAPI
    from Library.Platform.Database import DATABASE
    from Library.Scheduler.Scheduler import SchedulerAPI
    if sys.stdout is None or sys.stderr is None: TrayAPI.redirect(TrayAPI._LOG_)
    return TrayAPI.main(LoggingAPI(), lambda: SchedulerAPI(database=DATABASE).start(), database=DATABASE, script=Path(__file__).resolve())

def launch() -> int:
    """Applies a pending upgrade, then starts the daemon unless one already runs.

    Returns:
        The exit code, 0 on success.
    """
    base = find_base()
    # Running from the Quant environment would lock the folder to replace: relaunch from the base interpreter
    if Path(sys.prefix).resolve() != base.resolve():
        detach([str(base / Path(sys.executable).name), str(Path(__file__).resolve())])
        return 0
    environment = find_environment(base)
    try: outcome = upgrade(base, environment)
    except Exception as error:
        outcome = "Failed"
        journal(f"Environment Upgrade: Failed · {error}")
    try: running = settle(lambda: daemons(environment), 30.0)
    except Exception: running = []
    if running:
        journal(f"Scheduler Launch: Skipped · Already Running · {' · '.join(running)}")
        return 0
    detach([str(environment / "pythonw.exe"), str(Path(__file__).resolve()), "--daemon"])
    journal(f"Scheduler Launch: Started · Environment {outcome}")
    return 0

def main() -> int:
    """Runs the daemon with `--daemon`, otherwise the launcher.

    Returns:
        The exit code.
    """
    return daemon() if "--daemon" in sys.argv else launch()

if __name__ == "__main__":
    raise SystemExit(main())