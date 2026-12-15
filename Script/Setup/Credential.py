"""Setup.Credential: creates the Credential schema that holds every external secret, with a unique index on service and name."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Credential import CredentialAPI
from Library.Database import QueryAPI
from Library.Logging import LoggingAPI
from Script.Task import migrate, provision

def setup_credential(db):
    """Creates the Credential schema, its table and the unique index.

    Args:
        db: The open database.
    """
    db.create(schema=CredentialAPI.Schema)
    migrate(db, CredentialAPI)
    db.executeone(QueryAPI(f'CREATE UNIQUE INDEX IF NOT EXISTS "Credential_Service_Name_idx" ON "{CredentialAPI.Schema}"."{CredentialAPI.Table}" ("Service", "Name")'))

def main(database="Quant"):
    """Creates the Credential schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Credential", setup_credential, database=database, detail="Schema + 1 Table + 1 Index")

if __name__ == "__main__":
    raise SystemExit(main())