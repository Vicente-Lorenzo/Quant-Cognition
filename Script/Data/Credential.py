"""Entry point: refreshes every vault credential whose token is due, so the Data services always find a valid one."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Credential import VaultAPI
from Library.Logging import LoggingAPI
from Library.Spotware.Token import TokenAPI
from Script.Task import attempt

def refresh_credentials(vault: VaultAPI) -> str:
    """Rotates each due credential of the vault.

    Args:
        vault: The credential vault.

    Returns:
        A detail line with the refreshed, pending and failed counts, then the labels of the pending and failed ones.

    Raises:
        RuntimeError: When any credential failed to refresh; the message is the detail line.
    """
    refreshed, pending, failed = [], [], []
    with vault.scope():
        for row in vault.due():
            label = f"{row['Service']} · {row['Name']}"
            try: (refreshed if vault.rotate(row["UID"]) else pending).append(label)
            except Exception as error: failed.append(f"{label} ({type(error).__name__})")
    detail = " · ".join([f"{len(refreshed)} Refreshed · {len(pending)} Pending · {len(failed)} Failed", *pending, *failed])
    if failed: raise RuntimeError(detail)
    return detail

def main(database="Quant"):
    """Refreshes the due credentials of the database's vault.

    Args:
        database: The database holding the vault.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return attempt(log, "Credential", lambda: refresh_credentials(VaultAPI(database=database, refreshers={"Spotware": TokenAPI.refresh})))

if __name__ == "__main__":
    raise SystemExit(main())