"""A deployment's settings: `DeploymentAPI` parses the arguments of a task into them, and `Transport` names how the live run talks to the platform."""
from argparse import ArgumentParser, Namespace
from pathlib import Path
from typing import Union

from Library.Recovery.Snapshot import CatchUp
from Library.Scheduler.Task import TaskAPI
from Library.Strategy.Ladder import LadderAPI
from Library.Strategy.Markets import MarketsAPI
from Library.System.Limit import LimitAPI
from Library.System.Plan import PlanAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.IO import read_yaml
from Library.Utility.Runtime import split_arguments
from Library.Utility.Typing import MISSING, Missing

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
        parser.add_argument("--strategy", default=None)
        parser.add_argument("--ticker", default=None)
        parser.add_argument("--portfolio", default=None)
        parser.add_argument("--chart", default=None)
        parser.add_argument("--timeframe", default=None)
        parser.add_argument("--account", type=int, required=True)
        parser.add_argument("--parameters", required=True)
        parser.add_argument("--transport", default=Transport.Command.name, choices=Transport.names())
        parser.add_argument("--catch-up", default=CatchUp.Wait.name, choices=CatchUp.names())
        LimitAPI.declare(parser)
        parser.add_argument("--timeout", type=int, default=300)
        parser.add_argument("--handshake", type=int, default=180)
        parser.add_argument("--commit", default=None)
        parser.add_argument("--rehearsal", type=float, default=14.0)
        parser.add_argument("--paused", action="store_true")
        parser.add_argument("--suspended", default=None)
        parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
        parser.add_argument("--run", default=None)
        parser.add_argument("--user", default=None)
        return parser

    @classmethod
    def parse(cls, arguments: Union[str, Missing] = MISSING) -> Namespace:
        """Parses the argument text of a task.

        A deployment names its strategy, its securities and its timeframe, or the file of mandates that does (`--portfolio`). Beside a file, `--parameters` is the
        folder with a file for each mandate, and `--chart` and `--timeframe` only choose the chart the cBot stands on.

        Args:
            arguments: The task's arguments as one string; those of this process when missing.

        Returns:
            The settings.

        Raises:
            SystemExit: If an argument is missing, wrong, or says what the file says.
        """
        parser = cls.parser()
        settings = parser.parse_args(None if arguments is MISSING else split_arguments(arguments))
        if settings.portfolio is None:
            missing = [f"--{key}" for key in ("strategy", "ticker", "timeframe") if getattr(settings, key) is None]
            if missing: parser.error(f"the following arguments are required without --portfolio: {', '.join(missing)}")
            return settings
        beside = [f"--{key}" for key in ("strategy", "ticker") if getattr(settings, key) is not None]
        if beside: parser.error(f"{', '.join(beside)}: not allowed beside --portfolio, whose mandates name theirs")
        return settings

    @staticmethod
    def _listed_(text: Union[str, None]) -> list[str]:
        """Splits a list written on the command line on `,` or `;`, stripped and without empty entries.

        Args:
            text: The list; `None` for an empty one.
        """
        return [entry.strip() for entry in (text or "").replace(";", ",").split(",") if entry.strip()]

    @classmethod
    def suspended(cls, settings: Namespace) -> list[str]:
        """Lists the mandates a person suspends, by name.

        Args:
            settings: The parsed settings.
        """
        return cls._listed_(settings.suspended)

    @classmethod
    def tickers(cls, settings: Namespace) -> list[str]:
        """Lists the securities a deployment trades.

        Args:
            settings: The parsed settings.

        Returns:
            The products of the file of mandates, each once, or the tickers of `--ticker`.

        Raises:
            ValueError: If the file of mandates is refused.
        """
        if settings.portfolio is not None: return list(dict.fromkeys(entry.Product for entry in PlanAPI(settings.portfolio).Mandates))
        return cls._listed_(settings.ticker)

    @classmethod
    def chart(cls, settings: Namespace) -> tuple[str, str]:
        """Names the chart the cBot stands on: its security, the first one traded unless another is given, and its timeframe, a minute when a file of mandates gives each its own.

        Args:
            settings: The parsed settings.

        Raises:
            ValueError: As `tickers`.
        """
        return settings.chart or cls.tickers(settings)[0], str(TimeframeAPI.normalize(settings.timeframe or "M1"))

    @classmethod
    def finest(cls, settings: Namespace) -> list[tuple[str, TimeframeAPI]]:
        """Lists the timeframe each mandate of a deployment acts on, the finest it hears of the security it trades.

        Args:
            settings: The parsed settings.

        Returns:
            The security and the timeframe of each mandate, in the run's order.

        Raises:
            ValueError: As `tickers`, or if a mandate's markets are malformed.
        """
        pinned = Path(settings.parameters)
        if settings.portfolio is None: mandates = [(ticker, ticker, settings.timeframe, {}) for ticker in cls.tickers(settings)]
        else: mandates = [(entry.Name, entry.Product, entry.Timeframe, entry.Changes) for entry in PlanAPI(settings.portfolio).Mandates]
        found = []
        for name, ticker, timeframe, changes in mandates:
            parameters = LadderAPI.merge(read_yaml(pinned / f"{name}.yml" if pinned.is_dir() else pinned), changes)
            found.append((ticker, MarketsAPI.finest(parameters.get("MarketManagement"), TimeframeAPI.normalize(timeframe), ticker)))
        return found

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