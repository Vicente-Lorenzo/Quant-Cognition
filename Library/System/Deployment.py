"""A deployment's settings: `DeploymentAPI` parses the arguments of a task into them, and `Transport` names how the live run talks to the platform."""
from argparse import ArgumentParser, Namespace

from Library.Recovery.Snapshot import CatchUp
from Library.Scheduler.Task import TaskAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Runtime import split_arguments

class Transport(EnumerationAPI):
    """How a deployment reaches the platform: through cTrader's command line or through its Open API."""

    Command = 0
    OpenAPI = 1

class DeploymentAPI:
    """A live deployment's settings, read from the arguments of its scheduled task."""

    @staticmethod
    def parser() -> ArgumentParser:
        """Builds the parser of a deployment's arguments.

        Returns:
            The parser, without a help option.
        """
        parser = ArgumentParser(prog="Deployment", add_help=False)
        parser.add_argument("--strategy", required=True)
        parser.add_argument("--ticker", required=True)
        parser.add_argument("--chart", default=None)
        parser.add_argument("--timeframe", required=True)
        parser.add_argument("--account", type=int, required=True)
        parser.add_argument("--parameters", required=True)
        parser.add_argument("--transport", default=Transport.Command.name, choices=Transport.names())
        parser.add_argument("--catch-up", default=CatchUp.Wait.name, choices=CatchUp.names())
        parser.add_argument("--max-volume", type=float, default=None)
        parser.add_argument("--max-positions", type=int, default=None)
        parser.add_argument("--daily-loss", type=float, default=None)
        parser.add_argument("--total-loss", type=float, default=None)
        parser.add_argument("--start-balance", type=float, default=None)
        parser.add_argument("--zone", default=None)
        parser.add_argument("--timeout", type=int, default=300)
        parser.add_argument("--handshake", type=int, default=180)
        parser.add_argument("--commit", default=None)
        parser.add_argument("--rehearsal", type=float, default=14.0)
        parser.add_argument("--paused", action="store_true")
        parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
        parser.add_argument("--run", default=None)
        parser.add_argument("--user", default=None)
        return parser

    @classmethod
    def parse(cls, arguments: str) -> Namespace:
        """Parses the argument text of a task.

        Args:
            arguments: The task's arguments as one string.

        Returns:
            The settings.
        """
        return cls.parser().parse_args(split_arguments(arguments))

    @staticmethod
    def tickers(settings: Namespace) -> list[str]:
        """Lists the securities a deployment trades.

        Args:
            settings: The parsed settings.

        Returns:
            The tickers of `--ticker`, split on `,` or `;`, stripped and without empty entries.
        """
        return [ticker.strip() for ticker in settings.ticker.replace(";", ",").split(",") if ticker.strip()]

    @staticmethod
    def limits(settings: Namespace) -> dict:
        """Collects the limits a deployment sets for its `LimitAPI`.

        Args:
            settings: The parsed settings.

        Returns:
            The limits that were given, keyed as `LimitAPI` reads them.
        """
        pairs = (("Volume", settings.max_volume), ("Positions", settings.max_positions), ("DailyLoss", settings.daily_loss), ("TotalLoss", settings.total_loss), ("StartBalance", settings.start_balance), ("Zone", settings.zone))
        return {key: value for key, value in pairs if value is not None}

    @classmethod
    def load(cls, db, uid: str) -> tuple[dict, Namespace]:
        """Reads a deployment's task and parses its arguments.

        Args:
            db: The database holding the scheduler's tasks.
            uid: The task's UID.

        Returns:
            The task's row and its parsed settings.

        Raises:
            LookupError: If no task has that UID.
        """
        row = db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
        if row is None: raise LookupError(f"Deployment Lookup: Refused · No task {uid}")
        return row, cls.parse(row["Arguments"])