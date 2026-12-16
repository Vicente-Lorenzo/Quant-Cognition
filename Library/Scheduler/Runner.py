"""The run process: `RunnerCommandAPI`, started as `python -m Library.Scheduler.Runner <task> --database <name>` for every run.

It stays in the module (not among the scripts) because the daemon spawns it by module name."""
from argparse import ArgumentParser, Namespace

from Library.Scheduler.Task import TaskAPI
from Library.Scheduler.Executor import ExecutorAPI
from Library.Database import PostgresDatabaseAPI
from Library.Utility.Command import CommandAPI

class RunnerCommandAPI(CommandAPI):
    """The process the daemon and the manager spawn for one run: it loads the task and executes it through `ExecutorAPI`."""

    def __init__(self) -> None:
        """Names the CLI; it maps no exception to a refusal, so a failure keeps its traceback."""
        super().__init__(name="Runner", refusals=())

    @staticmethod
    def load(database: str, tid: str) -> TaskAPI:
        """Reads a task and detaches it from the connection, which closes before the run starts."""
        with PostgresDatabaseAPI(database=database) as db:
            task = TaskAPI(UID=tid, db=db, autoload=True)
        task._db_ = None
        return task

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the task, its cycle, attempt, trigger, arguments and auditor, and the database."""
        parser.add_argument("tid")
        parser.add_argument("--cycle", default=None)
        parser.add_argument("--retry", type=int, default=0)
        parser.add_argument("--manual", action="store_true")
        parser.add_argument("--arguments", default=None)
        parser.add_argument("--auditor", default=None)
        parser.add_argument("--database", required=True)

    def run(self, args: Namespace) -> int:
        """Executes the run; returns 0 whatever its outcome, which the run row records."""
        task = self.load(args.database, args.tid)
        ExecutorAPI(database=args.database).run(task, cycle=args.cycle, retry=args.retry, manual=args.manual, arguments=args.arguments, auditor=args.auditor)
        return 0

if __name__ == "__main__":
    raise SystemExit(RunnerCommandAPI().main())