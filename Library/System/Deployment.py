from argparse import ArgumentParser, Namespace

from Library.Recovery.Snapshot import CatchUp
from Library.Scheduler.Task import TaskAPI
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Runtime import split_arguments

class Transport(EnumerationAPI):

    Command = 0
    OpenAPI = 1

class DeploymentAPI:

    @staticmethod
    def parser() -> ArgumentParser:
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
        parser.add_argument("--paused", action="store_true")
        parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
        parser.add_argument("--run", default=None)
        parser.add_argument("--user", default=None)
        return parser

    @classmethod
    def parse(cls, arguments: str) -> Namespace:
        return cls.parser().parse_args(split_arguments(arguments))

    @staticmethod
    def tickers(settings: Namespace) -> list[str]:
        return [ticker.strip() for ticker in settings.ticker.replace(";", ",").split(",") if ticker.strip()]

    @staticmethod
    def limits(settings: Namespace) -> dict:
        pairs = (("Volume", settings.max_volume), ("Positions", settings.max_positions), ("DailyLoss", settings.daily_loss), ("TotalLoss", settings.total_loss), ("StartBalance", settings.start_balance), ("Zone", settings.zone))
        return {key: value for key, value in pairs if value is not None}

    @classmethod
    def load(cls, db, uid: str) -> tuple[dict, Namespace]:
        row = db.first(schema=TaskAPI.Schema, table=TaskAPI.Table, condition='"UID" = :uid:', parameters={"uid": uid})
        if row is None: raise LookupError(f"Deployment Lookup: Refused · No task {uid}")
        return row, cls.parse(row["Arguments"])