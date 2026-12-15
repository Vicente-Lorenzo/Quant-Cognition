"""Entry point: upgrades pip and the packages of the system interpreter from `Requirements.txt`."""
import sys
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Script.Python.Cache import ROOT, clean
from Library.Utility.Runtime import windowless

REQUIREMENTS = ROOT / "Requirements.txt"

def main():
    """Cleans the caches, upgrades pip, then the requirements.

    Returns:
        The exit code, 0 on success; a failing install raises.
    """
    clean()
    subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "pip"], check=True, **windowless())
    if not REQUIREMENTS.is_file():
        print(f"System Update: Skipped · {REQUIREMENTS.name} Absent · Use Conda.py for the Quant environment")
        return 0
    subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(REQUIREMENTS)], check=True, **windowless())
    print(f"System Update: Completed · {REQUIREMENTS.name}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())