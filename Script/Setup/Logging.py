"""Setup.Logging: creates the Logging schema, one durable row per captured log, and renders the `VerboseLevel` enumeration for the Connector."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI, VerboseLevel
from Library.Logging.Log import LogAPI
from Script.Setup.Enum import enum_block
from Script.Task import migrate, provision

def logging_block() -> str:
    """Returns the C# source of the `VerboseLevel` enumeration."""
    return enum_block("VerboseLevel", VerboseLevel)

def setup_logging(db):
    """Creates the Logging schema and its table.

    Args:
        db: The open database.
    """
    db.create(schema=LogAPI.Schema)
    migrate(db, LogAPI)

def main(database="Quant"):
    """Creates the Logging schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Logging", setup_logging, database=database, detail=f"{LogAPI.Schema}.{LogAPI.Table}")

if __name__ == "__main__":
    raise SystemExit(main())