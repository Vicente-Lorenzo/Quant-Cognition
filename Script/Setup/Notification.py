import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI
from Library.Notification import NotificationAPI
from Script.Task import provision

def setup_notification(db):
    NotificationAPI.migrate(db)

def main(database="Quant"):
    with LoggingAPI() as log:
        return provision(log, "Notification", setup_notification, database=database, detail="Schema + 3 Tables")

if __name__ == "__main__":
    raise SystemExit(main())