"""Entry point: prepares the upgrade of the Quant environment without touching it.

A successor environment (`Quant.next`) is built from `Quant.yml`, compared with the current one and, when packages moved, validated by the whole test suite. The outcome is recorded in `Upgrade.json` beside it; `Script/Scheduler.py` swaps a validated successor in at the next logon, when nothing runs from the environment.
"""
import os
import re
import sys
import json
import subprocess
from pathlib import Path
from typing import Callable, Union

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Utility.Datetime import INSTANT, utc_now
from Library.Utility.IO import read_json, read_yaml, remove, write_json
from Library.Utility.Path import traceback_root
from Library.Utility.Runtime import windowless
from Script.Task import attempt

def find_manifest() -> Path:
    """Returns the path of the environment manifest, `Quant.yml` at the repository root."""
    return traceback_root() / "Quant.yml"

def find_root() -> Path:
    """Returns the conda root.

    That is the folder two levels above an environment's interpreter, or the interpreter's own folder for the base installation.
    """
    interpreter = Path(sys.executable).resolve()
    return interpreter.parents[2] if (interpreter.parents[2] / "condabin").is_dir() else interpreter.parent

def find_environment() -> Path:
    """Returns the folder of the Quant environment."""
    return find_root() / "envs" / "Quant"

def sibling(environment: Path, suffix: str) -> Path:
    """Returns a folder beside an environment, named by a suffix.

    Args:
        environment: The environment folder.
        suffix: The suffix, such as `next` or `previous`.
    """
    return environment.with_name(f"{environment.name}.{suffix}")

def find_managers() -> list:
    """Lists the package manager executables to try, mamba first, then conda; the ones named by the environment variables, then the ones in the conda root, then the bare names on the path.

    Returns:
        The candidates without duplicates.
    """
    root = find_root()
    folders = (root / "Scripts", root / "Library" / "bin")
    found = [os.environ.get("MAMBA_EXE")] + [str(path) for folder in folders if (path := folder / "mamba.exe").is_file()]
    found += [os.environ.get("CONDA_EXE")] + [str(path) for folder in folders if (path := folder / "conda.exe").is_file()]
    found += ["mamba", "conda"]
    return list(dict.fromkeys(name for name in found if name))

def run_manager(arguments: list, accept: Union[Callable, None] = None, **kwargs) -> subprocess.CompletedProcess:
    """Runs the first manager that exists and whose result is accepted.

    Args:
        arguments: The manager's arguments.
        accept: A predicate on the result; None accepts any result.
        **kwargs: Forwarded to `subprocess.run`.

    Returns:
        The accepted result.

    Raises:
        FileNotFoundError: When no manager exists or none produced an accepted result.
    """
    environment = {**os.environ, "MAMBA_ROOT_PREFIX": str(find_root())}
    for manager in find_managers():
        try: result = subprocess.run([manager, *arguments], env=environment, **windowless(), **kwargs)
        except FileNotFoundError: continue
        if accept is None or accept(result): return result
    raise FileNotFoundError("Mamba or Conda executable not found")

def canonical(name: str) -> str:
    """Returns a package name in the canonical form, so that conda and pip spellings of the same package match."""
    return name.lower().replace("_", "-").replace(".", "-")

def tail(result: subprocess.CompletedProcess) -> str:
    """Summarizes a failed process for a log line.

    Returns:
        The last three lines that name an error, or the last three lines when none does, or the exit code when the output is empty.
    """
    lines = [line.strip() for line in f"{result.stdout or ''}\n{result.stderr or ''}".splitlines() if line.strip()]
    errors = [line for line in lines if re.search(r"error|critical|failed", line, re.IGNORECASE)]
    return " · ".join((errors or lines)[-3:]) or f"Exit {result.returncode}"

def execute(command: list, **kwargs) -> subprocess.CompletedProcess:
    """Runs a command and captures its output.

    Args:
        command: The command and its arguments.
        **kwargs: Forwarded to `subprocess.run`.

    Returns:
        The completed process.

    Raises:
        RuntimeError: When the command fails; the message is `tail` of its output.
    """
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", **windowless(), **kwargs)
    if result.returncode: raise RuntimeError(tail(result))
    return result

def manage(arguments: list, **kwargs) -> subprocess.CompletedProcess:
    """Runs the package manager and captures its output.

    Args:
        arguments: The manager's arguments.
        **kwargs: Forwarded to `subprocess.run`.

    Returns:
        The completed process.

    Raises:
        RuntimeError: When the manager fails; the message is `tail` of its output.
    """
    result = run_manager(arguments, capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs)
    if result.returncode: raise RuntimeError(tail(result))
    return result

def listing(prefix: Path) -> list:
    """Lists the packages installed in an environment.

    Args:
        prefix: The environment folder.

    Returns:
        The package records of `list --json`.
    """
    return json.loads(manage(["list", "--prefix", str(prefix), "--json"]).stdout)

def versions(rows: list) -> dict:
    """Maps the canonical name of each listed package to its version."""
    return {canonical(row["name"]): row["version"] for row in rows}

def declared(manifest: Path) -> tuple:
    """Reads the dependencies a manifest declares.

    Args:
        manifest: The environment file.

    Returns:
        The canonical names of the conda packages and the pip requirements, without pip options.
    """
    entries = read_yaml(manifest).get("dependencies", [])
    conda = [canonical(re.split(r"[=<>!~\s]", entry, maxsplit=1)[0]) for entry in entries if isinstance(entry, str)]
    pip = [item for entry in entries if isinstance(entry, dict) for item in entry.get("pip", []) if not str(item).startswith("-")]
    return conda, pip

def stale(prefix: Path, manifest: Path) -> bool:
    """Tells whether an environment lags behind what its manifest allows.

    It does when a declared conda package is missing, when updating every package would link anything, or when upgrading the pip requirements would install anything; the last two are dry runs.

    Args:
        prefix: The environment folder.
        manifest: The environment file.
    """
    conda, pip = declared(manifest)
    if set(conda) - set(versions(listing(prefix))): return True
    if (json.loads(manage(["update", "--prefix", str(prefix), "--all", "--dry-run", "--json"]).stdout).get("actions") or {}).get("LINK"): return True
    return bool(pip) and bool(json.loads(execute([str(prefix / "python.exe"), "-m", "pip", "install", "--upgrade", "--dry-run", "--quiet", "--report", "-", *pip]).stdout)["install"])

def moved(before: dict, after: dict) -> list:
    """Lists the packages whose version differs between two environments.

    Args:
        before: Name to version of the current environment.
        after: Name to version of the successor.

    Returns:
        One `name old → new` line per changed, added or removed package.
    """
    return [f"{name} {before.get(name, '-')} → {after.get(name, '-')}" for name in sorted(set(before) | set(after)) if before.get(name) != after.get(name)]

def summary(output: str) -> str:
    """Extracts the last pytest result line, such as `5 passed`, from its output.

    Returns:
        The line, or `No Summary`.
    """
    found = re.findall(r"^(\d+ (?:passed|failed|errors?)\b.*)$", output, re.MULTILINE)
    return found[-1].strip() if found else "No Summary"

def failures(output: str, limit: int = 5) -> list:
    """Returns the ids of the first failed or erroring tests in a `-rfE` pytest report, so a refused upgrade names them."""
    return re.findall(r"^(?:FAILED|ERROR) (\S+)", output, re.MULTILINE)[:limit]

def discard(prefix: Path) -> None:
    """Removes an environment folder, through the manager first, then from disk.

    Args:
        prefix: The environment folder; one that does not exist is ignored.
    """
    if not prefix.exists(): return
    run_manager(["env", "remove", "--prefix", str(prefix), "--yes"], capture_output=True)
    remove(prefix, safe=False)

def build(successor: Path, manifest: Path) -> None:
    """Creates the successor environment from the manifest.

    Args:
        successor: The folder to create.
        manifest: The environment file.
    """
    manage(["env", "create", "--prefix", str(successor), "--file", str(manifest), "--yes"])

def verify(successor: Path) -> str:
    """Runs the whole test suite with the successor's interpreter.

    Args:
        successor: The environment folder to test.

    Returns:
        The pytest summary line.

    Raises:
        RuntimeError: When any test fails; the message names the first failures.
    """
    result = run_manager(["run", "--prefix", str(successor), "python", "-m", "pytest", "Tests/", "-q", "-rfE", "-p", "no:cacheprovider"], cwd=traceback_root(), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode: raise RuntimeError(" · ".join([f"Tests failed on {successor.name}", summary(result.stdout), *failures(result.stdout)]))
    return summary(result.stdout)

def marker(environment: Path) -> Path:
    """Returns the file that records the upgrade state, inside the successor's folder."""
    return sibling(environment, "next") / "Upgrade.json"

def record(environment: Path, state: dict) -> None:
    """Writes the upgrade state with the build time.

    Args:
        environment: The Quant environment folder.
        state: The state fields, such as `State` and `Moved`.
    """
    write_json(marker(environment), {**state, "Built": utc_now().strftime(INSTANT)}, safe=False)

def report(log, environment: Path) -> None:
    """Logs the outcome of a swap once: a warning for an applied upgrade, an error for a restored one; then marks the record as reported.

    Args:
        log: The logger of the entry point.
        environment: The Quant environment folder.
    """
    state = read_json(marker(environment)) or {}
    if state.get("State") not in ("Applied", "Restored") or state.get("Reported") is not False: return
    if state["State"] == "Applied": log.warning(lambda: f"Environment Upgrade: Applied · {len(state.get('Moved', []))} Moved · {state.get('Applied')}")
    else: log.error(lambda: f"Environment Upgrade: Failed · {state.get('Reason')}")
    write_json(marker(environment), {**state, "Reported": True}, safe=False)

def describe(environment: Path) -> str:
    """Returns a one-line status of the environment, its successor and its previous copy.

    Args:
        environment: The Quant environment folder.
    """
    state, previous = read_json(marker(environment)) or {}, sibling(environment, "previous")
    upcoming = f"{state['State']} ({len(state.get('Moved', []))} Moved)" if state.get("State") else "None"
    return f"Environment State: Current {environment.name} · Next {upcoming} · Previous {'Kept' if previous.exists() else 'None'}"

def update_environment(log) -> str:
    """Prepares the next environment, validating it when packages moved.

    A successor already validated is only checked for staleness; a stale one is discarded and rebuilt. The state line is printed on every exit.

    Args:
        log: The logger of the entry point.

    Returns:
        The outcome: `Current`, `Validated` with the number of moved packages, or the note that a validated one waits for the next logon.

    Raises:
        RuntimeError: When the successor fails its tests; the failure is recorded first.
    """
    environment, manifest = find_environment(), find_manifest()
    successor = sibling(environment, "next")
    report(log, environment)
    # A validated successor waits for the next logon: it is checked for staleness, not rebuilt
    pending = (read_json(marker(environment)) or {}).get("State") == "Validated"
    try:
        if not stale(successor if pending else environment, manifest): return "Validated · Applied at the next logon" if pending else "Current"
        discard(successor)
        build(successor, manifest)
        changes = moved(versions(listing(environment)), versions(listing(successor)))
        if not changes:
            record(environment, {"State": "Current"})
            return "Current"
        # Moved packages are reported before the long test run, so a stuck run still names them
        for change in changes: log.warning(lambda change=change: f"Environment Upgrade: Pending · {change}")
        try: outcome = verify(successor)
        except RuntimeError as error:
            record(environment, {"State": "Failed", "Moved": changes, "Summary": str(error)})
            raise
        record(environment, {"State": "Validated", "Moved": changes, "Summary": outcome})
        log.warning(lambda: f"Environment Upgrade: Validated · {len(changes)} Moved · {outcome} · Applied at the next logon")
        return f"Validated · {len(changes)} Moved"
    finally:
        print(describe(environment), flush=True)

def main():
    """Prepares the upgrade of the Quant environment.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return attempt(log, "Environment", lambda: update_environment(log), detail=find_manifest().name)

if __name__ == "__main__":
    raise SystemExit(main())