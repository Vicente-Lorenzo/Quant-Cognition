"""
Data.Market: keeps every tick of the tracked securities in the database.

Two processes share the work and never wait for each other: `Live` saves the broker's price stream and `History` downloads the
past, below normal priority. They meet only in the database, so a long download or a crash of one never delays the other.
"""
import sys
from pathlib import Path
from argparse import ArgumentParser

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Runtime import subordinate
from Script.Data.History import HistoryServiceAPI
from Script.Data.Horizon import HORIZON
from Script.Data.Live import LiveServiceAPI
from Script.Data.Service import SupervisorAPI

class MarketServiceAPI(SupervisorAPI):
    """The supervisor of the two Market processes, `Live` and `History`.

    Respawns a crashed process with a growing backoff, so one never delays the other.
    """

    def __init__(self, *, interval: float = 5.0, backoff: float = 5.0, **kwargs) -> None:
        """
        Args:
            interval: Seconds between two looks at the processes.
            backoff: Seconds a crashed process waits before it starts again, for every crash in a row.
            **kwargs: Forwarded to `SupervisorAPI`.
        """
        super().__init__(script=Path(__file__).resolve(), flag="--feed", name="Market", interval=interval, backoff=backoff, **kwargs)

    def tracked(self) -> dict:
        """Returns the two processes, live first."""
        return {"Live": "Live", "History": "History"}

def main() -> int:
    """Runs the Market supervisor, or one of its two feeds when `--feed` names it.

    Returns:
        The exit code of the service.
    """
    parser = ArgumentParser(prog="Market")
    parser.add_argument("--feed", default=None, choices=["Live", "History"])
    parser.add_argument("--database", default="Quant")
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        if args.feed == "Live": return LiveServiceAPI(database=args.database).serve()
        if args.feed == "History":
            subordinate()
            return HistoryServiceAPI(horizon=HORIZON, database=args.database).serve()
        return MarketServiceAPI(database=args.database).serve()

if __name__ == "__main__":
    raise SystemExit(main())