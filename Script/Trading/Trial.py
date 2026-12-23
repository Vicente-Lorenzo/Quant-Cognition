"""Entry point of the daily run of the mandates on trial: a scheduled task that runs each offline from its first day to now and tells `Operations` what it would have made."""
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI, VerboseLevel
from Library.System.Trial import TrialAPI
from Script.Task import attempt

def main(database: str = "Quant") -> int:
    """Runs the trials and returns the task's exit code; one that failed is told in the message and does not fail the task.

    Args:
        database: The database of the scheduler, the book and the market.
    """
    with LoggingAPI() as log: return attempt(log, "Trial", lambda: TrialAPI(database=database).run(), operation="Replay")

if __name__ == "__main__":
    parser = ArgumentParser(prog="Trial", description="Runs every mandate on trial of the deployments offline and tells what it would have made")
    parser.add_argument("--database", default="Quant")
    arguments = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Debug)
    raise SystemExit(main(database=arguments.database))