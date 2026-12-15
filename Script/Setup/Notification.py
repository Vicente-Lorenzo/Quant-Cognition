"""Setup.Notification: creates the Notification schema (Recipient, Message and Delivery)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI
from Script.Task import provision

def setup_notification(db):
    """Creates the Notification tables.

    Args:
        db: The open database.
    """
    NotificationAPI.migrate(db)

def main(database="Quant"):
    """Creates the Notification schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Notification", setup_notification, database=database, detail="Schema + 3 Tables")

if __name__ == "__main__":
    raise SystemExit(main())