"""Entry point: creates or updates the conda environments declared by the repository's manifests (`Future.yml`, `Exotics.yml`); the Quant environment has its own upgrade flow in `Upgrade.py`."""
import os
import sys
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Script.Python.Cache import ROOT, clean
from Library.Utility.Runtime import windowless
from Script.Python.Upgrade import run_manager

ENVIRONMENTS = {"Future": ROOT / "Future.yml", "Exotics": ROOT / "Exotics.yml"}

def _base_():
    """Finds the conda installation root.

    Returns:
        The path `conda info --base` prints, or None when conda is not installed or fails.
    """
    conda = os.environ.get("CONDA_EXE", "conda")
    try: result = subprocess.run([conda, "info", "--base"], capture_output=True, text=True, **windowless())
    except FileNotFoundError: return None
    return Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None

def _exists_(base, name):
    """Tells whether an environment is already created.

    Args:
        base: The conda root; None when unknown.
        name: The environment's name.

    Returns:
        True when its history file exists; True when the root is unknown, so the caller updates instead of creating.
    """
    if base is None: return True
    return (base / "envs" / name / "conda-meta" / "history").is_file()

def ensure_environment(base, name, manifest):
    """Creates the environment from its manifest, or updates it and prunes the packages the manifest no longer lists.

    Args:
        base: The conda root, or None.
        name: The environment's name.
        manifest: The environment file; a missing one is skipped with a message.
    """
    if not manifest.is_file():
        print(f"Conda Update: Skipped · {manifest.name} Absent")
        return
    verb = "update" if _exists_(base, name) else "create"
    command = ["env", verb, "--name", name, "--file", str(manifest)]
    if verb == "update": command.append("--prune")
    run_manager(command, check=True)

def main():
    """Cleans the caches, then ensures every declared environment.

    Returns:
        The exit code, 0 on success.
    """
    clean()
    os.environ["CONDA_ALWAYS_YES"] = "true"
    base = _base_()
    for name, manifest in ENVIRONMENTS.items(): ensure_environment(base, name, manifest)
    print(f"Conda Update: Completed · {len(ENVIRONMENTS)} Environments")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())